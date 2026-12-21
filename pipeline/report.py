"""Warnings that show up in the GitHub Actions run summary (::warning::) and as plain lines locally."""
from __future__ import annotations

import os
import sys


def warn(message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning::{message}", flush=True)
    else:
        print(f"warning: {message}", file=sys.stderr, flush=True)
