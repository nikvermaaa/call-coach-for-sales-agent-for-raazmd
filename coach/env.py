"""Small standard-library loader for the project's local .env file."""

import os
from pathlib import Path


def load_dotenv(path: Path):
    """Load KEY=value lines, keeping shell-provided values higher priority."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        if value.startswith("export "):
            value = value[7:].lstrip()
        key, separator, raw = value.partition("=")
        key, raw = key.strip(), raw.strip()
        if not separator or not key.isidentifier():
            continue
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {"'", '"'}:
            raw = raw[1:-1]
        else:
            raw = raw.split(" #", 1)[0].strip()
        os.environ.setdefault(key, raw)
