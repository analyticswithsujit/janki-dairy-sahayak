-- 009_rate_limits.sql: fixed-window request counters, shared by every API worker.
-- Unlogged: counters are cheap to lose on a crash, and skipping the WAL keeps each hit fast.
create unlogged table rate_limits (
  key          text not null,          -- e.g. 'login_ip:1.2.3.4', 'turn:user:17'
  window_start timestamptz not null,
  n            int not null,
  primary key (key, window_start)
);
create index rate_limits_window_idx on rate_limits (window_start);
grant select, insert, update, delete on rate_limits to janki_app;
