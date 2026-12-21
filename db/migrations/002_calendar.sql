-- 002_calendar.sql: Patna festival and wedding calendar (2025-2027) for demand forecasting.
-- Seeded from db/seed/calendar/*.csv by scripts/load_calendar.py.

create table event_impact (
  event_key     text primary key,
  event_name    text not null,
  event_name_hi text,
  community     text,
  event_type    text check (event_type in ('festival','wedding_day','season','civic')),
  lead_days     int  default 0,
  ghee_lift numeric(4,2), paneer_lift numeric(4,2), butter_lift numeric(4,2),
  makhan_lift numeric(4,2), bread_lift numeric(4,2),
  why           text
);

create table events (
  id          bigserial primary key,
  date        date not null,
  event_key   text not null references event_impact(event_key),
  date_status text default 'confirmed',
  source      text,
  notes       text,
  added_by    text default 'seed',
  unique (date, event_key)
);

create table seasons (
  id         bigserial primary key,
  season_key text not null references event_impact(event_key),
  start_date date not null,
  end_date   date not null,
  source     text, notes text,
  unique (season_key, start_date)
);

create table calendar_sources (
  code   text primary key,
  source text not null,
  url    text
);

create table learned_lift (
  event_key  text references event_impact(event_key),
  item       text check (item in ('ghee','paneer','butter','makhan','bread')),
  lift       numeric(4,2),
  n_obs      int,
  updated_at timestamptz default now(),
  primary key (event_key, item)
);

-- Effective lift per date and item: strongest event in its lead window, times season multiplier.
create view effective_lift as
with items(item) as (values ('ghee'),('paneer'),('butter'),('makhan'),('bread')),
ev as (
  select e.date as event_date, e.event_key, i.lead_days, it.item,
         coalesce(l.lift, case it.item when 'ghee' then i.ghee_lift when 'paneer' then i.paneer_lift
           when 'butter' then i.butter_lift when 'makhan' then i.makhan_lift else i.bread_lift end) as lift
  from events e join event_impact i using (event_key) cross join items it
  left join learned_lift l on l.event_key = e.event_key and l.item = it.item
)
select d::date as date, ev.item, max(ev.lift) as event_lift,
       (array_agg(ev.event_key order by ev.lift desc))[1] as top_event
from ev cross join lateral generate_series(ev.event_date - ev.lead_days, ev.event_date, interval '1 day') d
group by 1, 2;

create view season_lift as
with items(item) as (values ('ghee'),('paneer'),('butter'),('makhan'),('bread'))
select d::date as date, it.item,
       exp(sum(ln(coalesce(l.lift, case it.item when 'ghee' then i.ghee_lift when 'paneer' then i.paneer_lift
           when 'butter' then i.butter_lift when 'makhan' then i.makhan_lift else i.bread_lift end)))) as season_lift
from seasons s join event_impact i on i.event_key = s.season_key cross join items it
left join learned_lift l on l.event_key = s.season_key and l.item = it.item
cross join lateral generate_series(s.start_date, s.end_date, interval '1 day') d
group by 1, 2;

create view upcoming_events as
select e.date, e.date - current_date as days_away, i.event_name, i.event_name_hi, i.lead_days,
       coalesce(l1.lift, i.ghee_lift)   as ghee_lift,
       coalesce(l2.lift, i.paneer_lift) as paneer_lift,
       coalesce(l3.lift, i.butter_lift) as butter_lift,
       coalesce(l4.lift, i.makhan_lift) as makhan_lift,
       coalesce(l5.lift, i.bread_lift)  as bread_lift,
       e.date_status
from events e
join event_impact i using (event_key)
left join learned_lift l1 on l1.event_key = e.event_key and l1.item = 'ghee'
left join learned_lift l2 on l2.event_key = e.event_key and l2.item = 'paneer'
left join learned_lift l3 on l3.event_key = e.event_key and l3.item = 'butter'
left join learned_lift l4 on l4.event_key = e.event_key and l4.item = 'makhan'
left join learned_lift l5 on l5.event_key = e.event_key and l5.item = 'bread'
where e.date between current_date and current_date + 30
order by e.date;
