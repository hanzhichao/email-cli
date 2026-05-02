"""
Email composition module - handles interactive compose/reply/forward
"""
import os
import sys
import tempfile
import subprocess
from typing import List, Optional, Dict
from datetime import datetime


def compose_in_editor(
    to: str = "",
    subject: str = "",
    body: str = "",
    cc: str = "",
    bcc: str = "",
    editor: str = "nano",
) -> Optional[Dict]:
    """
    Open an editor to compose an email.
    Returns dict with to, subject, body, cc, bcc or None if cancelled.
    """
    template = f"""To: {to}
Cc: {cc}
Bcc: {bcc}
Subject: {subject}
---
{body}"""

    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".txt",
        prefix="email-draft-",
        delete=False,
        encoding="utf-8"
    ) as f:
        f.write(template)
        tmpfile = f.name

    try:
        # Open editor
        result = subprocess.run([editor, tmpfile])
        if result.returncode != 0:
            return None

        # Read back
        with open(tmpfile, "r", encoding="utf-8") as f:
            content = f.read()

        return _parse_draft(content)
    finally:
        try:
            os.unlink(tmpfile)
        except Exception:
            pass


def _parse_draft(content: str) -> Optional[Dict]:
    """Parse draft file into email components."""
    if "---" not in content:
        return None

    header_part, body_part = content.split("---", 1)
    headers = {}
    for line in header_part.strip().splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()

    to_str = headers.get("to", "").strip()
    if not to_str:
        return None

    return {
        "to": [a.strip() for a in to_str.split(",") if a.strip()],
        "cc": [a.strip() for a in headers.get("cc", "").split(",") if a.strip()],
        "bcc": [a.strip() for a in headers.get("bcc", "").split(",") if a.strip()],
        "subject": headers.get("subject", "").strip(),
        "body": body_part.lstrip("\n"),
    }


def compose_interactive() -> Optional[Dict]:
    """Interactive line-by-line compose for terminals without editor."""
    print("\n📝 Compose Email")
    print("─" * 40)
    print("(Press Ctrl+C to cancel)\n")

    try:
        to_str = input("To: ").strip()
        if not to_str:
            print("Cancelled: no recipient.")
            return None
        cc_str = input("Cc (optional): ").strip()
        bcc_str = input("Bcc (optional): ").strip()
        subject = input("Subject: ").strip()

        print("Body (enter '.' on a new line to finish):")
        lines = []
        while True:
            line = input()
            if line == ".":
                break
            lines.append(line)
        body = "\n".join(lines)

        return {
            "to": [a.strip() for a in to_str.split(",") if a.strip()],
            "cc": [a.strip() for a in cc_str.split(",") if a.strip()],
            "bcc": [a.strip() for a in bcc_str.split(",") if a.strip()],
            "subject": subject,
            "body": body,
        }
    except KeyboardInterrupt:
        print("\nCancelled.")
        return None


def build_reply_body(original: dict, account_email: str) -> str:
    """Build quoted reply body."""
    date = original.get("date")
    date_str = date.strftime("%Y-%m-%d %H:%M") if date else "Unknown date"
    from_addr = original.get("from", "")
    body = original.get("body_text", "").strip()

    quoted = "\n".join(f"> {line}" for line in body.splitlines())
    return (
        f"\n\n"
        f"On {date_str}, {from_addr} wrote:\n"
        f"{quoted}\n"
    )


def build_forward_body(original: dict) -> str:
    """Build forwarded message body."""
    date = original.get("date")
    date_str = date.strftime("%Y-%m-%d %H:%M") if date else "Unknown date"

    return (
        f"\n\n"
        f"---------- Forwarded message ----------\n"
        f"From: {original.get('from', '')}\n"
        f"Date: {date_str}\n"
        f"Subject: {original.get('subject', '')}\n"
        f"To: {original.get('to', '')}\n"
        f"\n"
        f"{original.get('body_text', '').strip()}\n"
    )
