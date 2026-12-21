from __future__ import annotations

import json
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
SCHEMA = json.loads((ROOT / "schema" / "snapshot-v1.schema.json").read_text(encoding="utf-8"))


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def curated() -> dict:
    """The fixture copy: tests never read the live curated.json, which the owner edits."""
    return json.loads((FIXTURES / "curated.json").read_text(encoding="utf-8"))


def fake_jpeg(width: int, height: int) -> bytes:
    """SOI, an APP0 segment, SOF0 with the frame size, EOI: enough for image_size()."""
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


class StubDownload:
    """Stands in for the network: records requested URLs, fails for the ones listed."""

    def __init__(self, failing: tuple[str, ...] = ()):
        self.requested: list[str] = []
        self.failing = failing

    def __call__(self, url: str) -> bytes:
        self.requested.append(url)
        if any(part in url for part in self.failing):
            raise OSError("stubbed download failure")
        return fake_jpeg(1080, 1350)


def without_placeholders(data):
    """The fixture with every placeholder marker swapped for other fake values, to exercise non-fixture builds."""
    if isinstance(data, dict):
        result = {key: without_placeholders(value) for key, value in data.items()}
        if result.get("receptionPhone") == "+380000000000":
            result["receptionPhone"] = "+380000000001"
        if result.get("lat") == 0 and result.get("lng") == 0:
            result.update(lat=1.0, lng=1.0)
        return result
    if isinstance(data, list):
        return [without_placeholders(value) for value in data]
    if isinstance(data, str):
        for marker, swap in ((" (заглушка, вже минув)", ""), (" (заглушка)", ""), ("заглушка", "тест"),
                             (" (placeholder, already over)", ""), (" (placeholder)", ""), ("placeholder", "test"),
                             ("Placeholder", "Test")):
            data = data.replace(marker, swap)
    return data
