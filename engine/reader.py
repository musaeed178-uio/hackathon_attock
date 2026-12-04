"""Read raw messages from a text file.

Message content is never rewritten: the text of each message is kept exactly
as it appears in the file.  Metadata (a header id, a sender label and a date)
is read from the text only to support conflict resolution.

Two common layouts are supported:

1. Messages separated by one or more blank lines (a message may span lines).
2. One message per line, when the file has no blank-line separation.

Stable IDs are derived from the message content, so appending new messages does
not change the IDs of the messages that were already processed.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

HEADER_ID_PATTERN = re.compile(r"^\s*\[([^\]\n]{1,40})\]")
LABELLED_ID_PATTERN = re.compile(r"^\s*(?:id|message)\s*[:#]\s*([A-Za-z0-9_\-]{1,40})", re.IGNORECASE)
MSG_ID_PATTERN = re.compile(r"^\s*(MSG[ _-]?\d+)\b", re.IGNORECASE)
NUMBERED_PATTERN = re.compile(r"^\s*\d{1,3}[.)]\s+")
SENDER_PATTERN = re.compile(r"^\s*(?:sender|from|by)\s*[:\-]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
DATE_PATTERN = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}|\d{4}/\d{1,2}/\d{1,2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4})\b"
)


def read_messages(path) -> list[dict]:
    """Read every message from ``path`` as a list of message dictionaries.

    Each dictionary follows the shared contract and adds optional metadata:

    ``{"id", "content", "status": "pending", "sender", "date", "source_line"}``
    """
    raw_text = Path(path).read_text(encoding="utf-8-sig")
    blocks = _split_into_blocks(raw_text)

    messages: list[dict] = []
    used_ids: set[str] = set()

    for line_number, block in blocks:
        content = block.strip("\n")
        if not content.strip():
            continue

        header_id, sender, message_date = _read_header(content)
        message_id = _unique_id(header_id or content_id(content), used_ids)

        messages.append(
            {
                "id": message_id,
                "content": content,
                "status": "pending",
                "sender": sender,
                "date": message_date,
                "source_line": line_number,
            }
        )

    return messages


def read_new_messages(path, existing_messages) -> list[dict]:
    """Read the file and return only messages whose IDs are not yet known.

    This is a convenience for the Streamlit app: after appending a message to
    ``data/messages.txt`` it can ask for exactly the unprocessed messages and
    pass them to ``process_update``.
    """
    known_ids = {message["id"] for message in existing_messages or []}
    return [message for message in read_messages(path) if message["id"] not in known_ids]


def messages_from_texts(texts, existing_messages=None, sender="", date="") -> list[dict]:
    """Turn user-entered strings into message dictionaries with stable IDs.

    Text that is identical to a message already processed is skipped, so the
    same message cannot be counted twice.
    """
    existing = list(existing_messages or [])
    used_ids = {message["id"] for message in existing}
    known_content = {_content_fingerprint(message.get("content", "")) for message in existing}

    messages: list[dict] = []
    for text in texts:
        content = str(text or "").strip()
        if not content:
            continue
        if _content_fingerprint(content) in known_content:
            continue
        message_id = _unique_id(content_id(content), used_ids)
        messages.append(
            {
                "id": message_id,
                "content": content,
                "status": "pending",
                "sender": sender,
                "date": date,
                "source_line": 0,
            }
        )
        known_content.add(_content_fingerprint(content))
    return messages


def ensure_message(message, existing_messages=None) -> dict:
    """Normalise a caller-supplied message dictionary without losing content."""
    existing = list(existing_messages or [])
    used_ids = {item["id"] for item in existing}

    if not isinstance(message, dict):
        message = {"content": str(message or "")}

    content = str(message.get("content") or "").strip()
    message_id = str(message.get("id") or "").strip()
    if not message_id:
        message_id = _unique_id(content_id(content), used_ids)

    return {
        "id": message_id,
        "content": content,
        "status": message.get("status") or "pending",
        "sender": str(message.get("sender") or ""),
        "date": str(message.get("date") or ""),
        "source_line": message.get("source_line", 0),
    }


def content_id(content: str) -> str:
    """Deterministic ID for a message, based only on its content."""
    digest = hashlib.sha1(str(content).encode("utf-8")).hexdigest()
    return "msg_" + digest[:10]


def _unique_id(candidate: str, used_ids: set[str]) -> str:
    base = re.sub(r"\s+", "_", str(candidate).strip()) or "msg"
    message_id = base
    suffix = 2
    while message_id in used_ids:
        message_id = f"{base}_{suffix}"
        suffix += 1
    used_ids.add(message_id)
    return message_id


def _content_fingerprint(content: str) -> str:
    return hashlib.sha1(" ".join(str(content).split()).encode("utf-8")).hexdigest()


def _split_into_blocks(text: str) -> list[tuple[int, str]]:
    """Split the file into (starting line, block text) pairs."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")

    blocks: list[tuple[int, str]] = []
    current: list[str] = []
    start_line = 1

    for index, line in enumerate(lines, start=1):
        if line.strip() == "":
            if current:
                blocks.append((start_line, "\n".join(current)))
                current = []
        else:
            if not current:
                start_line = index
            current.append(line)

    if current:
        blocks.append((start_line, "\n".join(current)))

    if not blocks:
        return []

    # No blank-line separation: fall back to one message per line when every
    # line looks like the start of its own message.
    if len(blocks) == 1:
        block_start, block_text = blocks[0]
        block_lines = block_text.split("\n")
        if len(block_lines) > 1 and all(_looks_like_message_start(line) for line in block_lines):
            return [(block_start + offset, line) for offset, line in enumerate(block_lines)]

    return blocks


def _looks_like_message_start(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if HEADER_ID_PATTERN.match(stripped) or LABELLED_ID_PATTERN.match(stripped):
        return True
    if MSG_ID_PATTERN.match(stripped) or NUMBERED_PATTERN.match(stripped):
        return True
    if DATE_PATTERN.match(stripped):
        return True
    return False


def _read_header(block: str) -> tuple[str, str, str]:
    """Read an optional header id, sender and date from a message block."""
    lines = block.split("\n")
    first_line = lines[0] if lines else ""
    header_id = ""

    bracketed = HEADER_ID_PATTERN.match(first_line)
    if bracketed and any(character.isdigit() for character in bracketed.group(1)):
        header_id = bracketed.group(1).strip()
    else:
        plain = MSG_ID_PATTERN.match(first_line)
        if plain:
            header_id = plain.group(1).strip()
        else:
            labelled = LABELLED_ID_PATTERN.match(first_line)
            if labelled:
                header_id = labelled.group(1).strip()

    sender = ""
    sender_match = SENDER_PATTERN.search(block)
    if sender_match:
        sender = sender_match.group(1).strip()
    else:
        # Common one-line header form: "[ID] 2025-08-01 — District Office".
        if "—" in first_line or " - " in first_line:
            tail = first_line.split("—")[-1] if "—" in first_line else first_line.split(" - ")[-1]
            tail = tail.strip()
            if tail and not DATE_PATTERN.search(tail) and len(tail) <= 80:
                sender = tail

    date_match = DATE_PATTERN.search(first_line)
    message_date = date_match.group(1) if date_match else ""

    return header_id, sender, message_date
