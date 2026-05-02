"""
Configuration management for email-cli
Supports multiple accounts and protocols (IMAP/SMTP/Exchange)
"""
import os
import json
import getpass
from pathlib import Path
from typing import Optional

CONFIG_DIR = Path.home() / ".email-cli"
CONFIG_FILE = CONFIG_DIR / "config.json"


DEFAULT_CONFIG = {
    "accounts": {},
    "default_account": None,
    "settings": {
        "page_size": 20,
        "date_format": "%Y-%m-%d %H:%M",
        "editor": os.environ.get("EDITOR", "nano"),
        "signature": "",
        "preview_lines": 3,
    }
}


def load_config() -> dict:
    """Load configuration from file."""
    if not CONFIG_FILE.exists():
        return DEFAULT_CONFIG.copy()
    with open(CONFIG_FILE, "r") as f:
        data = json.load(f)
    # Merge with defaults for missing keys
    config = DEFAULT_CONFIG.copy()
    config.update(data)
    config["settings"] = {**DEFAULT_CONFIG["settings"], **data.get("settings", {})}
    return config


def save_config(config: dict):
    """Save configuration to file."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)
    # Secure permissions
    CONFIG_FILE.chmod(0o600)


def add_account(name: str, account_type: str = "imap") -> dict:
    """Interactive wizard to add a new email account."""
    config = load_config()

    print(f"\n📧 Adding new {account_type.upper()} account: {name}")
    print("─" * 40)

    account = {"type": account_type, "name": name}

    if account_type == "imap":
        account["email"] = input("Email address: ").strip()
        account["password"] = getpass.getpass("Password (app password recommended): ")
        account["imap_host"] = input(f"IMAP host [{_guess_imap(account['email'])}]: ").strip()
        if not account["imap_host"]:
            account["imap_host"] = _guess_imap(account["email"])
        account["imap_port"] = int(input("IMAP port [993]: ").strip() or "993")
        account["smtp_host"] = input(f"SMTP host [{_guess_smtp(account['email'])}]: ").strip()
        if not account["smtp_host"]:
            account["smtp_host"] = _guess_smtp(account["email"])
        account["smtp_port"] = int(input("SMTP port [587]: ").strip() or "587")
        account["use_ssl"] = True
        account["use_tls"] = True

    elif account_type == "exchange":
        account["email"] = input("Email address: ").strip()
        account["username"] = input("Username (domain\\user or email): ").strip()
        account["password"] = getpass.getpass("Password: ")
        ews_url = input("EWS URL (leave blank for autodiscover): ").strip()
        if ews_url:
            account["ews_url"] = ews_url
        account["autodiscover"] = not bool(ews_url)

    config["accounts"][name] = account
    if not config["default_account"]:
        config["default_account"] = name

    save_config(config)
    print(f"\n✅ Account '{name}' added successfully!")
    return account


def remove_account(name: str):
    """Remove an account from config."""
    config = load_config()
    if name not in config["accounts"]:
        print(f"❌ Account '{name}' not found.")
        return
    del config["accounts"][name]
    if config["default_account"] == name:
        config["default_account"] = next(iter(config["accounts"]), None)
    save_config(config)
    print(f"✅ Account '{name}' removed.")


def list_accounts(config: dict):
    """Display all configured accounts."""
    if not config["accounts"]:
        print("No accounts configured. Run: email-cli account add")
        return
    print("\n📬 Configured Accounts")
    print("─" * 40)
    for name, acc in config["accounts"].items():
        marker = "★" if name == config["default_account"] else " "
        print(f" {marker} {name:20s} {acc.get('email', '')} [{acc['type'].upper()}]")
    print()


def get_account(config: dict, name: Optional[str] = None) -> Optional[dict]:
    """Get account by name or return default."""
    if name:
        return config["accounts"].get(name)
    default = config.get("default_account")
    if default:
        return config["accounts"].get(default)
    return None


def _guess_imap(email: str) -> str:
    domain = email.split("@")[-1].lower()
    imap_map = {
        "gmail.com": "imap.gmail.com",
        "googlemail.com": "imap.gmail.com",
        "outlook.com": "outlook.office365.com",
        "hotmail.com": "outlook.office365.com",
        "live.com": "outlook.office365.com",
        "yahoo.com": "imap.mail.yahoo.com",
        "163.com": "imap.163.com",
        "126.com": "imap.126.com",
        "qq.com": "imap.qq.com",
        "sina.com": "imap.sina.com",
    }
    return imap_map.get(domain, f"imap.{domain}")


def _guess_smtp(email: str) -> str:
    domain = email.split("@")[-1].lower()
    smtp_map = {
        "gmail.com": "smtp.gmail.com",
        "googlemail.com": "smtp.gmail.com",
        "outlook.com": "smtp.office365.com",
        "hotmail.com": "smtp.office365.com",
        "live.com": "smtp.office365.com",
        "yahoo.com": "smtp.mail.yahoo.com",
        "163.com": "smtp.163.com",
        "126.com": "smtp.126.com",
        "qq.com": "smtp.qq.com",
        "sina.com": "smtp.sina.com",
    }
    return smtp_map.get(domain, f"smtp.{domain}")
