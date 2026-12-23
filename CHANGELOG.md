# Changelog

All notable changes. Dates are IST.

## [Unreleased] - fixes from testing the live demo

### Fixed
- "na" then "haan" could confirm an older read-back: a new quote now retires earlier ones, "na"
  retires all of them, and a bare "haan" with nothing open asks what the customer wants.
- A bare HAAN/NAHI on WhatsApp counts as a reminder answer only when our last message to that
  number was the reminder, and then only for that order; it never cancels an order nobody asked about.
- Follow-ups without a product ("order ghar par deliver kare", "khud le jaunga", "parso chahiye")
  change the pending read-back instead of "samajh nahi aaya"; 35 everyday phrasings are now tested.
- Seeded names pair naturally (no more "Rekha Kumar"); existing demo databases are fixed once on boot.
- Render: pasted connection strings are cleaned; image 10.4 GB to 1.3 GB; libgomp1 for LightGBM.

- Groq retired `llama-3.3-70b-versatile` (404 on every call, so the demo silently ran on rules):
  now `openai/gpt-oss-120b` with low reasoning effort; HTTP errors log the provider's error code.

### Added
- Hosted speech-to-text (`STT_PROVIDER=openai_compat`, e.g. Groq) for small hosts; Render + Neon deploy.
- Hosted LLM on the live demo (Groq free tier, reuses the STT key) for phrasings the rules don't
  understand. Rules first; read-backs and confirmations always use the checked template.

## [0.3.0] - 2026-12-21: production hardening

### Added
- Voice barge-in: the reply is spoken from a background task; customer speech stops the audio.
- Rate limits in Postgres (login per IP and per account, turns per user across chat, voice and
  WhatsApp, text-to-SQL, voice sockets).
- `/health/live`, `/health/ready` (alias `/readyz`), JSON logs with `request_id`, per-turn
  `stt_ms` / `agent_ms` / `tts_ms`.
- LLM retries with jittered backoff; one text-to-SQL self-correction on SQL errors (never on a
  firewall block, permission error or timeout).

### Fixed
- Same-day stock is returned when an order is cancelled, released or a no-show (database trigger).
- "Today" is the shop's date (IST) everywhere, including text-to-SQL; it used to flip at 05:30 IST in UTC.
- Backtests use prior festival lifts only; learned lifts leaked the future (0.5 to 1.1 WAPE points).
- Forecast item codes are fixed across fit and predict.

## [0.2.0] - 2026-12-21: WhatsApp, Excel, customer onboarding

### Added
- WhatsApp ordering by text and voice note through the Meta Cloud API webhook (HMAC-checked,
  deduplicated), and a local simulator at `/whatsapp-demo`.
- Automatic Excel workbook for the shopkeeper after every order change; optional Google Sheet.
- New customers give name, type, address and landmark before their first order; delivery range by
  area distance; customer tiers (Naya, Regular, Normal, Dhyan dein).

### Fixed
- 0.5 kg was written as "1 kg" in the Excel export.

## [0.1.0] - 2026-12-19: first complete system

### Added
- Architecture doc and ADRs; Postgres schema with Row Level Security; Patna festival calendar.
- JWT roles (customer, shopkeeper, delivery); order tools with read-back; sqlglot SQL firewall;
  grounded replies with a number check; no-show reminders, call alerts and auto-release.
- Streaming voice: Silero VAD (ONNX), faster-whisper partials, WebSocket, edge-tts; STT eval.
- Demand forecasting (seasonal naive, calendar naive, LightGBM) with a rolling backtest and prep plan.
- PWA storefront, shopkeeper dashboard and delivery list; CI, Dockerfile, Makefile.
