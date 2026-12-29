"""What a GitHub Actions run shows or passes on: warnings (::warning:: in the run summary, plain lines locally) and step
outputs."""
from __future__ import annotations

import os
import sys


def warn(message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning::{message}", flush=True)
    else:
        print(f"warning: {message}", file=sys.stderr, flush=True)


def set_output(name: str, value: str) -> None:
    """A step output that later jobs can read; nothing happens outside GitHub Actions."""
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8", newline="\n") as file:
            file.write(f"{name}<<END_OF_{name}\n{value}\nEND_OF_{name}\n")
