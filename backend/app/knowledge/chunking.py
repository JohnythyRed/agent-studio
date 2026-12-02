"""Structure-aware chunking: keeps paragraphs whole, follows headings, adds overlap."""

import re
from dataclasses import dataclass, field

from .extract import Section

_HEADING = re.compile(r"^(#{1,6})\s+(.+)$")
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


@dataclass
class DraftChunk:
    text: str
    meta: dict = field(default_factory=dict)


def _split_long(block: str, size: int) -> list[str]:
    """Split an oversized paragraph at sentence boundaries, hard-cutting only as a last resort."""
    out, current = [], ""
    for sentence in _SENTENCE.split(block):
        while len(sentence) > size:
            out.append(sentence[:size])
            sentence = sentence[size:]
        if current and len(current) + len(sentence) + 1 > size:
            out.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        out.append(current)
    return out


def _tail(text: str, overlap: int) -> str:
    """The last ~`overlap` characters, starting at a word boundary."""
    if overlap <= 0 or len(text) <= overlap:
        return ""
    tail = text[-overlap:]
    space = tail.find(" ")
    return tail[space + 1 :] if 0 <= space < len(tail) // 2 else tail


class _Builder:
    def __init__(self, size: int, overlap: int) -> None:
        self.size = size
        self.overlap = overlap
        self.chunks: list[DraftChunk] = []
        self.parts: list[str] = []
        self.length = 0
        self.has_new_text = False
        self.only_headings = True  # a heading must stay with the text that follows it
        self.meta: dict = {}

    def add(self, piece: str, meta: dict, heading: bool = False) -> None:
        if self.has_new_text and not self.only_headings and self.length + len(piece) > self.size:
            self.flush(keep_overlap=True)
        if not self.has_new_text:
            self.meta = meta
        self.parts.append(piece)
        self.length += len(piece) + 2
        self.has_new_text = True
        self.only_headings = self.only_headings and heading

    def flush(self, keep_overlap: bool) -> None:
        text = "\n\n".join(self.parts).strip()
        if self.has_new_text and text:
            self.chunks.append(DraftChunk(text, dict(self.meta)))
        prefix = _tail(text, self.overlap) if keep_overlap and self.has_new_text else ""
        self.parts = [prefix] if prefix else []
        self.length = len(prefix)
        self.has_new_text = False
        self.only_headings = True


def chunk_sections(sections: list[Section], size: int = 1500, overlap: int = 200) -> list[DraftChunk]:
    size = max(200, size)
    overlap = max(0, min(overlap, size // 2))
    builder = _Builder(size, overlap)
    headings: list[str] = []

    for section in sections:
        for block in re.split(r"\n\s*\n", section.text):
            block = block.strip()
            if not block:
                continue
            m = _HEADING.match(block.splitlines()[0])
            if m:
                # A new heading starts a fresh chunk once the current one has some substance.
                if builder.length > size * 0.3:
                    builder.flush(keep_overlap=False)
                level = len(m.group(1))
                del headings[level - 1 :]
                headings.append(m.group(2).strip())
            meta: dict = {}
            if section.page:
                meta["page"] = section.page
            if headings:
                meta["heading"] = " › ".join(headings)
            is_heading = bool(m) and len(block.splitlines()) == 1
            for piece in _split_long(block, size) if len(block) > size else [block]:
                builder.add(piece, meta, heading=is_heading)
        # Chunks never span pages, so page citations stay exact.
        if section.page:
            builder.flush(keep_overlap=False)
    builder.flush(keep_overlap=False)
    return builder.chunks
