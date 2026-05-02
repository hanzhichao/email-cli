# AGENTS.md — email-cli

## Project Type

Simple Python CLI tool (single package). Uses **setuptools** with editable install.

## Developer Commands

```bash
# Install (basic - IMAP/SMTP only)
pip install -e .

# Install with rich UI + Exchange support
pip install -e ".[all]"

# Run the CLI
email-cli --help

# Run tests (no tests currently)
python -m pytest tests/
```

## Architecture

- **Entry point**: `email_cli/cli.py` → `main()` → dispatch to command handlers
- **Modules**:
  - `cli.py` — argparse CLI dispatcher
  - `config.py` — account/settings management, config stored in `~/.email-cli/config.json`
  - `imap_client.py` — IMAP/SMTP client
  - `exchange_client.py` — Microsoft Exchange (EWS) client
  - `display.py` — terminal UI (rich-based)
  - `compose.py` — email composition (editor/interactive)
- **Session**: message UIDs stored in `~/.email-cli/.session` for index-based access (e.g., `email-cli read 3`)

## What Agents Would Likely Miss

- **No formal testing**: `tests/test_email_cli.py` is empty — add tests when modifying logic
- **No linting/type checking**: No `ruff`, `mypy`, `pyright`, or CI configured
- **Python 3.8+ required** (from setup.py)
- **Optional dependency**: `exchangelib` only needed for Exchange accounts
- **Message index context**: Commands like `read 3` reference the last `list` result via session file — agent might not realize this dependency