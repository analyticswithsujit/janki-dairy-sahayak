-- 004_settings.sql: shop policy defaults. The shopkeeper edits these from the dashboard.
insert into settings (key, value, description) values
  ('no_advance_max_kg',      '5',        'Max quantity per line (kg items) that needs no advance'),
  ('advance_pct',            '30',       'Advance as a percent of the order total for bulk/event orders'),
  ('advance_round_to_rupees','10',       'Round the advance up to a multiple of this many rupees'),
  ('trust_min_no_advance',   '0.6',      'Customers below this trust score always pay an advance'),
  ('trust_waive_advance',    '0.9',      'Regulars at or above this trust (and 10+ fulfilled orders) skip the bulk advance; event orders still pay'),
  ('trust_waive_min_orders', '10',       'Fulfilled orders needed before the bulk advance can be waived'),
  ('reminder_1_time',        '"10:00"',  'Day-before reminder 1 (local time)'),
  ('reminder_2_time',        '"18:00"',  'Day-before reminder 2 if no reply'),
  ('call_alert_time',        '"08:00"',  'Due-day call-to-confirm alert for the shopkeeper'),
  ('auto_release_time',      '"12:00"',  'Due-day auto-release of unconfirmed orders without advance'),
  ('timezone',               '"Asia/Kolkata"', 'Shop timezone'),
  ('shop_name',              '"Janki Ghee Bhandar"', 'Shown in messages'),
  ('shop_phone',             '"+919000000000"', 'Shop WhatsApp number (demo placeholder)'),
  ('safety_stock_z',         '1.28',     'z-score for prep safety stock (1.28 ~ 90% service level)');
