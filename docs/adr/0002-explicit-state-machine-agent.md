# ADR-0002: The agent is an explicit state machine with fixed tools

**Status:** accepted · **Date:** 2026-12-19

## Context
Ordering is a money flow. A free-form ReAct loop that can call any tool in any order is hard to
test and can write an order the customer never confirmed.

## Decision
Intent + slot extraction (LLM with JSON output, rule-based Hinglish parser as fallback) routes to a
small set of typed tools. Writes need a server-side quote and an explicit affirmative turn
(read-back confirmation). The conversation state (pending quote) lives on the server.

LangGraph would model this well, but the graph has five nodes and no cycles, so plain Python keeps
dependencies and cold-start low. The router is isolated in `app/domain/agent.py` so it can be
ported to LangGraph if the flow grows (multi-turn slot filling, human hand-off).

## Consequences
Every path is unit-testable without an LLM. Less "magical" conversation, which is the right trade
for orders.
