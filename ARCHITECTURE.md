# Architecture

## 1. Overview

A lightweight Python application using Streamlit for its UI and a Python processing engine for AI-powered relief planning.

## 2. Technology

- Python
- Streamlit
- One compatible LLM API or local model (Give option to add your own api key too)
- Pydantic (optional, for structured validation)
- JSON and text files for persistence

No separate frontend/backend servers or cloud database are required.

## 3. System Flow

1. Read messages from data/messages.txt.
2. Send messages to the language model for structured fact extraction.
3. Store extracted facts with their source message references.
4. Resolve conflicting, outdated and irrelevant information.
5. Generate plans for six operational areas.
6. Calculate quantities, costs, allocations and schedules using Python.
7. Validate every plan against all known constraints.
8. Save the plan, facts and trace.
9. Display results in Streamlit.

## 4. Six Operational Areas

- Shelter
- Food
- Transport
- Medical
- Budget
- Volunteer shifts

## 5. AI Responsibilities

AI is responsible for:
- Understanding English and Roman Urdu.
- Identifying relevant information.
- Extracting structured facts.
- Identifying the affected operational areas.
- Understanding whether a message proposes a change, correction or new constraint.

AI must not be trusted to perform critical arithmetic or override hard constraints.

## 6. Python Responsibilities

Python is responsible for:
- Calculations.
- Capacity checks.
- Budget restrictions.
- Vehicle load validation.
- Scheduling.
- Conflict and constraint validation.
- Update propagation.
- Token aggregation.

## 7. Conflict Resolution

Maintain a fact ledger.

Each fact must preserve:
- Value
- Area
- Source message ID
- Sender, if available
- Message date, if available
- Status
- Reason for acceptance or rejection

Consider explicit authority, message dates, explicit supersession and operational rules.

Do not assume the newest message is always correct.

If a conflict cannot be resolved safely, flag it for review.

## 8. Updates

When new messages are appended:

- Process only newly received messages.
- Identify affected areas.
- Update relevant facts.
- Recalculate affected plans.
- Revalidate dependent constraints.
- Preserve unaffected plans.
- Append calls to the existing trace.

Maximum: 5 model calls per update.
Maximum update duration: 60 seconds.

## 9. Execution Limits

- Full initial run: maximum 120 seconds.
- Update: maximum 60 seconds.
- One consistent command for processing messages.

## 10. Persistence

Use local JSON files for:
- Current facts and state.
- Current operational plan.
- Model trace.

Save the final report and full trace in output/.

## 11. Design Principle

Prefer deterministic Python logic over additional AI calls.

Every decision should be traceable to a source message and an operational rule.
