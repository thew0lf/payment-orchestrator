"""Secrets mounted as files: every file named like an environment variable in a directory under
SECRETS_DIR (default /run/secrets; the Helm chart mounts each Secret at /run/secrets/<secret>/<KEY>)
sets that variable, with one trailing newline removed. A variable already set is kept."""
from __future__ import annotations

import os
import re
from pathlib import Path

NAME = re.compile(r"[A-Z][A-Z0-9_]*")


def load(directory: str | None = None) -> int:
    root = Path(directory or os.environ.get("SECRETS_DIR") or "/run/secrets")
    if not root.is_dir():
        return 0
    n = 0
    for secret in sorted(root.iterdir()):
        if secret.name.startswith(".") or not secret.is_dir():
            continue
        for f in sorted(secret.iterdir()):
            if NAME.fullmatch(f.name) and f.name not in os.environ and f.is_file():
                os.environ[f.name] = f.read_text().removesuffix("\n")
                n += 1
    return n
