# Shared Interfaces and Contracts

Both frontend and backend must follow these interfaces.

## 1. Backend public functions

### reader.py

read_messages(path) -> list[dict]

Reads messages from a text file without modifying their original content.

### llm.py

extract_facts(messages, area="reading") -> dict

Sends messages to the configured model and returns structured extracted facts.

Every actual model call must be recorded.

### planner.py

build_plan(facts) -> dict

Builds the initial six-area operational plan using Python calculations.

### validator.py

validate_plan(plan, facts) -> list[dict]

Returns all detected constraint violations.

Each violation contains:
- area
- rule
- reason
- source_message_ids, when available

### updater.py

process_update(new_messages, state) -> dict

Processes new messages and updates the existing state.

Must respect the five-call and 60-second limits.

### trace.py

get_trace() -> list[dict]

Returns recorded model calls.

save_trace(path) -> None

Saves the full trace.

## 2. Main state structure

state = {
    "messages": [],
    "facts": [],
    "plan": {
        "shelter": {},
        "food": {},
        "transport": {},
        "medical": {},
        "budget": {},
        "shifts": {}
    },
    "rejected_messages": [],
    "unresolved_conflicts": [],
    "trace": []
}

## 3. Message structure

{
    "id": "unique message identifier",
    "content": "original message text",
    "status": "pending"
}

IDs must remain stable across updates.

## 4. Fact structure

{
    "area": "food",
    "fact_type": "example_fact",
    "value": 0,
    "unit": "example_unit",
    "source_message_ids": [],
    "status": "accepted",
    "reason": ""
}

Values and fact types must be extracted dynamically, never hardcoded to sample-pack facts.

## 5. Model trace structure

{
    "call_number": 1,
    "model": "actual model identifier",
    "area": "reading",
    "input": "actual model input",
    "output": "actual model output",
    "input_tokens": 0,
    "output_tokens": 0,
    "total_tokens": 0
}

Token values must come directly from the provider response.

The area must be one of:
reading, shelter, food, transport, medical, budget, shifts.

## 6. Main execution interface

The frontend must use:

run_initial(messages_path)

Returns the complete state.

process_update(new_messages, state)

Returns the updated state.

The backend must expose these functions through one stable public interface.

## 7. Error handling

- Model errors must not crash the application.
- Invalid JSON must be handled.
- Missing information must be flagged.
- Failed calculations must not silently produce a valid status.
- Rejected decisions must include specific reasons.
