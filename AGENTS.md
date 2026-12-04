# AGENTS.md — Project Instructions

## Project
HackShpere 2026 — Flood Relief Camp and Supply Distribution.

Build a working AI-assisted system that reads unstructured messages and produces a valid five-day relief operation plan.

## Mandatory Rules

1. Read ARCHITECTURE.md, CONTRACTS.md and your assigned task document before coding.
2. Do not hardcode facts, numbers, senders, messages or assumptions from the sample pack.
3. All messages must be read from data/messages.txt.
4. Every message must enter through the same processing command.
5. AI handles language understanding and fact extraction.
6. Python handles arithmetic, calculations and deterministic validation.
7. Never invent token counts. Use actual model-reported usage.
8. Record every model call with model, area, input, output and token counts.
9. Preserve source references for extracted facts and decisions.
10. Never silently accept conflicting or invalid information.
11. Never crash because of malformed model output or an invalid message.
12. Keep implementation simple. Avoid unnecessary dependencies and abstractions.
13. Do not introduce React, FastAPI, Supabase or another database.
14. Do not add features that are not required by the project brief.
15. Do not change shared interfaces without coordinating with the other branch.

## Git Rules

- main is the integration branch.
- frontend branch owns app.py and frontend-related files.
- backend branch owns engine/ and backend-related files.
- Do not work directly on main.
- Do not overwrite another branch's implementation.
- Commit changes with meaningful commit messages.
- Do not modify shared documentation without agreement.

## Code Quality

- Write readable, beginner-explainable Python.
- Use descriptive function and variable names.
- Add comments for non-obvious decisions.
- Handle exceptions explicitly.
- Keep functions focused.
- Avoid unnecessary classes and complicated agent frameworks.

## Final Requirement

Every implementation decision must be explainable to hackathon judges.

Do not claim functionality that has not been implemented and tested.

## Integration Handoff — 2026-12-04

### What was merged and changed

- Merged remote `backend` (`e707da2`) into `main`, then remote `frontend` (`6e60949`). Both merges completed without conflicts.
- Kept the backend public interfaces, planner, validator, incremental updater, persistence, and test suite intact.
- Polished the existing Streamlit app with a consistent navy/slate theme, readable metric cards and tables, clearer spacing, and responsive narrow-screen padding.
- Updated trace rendering to show token counts only when provider usage was reported. The backend's `usage_source="not_reported"` zero placeholders now appear as “Not reported”.
- The frontend continues to call `run_initial(messages_path)` and `process_update(new_messages, state)` and does not duplicate backend calculations.

### Run commands

```powershell
pip install -r requirements.txt
streamlit run app.py
python -m unittest discover -s engine -t . -v
```

Set `OPENAI_API_KEY` (or `LLM_API_KEY`) in the local environment or `.env` before expecting live language extraction. Do not commit credentials.

### Verification performed

- Python compilation: all 11 Python files compiled successfully.
- Backend tests: all 19 existing tests passed, including provider-reported token capture, conflict handling, invalid proposal rejection, and incremental update preservation.
- Streamlit: server started on port 8765 and `/_stcore/health` returned `ok`.
- Streamlit `AppTest`: initial page and sample-file action produced no UI exceptions; six planning area sections rendered. A queued update was processed, the queue cleared, and no UI exception occurred.
- After the initial run, both plan and trace download controls were enabled; the UI serialized the backend state for download.

### Known limits and unfinished work

- `data/messages.txt` is currently empty (0 bytes), so the initial run had no messages to extract or plan from. Add the supplied sample pack there before the demo; do not invent sample facts.
- No model credential was configured during verification. The temporary update was safely rejected with the backend's model-unavailable status, and no model calls or token counts were fabricated. A live extraction and populated AI trace still need a configured provider and non-empty messages.
- The generated state/plan/trace files under `output/` are ignored by Git and are created by the backend when messages are processed.
