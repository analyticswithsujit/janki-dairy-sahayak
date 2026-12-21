# How this project was built: an engineer directing an AI coding agent

I built Janki Dairy Sahayak with **Claude Code** (Anthropic's coding agent) as my pair programmer.
This page shows how I divided the work, the decisions I made, and how nothing the AI wrote was trusted
until tests, evals or a review had checked it. That last part is what I think matters most when you
work with AI: the code is cheap, so the engineering lies in the requirements, the guardrails and the
verification.

## Who did what

| | Me (Sujit Kumar) | Claude Code |
|---|---|---|
| Problem and scope | Chose the problem (my family's shop), the users, and what "done" means | Asked clarifying questions, proposed options |
| Architecture | Set the constraints and picked between designs (see decisions below) | Wrote the architecture doc and ADRs from those decisions |
| Implementation | Directed it phase by phase, asked for changes | Wrote the code, tests, migrations and docs |
| Verification | Set the bar: tests, evals and CI for every change; brought in an external senior review | Ran tests and evals, fixed what failed |
| Delivery | Decided what ships and when | Committed, pushed, kept CI green |

## The guardrails I set before any code

1. **Free tools only**, and **no company code**: a clean repo with its own synthetic data.
2. **The database does every calculation.** The LLM may only phrase a reply, and a number check
   rejects any reply with a number that is not in the facts (ADR-0003).
3. **Orders only through fixed tools** with a read-back and "haan", never free-form LLM actions (ADR-0002).
4. **Three independent security layers** for text-to-SQL: role checks in the API, a parser firewall,
   and Row Level Security in Postgres, so any one can fail without a data leak (ADR-0001).
5. **The official WhatsApp Cloud API only.** Unofficial automation of a personal number gets banned.
6. **Measure, don't claim**: every headline number in the README comes from a script in this repo.

## Decisions I made, and why

| Decision | Why |
|---|---|
| A voice agent for a dairy shop, in Hindi, English and Hinglish | Real users I know; production speech-to-text was the skill I wanted to prove |
| No advance up to 5 kg per item, as a database setting | Small orders the shop can absorb; the owner changes it without a deploy |
| Two WhatsApp reminders, then a warm call script for the shopkeeper | No-shows on big orders waste stock; a family shop calls, it does not just cancel |
| WhatsApp, not Telegram | Most customers here do not use Telegram |
| Festival and wedding calendar for Patna in the forecast | Chhath and the *lagan* season move demand more than anything else |
| One-way Excel export for the shopkeeper | Shopkeepers know Excel, not Postgres; one-way means a typo in Excel cannot change an order |
| New customers give name, type and address before the first order | Delivery range, advance rules and "regular customer" status all depend on it |
| No Claude co-author line on commits, this page instead | One clear, honest account of how the work was done |

## What verification caught

AI-written code looks finished before it is. These are real defects from this project, each caught by
a test, an eval or a review, and each now has a regression test.

| Defect | How it was caught | Fix |
|---|---|---|
| Any database role could fake its identity for RLS with `set_config` | Security test written to try exactly that escalation | Identity moved to a table keyed on the transaction id, written only by the app role |
| Whisper heard "दो किलो घी" as "तो किलो गी"; only 50% of Hinglish orders understood | Speech eval on 180 clips | Phonetic folding in the parser: **50% → 63%** correct orders, same transcripts |
| 0.5 kg printed as "1 kg" in the shopkeeper's Excel | Looking at the real exported file | Postgres `to_char` pattern bug; fixed with `trim_scale` |
| The WhatsApp simulator sometimes showed a reply twice | Running the demo end to end | Overlapping polls; one poll at a time |
| The voice server stopped listening while it spoke, so "barge-in" did not work | External senior review | Reply runs as a background task; speech cancels it |
| Cancelled same-day orders never returned their stock | External senior review | Database trigger returns reserved stock on cancel, release or no-show |
| "Today" flipped at 05:30 IST in a UTC container | External senior review | One `shop_today()` in IST everywhere, including text-to-SQL |
| The backtest could see festival lifts learned from later festivals | External senior review | Backtest reads prior lifts only. The leak flattered the model by **0.5 to 1.1 WAPE points** |
| LLM failures silently fell back to rules | External senior review | Retries with backoff inside a time budget, and every failure logged |

For the external review, the AI did not just apply the suggestions: I had it check each finding
against the code first, and report where it agreed, where it changed the fix and why (for example, an
interruption never cancels an order that is being written, only the audio).

## Results you can reproduce

| What | Result | Command |
|---|---|---|
| Tests | 284 passing in CI (unit, Postgres integration, RLS, WebSocket, WhatsApp, rate limits) | `make test` |
| Security red-team | 33 attack queries × 3 roles, all blocked | `pytest tests/test_sql_firewall.py` |
| Speech-to-text (whisper small, CPU) | 63% of orders fully correct, 2.7 s final latency | `make eval-stt` |
| Forecast (12-origin backtest) | LightGBM WAPE 20.9% vs 30.8% baseline; 21.5% vs 34.0% on festival days | `make backtest` |

## What is honest to say about the limits

- The sales data is synthetic (driven by the real Patna calendar); the speech eval uses synthetic
  voices. Real recordings from the shop are the next step.
- Final speech-to-text takes 2.7 s on a CPU. A GPU or a distilled model would bring that under 1 s.
- WhatsApp runs on Meta's free test number; a live shop needs a verified business number.

## How to read the history

The commits follow the order of work: architecture and data first, then security and the agent, then
voice, forecasting and the frontend, then WhatsApp, Excel and onboarding, then the review fixes.
`git log --reverse` tells the story.
