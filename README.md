# HackShpere — Flood Relief Planning System

AI-assisted flood relief planning and supply distribution system.

Built for HackShpere 2026, COMSATS University Attock.

## Objective

Process unstructured messages from a flood-hit district and generate a validated five-day relief operation plan.

## Operational Areas

- Shelter
- Food
- Transport
- Medical
- Budget
- Volunteer shifts

## Technology

- Python
- Streamlit
- Language model API / local model
- JSON and text files

## Setup

Install dependencies:

pip install -r requirements.txt

Configure model credentials in a local .env file.

Run the application:

streamlit run app.py

## Input

Place messages in:

data/messages.txt

All facts must be extracted dynamically from the supplied messages.

## Output

The system generates:
- Operational plan
- Extracted facts
- Rejected messages and conflicts
- Full model execution trace
- Actual token usage

## Architecture

See ARCHITECTURE.md.

## Development Instructions

See AGENTS.md, FRONTEND.md, BACKEND.md and CONTRACTS.md.

## Team

HackShpere 2026 — Three-member development team.
