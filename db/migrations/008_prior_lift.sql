-- 008_prior_lift.sql: festival lifts from priors only (no learned_lift).
-- learned_lift is fitted on all past festivals, so a backtest that used effective_lift could, at an
-- origin in 2025, see a lift learned from a 2026 festival. Backtests read this view instead.
create view prior_lift as
with items(item) as (values ('ghee'),('paneer'),('butter'),('makhan'),('bread')),
ev as (
  select e.date as event_date, e.event_key, i.lead_days, it.item,
         case it.item when 'ghee' then i.ghee_lift when 'paneer' then i.paneer_lift
           when 'butter' then i.butter_lift when 'makhan' then i.makhan_lift else i.bread_lift end as lift
  from events e join event_impact i using (event_key) cross join items it
)
select d::date as date, ev.item, max(ev.lift) as event_lift,
       (array_agg(ev.event_key order by ev.lift desc))[1] as top_event
from ev cross join lateral generate_series(ev.event_date - ev.lead_days, ev.event_date, interval '1 day') d
group by 1, 2;
grant select on prior_lift to janki_app;
