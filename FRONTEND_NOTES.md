# Frontend Implementation Notes

Branch: `frontend` — owns `app.py` and this note file. No backend files were touched.

## What was completed

A single Streamlit application (`app.py`) implementing all six sections required by FRONTEND.md:

1. **Dashboard Overview** — total displaced families, total displaced people, overall plan
   status, messages processed, model calls and total tokens, in two metric rows, with a
   colored status banner (error when violations exist, warning for unresolved conflicts,
   success when the backend reports none).
2. **Six Operational Areas** — Shelter, Food, Transport, Medical, Budget and Volunteer
   Shifts as separate expandable sections. Each renders whatever the backend returned:
   short numbers as metrics, lists of records as tables, nested groups as sub-expanders,
   long notes as captions, and violations/warnings as error/warning boxes with the rule,
   reason and source message IDs. Areas containing violations open automatically.
3. **Message Management** — status counters (accepted / outdated / irrelevant / rejected /
   pending), the loaded message table, an extracted fact ledger with a status filter and
   per-fact reasons and sources, the newly received (queued) messages, and a text box to
   add new messages to the update queue.
4. **AI Execution Trace** — call number, model, area tag, input, output, input/output/total
   tokens per call, plus totals (calls, provider-reported tokens, areas covered) and a
   detail viewer that shows the full input and output of any selected call.
5. **Rejected Messages and Conflicts** — one card per rejected message with the original
   message, the rejected action or fact, the violated rule, the reason and source IDs;
   unresolved conflicts are flagged separately with a "not applied to the plan" note.
   Unknown record keys fall back to a "Raw record" view so nothing is hidden.
6. **File Operations** — messages-file path input, "Generate initial plan" (calls
   `run_initial`), "Check file for new messages" (diffs `engine.reader.read_messages`
   against the state and queues only new IDs), "Process queued messages" (calls
   `process_update`), the update queue preview, and JSON downloads for the final plan and
   the full trace.

Extras that support the brief: sidebar with status, jump links and an optional session API
key (exported as `OPENAI_API_KEY`, otherwise the backend reads `.env`); run durations and
limit captions (120 s initial, 5 calls / 60 s update).

## Design rules followed

- `app.py` contains **no** relief arithmetic, validation or fact extraction. Headline
  numbers are read from plan fields or accepted facts the backend produced; if none exist,
  the UI shows a dash instead of calculating one.
- Backend functions are imported defensively. If `engine.pipeline` is empty or missing
  `run_initial` / `process_update`, the app still starts and shows exactly what is missing.
- Every backend call is wrapped so a model error or malformed return value shows an
  `st.error` message instead of crashing the page (verified: a stub `IndexError` inside
  `run_initial` produced an error banner, not a traceback).
- Trace tokens are summed only from provider-reported integers; if calls exist without
  token counts, the UI says "Not reported" rather than showing a made-up zero.
- Uses only Streamlit native components plus `pandas` (already a Streamlit dependency).
  No new packages were added to `requirements.txt`.

## Modified files

| File | Change |
|---|---|
| `app.py` | Full dashboard (was an empty file) |
| `FRONTEND_NOTES.md` | This note (new) |

Nothing under `engine/`, `data/`, `README.md` or the shared `*.md` docs was modified.

## Dependencies

Unchanged `requirements.txt`: `streamlit` (1.63.0 used in testing; `pandas` comes with it),
`python-dotenv`, `pydantic`. No React, FastAPI or database was introduced.

## How it was tested

- `python -m py_compile app.py`.
- Streamlit `AppTest` against the real repo (empty backend): app loads, shows the
  "backend not ready" warning, no exceptions.
- Streamlit `AppTest` against a **temporary stub backend** (a copy of the repo in the
  system temp directory implementing the CONTRACTS.md interfaces): 40 checks covering
  initial run, all six metrics, six area sections, violation display and auto-expand,
  message status counts, queue add/process, file-based new-message detection and ID
  stability, fact filter, trace detail viewer and downloads — all passed.
- Live browser run (`streamlit run app.py`, stub backend): dashboard rendered in dark
  mode with zero console errors; plan generation, area tables, trace panel, message
  table, fact ledger, conflict cards and file operations verified visually.

The stub backend and test scripts live only in the temp directory and were never committed.

## Integration requirements for the backend branch

1. `engine.pipeline` must expose `run_initial(messages_path)` and
   `process_update(new_messages, state)` returning the state dict from CONTRACTS.md §2.
   The UI reads these two names and nothing else from `pipeline`.
2. `engine.reader.read_messages(path)` is used by the "Check file for new messages"
   button. IDs must be stable across reads (contract requirement), otherwise new messages
   cannot be detected. If this import fails, the button disables itself and the paste
   box remains as the update path.
3. The UI looks for violations under `violations` / `validation_errors` /
   `constraint_violations` / `validation`, either at state top level or inside a plan
   area, with items shaped `{area, rule, reason, source_message_ids}`. If the validator
   stores them elsewhere, the plan still renders — only the status banner and
   auto-expansion would miss them. Coordinate before changing this.
4. Headline overview numbers are found under common field names (`total_families`,
   `displaced_families`, `families`, `total_people`, `displaced_people`, `population`, …)
   in the plan or as accepted facts with those `fact_type`s. The planner may add a
   `summary` block using these names; anything else shows as a dash.
5. Message statuses (`accepted`, `outdated`, `irrelevant`, `rejected`, `pending`) drive the
   status counters; `rejected_messages` items may carry `content` or only `message_id`
   (the UI resolves the text from the state), plus `rejected_fact`/`action`,
   `rule`/`violated_rule` and `reason`.
6. Token totals must be real provider values in `total_tokens` per trace entry — the UI
   never estimates.
7. The frontend does not write `output/`; saving the plan and trace files stays a backend
   responsibility (ARCHITECTURE.md §10). The download buttons serialize the state directly.
