# Security policy

## Reporting a vulnerability

Please use GitHub's **private vulnerability reporting** (Security tab → "Report a vulnerability").
Do not open a public issue. You will get a reply within 7 days.

## What is in place

| Layer | Control |
|---|---|
| API | JWT roles (customer, shopkeeper, delivery) checked on every route; bcrypt passwords; login timing does not reveal which usernames exist |
| Abuse | Rate limits in Postgres: login per IP and per account (lockout after 5 wrong passwords), turns and text-to-SQL per user |
| Text-to-SQL | sqlglot parser firewall (SELECT only, allowlisted views and functions, forced LIMIT), read-only role, statement timeout |
| Database | Row Level Security on every customer table; the RLS identity cannot be set by the query role |
| LLM output | Numbers in replies must exist in database facts; orders only through fixed tools with a read-back |
| WhatsApp | `X-Hub-Signature-256` HMAC check on every webhook; deduplication by message id |
| Secrets | Read from the environment only; the app refuses to start in production with the dev JWT secret |

The test suite includes a red-team set of 33 attack queries run against every role
(`tests/test_sql_firewall.py`) and RLS tests that bypass the firewall on purpose (`tests/test_rls.py`).
