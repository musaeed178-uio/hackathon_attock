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
