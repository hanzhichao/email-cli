#!/usr/bin/env python3
"""
email-cli — A powerful command-line email client
Supports IMAP/SMTP and Microsoft Exchange (EWS)

Usage:
  email-cli [OPTIONS] COMMAND [ARGS]...

Commands:
  account   Manage email accounts
  list      List emails in inbox/folder
  read      Read a specific email
  send      Compose and send a new email
  reply     Reply to an email
  forward   Forward an email
  delete    Delete email(s)
  flag      Flag/unflag email(s)
  move      Move email(s) to another folder
  folders   List all folders
  search    Search emails
  attach    Download attachment from email
"""

import sys
import os
import argparse
import textwrap
from pathlib import Path
from typing import Optional, List

from email_cli.config import (
    load_config, save_config, add_account, remove_account,
    list_accounts, get_account
)
from email_cli.imap_client import IMAPClient, SMTPClient
from email_cli.compose import (
    compose_in_editor, compose_interactive,
    build_reply_body, build_forward_body
)
from email_cli.display import (
    print_message_list, print_message, print_folders,
    print_success, print_error, print_info, print_warning,
    confirm, console
)


def get_imap_client(config: dict, account_name: Optional[str] = None) -> IMAPClient:
    account = get_account(config, account_name)
    if not account:
        print_error("No account configured. Run: email-cli account add")
        sys.exit(1)
    if account.get("type") == "exchange":
        print_error("Use --type exchange or configure an IMAP account for this command.")
        sys.exit(1)
    return IMAPClient(account)


def get_client(config: dict, account_name: Optional[str] = None):
    """Get the appropriate client (IMAP or Exchange) for the account."""
    account = get_account(config, account_name)
    if not account:
        print_error("No account configured. Run: email-cli account add")
        sys.exit(1)

    if account.get("type") == "exchange":
        from .exchange_client import ExchangeClient
        return ExchangeClient(account)
    else:
        return IMAPClient(account)


# ─── ACCOUNT COMMANDS ─────────────────────────────────────────────────────────

def cmd_account(args, config):
    sub = args.action
    if sub == "add":
        atype = getattr(args, "type", "imap") or "imap"
        add_account(args.name, atype)
    elif sub == "remove":
        remove_account(args.name)
    elif sub == "list":
        list_accounts(config)
    elif sub == "default":
        if args.name not in config["accounts"]:
            print_error(f"Account '{args.name}' not found.")
        else:
            config["default_account"] = args.name
            save_config(config)
            print_success(f"Default account set to '{args.name}'")
    elif sub == "test":
        account = get_account(config, args.name)
        if not account:
            print_error("Account not found.")
            return
        print_info(f"Testing connection for {account['email']}...")
        try:
            client = get_client(config, args.name)
            with client as c:
                if hasattr(c, "list_folders"):
                    c.list_folders()
            print_success("Connection successful!")
        except Exception as e:
            print_error(f"Connection failed: {e}")
    else:
        print_error("Unknown account action. Use: add, remove, list, default, test")


# ─── LIST COMMAND ─────────────────────────────────────────────────────────────

def cmd_list(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    folder = args.folder or "INBOX"
    limit = args.limit or config["settings"].get("page_size", 20)
    unread_only = args.unread

    print_info(f"Fetching {folder}...")

    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                messages = c.fetch_headers(folder, limit=limit, unread_only=unread_only)
                print_message_list(messages, folder)
        else:
            with IMAPClient(account) as c:
                if unread_only:
                    criteria = "UNSEEN"
                elif args.search:
                    criteria = f'SUBJECT "{args.search}"'
                else:
                    criteria = "ALL"

                uids = c.search_messages(criteria, folder)
                if not uids:
                    print_info(f"No messages found in {folder}")
                    return

                # Paginate: take last N (most recent)
                page_uids = uids[-limit:]
                messages = c.fetch_headers(page_uids)
                messages.reverse()  # newest first
                print_message_list(messages, folder)

                # Store UIDs for reference by index
                _store_session({"uids": page_uids[::-1], "folder": folder})

    except Exception as e:
        print_error(f"Failed to list messages: {e}")
        if args.verbose:
            import traceback; traceback.print_exc()


# ─── READ COMMAND ─────────────────────────────────────────────────────────────

def cmd_read(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    uid = _resolve_uid(args.uid, args.folder or "INBOX")

    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                msg = c.fetch_message(uid)
        else:
            with IMAPClient(account) as c:
                c.select_folder(args.folder or "INBOX")
                msg = c.fetch_message(uid)

        print_message(msg)

        # Offer actions after reading
        if not args.no_prompt:
            _post_read_prompt(msg, args, config, account)

    except Exception as e:
        print_error(f"Failed to read message: {e}")
        if args.verbose:
            import traceback; traceback.print_exc()


def _post_read_prompt(msg, args, config, account):
    """Interactive prompt after reading a message."""
    print("\nActions: [r]eply  [f]orward  [d]elete  [F]lag  [q]quit")
    try:
        action = input("Action: ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        return

    if action == "r":
        args.uid = msg["uid"]
        cmd_reply(args, config)
    elif action == "f":
        args.uid = msg["uid"]
        cmd_forward(args, config)
    elif action == "d":
        if confirm(f"Delete this message?", default=False):
            _delete_message(account, msg["uid"], args.folder or "INBOX")
    elif action in ("F", "flag"):
        _flag_message(account, msg["uid"], args.folder or "INBOX")


# ─── SEND COMMAND ─────────────────────────────────────────────────────────────

def cmd_send(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    editor = config["settings"].get("editor", "nano")

    # Determine if sending HTML or markdown
    is_html = args.html or args.markdown

    # Pre-fill from args
    to = args.to or ""
    subject = args.subject or ""
    body = ""
    signature = config["settings"].get("signature", "")
    if signature:
        body = f"\n\n-- \n{signature}"

    result = None

    if args.body:
        body = args.body
        result = {
            "to": [a.strip() for a in to.split(",") if a.strip()],
            "cc": [a.strip() for a in (args.cc or "").split(",") if a.strip()],
            "bcc": [a.strip() for a in (args.bcc or "").split(",") if a.strip()],
            "subject": subject,
            "body": args.body,
        }
    elif not args.no_editor:
        result = compose_in_editor(to=to, subject=subject, body=body, editor=editor)
    else:
        result = compose_interactive()

    if not result:
        print_warning("Send cancelled.")
        return

    if not result.get("to"):
        print_error("No recipient specified.")
        return
    if not result.get("subject"):
        if not confirm("No subject. Send anyway?"):
            return

    # Convert markdown to HTML if requested
    if args.markdown:
        try:
            import markdown_it
            md = markdown_it.MarkdownIt()
            result["body"] = md.render(result["body"])
            is_html = True
        except ImportError:
            print_warning("markdown-it-py not installed, sending as plain text")
            print_info("Install with: pip install markdown-it-py")

    attachments = args.attach or []

    print_info(f"Sending to: {', '.join(result['to'])}...")
    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                c.send(
                    to=result["to"],
                    subject=result["subject"],
                    body=result["body"],
                    cc=result.get("cc", []),
                    attachments=attachments,
                )
        else:
            smtp = SMTPClient(account)
            smtp.send(
                to=result["to"],
                subject=result["subject"],
                body=result["body"],
                cc=result.get("cc", []),
                bcc=result.get("bcc", []),
                attachments=attachments,
                html=is_html,
            )
        print_success(f"Email sent to {', '.join(result['to'])}!")
    except Exception as e:
        print_error(f"Failed to send: {e}")
        if args.verbose:
            import traceback; traceback.print_exc()


# ─── REPLY COMMAND ────────────────────────────────────────────────────────────

def cmd_reply(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    uid = _resolve_uid(args.uid, args.folder or "INBOX")
    editor = config["settings"].get("editor", "nano")

    # Fetch original
    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                original = c.fetch_message(uid)
        else:
            with IMAPClient(account) as c:
                c.select_folder(args.folder or "INBOX")
                original = c.fetch_message(uid)
    except Exception as e:
        print_error(f"Cannot fetch original message: {e}")
        return

    # Build reply
    to = original.get("reply_to") or original.get("from", "")
    if args.all:
        # Reply-all: include all original recipients except self
        all_to = [original.get("from", "")]
        for addr in original.get("to", "").split(","):
            addr = addr.strip()
            if addr and account["email"] not in addr:
                all_to.append(addr)
        to = ", ".join(all_to)

    subject = original.get("subject", "")
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"

    body = build_reply_body(original, account["email"])
    signature = config["settings"].get("signature", "")
    if signature:
        body = f"\n\n-- \n{signature}{body}"

    result = compose_in_editor(to=to, subject=subject, body=body, editor=editor)
    if not result:
        print_warning("Reply cancelled.")
        return

    print_info(f"Sending reply to {', '.join(result['to'])}...")
    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                c.send(
                    to=result["to"],
                    subject=result["subject"],
                    body=result["body"],
                    cc=result.get("cc", []),
                )
        else:
            smtp = SMTPClient(account)
            smtp.send(
                to=result["to"],
                subject=result["subject"],
                body=result["body"],
                cc=result.get("cc", []),
                reply_to_msg=original,
            )
        print_success("Reply sent!")
    except Exception as e:
        print_error(f"Failed to send reply: {e}")


# ─── FORWARD COMMAND ──────────────────────────────────────────────────────────

def cmd_forward(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    uid = _resolve_uid(args.uid, args.folder or "INBOX")
    editor = config["settings"].get("editor", "nano")

    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                original = c.fetch_message(uid)
        else:
            with IMAPClient(account) as c:
                c.select_folder(args.folder or "INBOX")
                original = c.fetch_message(uid)
    except Exception as e:
        print_error(f"Cannot fetch message: {e}")
        return

    subject = original.get("subject", "")
    if not subject.lower().startswith("fwd:"):
        subject = f"Fwd: {subject}"

    body = build_forward_body(original)
    result = compose_in_editor(to=args.to or "", subject=subject, body=body, editor=editor)
    if not result:
        print_warning("Forward cancelled.")
        return

    print_info(f"Forwarding to {', '.join(result['to'])}...")
    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                c.send(to=result["to"], subject=result["subject"], body=result["body"])
        else:
            smtp = SMTPClient(account)
            smtp.send(to=result["to"], subject=result["subject"], body=result["body"])
        print_success("Forwarded successfully!")
    except Exception as e:
        print_error(f"Failed to forward: {e}")


# ─── DELETE COMMAND ───────────────────────────────────────────────────────────

def cmd_delete(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    uid = _resolve_uid(args.uid, args.folder or "INBOX")

    if not args.yes and not confirm(f"Delete message {args.uid}?"):
        return

    _delete_message(account, uid, args.folder or "INBOX")


def _delete_message(account, uid, folder="INBOX"):
    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                c.delete_message(uid)
        else:
            with IMAPClient(account) as c:
                c.select_folder(folder)
                # Common trash folder names
                c.delete_message(uid, trash_folder=None)
        print_success(f"Message deleted.")
    except Exception as e:
        print_error(f"Failed to delete: {e}")


# ─── FLAG COMMAND ─────────────────────────────────────────────────────────────

def cmd_flag(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    uid = _resolve_uid(args.uid, args.folder or "INBOX")
    _flag_message(account, uid, args.folder or "INBOX", flag=not args.unflag)


def _flag_message(account, uid, folder="INBOX", flag=True):
    try:
        with IMAPClient(account) as c:
            c.select_folder(folder)
            c.flag_message(uid, flag)
        action = "flagged" if flag else "unflagged"
        print_success(f"Message {action}.")
    except Exception as e:
        print_error(f"Failed to flag: {e}")


# ─── MOVE COMMAND ─────────────────────────────────────────────────────────────

def cmd_move(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    uid = _resolve_uid(args.uid, args.folder or "INBOX")

    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                c.move_message(uid, args.dest)
        else:
            with IMAPClient(account) as c:
                c.select_folder(args.folder or "INBOX")
                c.move_message(uid, args.dest)
        print_success(f"Moved to {args.dest}.")
    except Exception as e:
        print_error(f"Failed to move: {e}")


# ─── FOLDERS COMMAND ──────────────────────────────────────────────────────────

def cmd_folders(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    try:
        if account.get("type") == "exchange":
            from .exchange_client import ExchangeClient
            with ExchangeClient(account) as c:
                folders = c.list_folders()
        else:
            with IMAPClient(account) as c:
                raw_folders = c.list_folders()
                folders = []
                for f in raw_folders:
                    name = f["name"]
                    try:
                        status = c.get_folder_status(name)
                        folders.append({
                            "name": name,
                            "total": status["total"],
                            "unseen": status["unseen"],
                        })
                    except Exception:
                        folders.append({"name": name, "total": "", "unseen": 0})
        print_folders(folders)
    except Exception as e:
        print_error(f"Failed to list folders: {e}")


# ─── SEARCH COMMAND ───────────────────────────────────────────────────────────

def cmd_search(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    folder = args.folder or "INBOX"
    query = args.query

    # Build IMAP search criteria
    criteria_parts = []
    if args.from_addr:
        criteria_parts.append(f'FROM "{args.from_addr}"')
    if args.to_addr:
        criteria_parts.append(f'TO "{args.to_addr}"')
    if args.subject:
        criteria_parts.append(f'SUBJECT "{args.subject}"')
    if args.unread:
        criteria_parts.append("UNSEEN")
    if args.since:
        criteria_parts.append(f'SINCE "{args.since}"')
    if query:
        criteria_parts.append(f'TEXT "{query}"')

    criteria = " ".join(criteria_parts) if criteria_parts else f'TEXT "{query}"'

    print_info(f"Searching {folder} for: {query or criteria}")

    try:
        with IMAPClient(account) as c:
            uids = c.search_messages(criteria, folder)
            if not uids:
                print_info("No messages found.")
                return
            limit = args.limit or 20
            page_uids = uids[-limit:]
            messages = c.fetch_headers(page_uids)
            messages.reverse()
            print_message_list(messages, f"{folder} [search: {query}]")
            _store_session({"uids": page_uids[::-1], "folder": folder})
    except Exception as e:
        print_error(f"Search failed: {e}")


# ─── ATTACH COMMAND ───────────────────────────────────────────────────────────

def cmd_attach(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    uid = _resolve_uid(args.uid, args.folder or "INBOX")

    try:
        with IMAPClient(account) as c:
            c.select_folder(args.folder or "INBOX")
            msg = c.fetch_message(uid)

        attachments = msg.get("attachments", [])
        if not attachments:
            print_info("No attachments in this message.")
            return

        print_info(f"Attachments in message {uid}:")
        for i, att in enumerate(attachments, 1):
            size_kb = att["size"] / 1024
            print(f"  {i}. {att['filename']} ({size_kb:.1f} KB)")

        if args.filename:
            dest = args.dest or "."
            with IMAPClient(account) as c:
                c.select_folder(args.folder or "INBOX")
                saved = c.save_attachment(uid, args.filename, dest)
            print_success(f"Saved: {saved}")
        elif args.all:
            dest = args.dest or "."
            for att in attachments:
                Path(dest).mkdir(parents=True, exist_ok=True)
                path = Path(dest) / att["filename"]
                path.write_bytes(att["data"])
                print_success(f"Saved: {path}")
    except Exception as e:
        print_error(f"Failed: {e}")


# ─── MARK COMMAND ─────────────────────────────────────────────────────────────

def cmd_mark(args, config):
    account = get_account(config, args.account)
    if not account:
        print_error("No account configured.")
        sys.exit(1)

    uid = _resolve_uid(args.uid, args.folder or "INBOX")
    read = args.status == "read"

    try:
        with IMAPClient(account) as c:
            c.select_folder(args.folder or "INBOX")
            c.mark_read(uid, read)
        print_success(f"Marked as {'read' if read else 'unread'}.")
    except Exception as e:
        print_error(f"Failed: {e}")


# ─── SETTINGS COMMAND ─────────────────────────────────────────────────────────

def cmd_settings(args, config):
    if args.set:
        key, _, value = args.set.partition("=")
        config["settings"][key.strip()] = value.strip()
        save_config(config)
        print_success(f"Setting '{key}' = '{value}'")
    else:
        print("\n⚙️  Settings")
        print("─" * 40)
        for k, v in config["settings"].items():
            print(f"  {k:20s} = {v}")
        print()


# ─── SESSION HELPERS ──────────────────────────────────────────────────────────

SESSION_FILE = Path.home() / ".email-cli" / ".session"


def _store_session(data: dict):
    """Store current session UIDs for index-based access."""
    import json
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(SESSION_FILE, "w") as f:
        json.dump(data, f)


def _load_session() -> dict:
    """Load session data."""
    import json
    if SESSION_FILE.exists():
        with open(SESSION_FILE) as f:
            return json.load(f)
    return {}


def _resolve_uid(uid_or_index: str, folder: str = "INBOX") -> str:
    """Resolve a number index to UID using session data."""
    try:
        idx = int(uid_or_index)
        session = _load_session()
        uids = session.get("uids", [])
        if 1 <= idx <= len(uids):
            return uids[idx - 1]
    except (ValueError, TypeError):
        pass
    return str(uid_or_index)


# ─── ARGUMENT PARSER ──────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="email-cli",
        description="📧 email-cli — Command-line email client (IMAP/SMTP/Exchange)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent("""
        Examples:
          email-cli account add mymail                    # Add IMAP account
          email-cli account add work --type exchange      # Add Exchange account
          email-cli list                                  # List inbox
          email-cli list --folder "Sent" --limit 10      # List sent folder
          email-cli list --unread                         # Unread only
          email-cli read 3                                # Read message #3
          email-cli send --to alice@example.com           # Compose and send
          email-cli reply 3                               # Reply to message #3
          email-cli reply 3 --all                         # Reply-all
          email-cli forward 3 --to bob@example.com        # Forward
          email-cli delete 3                              # Delete message
          email-cli flag 3                                # Flag message
          email-cli move 3 --dest Archive                 # Move to folder
          email-cli search "meeting" --from boss@co.com  # Search
          email-cli attach 3 --all --dest ~/Downloads    # Save attachments
          email-cli folders                               # List all folders
        """)
    )

    parser.add_argument("-a", "--account", metavar="NAME", help="Account to use")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose output")

    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    # ── account ──
    p_acc = subparsers.add_parser("account", help="Manage email accounts")
    acc_sub = p_acc.add_subparsers(dest="action", metavar="ACTION")

    p_add = acc_sub.add_parser("add", help="Add a new account")
    p_add.add_argument("name", help="Account name/alias")
    p_add.add_argument("--type", choices=["imap", "exchange"], default="imap")

    p_rem = acc_sub.add_parser("remove", help="Remove an account")
    p_rem.add_argument("name")

    acc_sub.add_parser("list", help="List all accounts")

    p_def = acc_sub.add_parser("default", help="Set default account")
    p_def.add_argument("name")

    p_test = acc_sub.add_parser("test", help="Test account connection")
    p_test.add_argument("name", nargs="?")

    # ── list ──
    p_list = subparsers.add_parser("list", aliases=["ls", "inbox"], help="List emails")
    p_list.add_argument("-f", "--folder", default="INBOX", help="Folder name (default: INBOX)")
    p_list.add_argument("-n", "--limit", type=int, help="Max messages to show")
    p_list.add_argument("-u", "--unread", action="store_true", help="Show unread only")
    p_list.add_argument("-s", "--search", help="Filter by subject keyword")

    # ── read ──
    p_read = subparsers.add_parser("read", aliases=["view", "open"], help="Read a message")
    p_read.add_argument("uid", help="Message number or UID")
    p_read.add_argument("-f", "--folder", default="INBOX")
    p_read.add_argument("--no-prompt", action="store_true", help="Don't show action prompt")

    # ── send ──
    p_send = subparsers.add_parser("send", aliases=["compose", "new"], help="Send a new email")
    p_send.add_argument("--to", help="Recipient(s), comma-separated")
    p_send.add_argument("--cc", help="CC recipients")
    p_send.add_argument("--bcc", help="BCC recipients")
    p_send.add_argument("--subject", "-s", help="Subject")
    p_send.add_argument("--body", "-b", help="Body text (skip editor)")
    p_send.add_argument("--attach", action="append", metavar="FILE", help="Attachments (can be used multiple times)")
    p_send.add_argument("--no-editor", action="store_true", help="Use interactive mode")
    p_send.add_argument("--html", action="store_true", help="Send as HTML email")
    p_send.add_argument("--markdown", "-m", action="store_true", help="Convert markdown to HTML and send")

    # ── reply ──
    p_reply = subparsers.add_parser("reply", help="Reply to a message")
    p_reply.add_argument("uid", help="Message number or UID")
    p_reply.add_argument("-f", "--folder", default="INBOX")
    p_reply.add_argument("--all", action="store_true", help="Reply to all")

    # ── forward ──
    p_fwd = subparsers.add_parser("forward", aliases=["fwd"], help="Forward a message")
    p_fwd.add_argument("uid", help="Message number or UID")
    p_fwd.add_argument("-f", "--folder", default="INBOX")
    p_fwd.add_argument("--to", help="Forward to address")

    # ── delete ──
    p_del = subparsers.add_parser("delete", aliases=["rm", "del"], help="Delete a message")
    p_del.add_argument("uid", help="Message number or UID")
    p_del.add_argument("-f", "--folder", default="INBOX")
    p_del.add_argument("-y", "--yes", action="store_true", help="Skip confirmation")

    # ── flag ──
    p_flag = subparsers.add_parser("flag", aliases=["star"], help="Flag a message")
    p_flag.add_argument("uid", help="Message number or UID")
    p_flag.add_argument("-f", "--folder", default="INBOX")
    p_flag.add_argument("--unflag", action="store_true", help="Unflag instead")

    # ── move ──
    p_move = subparsers.add_parser("move", aliases=["mv"], help="Move message to folder")
    p_move.add_argument("uid", help="Message number or UID")
    p_move.add_argument("--dest", required=True, help="Destination folder")
    p_move.add_argument("-f", "--folder", default="INBOX")

    # ── folders ──
    p_fold = subparsers.add_parser("folders", aliases=["folder", "dirs"], help="List folders")

    # ── search ──
    p_search = subparsers.add_parser("search", aliases=["find", "grep"], help="Search emails")
    p_search.add_argument("query", nargs="?", help="Search query")
    p_search.add_argument("-f", "--folder", default="INBOX")
    p_search.add_argument("--from", dest="from_addr", help="From address")
    p_search.add_argument("--to", dest="to_addr", help="To address")
    p_search.add_argument("--subject", help="Subject keyword")
    p_search.add_argument("--since", help="Since date (e.g. 01-Jan-2024)")
    p_search.add_argument("-u", "--unread", action="store_true")
    p_search.add_argument("-n", "--limit", type=int, default=20)

    # ── attach ──
    p_att = subparsers.add_parser("attach", aliases=["attachment", "save"], help="Download attachments")
    p_att.add_argument("uid", help="Message number or UID")
    p_att.add_argument("-f", "--folder", default="INBOX")
    p_att.add_argument("--filename", help="Specific attachment filename to save")
    p_att.add_argument("--all", action="store_true", help="Save all attachments")
    p_att.add_argument("--dest", help="Destination directory (default: .)")

    # ── mark ──
    p_mark = subparsers.add_parser("mark", help="Mark message read/unread")
    p_mark.add_argument("uid", help="Message number or UID")
    p_mark.add_argument("status", choices=["read", "unread"])
    p_mark.add_argument("-f", "--folder", default="INBOX")

    # ── settings ──
    p_set = subparsers.add_parser("settings", aliases=["config"], help="View/set settings")
    p_set.add_argument("--set", help="Set key=value (e.g. page_size=30)")

    return parser


# ─── MAIN ─────────────────────────────────────────────────────────────────────

def main():
    parser = build_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    config = load_config()

    command = args.command
    dispatch = {
        "account": cmd_account,
        "list": cmd_list, "ls": cmd_list, "inbox": cmd_list,
        "read": cmd_read, "view": cmd_read, "open": cmd_read,
        "send": cmd_send, "compose": cmd_send, "new": cmd_send,
        "reply": cmd_reply,
        "forward": cmd_forward, "fwd": cmd_forward,
        "delete": cmd_delete, "rm": cmd_delete, "del": cmd_delete,
        "flag": cmd_flag, "star": cmd_flag,
        "move": cmd_move, "mv": cmd_move,
        "folders": cmd_folders, "folder": cmd_folders, "dirs": cmd_folders,
        "search": cmd_search, "find": cmd_search, "grep": cmd_search,
        "attach": cmd_attach, "attachment": cmd_attach, "save": cmd_attach,
        "mark": cmd_mark,
        "settings": cmd_settings, "config": cmd_settings,
    }

    handler = dispatch.get(command)
    if handler:
        handler(args, config)
    else:
        print_error(f"Unknown command: {command}")
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
