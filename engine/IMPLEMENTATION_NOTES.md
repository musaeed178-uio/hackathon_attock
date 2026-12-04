# Backend Implementation Notes

HackShpere 2026 — Flood Relief Camp and Supply Distribution
Branch: `backend` (owns `engine/`)

## 1. What is implemented

| Module | Responsibility |
| --- | --- |
| `engine/reader.py` | Reads `data/messages.txt` without rewriting content, assigns stable IDs, extracts optional header id/sender/date, supports appended messages. |
| `engine/facts.py` | Shared fact schema (areas, fact types, units), validation of model output, and deterministic conflict resolution. |
| `engine/llm.py` | One OpenAI-compatible language-understanding call, Roman Urdu + English prompt, JSON repair attempt, provider-reported token usage, graceful model errors. |
| `engine/planner.py` | Builds all six operational areas using Python arithmetic only. |
| `engine/validator.py` | Checks capacity, separation, budget (including restricted pools), vehicles, routes, cold chain, medical coverage, volunteer limits and ledger conflicts. |
| `engine/updater.py` | Processes only new messages, re-resolves the ledger, recalculates only affected areas, rejects proposals that would break a hard constraint, enforces the call budget. |
| `engine/trace.py` | Sequential call numbers, actual model/input/output and provider token counts, totals, save to JSON, restore a saved trace. |
| `engine/pipeline.py` | Public `run_initial` / `process_update`, persistence, dashboard summary helpers and Markdown report. |
| `engine/test_backend.py` | 19 automated tests, including a real local HTTP provider stub. |

No six-agent design: one extraction call, everything else is deterministic Python.

## 2. Public interface

```python
from engine.pipeline import (
    run_initial,        # (messages_path, output_dir="output") -> state
    process_update,     # (new_messages, state, output_dir="output") -> state
    load_state,         # (path="data/state.json") -> state | None
    save_state,         # (state, path="data/state.json") -> None
    plan_summary,       # (state) -> dashboard numbers
    collect_violations, # (state) -> list of violations
    overall_status,     # (state) -> "complete" | "review" | "incomplete" | "invalid"
)

from engine.llm import configure_model, model_config
from engine.reader import read_new_messages, messages_from_texts
```

`process_update` accepts either a list of message dictionaries or a list of plain strings.
Message dictionaries may contain `id`, `content`, `sender`, `date`; missing ids are generated
from the content and remain stable.

## 3. State structure (unchanged from CONTRACTS.md)

```python
{
  "messages": [],
  "facts": [],
  "plan": {
    "shelter": {}, "food": {}, "transport": {},
    "medical": {}, "budget": {}, "shifts": {}
  },
  "rejected_messages": [],
  "unresolved_conflicts": [],
  "trace": []
}
```

Each `plan` area also contains `status`, `source_message_ids`, `assumptions`,
`missing_information`, `violations`, and its own domain fields (for example
`shelter.total_people`, `food.items`, `transport.vehicle_types`, `medical.cold_chain`,
`budget.planned_costs`, `shifts.coverage`).

Fact dictionaries always contain the contract keys `area`, `fact_type`, `value`, `unit`,
`source_message_ids`, `status`, `reason`, plus additive keys `subject`, `sender`,
`message_date`, `authority`, `confidence`, `evidence`, `correction`, `supersedes`, `sequence`.

## 4. Fact statuses

| Status | Meaning |
| --- | --- |
| `accepted` | Current value for one `(area, fact_type, subject)` identity. |
| `duplicate` | Same value reported by another message; kept as supporting evidence. |
| `superseded` | Replaced by a better-supported value. |
| `conflict` | Conflicting value that no rule resolves safely; excluded from the plan and flagged. |
| `review` | Valid extraction outside the operational schema; excluded from calculations. |
| `rejected` | Invalid extraction or rejected proposal, with a specific rule and reason. |

Conflict order: explicit supersession → explicit correction (at equal or higher authority) →
reporting authority → later date only between senders of equal authority → flag for review.
The newest message is never accepted automatically.

## 5. Message statuses

`pending`, `accepted`, `outdated`, `conflict`, `review`, `irrelevant`, `rejected`, `processed`.
Each message also has `status_reason` (and `areas` when the model identified them).

## 6. Calculations

- Shelter: people, families, capacity, gap, extra sites, separation, duration.
- Food: per-person/per-family/per-total rations × population × 5 days; stock and shortfall per item;
  purchase cost only when the unit cost unit matches the item unit.
- Transport: total kg cargo / 5 = daily cargo; trips = ceil(daily cargo ÷ payload);
  vehicles needed = ceil(trips ÷ trips per day); fuel and hire costs per vehicle type.
- Medical: staff required from an explicit requirement or a coverage ratio;
  supply coverage days and procurement; cold-chain temperature and capacity; clinic capacity.
- Budget: sum of area costs, restricted pools, category limits, remaining funds.
- Shifts: 24-hour camp coverage from shift length, volunteers per shift, per-role coverage,
  unstaffed shifts, volunteer-hours per day.

All arithmetic is in `planner.py`; the model never performs calculations.

## 7. Model configuration

Environment variables (a project `.env` is read when `python-dotenv` is installed):

| Variable | Purpose |
| --- | --- |
| `LLM_API_KEY` or `OPENAI_API_KEY` | Provider key. |
| `LLM_MODEL` or `OPENAI_MODEL` | Model identifier (default `gpt-4o-mini`). |
| `LLM_BASE_URL` or `OPENAI_BASE_URL` | OpenAI-compatible base URL (default `https://api.openai.com/v1`). |

The Streamlit app can also call `engine.llm.configure_model(api_key=..., model=..., base_url=...)`
so users can supply their own key without editing files. A missing key is returned as a specific
model error; it never raises.

Token counts come only from the provider response (`prompt_tokens`/`completion_tokens` or
`input_tokens`/`output_tokens`). If the provider reports no usage, counts are stored as `0`
with `usage_source = "not_reported"`. Nothing is estimated.

## 8. Output files

`run_initial` and `pipeline.process_update` write to `output/`:

- `state.json` — complete state
- `plan.json` — the six-area plan
- `facts.json` — the fact ledger
- `trace.json` — the full model trace
- `report.md` — readable operation plan

`save_state`/`load_state` use `data/state.json` (gitignored) for Streamlit session persistence.
A reloaded state continues the saved trace rather than restarting call numbers.

## 9. Frontend integration requirements

1. Import only from `engine.pipeline` (and `engine.llm.configure_model` for the API-key option).
   Do not re-implement calculations or validation in `app.py`.
2. Use `run_initial("data/messages.txt")` for the initial run. Render `plan_summary(state)`
   for total families, total people, plan status, messages processed, model calls and tokens.
3. For new messages, pass plain strings (or dicts) to `process_update`. To read messages appended
   to the file, use `engine.reader.read_new_messages(path, state["messages"])` first.
4. Show each area from `state["plan"][area]`; `violations` inside each area already carry
   `rule`, `reason`, `severity` and `source_message_ids`.
5. Show `state["trace"]` directly for the AI trace table; it already has call number, model,
   area, input, output, and token counts.
6. Show `state["rejected_messages"]` and `state["unresolved_conflicts"]` as-is; rejected items
   always include a specific rule and reason.
7. Download `output/plan.json`, `output/trace.json` and `output/report.md` for file operations.
8. Handle a `None` value gracefully (means "not stated"), and surface
   `state["rejected_messages"]` entries with rule `model_unavailable` when the model is not configured.
9. `process_update` returns a new state; do not mutate the old one in place.

## 10. Dependencies

No new dependencies. The backend uses only the Python standard library
(`json`, `urllib`, `hashlib`, `re`, `math`, `datetime`, `copy`, `time`).
`python-dotenv` is optional and already in `requirements.txt`.

## 11. Limits, assumptions and known limitations

- Initial run: one extraction call, plus at most one JSON-repair call (120-second budget).
- Update: at most two calls (cap is five), 60-second budget passed to the model call.
- The plan horizon is five days per the brief; a different stated duration is flagged.
- When shift length is known but camp hours are not, 24-hour staffing is assumed and the
  assumption is listed in the plan.
- Cargo is computed from kg-unit food and medical quantities; non-kg items are not converted.
- If a cold-chain item has no matching named store, the coldest recorded store is used and shown.
- Remaining budget is `None` when any area has an uncosted requirement, rather than guessed.
- One introduced hard violation is rejected per update pass; any remaining violation is
  still reported in the plan.
- Transport cost uses only recorded components (fuel and/or hire).
- The model's extraction quality depends on the chosen provider/model; malformed replies fail safely.

## 12. Testing performed

```bash
python -m unittest discover -s engine -t . -v
```

19 tests pass. They cover message parsing and stable IDs, header metadata, a real local
HTTP chat-completions call with provider token capture, malformed and non-JSON replies,
missing API key, plan arithmetic, duplicate handling, authority/date conflict resolution,
unresolvable conflicts, invalid model facts, model failure, empty input, incremental updates
with unaffected-plan preservation, price propagation, proposal rejection, persistence and
trace continuation.

No real provider was called during development; the model path was verified against a local
stub server and injected transport responses. A live run needs a valid key in `.env`
(or `configure_model`) and was not executed here.
