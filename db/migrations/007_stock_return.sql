-- 007_stock_return.sql: give back stock held by an order that will not go out.
-- confirm_order takes same-day stock off the shelf and marks the order stock_reserved. If that order
-- is then cancelled, released, or the customer does not come (no_show), the stock goes back.
-- A trigger, so every path (customer cancel, WhatsApp "NAHI", shopkeeper, auto-release job) is covered
-- and the return happens in the same transaction as the status change.
alter table orders add column stock_reserved boolean not null default false;

create function return_reserved_stock() returns trigger
language plpgsql as $$
begin
  if new.stock_reserved and new.status in ('cancelled', 'released', 'no_show')
     and old.status is distinct from new.status then
    update products p set stock_qty = p.stock_qty + oi.qty
      from order_items oi where oi.order_id = new.id and oi.product_id = p.id;
    new.stock_reserved := false;
  end if;
  return new;
end $$;

create trigger orders_return_stock before update of status on orders
  for each row execute function return_reserved_stock();

-- The shop's date in SQL, for jobs and reports (matches app.timeutil.shop_today).
create function shop_today() returns date language sql stable as $$
  select (now() at time zone (select value #>> '{}' from settings where key = 'timezone'))::date
$$;
