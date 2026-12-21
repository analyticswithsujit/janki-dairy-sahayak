-- 001_core.sql: core ordering schema for Janki Dairy Sahayak
-- Money is integer paise. Quantities are numeric(10,3) in the product's unit.

create table schema_migrations (
  version    text primary key,
  applied_at timestamptz not null default now()
);

create table settings (
  key         text primary key,
  value       jsonb not null,
  description text not null,
  updated_at  timestamptz not null default now()
);

create table customers (
  id           bigserial primary key,
  name         text not null,
  phone        text not null unique check (phone ~ '^\+91[6-9][0-9]{9}$'),
  segment      text not null check (segment in ('home','restaurant','event')),
  locality     text not null,
  language     text not null default 'hi' check (language in ('hi','en','hinglish')),
  fulfilled_count int not null default 0,
  no_show_count   int not null default 0,
  created_at   timestamptz not null default now()
);

-- Beta-smoothed reliability; see docs/ARCHITECTURE.md 3.5
create function trust_score(fulfilled int, no_shows int) returns numeric
language sql immutable as $$
  select round((fulfilled + 4)::numeric / (fulfilled + 2 * no_shows + 5), 3)
$$;

create table app_users (
  id            bigserial primary key,
  username      text not null unique,
  password_hash text not null,
  role          text not null check (role in ('customer','shopkeeper','delivery')),
  customer_id   bigint references customers(id),
  display_name  text not null,
  active        boolean not null default true,
  check ((role = 'customer') = (customer_id is not null))
);

create table products (
  id            bigserial primary key,
  sku           text not null unique,
  item          text not null check (item in ('ghee','makhan','butter','paneer','bread')),
  name_en       text not null,
  name_hi       text not null,
  aliases       text[] not null default '{}',     -- Hinglish / Devanagari spellings for matching
  unit          text not null check (unit in ('kg','packet')),
  price_paise   int  not null check (price_paise > 0),  -- per unit
  stock_qty     numeric(10,3) not null default 0 check (stock_qty >= 0),
  no_advance_max_qty numeric(10,3),                 -- null = use settings.no_advance_max_kg
  min_qty       numeric(10,3) not null default 0.25,
  qty_step      numeric(10,3) not null default 0.25,
  active        boolean not null default true,
  image_url     text
);

create table delivery_staff (
  id       bigserial primary key,
  user_id  bigint not null unique references app_users(id),
  name     text not null,
  phone    text not null
);

create table orders (
  id              bigserial primary key,
  customer_id     bigint not null references customers(id),
  status          text not null default 'placed' check (status in
                    ('placed','confirmed','out_for_delivery','fulfilled','cancelled','no_show','released')),
  channel         text not null default 'voice' check (channel in ('voice','chat','whatsapp','walk_in','phone')),
  fulfilment      text not null default 'pickup' check (fulfilment in ('pickup','delivery')),
  due_date        date not null,
  is_bulk         boolean not null default false,   -- any line above the no-advance limit
  is_event        boolean not null default false,
  total_paise     int  not null check (total_paise >= 0),
  advance_required_paise int not null default 0,
  advance_paid_paise     int not null default 0,
  customer_confirmed_at  timestamptz,               -- reply to a reminder
  delivery_staff_id bigint references delivery_staff(id),
  notes           text,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now()
);
create index orders_due_idx on orders (due_date, status);
create index orders_customer_idx on orders (customer_id);

create table order_items (
  id           bigserial primary key,
  order_id     bigint not null references orders(id) on delete cascade,
  product_id   bigint not null references products(id),
  qty          numeric(10,3) not null check (qty > 0),
  unit_price_paise int not null,
  line_total_paise int not null
);
create index order_items_order_idx on order_items (order_id);

-- Server-side quote awaiting read-back confirmation (never trusted from the client)
create table order_quotes (
  id           uuid primary key default gen_random_uuid(),
  customer_id  bigint not null references customers(id),
  payload      jsonb not null,          -- lines, totals, advance, due_date: all computed server-side
  expires_at   timestamptz not null default now() + interval '10 minutes',
  used_order_id bigint references orders(id),
  created_at   timestamptz not null default now()
);

-- Walk-in sales that never become orders (counter sales); used for forecasting
create table walk_in_sales (
  id          bigserial primary key,
  sale_date   date not null,
  product_id  bigint not null references products(id),
  qty         numeric(10,3) not null check (qty > 0)
);
create index walk_in_sales_date_idx on walk_in_sales (sale_date);

create table reminders (                -- outbox
  id           bigserial primary key,
  order_id     bigint not null references orders(id) on delete cascade,
  kind         text not null check (kind in ('reminder_1','reminder_2','call_alert','auto_release')),
  due_at       timestamptz not null,
  status       text not null default 'pending' check (status in ('pending','sent','skipped','failed')),
  attempts     int not null default 0,
  last_error   text,
  sent_at      timestamptz,
  unique (order_id, kind)
);
create index reminders_due_idx on reminders (status, due_at);

create table shop_alerts (
  id           bigserial primary key,
  order_id     bigint not null references orders(id) on delete cascade,
  kind         text not null check (kind in ('call_to_confirm','auto_released','low_stock','prep')),
  title        text not null,
  call_script  text,
  wa_me_link   text,
  resolved_at  timestamptz,
  created_at   timestamptz not null default now(),
  unique (order_id, kind)
);

create table audit_log (
  id         bigserial primary key,
  at         timestamptz not null default now(),
  actor      text not null,
  role       text not null,
  action     text not null,
  detail     jsonb not null default '{}',
  verdict    text not null default 'ok'
);
