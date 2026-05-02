"""
Exchange Web Services (EWS) backend using exchangelib.
Falls back gracefully if exchangelib is not installed.
"""
from typing import List, Optional
from datetime import datetime

try:
    from exchangelib import (
        Credentials, Account, Configuration, DELEGATE,
        Message, FileAttachment, HTMLBody, Mailbox,
        FolderCollection, IMPERSONATION
    )
    from exchangelib.protocol import BaseProtocol
    import urllib3
    EXCHANGELIB_AVAILABLE = True
except ImportError:
    EXCHANGELIB_AVAILABLE = False


def check_available():
    if not EXCHANGELIB_AVAILABLE:
        raise ImportError(
            "exchangelib is not installed. Install it with:\n"
            "  pip install exchangelib"
        )


class ExchangeClient:
    """Microsoft Exchange / Office 365 client via EWS."""

    def __init__(self, account_cfg: dict):
        check_available()
        self.cfg = account_cfg
        self.account: Optional["Account"] = None

    def connect(self):
        creds = Credentials(
            username=self.cfg.get("username", self.cfg["email"]),
            password=self.cfg["password"]
        )
        if self.cfg.get("ews_url"):
            config = Configuration(
                service_endpoint=self.cfg["ews_url"],
                credentials=creds
            )
            self.account = Account(
                primary_smtp_address=self.cfg["email"],
                config=config,
                autodiscover=False,
                access_type=DELEGATE,
            )
        else:
            self.account = Account(
                primary_smtp_address=self.cfg["email"],
                credentials=creds,
                autodiscover=True,
                access_type=DELEGATE,
            )
        return self

    def __enter__(self):
        return self.connect()

    def __exit__(self, *args):
        pass

    def list_folders(self) -> List[dict]:
        """List all folders in mailbox."""
        folders = []
        for folder in self.account.root.walk():
            folders.append({
                "name": folder.name,
                "total": getattr(folder, "total_count", 0),
                "unread": getattr(folder, "unread_count", 0),
            })
        return folders

    def fetch_headers(self, folder_name: str = "inbox", limit: int = 20, unread_only: bool = False) -> List[dict]:
        """Fetch message headers from a folder."""
        folder = self._get_folder(folder_name)
        qs = folder.all().order_by("-datetime_received")
        if unread_only:
            qs = folder.filter(is_read=False).order_by("-datetime_received")

        messages = []
        for msg in qs[:limit]:
            sender = ""
            if msg.sender:
                sender = f"{msg.sender.name} <{msg.sender.email_address}>"
            messages.append({
                "uid": str(msg.id),
                "subject": msg.subject or "(no subject)",
                "from": sender,
                "date": msg.datetime_received,
                "is_read": msg.is_read,
                "is_flagged": msg.flag and msg.flag.flag_status == "Flagged",
            })
        return messages

    def fetch_message(self, msg_id: str) -> dict:
        """Fetch full message by ID."""
        folder = self.account.inbox
        item = folder.get(id=msg_id)

        attachments = []
        for att in (item.attachments or []):
            if isinstance(att, FileAttachment):
                attachments.append({
                    "filename": att.name,
                    "content_type": att.content_type,
                    "size": att.size,
                    "data": att.content,
                })

        sender = ""
        if item.sender:
            sender = f"{item.sender.name} <{item.sender.email_address}>"

        to_addrs = []
        for r in (item.to_recipients or []):
            to_addrs.append(f"{r.name} <{r.email_address}>")

        body_text = ""
        if item.body:
            # Strip HTML if needed
            import re
            body_text = re.sub(r"<[^>]+>", "", str(item.body))

        # Mark as read
        item.is_read = True
        item.save()

        return {
            "uid": str(item.id),
            "subject": item.subject or "(no subject)",
            "from": sender,
            "to": ", ".join(to_addrs),
            "date": item.datetime_received,
            "body_text": body_text,
            "body_html": str(item.body) if item.body else "",
            "attachments": attachments,
            "message_id": item.message_id or "",
            "is_read": True,
        }

    def send(
        self,
        to: List[str],
        subject: str,
        body: str,
        cc: Optional[List[str]] = None,
        attachments: Optional[List[str]] = None,
        html: bool = False,
    ):
        """Send an email via Exchange."""
        from pathlib import Path
        to_recipients = [Mailbox(email_address=addr) for addr in to]
        cc_recipients = [Mailbox(email_address=addr) for addr in (cc or [])]

        msg_body = HTMLBody(body) if html else body
        msg = Message(
            account=self.account,
            subject=subject,
            body=msg_body,
            to_recipients=to_recipients,
            cc_recipients=cc_recipients,
        )

        if attachments:
            for filepath in attachments:
                p = Path(filepath)
                if p.exists():
                    with open(p, "rb") as f:
                        msg.attach(FileAttachment(name=p.name, content=f.read()))

        msg.send()

    def delete_message(self, msg_id: str, soft: bool = True):
        """Delete a message (soft=move to Deleted Items, False=hard delete)."""
        folder = self.account.inbox
        item = folder.get(id=msg_id)
        if soft:
            item.move_to_trash()
        else:
            item.delete()

    def move_message(self, msg_id: str, dest_folder: str):
        """Move message to another folder."""
        item = self.account.inbox.get(id=msg_id)
        target = self._get_folder(dest_folder)
        item.move(target)

    def _get_folder(self, name: str):
        name_lower = name.lower()
        folder_map = {
            "inbox": self.account.inbox,
            "sent": self.account.sent,
            "drafts": self.account.drafts,
            "trash": self.account.trash,
            "junk": self.account.junk,
        }
        if name_lower in folder_map:
            return folder_map[name_lower]
        # Search by name
        for folder in self.account.root.walk():
            if folder.name.lower() == name_lower:
                return folder
        return self.account.inbox
