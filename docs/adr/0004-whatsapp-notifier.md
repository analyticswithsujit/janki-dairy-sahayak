# ADR-0004: WhatsApp via the official Cloud API, behind a notifier interface

**Status:** accepted · **Date:** 2026-12-19

## Context
Patna customers use WhatsApp, not Telegram. Unofficial automation of a personal number risks a ban.

## Decision
`Notifier` interface with: Meta WhatsApp Cloud API (free test number for the demo, template
messages), a `wa.me` one-tap link the shopkeeper sends from his own phone (free fallback), and a
console notifier for development. Reminders go through an outbox table for idempotent retries.

## Consequences
The demo can message at most 5 verified test recipients. Production needs a verified business
number; no code change.
