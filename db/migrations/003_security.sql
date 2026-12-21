-- 003_security.sql: least-privilege roles, Row Level Security, and curated views for text-to-SQL.
-- Roles are created without passwords here; scripts/migrate.py sets passwords from env.

do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'janki_app') then
    create role janki_app login;
  end if;
  if not exists (select 1 from pg_roles where rolname = 'nl2sql_reader') then
    create role nl2sql_reader nologin;
  end if;
end $$;

-- The API role may switch into the reader role for text-to-SQL (SET LOCAL ROLE).
grant nl2sql_reader to janki_app;

grant usage on schema public to janki_app, nl2sql_reader;
grant select, insert, update, delete on all tables in schema public to janki_app;
grant usage, select on all sequences in schema public to janki_app;
revoke all on schema_migrations from janki_app;
grant select on schema_migrations to janki_app;

-- Caller identity for RLS. The server inserts one row per text-to-SQL transaction (as janki_app), then
-- switches to nl2sql_reader. The row is keyed on the transaction id and rolled back afterwards.
-- The reader cannot write or even read this table, so generated SQL cannot change who it is
-- (unlike session GUCs, which any role can set with set_config()).
create table nl2sql_context (
  xid         bigint primary key,
  role        text not null check (role in ('customer','shopkeeper','delivery')),
  customer_id bigint,
  staff_id    bigint
);
grant insert on nl2sql_context to janki_app;

create function app_role() returns text language sql stable security definer set search_path = public as
  $$ select coalesce((select role from nl2sql_context where xid = txid_current()), 'none') $$;
create function app_customer_id() returns bigint language sql stable security definer set search_path = public as
  $$ select customer_id from nl2sql_context where xid = txid_current() $$;
create function app_staff_id() returns bigint language sql stable security definer set search_path = public as
  $$ select staff_id from nl2sql_context where xid = txid_current() $$;
revoke all on function app_role(), app_customer_id(), app_staff_id() from public;
grant execute on function app_role(), app_customer_id(), app_staff_id() to nl2sql_reader, janki_app;

-- Row Level Security --------------------------------------------------------
alter table orders      enable row level security;
alter table order_items enable row level security;
alter table customers   enable row level security;

create policy app_all on orders      to janki_app using (true) with check (true);
create policy app_all on order_items to janki_app using (true) with check (true);
create policy app_all on customers   to janki_app using (true) with check (true);

create policy reader_orders on orders for select to nl2sql_reader using (
     app_role() = 'shopkeeper'
  or (app_role() = 'customer' and customer_id = app_customer_id())
  or (app_role() = 'delivery' and delivery_staff_id = app_staff_id())
);
create policy reader_items on order_items for select to nl2sql_reader using (
  exists (select 1 from orders o where o.id = order_items.order_id)   -- inherits orders RLS
);
create policy reader_customers on customers for select to nl2sql_reader using (
     app_role() = 'shopkeeper'
  or (app_role() = 'customer' and id = app_customer_id())
  or (app_role() = 'delivery' and exists (select 1 from orders o where o.customer_id = customers.id))
);

-- Column-level grants: the reader can never see phone numbers or password hashes, even on base tables.
grant select (id, name, segment, locality, fulfilled_count, no_show_count) on customers to nl2sql_reader;
grant select (id, customer_id, status, fulfilment, due_date, is_bulk, is_event, total_paise,
              advance_required_paise, advance_paid_paise, delivery_staff_id, created_at) on orders to nl2sql_reader;
grant select (order_id, product_id, qty, line_total_paise) on order_items to nl2sql_reader;
grant select (id, sku, item, name_en, name_hi, unit, price_paise, stock_qty, active) on products to nl2sql_reader;
grant select on walk_in_sales, events, event_impact, seasons, learned_lift to nl2sql_reader;

-- Curated views: the only relations the LLM is told about. security_invoker => RLS of the caller applies.
create view v_catalog with (security_invoker = true) as
  select sku, item, name_en, name_hi, unit, round(price_paise / 100.0, 2) as price_rupees
  from products where active;

create view v_stock with (security_invoker = true) as
  select sku, item, name_en, unit, stock_qty from products where active;

create view v_orders with (security_invoker = true) as
  select o.id as order_id, o.customer_id, c.name as customer_name, c.segment, c.locality,
         o.status, o.fulfilment, o.due_date, o.is_bulk, o.is_event,
         round(o.total_paise / 100.0, 2)            as total_rupees,
         round(o.advance_required_paise / 100.0, 2) as advance_required_rupees,
         round(o.advance_paid_paise / 100.0, 2)     as advance_paid_rupees,
         o.delivery_staff_id, o.created_at
  from orders o join customers c on c.id = o.customer_id;

create view v_order_items with (security_invoker = true) as
  select oi.order_id, p.item, p.name_en as product_name, oi.qty, p.unit,
         round(oi.line_total_paise / 100.0, 2) as line_total_rupees
  from order_items oi join products p on p.id = oi.product_id;

create view v_customers with (security_invoker = true) as
  select id as customer_id, name, segment, locality, fulfilled_count, no_show_count,
         trust_score(fulfilled_count, no_show_count) as trust_score
  from customers;

-- Daily units sold per item: walk-in counter sales + fulfilled orders.
create view v_daily_sales with (security_invoker = true) as
  select sale_date as date, item, sum(qty) as qty from (
    select w.sale_date, p.item, w.qty from walk_in_sales w join products p on p.id = w.product_id
    union all
    select o.due_date, p.item, oi.qty from orders o
      join order_items oi on oi.order_id = o.id join products p on p.id = oi.product_id
    where o.status = 'fulfilled'
  ) s group by 1, 2;

create view v_upcoming_events with (security_invoker = true) as select * from upcoming_events;

grant select on v_catalog, v_stock, v_orders, v_order_items, v_customers, v_daily_sales,
                v_upcoming_events, upcoming_events, effective_lift, season_lift to nl2sql_reader;
grant select on all tables in schema public to janki_app;
revoke all on app_users from nl2sql_reader;
revoke all on nl2sql_context from nl2sql_reader;
