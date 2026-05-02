"""
Terminal UI display utilities for email-cli
Uses rich for beautiful terminal output
"""
import textwrap
import re
from datetime import datetime
from typing import List, Optional

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.text import Text
    from rich.columns import Columns
    from rich.rule import Rule
    from rich.padding import Padding
    from rich import box
    RICH_AVAILABLE = True
except ImportError:
    RICH_AVAILABLE = False

console = Console() if RICH_AVAILABLE else None


def _format_date(dt: Optional[datetime]) -> str:
    """Format date for display."""
    if not dt:
        return "Unknown"
    now = datetime.now(dt.tzinfo) if dt.tzinfo else datetime.now()
    diff = now - dt
    if diff.days == 0:
        return dt.strftime("%H:%M")
    elif diff.days < 7:
        return dt.strftime("%a %H:%M")
    elif diff.days < 365:
        return dt.strftime("%b %d")
    return dt.strftime("%Y-%m-%d")


def _extract_name(addr: str) -> str:
    """Extract display name from email address."""
    if "<" in addr:
        name = addr.split("<")[0].strip().strip('"')
        return name or addr.split("<")[1].rstrip(">")
    return addr.split("@")[0] if "@" in addr else addr


def print_message_list(messages: List[dict], folder: str = "INBOX", page: int = 1, total: int = 0):
    """Print a list of emails in a beautiful table."""
    if not messages:
        if RICH_AVAILABLE:
            console.print(f"\n[dim]No messages in {folder}[/dim]\n")
        else:
            print(f"\nNo messages in {folder}\n")
        return

    if RICH_AVAILABLE:
        table = Table(
            show_header=True,
            header_style="bold cyan",
            box=box.SIMPLE_HEAVY,
            padding=(0, 1),
            expand=True,
        )
        table.add_column("#", style="dim", width=4, justify="right")
        table.add_column("", width=2)   # flags
        table.add_column("From", min_width=18, max_width=28)
        table.add_column("Subject", ratio=3)
        table.add_column("Date", width=10, justify="right")

        for i, msg in enumerate(messages, 1):
            uid = msg.get("uid", "?")
            is_read = msg.get("is_read", True)
            is_flagged = msg.get("is_flagged", False)

            # Flags indicator
            flag_str = ""
            if is_flagged:
                flag_str = "⚑"
            elif not is_read:
                flag_str = "●"

            sender = _extract_name(msg.get("from", ""))
            subject = msg.get("subject", "(no subject)")
            date_str = _format_date(msg.get("date"))

            row_style = "bold" if not is_read else ""
            flag_style = "yellow" if is_flagged else ("bright_blue" if not is_read else "dim")

            table.add_row(
                str(i),
                Text(flag_str, style=flag_style),
                Text(sender[:26], style=row_style),
                Text(subject, style=row_style, overflow="ellipsis"),
                Text(date_str, style="dim"),
                style=row_style,
            )

        console.print()
        console.print(Rule(f"[cyan]{folder}[/cyan]  [dim]{len(messages)} messages[/dim]"))
        console.print(table)
        console.print(Rule())
    else:
        print(f"\n{'─'*70}")
        print(f"  {folder} — {len(messages)} messages")
        print(f"{'─'*70}")
        for i, msg in enumerate(messages, 1):
            unread = " *" if not msg.get("is_read", True) else "  "
            flagged = "⚑" if msg.get("is_flagged") else " "
            sender = _extract_name(msg.get("from", ""))[:20]
            subject = msg.get("subject", "")[:35]
            date_str = _format_date(msg.get("date"))
            print(f" {i:3d}{unread}{flagged} {sender:<20} {subject:<35} {date_str}")
        print(f"{'─'*70}\n")


def print_message(msg: dict):
    """Print full email message."""
    subject = msg.get("subject", "(no subject)")
    from_addr = msg.get("from", "")
    to_addr = msg.get("to", "")
    cc_addr = msg.get("cc", "")
    date = msg.get("date")
    date_str = date.strftime("%Y-%m-%d %H:%M:%S %Z") if date else "Unknown"
    attachments = msg.get("attachments", [])
    body = msg.get("body_text", "") or _strip_html(msg.get("body_html", ""))

    if RICH_AVAILABLE:
        console.print()
        console.print(Rule("[bold cyan]Message[/bold cyan]"))

        # Headers panel
        header_lines = []
        header_lines.append(f"[bold]From:[/bold]    {from_addr}")
        header_lines.append(f"[bold]To:[/bold]      {to_addr}")
        if cc_addr:
            header_lines.append(f"[bold]Cc:[/bold]      {cc_addr}")
        header_lines.append(f"[bold]Date:[/bold]    {date_str}")
        header_lines.append(f"[bold]Subject:[/bold] [bright_white bold]{subject}[/bright_white bold]")

        if attachments:
            att_names = ", ".join(a["filename"] for a in attachments)
            header_lines.append(f"[bold]Attachments:[/bold] [yellow]{att_names}[/yellow]")

        console.print(Panel("\n".join(header_lines), border_style="cyan", padding=(0, 1)))

        # Body
        body_clean = body.strip()
        console.print(Padding(body_clean, (1, 2)))
        console.print(Rule())
    else:
        print(f"\n{'─'*70}")
        print(f"From:    {from_addr}")
        print(f"To:      {to_addr}")
        if cc_addr:
            print(f"Cc:      {cc_addr}")
        print(f"Date:    {date_str}")
        print(f"Subject: {subject}")
        if attachments:
            print(f"Attachments: {', '.join(a['filename'] for a in attachments)}")
        print(f"{'─'*70}")
        print(body.strip())
        print(f"{'─'*70}\n")


def print_folders(folders: List[dict]):
    """Print folder list."""
    if RICH_AVAILABLE:
        table = Table(
            show_header=True,
            header_style="bold cyan",
            box=box.SIMPLE,
        )
        table.add_column("Folder", ratio=2)
        table.add_column("Total", justify="right", width=8)
        table.add_column("Unread", justify="right", width=8)

        for folder in folders:
            name = folder.get("name", "")
            total = str(folder.get("total", ""))
            unseen = folder.get("unseen", folder.get("unread", 0))
            style = "bold bright_blue" if unseen else ""
            table.add_row(name, total, str(unseen) if unseen else "", style=style)

        console.print()
        console.print(Rule("[cyan]Folders[/cyan]"))
        console.print(table)
    else:
        print(f"\n{'─'*50}")
        print(f"{'Folder':<30} {'Total':>7} {'Unread':>7}")
        print(f"{'─'*50}")
        for f in folders:
            name = f.get("name", "")
            total = f.get("total", "")
            unseen = f.get("unseen", f.get("unread", 0))
            print(f"{name:<30} {str(total):>7} {str(unseen) if unseen else '':>7}")
        print()


def print_success(msg: str):
    if RICH_AVAILABLE:
        console.print(f"[green]✅ {msg}[/green]")
    else:
        print(f"✅ {msg}")


def print_error(msg: str):
    if RICH_AVAILABLE:
        console.print(f"[red]❌ {msg}[/red]")
    else:
        print(f"❌ {msg}")


def print_info(msg: str):
    if RICH_AVAILABLE:
        console.print(f"[cyan]ℹ {msg}[/cyan]")
    else:
        print(f"ℹ {msg}")


def print_warning(msg: str):
    if RICH_AVAILABLE:
        console.print(f"[yellow]⚠ {msg}[/yellow]")
    else:
        print(f"⚠ {msg}")


def confirm(prompt: str, default: bool = False) -> bool:
    """Ask for confirmation."""
    hint = "[Y/n]" if default else "[y/N]"
    answer = input(f"{prompt} {hint}: ").strip().lower()
    if not answer:
        return default
    return answer in ("y", "yes")


def _strip_html(html: str) -> str:
    """Strip HTML tags for plain text display."""
    if not html:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<p[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&quot;", '"', text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
