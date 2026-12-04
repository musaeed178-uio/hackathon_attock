# Frontend Development Instructions

## Ownership

This branch owns:
- app.py

Do not implement backend business logic or modify engine/.

## Technology

Use Python and Streamlit only.

## Objective

Build a clean NGO Flood Relief Command Center dashboard.

The interface must make operational decisions easy to inspect.

## Required Sections

### 1. Dashboard Overview

Display:
- Total displaced families.
- Total displaced people.
- Overall plan status.
- Messages processed.
- Model calls.
- Total tokens.

### 2. Six Operational Areas

Provide separate expandable sections for:

- Shelter
- Food
- Transport
- Medical
- Budget
- Volunteer shifts

Show relevant calculations, allocations, constraints and warnings.

### 3. Message Management

- Display processed messages.
- Display newly received messages.
- Allow users to add new messages.
- Show accepted, outdated, irrelevant and rejected statuses.

### 4. AI Execution Trace

Display:
- Call number.
- Model name.
- Area tag.
- Input.
- Output.
- Input tokens.
- Output tokens.
- Total tokens.

### 5. Rejected Messages and Conflicts

Display:
- Original message.
- Rejected action or fact.
- Specific violated rule.
- Reason for rejection.

### 6. File Operations

Provide:
- Initial plan generation from data/messages.txt.
- Update processing for newly appended messages.
- Download final plan and full trace.

## Integration Contract

Import backend functions from engine.pipeline:

run_initial(messages_path)

process_update(new_messages, state)

Do not duplicate backend calculations or validation in app.py.

The UI must display the backend's actual results.

Handle loading, errors and missing information gracefully.

## Design

- Professional relief-command-center appearance.
- Clear typography and hierarchy.
- Use Streamlit native components.
- Avoid unnecessary animations and decoration.
- Make important warnings visible.
- Keep the interface understandable without instructions.

## Deliverable

A working Streamlit application integrated with the backend contract.
