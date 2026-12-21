# ADR-0001: Text-to-SQL is defended in three independent layers

**Status:** accepted · **Date:** 2026-12-19

## Context
The assistant answers free-form questions ("pichhle hafte kitna paneer bika?") by generating SQL.
An LLM can be prompt-injected by the user or simply be wrong. A customer must never see another
customer's orders, and no generated SQL may change data.

## Decision
1. **API**: JWT role decides which views are even described to the LLM.
2. **Parser firewall (sqlglot)**: single `SELECT`, allowlisted views only, no system schemas,
   denylisted functions blocked, `LIMIT` enforced. Parsing (not regex) means comments, casing and
   quoting tricks do not bypass it.
3. **Database**: execution as `nl2sql_reader` (SELECT on `v_*` views only) in a `READ ONLY`
   transaction with `statement_timeout`; RLS on base tables keyed on a per-transaction `nl2sql_context` row the reader cannot touch
   (not on `set_config` GUCs, which any role can overwrite).
   Views are `security_invoker` so RLS applies to the caller.

## Consequences
Any single layer can fail without a data leak. The cost is maintaining a per-role view allowlist,
which also doubles as the schema description in the prompt (smaller prompt, better accuracy).
