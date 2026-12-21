# Janki Dairy Sahayak: Architecture

> *Grandma's trusted taste, now just a voice away.*

Janki Dairy Sahayak is a voice-first ordering assistant for **Janki Ghee Bhandar**, a family dairy
shop in Patna, Bihar. Customers order ghee, makhan, butter, paneer and bread by speaking in Hindi,
English or Hinglish. The shopkeeper gets grounded answers about stock, orders and demand, and the
delivery boy sees only his deliveries.

This document is the design of record. Decisions that were contested are written up as ADRs in
[`docs/adr/`](adr/).

---

## 1. Goals and non-goals

**Goals**

1. A customer can place, check and cancel an order by voice, with a read-back confirmation before
   anything is written.
2. Every number the assistant says (price, total, quantity, advance, forecast) comes from the
   database. The LLM only phrases the reply.
3. Natural-language questions ("aaj kitne order pending hain?") are answered by text-to-SQL that
   cannot read or change data outside the caller's role.
4. Big and event orders do not turn into no-shows that waste perishable stock.
5. The shopkeeper sees a daily prep suggestion that accounts for festivals and wedding season.
6. Everything runs on free tools: open-weights models, free tiers, open-source libraries.

**Non-goals (v1)**: online payments (advance is recorded, not collected), multi-shop tenancy,
route optimisation for deliveries, native mobile apps (a PWA covers it).

## 2. System context

```
 Customer (PWA / WhatsApp)     Shopkeeper (PWA dashboard)     Delivery boy (PWA)
          │  voice / text                 │                         │
          ▼                               ▼                         ▼
 ┌───────────────────────────── FastAPI service ───────────────────────────────┐
 │  /ws/voice  ──►  VAD (Silero) ─► STT (faster-whisper) ─┐                     │
 │  /chat      ─────────────────────────────────────────── ▼                    │
 │                                            Agent (intent → tool router)      │
 │  JWT auth + RBAC (customer | shopkeeper | delivery)     │                     │
 │       ┌──────────────┬───────────────────┬─────────────┴──────┐             │
 │   Order tools    Text-to-SQL         No-show engine       Forecaster         │
 │ (quote/confirm)  (sqlglot firewall)  (policy, trust,      (baseline,         │
 │       │          + read-only role    reminders, alerts)    LightGBM,         │
 │       │          + RLS)                    │               Prophet)          │
 │       ▼               ▼                    ▼                  ▼              │
 │                 Grounded reply writer (LLM phrases, number check)             │
 │                          │                                                   │
 │                          ▼  edge-tts (hi-IN) ─► audio back on the socket     │
 └──────────────────────────┬──────────────────────────────┬───────────────────┘
                            ▼                              ▼
              Postgres 16 / Supabase (RLS)       Notifier interface
              orders, customers, settings,       ├─ WhatsApp Cloud API (test number)
              calendar, learned_lift, audit      ├─ wa.me one-tap link (fallback)
                                                 └─ Console (dev/tests)
```

## 3. Components

### 3.1 Data layer (Postgres 16, Supabase free tier in production)

| Table | Purpose |
|---|---|
| `app_users` | Login identity, role (`customer`, `shopkeeper`, `delivery`), bcrypt hash |
| `customers` | Name, phone, segment (`home`, `restaurant`, `event`), locality, trust counters |
| `products` | SKU, names (en/hi/Hinglish aliases), unit, price in paise, stock, optional per-product no-advance limit |
| `orders`, `order_items` | Header + lines. Money is integer paise; quantities are `numeric(10,3)` |
| `order_quotes` | Server-side quote awaiting read-back confirmation; expires after 10 min |
| `settings` | Typed key/value: `no_advance_max_kg` = 5, `advance_pct` = 30, reminder times, trust cut-offs |
| `reminders` | Outbox of scheduled notifications (idempotent, retried) |
| `shop_alerts` | Call-to-confirm alerts with the generated call script and wa.me link |
| `event_impact`, `events`, `seasons`, `learned_lift` | Patna festival and wedding calendar (2025 to 2027) |
| `daily_sales` | Materialised daily sales per item for forecasting |
| `audit_log` | Every tool call and every text-to-SQL query, with the caller and the verdict |

**Money and units.** Prices and totals are stored as integer paise and computed in SQL, never by
the LLM and never with floats. Each product has a unit (`kg` or `packet`).

### 3.2 Security: three independent layers

1. **API layer: JWT + RBAC.** Short-lived HS256 access tokens carry `sub`, `role` and, for
   customers, `customer_id`. FastAPI dependencies enforce role per route.
2. **Query layer: sqlglot firewall** (text-to-SQL only). The generated SQL is parsed, not
   regex-matched. Rejected unless *all* hold: exactly one statement; a `SELECT` (CTEs allowed);
   every table is in the caller role's allowlist of **views**; no system schemas
   (`pg_catalog`, `information_schema`); no denylisted functions (`pg_sleep`, `pg_read_file`,
   `dblink`, `set_config`, `lo_*`, ...); no `SELECT INTO`, no locking clauses. A `LIMIT` is
   injected or clamped.
3. **Database layer: least-privilege role + Row Level Security.** Text-to-SQL runs as
   `nl2sql_reader`, which has `SELECT` on the curated `v_*` views only, inside a
   `READ ONLY` transaction with `statement_timeout`. The server writes the caller's identity into
   `nl2sql_context`, keyed on the transaction id, *before* switching role; the reader can neither
   read nor write that table, and the transaction is always rolled back. RLS policies on the base
   tables filter rows by it. Session settings (`set_config`) are deliberately not used, because any
   role can call `set_config` and impersonate the shopkeeper. A customer who tricks the LLM into
   "show all orders" gets only their own rows, even if the firewall had a bug.

Order writes never go through text-to-SQL. They go through fixed, typed tools (3.3).

### 3.3 Agent and order tools

The agent is a small explicit state machine, not a free-form loop (see ADR-0002):

```
utterance ─► intent + slots (LLM, JSON schema; rule-based Hinglish parser as fallback)
          ├─ place_order   ─► quote_order(items, date)  ─► read-back ─► "haan" ─► confirm_order(quote_id)
          ├─ order_status  ─► get_my_orders()
          ├─ cancel_order  ─► cancel_order(order_id)  (read-back first)
          ├─ ask_data      ─► text-to-SQL (firewalled) ─► rows
          └─ smalltalk     ─► canned warm reply
                                         │
                       facts (JSON from DB) ─► reply writer ─► number check ─► reply
```

* `quote_order` resolves product aliases ("makkhan", "मक्खन", "white butter"), prices lines in SQL,
  applies the advance policy and stores an `order_quotes` row. Nothing is ordered yet.
* The assistant reads the quote back ("2 kilo desi ghee aur 1 kilo paneer, kul ₹2,060. Pakka
  karein?"). Only an affirmative turn calls `confirm_order(quote_id)`, which is idempotent and
  re-checks stock in one transaction.

### 3.4 Grounded replies

The reply writer receives only a `facts` JSON from the database and the intent. After the LLM
writes the reply, a **number check** extracts every number in it (Latin and Devanagari digits,
₹ amounts, decimals, "dhai/dedh" words) and verifies each one exists in `facts`. If any number is
not grounded, the reply is discarded and a deterministic template reply is used instead. The event
is logged, so hallucination rate is a tracked metric.

### 3.5 No-show handling

**Advance policy** (all thresholds are rows in `settings`, editable by the shopkeeper):

| Condition | Advance |
|---|---|
| Every line ≤ `no_advance_max_kg` (5 kg; per-product override, e.g. 30 packets for bread) and segment ≠ event | None |
| Any line above the limit, or segment = `event`, or customer trust < `trust_min_no_advance` (0.6) | `advance_pct` (30%) of the total, rounded up to ₹10 |
| Exception: a regular with trust ≥ `trust_waive_advance` (0.9) and ≥ 10 fulfilled orders placing a bulk, non-event order | None (a restaurant ordering 8 kg paneer every week should not be asked for an advance) |

**Trust score.** Beta-smoothed reliability:
`trust = (fulfilled + 4) / (fulfilled + 2 × no_shows + 5)`. A new customer starts at 0.8;
each no-show costs twice what a fulfilment earns.

**Escalation timeline** for any order that needs an advance or is above the limit:

```
D-1 10:00  reminder 1 (WhatsApp template, "Reply HAAN to confirm")
D-1 18:00  reminder 2 if no reply
D-0 08:00  call-to-confirm alert on the shopkeeper dashboard, with an LLM-written warm,
           family-style call script built from DB facts, and a one-tap wa.me link
D-0 12:00  auto-release reserved stock if still unconfirmed and no advance was paid
```

Reminders are written to an outbox table and sent by a job runner (`python -m app.jobs tick`,
every 15 min via cron or GitHub Actions), so a crash never sends twice or skips one.

**Notifier interface.** `Notifier.send(to, template, params)` with three implementations:
WhatsApp Cloud API (Meta's free test number), wa.me deep link (zero-cost fallback sent by the
shopkeeper from his own phone), and console (dev/tests). Unofficial personal-WhatsApp automation is
deliberately not used because of ban risk.

### 3.6 Voice pipeline

```
browser mic ─► AudioWorklet (16 kHz mono PCM16, 32 ms frames) ─► WebSocket /ws/voice
   ─► Silero VAD (speech start/end, 400 ms end-of-speech hangover)
   ─► faster-whisper (CTranslate2, int8 on CPU; "small" default)
        partial transcript every ~700 ms on the growing buffer, final on end-of-speech
        initial_prompt = product vocabulary in Hinglish to bias decoding
   ─► agent ─► edge-tts (hi-IN-SwaraNeural) ─► MP3 chunks back on the socket
```

Messages on the socket are JSON control frames (`partial`, `final`, `reply`, `error`) plus binary
audio. Barge-in: a new speech start cancels TTS playback.

**Latency budget (CPU, small int8, target p95):** VAD end detection 400 ms, final STT 900 ms, agent +
DB 300 ms, LLM phrasing 600 ms, first TTS chunk 400 ms. About 2.6 s from end of speech to first audio.

### 3.7 Evaluations

| Eval | Metric | Where |
|---|---|---|
| STT on Hindi / English / Hinglish order utterances | WER, CER, and *entity accuracy* (item + quantity correct) | `evals/stt` |
| Voice latency | p50/p95 of first partial, final transcript, end-to-end to first audio | `evals/stt` |
| Text-to-SQL | Execution accuracy against gold SQL results | `evals/text2sql` |
| Firewall red-team | Block rate on injection/exfiltration prompts (must be 100%) | `tests/` + `evals/text2sql` |
| Grounding | Share of LLM replies that fail the number check | logged in `audit_log` |
| Forecasting | WAPE and MAPE vs seasonal-naive baseline, rolling-origin backtest | `app/forecast` |

Entity accuracy matters more than WER here: "do kilo" vs "do kilo ka" is a WER error but not an
ordering error; "do" vs "dus" is a disaster.

### 3.8 Demand forecasting

* Target: daily quantity sold per item (walk-in + delivered orders).
* Features: day of week, month, festival lift for the date and its lead window (from the calendar,
  `learned_lift` overriding priors), season multipliers, lag-7, lag-14, rolling-28 mean.
* Models: seasonal naive (same weekday last week) as the baseline, LightGBM (global model across
  items), Prophet with the festival calendar as holidays (optional extra).
* Backtest: rolling origin, 14-day horizon. Report WAPE (stable at low volume) and MAPE.
* **Prep suggestion** = forecast walk-in demand + booked advance orders for that date + safety stock
  (z × residual std), rounded to the shop's pack size. Shown as "Next 14 days" on the dashboard.
* Nightly job writes `learned_lift` from actual vs baseline after each event.

### 3.9 Frontend

A PWA (plain HTML/JS, no build step) served by FastAPI: catalog, push-to-talk mic, order status,
shopkeeper dashboard (alerts, prep), delivery list. Installable, shareable link for the WhatsApp
catalog and bio.

### 3.10 Running more than one worker, and operations

**What is safe across workers (and machines):** all order state is in Postgres.
- `confirm_order` is idempotent in the database: the quote row is locked (`SELECT … FOR UPDATE`) and
  `order_quotes.used_order_id` records the order, so a repeated "haan", a retried webhook or two
  workers racing on the same quote create exactly one order.
- WhatsApp deliveries are deduplicated by `wa_inbound.message_id` (primary key).
- Onboarding steps live on the customer row; reminders are claimed with `FOR UPDATE SKIP LOCKED`.
- Same-day stock is taken with a conditional `UPDATE … WHERE stock_qty >= qty`, and a trigger gives it
  back when the order is cancelled, released or a no-show.

**What is per-connection:** a voice WebSocket's audio buffer, VAD state and the reply task live in
the worker that holds the socket. That is fine (a call is one socket), but a load balancer must keep
the socket on one worker, which WebSockets do by nature. If the socket drops, the customer reconnects
and starts a new utterance; nothing is ordered without the read-back and "haan".

**Not shared across workers:** the Excel export debounce and the 10-minute prep-plan cache are
in-process. Two workers may both rebuild the file; the write is atomic, so the result is the same.

**Time:** "today" is always the shop's date (`app.timeutil.shop_today`, `SHOP_TIMEZONE`, default
Asia/Kolkata), and text-to-SQL runs with the session time zone set to the shop's, so `current_date`
agrees. A container in UTC would otherwise flip the date at 05:30 IST.

**Operations:**
- `/health/live` (process up) and `/health/ready` (database answers, `nl2sql_reader` exists, no
  migration pending; 503 otherwise) for the orchestrator.
- JSON logs, one object per line, each with `request_id` (from `X-Request-ID` or generated, echoed in
  the response). Voice turns log `turn_id`, `stt_ms`, `agent_ms`, `first_audio_ms`, `tts_ms` and the
  outcome (`spoken`, `barge_in`, `interrupted_before_audio`); WhatsApp turns log `stt_ms`, `agent_ms`.
- Rate limits (counters in Postgres, so all workers share them; `app/security/ratelimit.py`):
  login 20/min per IP and 5 wrong passwords per 15 min per username (then even the right password
  waits), 30 turns/min per user across chat, voice and WhatsApp (LLM cost), 10 text-to-SQL questions/min,
  10 voice sockets/min. Answers 429 with `Retry-After`; voice gets an `error: rate_limited` event or
  close code 4429; a WhatsApp flood gets one polite reply, then silence. Behind a proxy, run uvicorn
  with `--proxy-headers --forwarded-allow-ips=<proxy>`; `X-Forwarded-For` is never trusted directly.
- `/readyz` is an alias of `/health/ready`.
- LLM calls retry timeouts, 429 and 5xx with jittered backoff inside one time budget, and log every
  failure, so a fall-back to rules is visible.

## 4. Technology choices (all free)

| Concern | Choice | Why |
|---|---|---|
| API | FastAPI, Pydantic v2 | Async, WebSockets, typed |
| DB | Postgres 16 / Supabase free | RLS, views, real SQL for text-to-SQL |
| SQL safety | sqlglot | Real parser with Postgres dialect |
| LLM | Qwen3 via any OpenAI-compatible endpoint (Ollama locally, or a free hosted tier) | Open weights, swappable |
| STT | faster-whisper | Best CPU latency for Whisper |
| VAD | Silero VAD (ONNX) | Small, accurate, CPU |
| TTS | edge-tts | Free neural Hindi voices |
| Forecast | LightGBM, Prophet (optional) | Strong tabular baseline + interpretable seasonal model |
| CI | GitHub Actions with a Postgres service | Runs migrations and the full test suite |

## 5. Delivery phases

| Phase | Scope | Exit criteria |
|---|---|---|
| 0 | Architecture, ADRs, repo, CI | CI green on an empty test |
| 1 | Schema, migrations, synthetic data, calendar loader | Migrations apply on a clean DB; seed is deterministic |
| 2 | Auth, RBAC, order tools, advance policy | API tests for each role pass |
| 3 | Text-to-SQL, firewall, RLS, grounded replies | Red-team suite 100% blocked; RLS tests pass |
| 4 | No-show engine, notifiers, jobs | Timeline simulation test passes |
| 5 | Voice pipeline + STT/latency evals | Eval report generated |
| 6 | Forecasting + PWA | Backtest beats baseline on WAPE |

## 6. Risks

* **Hinglish STT accuracy.** Mitigated by vocabulary prompting, entity-level eval, and read-back
  confirmation so a misheard quantity is caught by the customer.
* **Free-tier limits** (Supabase pauses idle projects, WhatsApp test number allows 5 recipients).
  Fine for a demo; documented.
* **Calendar dates differ between panchangs.** Dates carry a `date_status`; the shopkeeper can edit.
* **Synthetic data flatters models.** Clearly labelled; the backtest is about the method.
