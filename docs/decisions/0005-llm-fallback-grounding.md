# ADR-0005: LLM fallback picks rows; it never supplies numbers

**Status:** Superseded by [ADR-0006](0006-static-snapshot-only.md) (accepted Milestone 2)

## Context
Rules handle the common statement layouts, but labels vary ("Turnover from cement", an unlabelled grand total). An LLM can recognize such rows, but it can also invent or mistype a number. And the statement text comes from a PDF, so it may contain text written to steer a model.

## Decision
- **Rules run first.** The LLM is called only for headline metrics the rules miss. It's never called for debt components: a missing debt line is quarantined or recorded as `absent_line`, never guessed.
- **The model chooses; it doesn't write.** It sees the parsed rows of one statement, each with an id, and answers with a row id (or null) plus that row's current-year text copied exactly. The output schema is validated with Pydantic, with one retry.
- **Grounding check.** A pick is kept only if all four hold:
  1. the row id was offered;
  2. the echoed text equals the printed cell;
  3. the label isn't on the metric's deny list;
  4. the sign fits the metric.
- **The value comes from the parsed cell** (raw text, number, page, bounding box), never from the model's reply.
- **Every LLM pick has status `needs_review`.** If no pick passes the check, the metric stays quarantined, with the reason recorded.
- **Untrusted text is fenced.** The rows go inside `<untrusted_document>` tags, and the system prompt says their contents are data. Because the model can only choose among offered rows, an injected instruction can at worst cause a wrong pick. The grounding check and human review are there to catch that.
- **Spend is capped.** Each call is checked against the daily cap using its worst-case cost before it's sent, and every call (including refusals) is written to `ops.llm_call`.

## Consequences
- A model error can make a metric *missing*, but can't put a wrong digit in the database.
- The fallback is only as good as row parsing: if a value isn't parsed into a row, the LLM can't select it. That's intentional, because such a value has no reliable bounding box either.
- The provider is configuration: any OpenAI-compatible endpoint works. The default is local Ollama (`qwen3:8b`) with thinking turned off, at $0.
