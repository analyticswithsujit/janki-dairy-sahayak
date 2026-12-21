-- 006_customer_profile.sql: full customer details, delivery areas, regular customers.
-- A new customer gives name, type and address (with landmark) before the first order is quoted.

-- Delivery areas with road distance from the shop. Demo values from a shop near Ashok Rajpath;
-- the shopkeeper edits this table (or the Excel sheet "Delivery area" shows it).
create table localities (
  name         text primary key,
  aliases      text[] not null default '{}',     -- spellings customers use, incl. Devanagari
  distance_km  numeric(5,1) not null check (distance_km >= 0)
);
insert into localities (name, aliases, distance_km) values
  ('Ashok Rajpath',     '{"ashok rajpath","अशोक राजपथ","pmch","patna university"}', 0.5),
  ('Gandhi Maidan',     '{"gandhi maidan","गांधी मैदान","maidan"}', 1.5),
  ('Fraser Road',       '{"fraser road","frazer road","फ्रेजर रोड","dak bungalow","डाक बंगला"}', 2.0),
  ('Kadamkuan',         '{"kadamkuan","kadam kuan","कदमकुआं"}', 2.0),
  ('Rajendra Nagar',    '{"rajendra nagar","राजेंद्र नगर"}', 3.0),
  ('Boring Road',       '{"boring road","बोरिंग रोड"}', 4.0),
  ('Kidwaipuri',        '{"kidwaipuri","किदवईपुरी"}', 4.0),
  ('Kankarbagh',        '{"kankarbagh","kankar bagh","कंकड़बाग","कंकड़ बाग"}', 5.0),
  ('Gardanibagh',       '{"gardanibagh","gardani bagh","गर्दनीबाग"}', 6.0),
  ('Bailey Road',       '{"bailey road","baily road","बेली रोड"}', 6.0),
  ('Kurji',             '{"kurji","कुर्जी"}', 6.0),
  ('Bahadurpur',        '{"bahadurpur","बहादुरपुर"}', 6.5),
  ('Patna City',        '{"patna city","patna sahib","पटना सिटी","पटना साहिब"}', 8.0),
  ('Anisabad',          '{"anisabad","अनीसाबाद"}', 8.0),
  ('Patliputra Colony', '{"patliputra colony","pataliputra colony","patliputra","पाटलिपुत्र"}', 8.0),
  ('Digha',             '{"digha","दीघा"}', 10.0),
  ('Saguna More',       '{"saguna more","saguna mor","सगुना मोड़"}', 13.0),
  ('Danapur',           '{"danapur","दानापुर"}', 16.0);
grant select on localities to janki_app;

insert into settings (key, value, description) values
  ('delivery_radius_km', '8',  'Home delivery only within this many km of the shop; farther areas get pickup'),
  ('regular_min_orders', '5',  'Fulfilled orders after which a customer counts as a regular'),
  ('regular_min_trust',  '0.8', 'Trust score a regular must keep')
on conflict (key) do nothing;

alter table customers
  add column address        text,                  -- house / flat, street, mohalla, as the customer wrote it
  add column landmark       text,
  add column onboarding     text check (onboarding in ('name','segment','address','area','landmark')),
  add column pending_text   text,                  -- the first order message, quoted once details are in
  -- Customers the shop adds itself are known; self-registered ones (WhatsApp, app) insert NULL here
  -- and must give their details before the first order.
  add column profile_done_at timestamptz default now();

update customers set profile_done_at = null where locality = 'WhatsApp';
update customers set address = 'Pata dukaan ke register mein' where address is null and profile_done_at is not null;

alter table orders add column delivery_address text;   -- snapshot at order time, for the delivery boy

-- naya / regular / dhyan_dein (watch: repeated no-shows) / normal
create function customer_tier(fulfilled int, no_shows int) returns text
language sql stable as $$
  select case
    when fulfilled = 0 and no_shows = 0 then 'naya'
    when no_shows >= 2 and trust_score(fulfilled, no_shows) < 0.6 then 'dhyan_dein'
    when fulfilled >= (select (value #>> '{}')::int from settings where key = 'regular_min_orders')
     and trust_score(fulfilled, no_shows) >= (select (value #>> '{}')::numeric from settings where key = 'regular_min_trust')
      then 'regular'
    else 'normal' end
$$;

create view customer_profile as
  select c.id, c.name, c.phone, c.segment, c.locality, c.address, c.landmark,
         l.distance_km,
         l.distance_km is not null
           and l.distance_km <= (select (value #>> '{}')::numeric from settings where key = 'delivery_radius_km')
           as delivers_here,
         c.fulfilled_count, c.no_show_count, trust_score(c.fulfilled_count, c.no_show_count) as trust,
         customer_tier(c.fulfilled_count, c.no_show_count) as tier,
         c.profile_done_at, c.onboarding, c.created_at
    from customers c left join localities l on l.name = c.locality;
grant select on customer_profile to janki_app;
-- Text-to-SQL keeps its column grants from 003: it never sees address, landmark or phone.
