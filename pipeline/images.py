"""Re-hosting: Instagram media URLs expire, so every image is copied into the Pages site under v1/images/."""
from __future__ import annotations

import hashlib
import shutil
import struct
import subprocess
import tempfile
import urllib.request
import zlib
from pathlib import Path
from typing import Callable, Optional, Tuple

from pipeline.report import warn

TIMEOUT_SECONDS = 60
Download = Callable[[str], bytes]
Hosted = Tuple[str, Optional[int], Optional[int]]
# Instagram serves feed images 1080 px wide (sometimes 1440); thumbnails are smaller. Wider files only cost bandwidth.
MAX_WIDTH = 1080
Runner = Callable[[list], None]


def download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "crossbee-content"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def image_size(data: bytes) -> tuple[int | None, int | None]:
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        offset = 2
        while offset + 9 < len(data):
            if data[offset] != 0xFF:
                break
            marker = data[offset + 1]
            length = struct.unpack(">H", data[offset + 2:offset + 4])[0]
            # SOF0..SOF15 carry the frame size; C4 (DHT), C8 (JPG) and CC (DAC) share the range but do not.
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[offset + 5:offset + 9])
                return width, height
            offset += 2 + length
    return None, None


def is_picture(data: bytes) -> bool:
    return data[:2] == b"\xff\xd8" or extension(data) != "jpg"


def extension(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "jpg"


def _run(command: list) -> None:
    subprocess.run(command, check=True, capture_output=True, timeout=TIMEOUT_SECONDS)


def _resize_command(tool: str, max_width: int, source: Path, target: Path) -> list:
    if Path(tool).name == "sips":
        return [tool, "--resampleWidth", str(max_width), "-s", "format", "jpeg", str(source), "--out", str(target)]
    # mogrify, never `convert`: on Windows that name is a disk tool. It writes <-path>/<source stem>.jpg.
    return [tool, "-resize", f"{max_width}x", "-format", "jpg", "-path", str(target.parent), str(source)]


def resize(data: bytes, max_width: int = MAX_WIDTH, run: Runner = _run, tool: str | None = None) -> bytes:
    """Scales an image down to max_width with macOS `sips` or ImageMagick's `mogrify` (the standard library cannot
    decode JPEG). Without a tool, or when it fails, the original bytes are kept: a too-large image is still a correct
    image (the app decodes it smaller)."""
    width, _ = image_size(data)
    if width is None or width <= max_width:
        return data
    tool = tool or shutil.which("sips") or shutil.which("mogrify")
    if not tool:
        warn(f"image {width} px wide kept as is: neither sips nor mogrify found")
        return data
    with tempfile.TemporaryDirectory() as tmp:
        source, target = Path(tmp) / f"image.{extension(data)}", Path(tmp) / "out" / "image.jpg"
        source.write_bytes(data)
        target.parent.mkdir()
        try:
            run(_resize_command(tool, max_width, source, target))
            return target.read_bytes()
        except (OSError, subprocess.SubprocessError) as error:
            warn(f"image {width} px wide kept as is: {type(error).__name__}")
            return data


def download_resized(url: str) -> bytes:
    return resize(download(url))


HASH_CHARS = 12


def hosted_name(stem: str, data: bytes) -> str:
    """`<stem>-<sha256 prefix>.<ext>`: the app caches images by URL, so a new picture under the same stem (a coach's new
    photo is always `team-<id>`) must get a new URL. 12 hex characters are plenty for a few hundred files."""
    return f"{stem}-{hashlib.sha256(data).hexdigest()[:HASH_CHARS]}.{extension(data)}"


class ImageStore:
    """Writes images to <site>/v1/images/ and returns (relative url, width, height), or None when the copy failed."""

    def __init__(self, version_dir: Path, fetch: Download = download):
        self.images_dir = version_dir / "images"
        self.fetch = fetch

    def host(self, source_url: str, stem: str) -> Hosted | None:
        try:
            data = self.fetch(source_url)
        except Exception as error:  # noqa: BLE001 - one missing image must not fail the whole snapshot
            warn(f"image {stem} not copied: {type(error).__name__}")
            return None
        if not is_picture(data):
            warn(f"image {stem} not copied: the file is no picture")
            return None
        name = hosted_name(stem, data)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        (self.images_dir / name).write_bytes(data)
        width, height = image_size(data)
        return f"images/{name}", width, height


def placeholder_png(seed: str) -> bytes:
    """A flat brand-coloured PNG for fixture builds (a Download stand-in); size and colour depend on the seed."""
    sizes = [(1080, 1350), (1080, 1080), (1080, 566)]
    digest = hashlib.sha256(seed.encode()).digest()
    width, height = sizes[digest[0] % len(sizes)]
    colours = [(0xF5, 0xB7, 0x00), (0x1A, 0x1A, 0x1A), (0xFF, 0xD5, 0x4F)]
    row = b"\x00" + bytes(colours[digest[1] % len(colours)]) * width

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(row * height, 9))
        + chunk(b"IEND", b"")
    )
