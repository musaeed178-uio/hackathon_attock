# Backend Development Instructions

## Ownership

This branch owns:
- engine/

Do not implement the Streamlit interface.

## Main Objective

Implement the complete processing engine that converts raw messages into a validated five-day relief operation plan.

## Implementation Order

1. reader.py
   - Read messages from text files.
   - Preserve original content.
   - Assign stable IDs.
   - Support additional messages.

2. llm.py
   - Connect to the selected model.
   - Extract structured facts.
   - Support English and Roman Urdu.
   - Capture genuine token usage.
   - Record actual model inputs and outputs.
   - Handle model errors and malformed responses.

3. planner.py
   - Build all six operational areas.
   - Perform calculations using Python.
   - Never hardcode sample-pack facts.
   - Preserve source references.

4. validator.py
   - Check all known constraints.
   - Check restricted budget pools.
   - Check shelter capacity and separation.
   - Check vehicle capacities and road restrictions.
   - Check medical cold-chain requirements.
   - Check volunteer limits and medical coverage.
   - Return specific violations.

5. updater.py
   - Process newly received messages.
   - Identify affected areas.
   - Update existing facts and plans.
   - Preserve unaffected areas.
   - Reject invalid proposed actions.
   - Respect update limits.

6. trace.py
   - Record every model call.
   - Maintain sequential call numbers.
   - Preserve actual provider token counts.
   - Calculate totals.
   - Save full traces.

7. pipeline.py
   - Expose run_initial(messages_path).
   - Expose process_update(new_messages, state).
   - Coordinate all backend modules.
   - Return the shared state structure.

## Important

Do not create six separate AI agents.

Prefer one language-understanding call and deterministic Python processing.

Additional model calls should only be made when necessary and justified.

Do not invent missing operational information.

Every rejected action must have a specific rule and explanation.

## Deliverable

A working backend that can be imported and called by app.py.

Provide example calls and a short explanation of how each module works.
