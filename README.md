# Janki Dairy Sahayak

[![CI](https://github.com/analyticswithsujit/janki-dairy-sahayak/actions/workflows/ci.yml/badge.svg)](https://github.com/analyticswithsujit/janki-dairy-sahayak/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Postgres 16](https://img.shields.io/badge/postgres-16-336791)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

> **Grandma's trusted taste, now just a voice away.**

A voice-first ordering assistant for **Janki Ghee Bhandar**, a family dairy shop in Patna, Bihar,
named after my grandmother. Customers order ghee, makhan, butter, paneer and bread by speaking in
Hindi, English or Hinglish. The shopkeeper asks questions in plain language, gets a daily prep plan
that knows about Chhath and the wedding season, and never loses stock to a 25 kg paneer order that
nobody comes to collect.

Built from scratch as an AI engineering project: streaming speech-to-text, an LLM agent with fixed
tools, text-to-SQL behind a parser firewall and Row Level Security, grounded replies, and demand
forecasting, all with tests, evals and CI. Everything runs on free tools.

```
Customer: "kal ke liye dhai kilo malai paneer aur 2 packet bread ghar bhej dena"
Sahayak:  "Manoj ji, aapka order: 2.5 kg Malai paneer (₹1,150), 2 packets White bread (₹90).
           Kul ₹1,240, 21 Dec ko delivery. Order pakka karein? Haan ya nahi boliye."
Customer: "haan"
Sahayak:  "Dhanyavaad ji! Order number 6634 pakka ho gaya, 21 Dec ke liye."
```

## Screenshots

| Customer: order read-back | Customer: confirmed | Delivery |
|---|---|---|
| ![](docs/screenshots/2-customer-readback.png) | ![](docs/screenshots/3-customer-confirmed.png) | ![](docs/screenshots/5-delivery.png) |

Shopkeeper dashboard (call-to-confirm alerts with a warm call script, 14-day prep plan, Hinglish
questions answered by firewalled text-to-SQL): [docs/screenshots/4-shopkeeper-dashboard.png](docs/screenshots/4-shopkeeper-dashboard.png)

**Ordering on WhatsApp** (text or voice note) uses the same agent. Try it locally at
`/whatsapp-demo`, and every order lands in an Excel file for the shopkeeper:
**[docs/WHATSAPP_AND_EXCEL.md](docs/WHATSAPP_AND_EXCEL.md)**.

| WhatsApp: text order and reminder | WhatsApp: voice note |
|---|---|
| ![](docs/screenshots/6-whatsapp-text-order.png) | ![](docs/screenshots/7-whatsapp-voice-note.png) |

| New customer: details first, then the order | Shopkeeper: customers and tiers |
|---|---|
| ![](docs/screenshots/9-whatsapp-new-customer.png) | ![](docs/screenshots/10-dashboard-customers.png) |

New here? Read **[docs/WALKTHROUGH.md](docs/WALKTHROUGH.md)** (one order followed through every part,
plus interview Q&A). On Windows: **[docs/RUN_ON_WINDOWS.md](docs/RUN_ON_WINDOWS.md)**.

## What it does

| Capability | How |
|---|---|
| **Voice ordering** | Browser mic → WebSocket → Silero VAD → streaming faster-whisper (partials every 700 ms) → agent → edge-tts reply |
| **Safe writes** | Orders go only through typed tools: `quote_order` → read-back → "haan" → `confirm_order` (idempotent) |
| **Grounded answers** | The database does all maths. The LLM only rephrases a template, and a number check rejects any reply with a number that is not in the facts |
| **Questions in plain language** | Text-to-SQL, checked by a sqlglot firewall, run as a read-only role under Postgres RLS |
| **Roles** | Customer, shopkeeper, delivery boy, with JWT RBAC in the API and RLS in the database |
| **No-show protection** | 5 kg no-advance threshold (a DB setting), trust score, 2 WhatsApp reminders, call-to-confirm alert with a warm call script, auto-release |
| **Demand forecasting** | LightGBM vs seasonal-naive baselines with the Patna festival and *lagan* calendar; prep plan = forecast + booked orders + safety stock |
| **WhatsApp ordering** | Meta Cloud API webhook (HMAC-checked, deduplicated by message id). Text and voice notes (ffmpeg + Whisper) go to the same agent; unknown numbers are registered; replies to reminders confirm the order |
| **New customer details** | Before the first order: name, type, full address and landmark, one question at a time. The area gives the distance from the shop; "ghar bhej do" uses the saved address, or becomes pickup beyond the delivery radius. Customers are tagged Naya / Regular / Dhyan dein from order history |
| **Shopkeeper's Excel** | Every order change rebuilds `exports/janki_orders.xlsx` (today and tomorrow, all orders, customers, rates); optional Google Sheet; one way only, so Excel can never change an order |
| **Storefront** | Installable PWA with catalog, mic, order status, shopkeeper dashboard and delivery list |

## How this was built

I designed and directed this project and built it with **Claude Code** as my pair programmer. I set
the requirements, the guardrails (database does all maths, fixed order tools, three security layers,
free tools only) and every product decision; the agent wrote the code under that direction; and
nothing shipped until tests, evals or an external senior review had checked it. Those checks caught
real defects, including an RLS identity spoof, a backtest leak that flattered the model by up to
1.1 WAPE points, and Whisper mishearing "दो किलो घी" (fixed: 50% → 63% of orders understood).

The full account, with who did what, my decisions and every defect caught:
**[docs/BUILDING_WITH_AI.md](docs/BUILDING_WITH_AI.md)**.

## Architecture

```mermaid
flowchart LR
  subgraph Client[PWA]
    MIC[Mic AudioWorklet<br/>16 kHz PCM16] -->|WebSocket| WS
    UI[Catalog / dashboard] -->|REST + JWT| API
  end
  subgraph Server[FastAPI]
    WS[/ws/voice/] --> VAD[Silero VAD<br/>ONNX] --> STT[faster-whisper<br/>partial + final]
    STT --> AGENT
    API[/chat, /orders, /ask/] --> AGENT[Agent<br/>intent → fixed tool]
    AGENT --> TOOLS[Order tools<br/>quote / confirm / cancel]
    AGENT --> NL2SQL[Text-to-SQL] --> FW[sqlglot firewall]
    AGENT --> WRITER[Grounded writer<br/>LLM + number check]
    WRITER --> TTS[edge-tts]
    JOBS[Job runner] --> NOSHOW[No-show engine] --> NOTIFY[Notifier<br/>WhatsApp Cloud API / wa.me]
    FC[Forecaster<br/>LightGBM] --> PREP[Prep plan]
  end
  TOOLS --> DB[(Postgres 16 / Supabase<br/>RLS)]
  FW -->|nl2sql_reader, READ ONLY| DB
  NOSHOW --> DB
  FC --> DB
```

Full design, latency budget and trade-offs: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
Decision records: [docs/adr/](docs/adr/).

## Engineering decisions worth reading

1. **Text-to-SQL in three independent layers** ([ADR-0001](docs/adr/0001-text-to-sql-defense-in-depth.md)).
   JWT decides which views exist for the caller; sqlglot parses and allow-lists (one `SELECT`, views
   only, function allowlist, enforced `LIMIT`, SQL regenerated from the checked AST); then the query
   runs as `nl2sql_reader` in a read-only transaction under RLS. Identity for RLS is a per-transaction
   row the reader cannot read or write, **not** `set_config()`, which any role can call to impersonate
   the shopkeeper. The tests prove a customer gets only their own rows *even when the firewall is
   bypassed* (`tests/test_rls.py`).
2. **Fixed tools, not a free-form agent** ([ADR-0002](docs/adr/0002-explicit-state-machine-agent.md)).
   Money flows are a state machine with a server-side quote and an explicit read-back confirmation.
3. **Numbers come from the DB** ([ADR-0003](docs/adr/0003-grounded-replies-number-check.md)).
   The number check understands ₹1,98,000, Devanagari digits and *dedh/dhai/aadha*.
4. **Silero VAD without PyTorch.** The ONNX model shipped in the wheel is run with onnxruntime
   directly, which keeps the image small and cold starts fast.
5. **Entity accuracy over WER.** "do kilo" vs "do kilo ka" is a WER error; "do" vs "dus" is a wrong
   order. The STT eval reports both.
6. **Direct multi-horizon forecasting.** No lag shorter than the 14-day horizon, with a leakage test;
   backtests use prior festival lifts only, never lifts learned from later festivals.
7. **Safe with many workers.** Order idempotency lives in Postgres (`order_quotes.used_order_id`,
   `wa_inbound` message ids), not in memory; only a voice socket's audio state is per-connection.
   See [ARCHITECTURE.md §3.10](docs/ARCHITECTURE.md).
8. **Barge-in.** The reply is spoken from a background task while the socket keeps listening; when the
   customer starts talking, the audio stops at once (an order being written is never cut half way).
9. **Rate limits in Postgres.** Login brute force and LLM cost spikes are capped per IP, per account
   and per user, with counters every worker shares.

## Results

**Demand forecasting** (synthetic data driven by the real Patna calendar; rolling origin,
12 origins × 14-day horizon, `python -m app.forecast.backtest`, data seeded with `--today 2026-12-21`;
the backtest reads prior festival lifts only, so it never sees a lift learned from a later festival):

| model | WAPE all days | MAPE all days | bias | WAPE on festival / wedding days |
|---|---|---|---|---|
| seasonal naive (baseline) | 30.8% | 37.1% | +0.2% | 34.0% |
| calendar naive (baseline × festival priors) | 22.7% | 26.6% | +3.7% | 29.3% |
| **LightGBM (global, calendar features)** | **20.9%** | **26.1%** | **+2.3%** | **21.5%** |

The nightly job learns the shop's real festival lift from sales: for Chhath Kharna it learns a ghee
lift of 3.30 against a prior of 3.5. Using those learned lifts inside the backtest would leak the
future: it makes LightGBM look 0.5 points better (20.4%) and calendar naive 1.1 points better, which is
why backtests read the `prior_lift` view.

**Security red-team:** 33 attack queries × 3 roles, 100% blocked by the firewall; RLS holds with
the firewall bypassed. **Tests:** 284 passing (unit, Postgres integration, RLS, WebSocket and barge-in, WhatsApp webhook, onboarding, Excel export, LLM retries, readiness, rate limits).

**Text-to-SQL** ([evals/text2sql](evals/text2sql)): the offline pattern matcher scores 6/15 on
execution accuracy and is the floor; run `make eval-sql` with `LLM_PROVIDER=openai_compat` and a
Qwen3 model for the real number.

**Speech-to-text** ([evals/stt](evals/stt), full report in
[results/stt_small_auto.md](evals/stt/results/stt_small_auto.md)): 30 Hindi, Hinglish and English order
utterances × 2 neural voices × clean / 20 dB / 10 dB shop noise = 180 files, streamed in 40 ms frames
through the production VAD + STT path. faster-whisper `small`, int8, 4 shared CPU cores, language
auto-detect:

| language | WER (clean) | entity accuracy, clean | entity accuracy, 10 dB noise |
|---|---|---|---|
| English | 19.0% | 79% | 64% |
| Hindi | 41.9% | 62% | 62% |
| Hinglish | 53.5% | 50% | 38% |
| **all** | **38.1%** | **63%** | **54%** |

Final-transcript compute: p50 2.7 s, p95 3.3 s on CPU, so end of speech to transcript is about 3.7 s
at p95, well above the 1.3 s budget.

What the eval changed: the first run showed Whisper writing *"मुझे तो किलो गी चाही"* for
*"मुझे दो किलो घी चाहिए"*. It drops aspiration (घ→ग), swaps retroflex and dental (ढाई→दाई) and
writes English numbers in Devanagari (वन केजी). Phonetic folding in the NLU, scored again on the
**same transcripts**, raised clean entity accuracy from 50% to 63% (Hindi 44%→62%, Hinglish 31%→50%).
That is still far from good enough to skip confirmation, which is exactly why every order is read
back before it is written. Next steps, in order of expected gain: a larger model (`large-v3-turbo`) on a GPU or
`distil` for latency, forcing `language="hi"` for Hinglish, LLM slot extraction on the n-best list,
and fine-tuning on real recordings. Synthetic speech is optimistic, so real recordings go under
`evals/stt/audio/real/`.

## Live demo

**https://janki-dairy-sahayak.onrender.com** (Render free web service + Neon free Postgres). Log in as
`customer1` / `customer@demo`, `shopkeeper` / `janki@demo` or `delivery1` / `delivery@demo`; the
WhatsApp simulator is at `/whatsapp-demo`. Setup is one Blueprint (`render.yaml`); `deploy/render/start.sh`
derives the least-privilege `janki_app` connection from the owner URL, runs migrations, and seeds
synthetic data on first boot. Render redeploys `main` only after CI passes.

Free-tier trade-offs, chosen on purpose: the service sleeps after 15 idle minutes (first visit then
takes about a minute), and speech-to-text runs on a hosted Whisper (`whisper-large-v3-turbo` through
Groq's OpenAI-compatible API, `STT_PROVIDER=openai_compat`) because in-process Whisper plus the app
peaks near 550 MB, over the 512 MB plan. Local faster-whisper stays the default everywhere else, and
the hosted path skips live partials so each utterance costs one request.

The live demo also turns on a hosted LLM (`llama-3.3-70b-versatile` on Groq's free tier, same key)
for the long tail of Hindi and Hinglish the rules don't cover. The tested rule parser still goes
first; the LLM only sees what the rules call unknown, read-backs and confirmations always use the
checked template, and any other LLM reply with a number not in the database facts is replaced by
the template. If Groq is slow, rate-limited or down, the turn falls back to the rules within 6 s.

## Quick start

```bash
git clone <this repo> && cd janki-dairy-sahayak
python -m venv .venv && . .venv/bin/activate
make install                      # API, tests, forecasting, Silero VAD (no torch)
make db                           # Postgres 16 in Docker (or point .env at Supabase)
cp .env.example .env
make bootstrap                    # migrations + Patna calendar + synthetic data
make run                          # http://localhost:8000  (API docs at /docs)
```

Demo logins: `customer1 / customer@demo`, `shopkeeper / janki@demo`, `delivery1 / delivery@demo`.

* **Voice:** `make install-voice`. The first run downloads the Whisper model from Hugging Face.
* **LLM:** works offline with `LLM_PROVIDER=rules`. For natural replies and real text-to-SQL, run
  `ollama pull qwen3:8b` and set `LLM_PROVIDER=openai_compat`. Any OpenAI-compatible endpoint works.
* **WhatsApp:** create a Meta developer app, use its free test number, add an `order_reminder`
  template, then set `NOTIFIER=whatsapp_cloud` and the `WHATSAPP_*` variables. Without it, reminders
  print to the console and the dashboard offers a one-tap `wa.me` link.
* **Jobs:** `python -m app.jobs tick` every 15 minutes (reminders, alerts, auto-release) and
  `python -m app.jobs nightly` once a day (learn festival lifts).

## Project layout

```
app/
  api/            FastAPI app, routers (auth, orders, chat/ask, shop, forecast, voice WebSocket)
  security/       JWT + RBAC, sqlglot firewall
  domain/         order tools, advance policy + trust score, no-show engine, NLU, agent
  llm/            LLM clients, grounded writer, number check, text-to-SQL
  voice/          Silero VAD (ONNX), segmenter, faster-whisper STT, edge-tts, streaming session
  forecast/       data loading, models, backtest, prep plan, learned lifts
  notify/         notifier interface, WhatsApp Cloud API, wa.me
  jobs/           tick / nightly runner
db/migrations/    schema, calendar, roles + RLS + views, settings
db/seed/calendar/ Patna festival and wedding calendar 2025-2027 (389 dated events, 34 seasons)
scripts/          migrate, load calendar, synthetic data, bootstrap
evals/            STT (WER, entity accuracy, latency) and text-to-SQL (execution accuracy)
web/              PWA (no build step)
tests/            unit, Postgres integration, RLS, red-team, WebSocket, WhatsApp, onboarding, Excel, ops, rate limits (284 cases)
```

## Data

All customers, phones, restaurants, prices and sales are **synthetic** and generated
deterministically (`scripts/seed_synthetic.py`). Demand follows the festival calendar, weekday
pattern, growth and noise. The festival and wedding calendar is real and sourced
(`db/seed/calendar/sources.csv`); per-item lifts are priors from local food customs, which the model
replaces with learned lifts.

## Roadmap

- [ ] Real recordings from family members for the Hinglish STT eval, and a fine-tune comparison
- [ ] Google Sheet sync (orders DB → sheet; calendar sheet → DB)
- [ ] UPI deep link for the advance payment
- [ ] Product photos in Supabase Storage with shopkeeper upload
- [ ] LangGraph port of the agent if multi-turn slot filling grows

## License

MIT © 2026 Sujit Kumar
