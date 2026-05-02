"""
IMAP/SMTP backend for email-cli
Handles connection, fetching, sending, and folder management
"""
import imaplib
import smtplib
import email
import email.header
import email.utils
import ssl
import re
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from datetime import datetime
from typing import List, Optional, Dict, Tuple
from pathlib import Path


def decode_header(value: str) -> str:
    """Safely decode email header value."""
    if not value:
        return ""
    parts = email.header.decode_header(value)
    decoded = []
    for part, charset in parts:
        if isinstance(part, bytes):
            try:
                decoded.append(part.decode(charset or "utf-8", errors="replace"))
            except Exception:
                decoded.append(part.decode("latin-1", errors="replace"))
        else:
            decoded.append(str(part))
    return " ".join(decoded)


def parse_date(date_str: str) -> Optional[datetime]:
    """Parse email date string."""
    if not date_str:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(date_str)
        return parsed
    except Exception:
        return None


class IMAPClient:
    """IMAP email client."""

    def __init__(self, account: dict):
        self.account = account
        self.conn: Optional[imaplib.IMAP4_SSL] = None
        self.current_folder = "INBOX"

    def connect(self):
        """Connect and authenticate."""
        host = self.account["imap_host"]
        port = self.account.get("imap_port", 993)
        
        ctx = ssl.create_default_context()
        if host in ("imap.126.com", "imap.163.com"):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        
        try:
            self.conn = imaplib.IMAP4_SSL(host, port, ssl_context=ctx)
            self.conn.login(self.account["email"], self.account["password"])
            
            if host in ("imap.126.com", "imap.163.com"):
                self._send_imap_id()
            
            return True
        except imaplib.IMAP4.error as e:
            raise ConnectionError(f"IMAP login failed: {e}")
    
    def _send_imap_id(self):
        """Send IMAP ID command (required for 126.com, 163.com)."""
        try:
            imaplib.Commands['ID'] = ('AUTH',)
            client_id = ("name", "email-cli", "version", "1.0", "vendor", "email-cli")
            self.conn._simple_command('ID', '("' + '" "'.join(client_id) + '")')
        except Exception:
            pass

    def disconnect(self):
        """Safely disconnect."""
        if self.conn:
            try:
                self.conn.logout()
            except Exception:
                pass
            self.conn = None

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *args):
        self.disconnect()

    def list_folders(self) -> List[dict]:
        """List all mail folders."""
        status, folders = self.conn.list()
        result = []
        for f in folders:
            if isinstance(f, bytes):
                decoded = f.decode()
                # Parse: (\HasNoChildren) "/" "INBOX"
                match = re.match(r'\(([^)]*)\)\s+"([^"]+)"\s+"?([^"]+)"?', decoded)
                if match:
                    flags, sep, name = match.groups()
                    result.append({
                        "name": name.strip(),
                        "flags": flags,
                        "separator": sep
                    })
        return result

    def select_folder(self, folder: str = "INBOX") -> int:
        """Select folder, return message count."""
        status, data = self.conn.select(f'"{folder}"')
        if status != "OK":
            raise ValueError(f"Cannot select folder: {folder}")
        self.current_folder = folder
        return int(data[0])

    def search_messages(self, criteria: str = "ALL", folder: str = "INBOX") -> List[str]:
        """Search messages in folder. Returns list of UIDs."""
        self.select_folder(folder)
        status, data = self.conn.uid("search", None, criteria)
        if status != "OK" or not data[0]:
            return []
        uids = data[0].decode().split()
        return uids  # newest last

    def fetch_headers(self, uids: List[str]) -> List[dict]:
        """Fetch header info for multiple messages."""
        if not uids:
            return []
        uid_set = ",".join(uids)
        status, data = self.conn.uid(
            "fetch", uid_set,
            "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM TO SUBJECT DATE CC)])"
        )
        messages = []
        i = 0
        while i < len(data):
            item = data[i]
            if isinstance(item, tuple):
                uid_match = re.search(rb"UID (\d+)", item[0])
                flags_match = re.search(rb"FLAGS \(([^)]*)\)", item[0])
                uid = uid_match.group(1).decode() if uid_match else "?"
                flags = flags_match.group(1).decode() if flags_match else ""
                msg = email.message_from_bytes(item[1])
                messages.append({
                    "uid": uid,
                    "flags": flags,
                    "from": decode_header(msg.get("From", "")),
                    "to": decode_header(msg.get("To", "")),
                    "cc": decode_header(msg.get("Cc", "")),
                    "subject": decode_header(msg.get("Subject", "(no subject)")),
                    "date": parse_date(msg.get("Date", "")),
                    "is_read": "\\Seen" in flags,
                    "is_flagged": "\\Flagged" in flags,
                })
            i += 1
        return messages

    def fetch_message(self, uid: str) -> dict:
        """Fetch full message content."""
        status, data = self.conn.uid("fetch", uid, "(FLAGS RFC822)")
        if status != "OK":
            raise ValueError(f"Cannot fetch message {uid}")

        raw = None
        flags = ""
        for item in data:
            if isinstance(item, tuple):
                flags_match = re.search(rb"FLAGS \(([^)]*)\)", item[0])
                if flags_match:
                    flags = flags_match.group(1).decode()
                raw = item[1]

        if not raw:
            raise ValueError("Empty message data")

        msg = email.message_from_bytes(raw)

        # Mark as read
        self.conn.uid("store", uid, "+FLAGS", "\\Seen")

        body_text = ""
        body_html = ""
        attachments = []

        if msg.is_multipart():
            for part in msg.walk():
                ct = part.get_content_type()
                cd = str(part.get("Content-Disposition", ""))
                if "attachment" in cd:
                    filename = decode_header(part.get_filename() or "attachment")
                    attachments.append({
                        "filename": filename,
                        "content_type": ct,
                        "size": len(part.get_payload(decode=True) or b""),
                        "data": part.get_payload(decode=True),
                    })
                elif ct == "text/plain" and not body_text:
                    payload = part.get_payload(decode=True)
                    charset = part.get_content_charset() or "utf-8"
                    body_text = payload.decode(charset, errors="replace") if payload else ""
                elif ct == "text/html" and not body_html:
                    payload = part.get_payload(decode=True)
                    charset = part.get_content_charset() or "utf-8"
                    body_html = payload.decode(charset, errors="replace") if payload else ""
        else:
            payload = msg.get_payload(decode=True)
            charset = msg.get_content_charset() or "utf-8"
            body_text = payload.decode(charset, errors="replace") if payload else ""

        return {
            "uid": uid,
            "flags": flags,
            "from": decode_header(msg.get("From", "")),
            "to": decode_header(msg.get("To", "")),
            "cc": decode_header(msg.get("Cc", "")),
            "subject": decode_header(msg.get("Subject", "(no subject)")),
            "date": parse_date(msg.get("Date", "")),
            "body_text": body_text,
            "body_html": body_html,
            "attachments": attachments,
            "message_id": msg.get("Message-ID", ""),
            "reply_to": decode_header(msg.get("Reply-To", "")),
            "is_read": "\\Seen" in flags,
            "is_flagged": "\\Flagged" in flags,
        }

    def delete_message(self, uid: str, trash_folder: Optional[str] = None):
        """Move message to trash or delete permanently."""
        if trash_folder:
            # Try to move to trash
            result = self.conn.uid("copy", uid, f'"{trash_folder}"')
            if result[0] == "OK":
                self.conn.uid("store", uid, "+FLAGS", "\\Deleted")
                self.conn.expunge()
                return
        # Permanent delete
        self.conn.uid("store", uid, "+FLAGS", "\\Deleted")
        self.conn.expunge()

    def flag_message(self, uid: str, flag: bool = True):
        """Flag/unflag a message."""
        op = "+FLAGS" if flag else "-FLAGS"
        self.conn.uid("store", uid, op, "\\Flagged")

    def mark_read(self, uid: str, read: bool = True):
        """Mark message as read/unread."""
        op = "+FLAGS" if read else "-FLAGS"
        self.conn.uid("store", uid, op, "\\Seen")

    def move_message(self, uid: str, dest_folder: str):
        """Move message to another folder."""
        result = self.conn.uid("copy", uid, f'"{dest_folder}"')
        if result[0] != "OK":
            raise ValueError(f"Failed to copy to {dest_folder}")
        self.conn.uid("store", uid, "+FLAGS", "\\Deleted")
        self.conn.expunge()

    def get_folder_status(self, folder: str) -> dict:
        """Get unread count and total for folder."""
        status, data = self.conn.status(f'"{folder}"', "(MESSAGES UNSEEN)")
        if status != "OK":
            return {"total": 0, "unseen": 0}
        info = data[0].decode() if isinstance(data[0], bytes) else str(data[0])
        total = re.search(r"MESSAGES (\d+)", info)
        unseen = re.search(r"UNSEEN (\d+)", info)
        return {
            "total": int(total.group(1)) if total else 0,
            "unseen": int(unseen.group(1)) if unseen else 0,
        }

    def save_attachment(self, uid: str, filename: str, dest_dir: str = ".") -> str:
        """Save attachment to disk."""
        msg = self.fetch_message(uid)
        for att in msg["attachments"]:
            if att["filename"] == filename:
                dest = Path(dest_dir) / filename
                dest.write_bytes(att["data"])
                return str(dest)
        raise ValueError(f"Attachment '{filename}' not found in message {uid}")


class SMTPClient:
    """SMTP email sender."""

    def __init__(self, account: dict):
        self.account = account

    def send(
        self,
        to: List[str],
        subject: str,
        body: str,
        cc: Optional[List[str]] = None,
        bcc: Optional[List[str]] = None,
        attachments: Optional[List[str]] = None,
        reply_to_msg: Optional[dict] = None,
        html: bool = False,
    ):
        """Send an email."""
        if html and attachments:
            msg = MIMEMultipart("mixed")
        elif html:
            msg = MIMEMultipart("alternative")
        else:
            msg = MIMEMultipart()
        msg["From"] = self.account["email"]
        msg["To"] = ", ".join(to)
        msg["Subject"] = subject
        if cc:
            msg["Cc"] = ", ".join(cc)

        # Reply headers
        if reply_to_msg:
            if reply_to_msg.get("message_id"):
                msg["In-Reply-To"] = reply_to_msg["message_id"]
                msg["References"] = reply_to_msg["message_id"]

        # Body
        if html:
            msg.attach(MIMEText(body, "html", "utf-8"))
        else:
            msg.attach(MIMEText(body, "plain", "utf-8"))

        # Attachments
        if attachments:
            for filepath in attachments:
                p = Path(filepath)
                if not p.exists():
                    raise FileNotFoundError(f"Attachment not found: {filepath}")
                with open(p, "rb") as f:
                    part = MIMEBase("application", "octet-stream")
                    part.set_payload(f.read())
                encoders.encode_base64(part)
                part.add_header(
                    "Content-Disposition",
                    f"attachment; filename={p.name}"
                )
                msg.attach(part)

        # All recipients
        all_to = list(to)
        if cc:
            all_to.extend(cc)
        if bcc:
            all_to.extend(bcc)

        host = self.account["smtp_host"]
        port = self.account.get("smtp_port", 587)
        
        ctx = ssl.create_default_context()
        if host in ("smtp.126.com", "smtp.163.com"):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        
        if port == 465:
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as server:
                server.login(self.account["email"], self.account["password"])
                server.sendmail(self.account["email"], all_to, msg.as_string())
        else:
            with smtplib.SMTP(host, port, timeout=30) as server:
                server.starttls(context=ctx)
                server.login(self.account["email"], self.account["password"])
                server.sendmail(self.account["email"], all_to, msg.as_string())
