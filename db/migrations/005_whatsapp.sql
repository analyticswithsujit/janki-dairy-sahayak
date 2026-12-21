-- 005_whatsapp.sql: inbound WhatsApp messages (dedupe Meta's webhook retries + audit of what was heard)
create table wa_inbound (
  message_id  text primary key,              -- Meta's wamid; a retry with the same id is ignored
  from_phone  text not null,
  kind        text not null check (kind in ('text','audio','other')),
  body        text,                          -- text, or the transcript of a voice note
  stt_ms      int,
  reply       text,
  received_at timestamptz not null default now()
);
create index wa_inbound_phone_idx on wa_inbound (from_phone, received_at desc);
grant select, insert, update on wa_inbound to janki_app;
