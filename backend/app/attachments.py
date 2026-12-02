"""Files attached to chat messages: stored in the room workspace, prepared for the models."""

import io
import mimetypes
import re
import time
from pathlib import Path

from .knowledge.extract import SUPPORTED as TEXT_EXTRACTABLE
from .knowledge.extract import ExtractionError, extract, join_sections
from .providers.base import Attachment
from .tools.base import safe_path

UPLOAD_DIR = "uploads"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
# Longest image edge sent to models; larger images cost more tokens without helping.
MAX_IMAGE_EDGE = 1568
MAX_IMAGE_BYTES = 4_500_000
MAX_TEXT_CHARS = 40_000


def safe_filename(name: str) -> str:
    stem = Path(name).name
    stem = re.sub(r"[^\w.\- ]+", "_", stem, flags=re.UNICODE).strip(" .") or "file"
    return stem[:120]


def store_upload(workspace: Path, filename: str, data: bytes) -> dict:
    folder = workspace / UPLOAD_DIR
    folder.mkdir(parents=True, exist_ok=True)
    name = safe_filename(filename)
    target = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}"
    i = 1
    while target.exists():
        target = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{i}-{name}"
        i += 1
    target.write_bytes(data)
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return {"path": f"{UPLOAD_DIR}/{target.name}", "name": name, "mime": mime, "size": len(data)}


def _shrink_image(data: bytes, mime: str) -> tuple[bytes, str]:
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except Exception:
        return data, mime
    if max(img.size) <= MAX_IMAGE_EDGE and len(data) <= MAX_IMAGE_BYTES and mime != "image/gif":
        return data, mime
    if getattr(img, "is_animated", False):
        img.seek(0)
    img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))
    out = io.BytesIO()
    if img.mode in ("RGBA", "LA", "P"):
        img.convert("RGBA").save(out, format="PNG", optimize=True)
        return out.getvalue(), "image/png"
    img.convert("RGB").save(out, format="JPEG", quality=85)
    return out.getvalue(), "image/jpeg"


def load_attachment(workspace: Path, meta: dict) -> Attachment:
    path = safe_path(workspace, meta["path"])
    data = path.read_bytes()
    name = meta.get("name") or path.name
    mime = meta.get("mime") or mimetypes.guess_type(name)[0] or "application/octet-stream"
    if mime in IMAGE_TYPES:
        data, mime = _shrink_image(data, mime)
        return Attachment(name=name, mime=mime, kind="image", data=data, path=meta["path"])
    text = None
    if Path(name).suffix.lower() in TEXT_EXTRACTABLE:
        try:
            text, _ = join_sections(extract(path, name))
        except ExtractionError as exc:
            text = f"[Could not extract text: {exc}]"
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS] + f"\n[… truncated; read the rest from {meta['path']}]"
    if mime == "application/pdf":
        return Attachment(name=name, mime=mime, kind="pdf", data=data, text=text, path=meta["path"])
    return Attachment(name=name, mime=mime, kind="text" if text is not None else "other", text=text, path=meta["path"])


def describe(metas: list[dict]) -> str:
    """Note appended to the message so every agent knows where the files are."""
    if not metas:
        return ""
    lines = [f"- {m['path']} ({m.get('mime', '')}, {max(1, m.get('size', 0) // 1024)} kB)" for m in metas]
    return "\n\n[Attached files, saved in the shared workspace:\n" + "\n".join(lines) + "]"
