"""Index the narrative parts of each report (chairman's review, directors' report, CEO
message) as embedded chunks in pgvector. Only these chunks feed narrative answers; numeric
answers never read them.

Chunks never cross a page, so every retrieved passage cites exactly one page. Text is
rebuilt from word boxes with two-column pages read left column first, so sentences aren't
interleaved across columns.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass

from apc.parse.pdf import ParsedPage, Word, words_to_text

log = logging.getLogger(__name__)

INDEXER_VERSION = "narrative-v1"
HEADING_FRACTION = 0.22  # titles sit in the top part of the page
MARGIN_FRACTION = 0.05  # running headers and page footers live in these bands
GUTTER_MIN_WIDTH = 10.0  # points
MIN_WORDS = 40  # cover pages, photos and dividers aren't worth indexing
MAX_SECTION_PAGES = 15
CHUNK_CHARS = 900
OVERLAP_CHARS = 150

NARRATIVE_TITLES = re.compile(
    r"chairman[\u2019'`]?s?[\u2019'`]?\s+(review|message|report|statement)|"
    r"review\s+report\s+by\s+the\s+chairman|"
    r"directors[\u2019'`]?\s+report|report\s+of\s+the\s+directors|"
    r"(ceo|chief\s+executive|managing\s+director)[\u2019'`]?s?[\u2019'`]?\s+(message|review|statement)|"
    r"message\s+from\s+the\s+(ceo|chief\s+executive|chairman)|"
    r"management\s+(review|discussion)|business\s+review|operating\s+review",
    re.I,
)
# Headings that end a narrative section even without a new narrative title.
STOP_TITLES = re.compile(
    r"auditor[\u2019'`]?s?[\u2019'`]?\s+(review\s+)?report|statement\s+of\s+(financial|profit|compliance|"
    r"comprehensive|changes|cash|value)|financial\s+statements|notes\s+to\s+the|"
    r"notice\s+of\s+(the\s+)?annual|pattern\s+of\s+shareholding|key\s+financial|"
    r"horizontal|vertical\s+analysis|form\s+of\s+proxy|glossary|corporate\s+social|"
    r"(environment|sustainability)[a-z ,&]*report|esg\b",
    re.I,
)
ALL_CAPS_HEADING = re.compile(r"^[A-Z][A-Z\u2019'&,()\- ]{7,}$")


def section_name(title: str) -> str:
    t = title.lower()
    if "chairman" in t:
        return "Chairman's review"
    if "director" in t:
        return "Directors' report"
    if re.search(r"ceo|chief executive|managing director", t):
        return "Chief executive's message"
    return "Management review"


def heading(page: ParsedPage) -> str:
    """Text of the top band of the page, where section titles sit."""
    limit = page.height * HEADING_FRACTION
    return words_to_text([w for w in page.words if w.top <= limit])


def _first_heading_line(page: ParsedPage) -> str | None:
    for line in heading(page).splitlines():
        if ALL_CAPS_HEADING.match(line.strip()):
            return line.strip()
    return None


def body_words(page: ParsedPage) -> list[Word]:
    """Words outside the running header/footer bands."""
    lo, hi = page.height * MARGIN_FRACTION, page.height * (1 - MARGIN_FRACTION)
    return [w for w in page.words if lo <= w.top <= hi]


def _group_lines(words: list[Word], tolerance: float = 3.0) -> list[list[Word]]:
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: (w.top, w.x0)):
        if lines and abs(lines[-1][0].top - w.top) <= tolerance:
            lines[-1].append(w)
        else:
            lines.append([w])
    return lines


def _crosses(line: list[Word], x: float) -> bool:
    half = GUTTER_MIN_WIDTH / 2  # wider than any word space, narrower than a real gutter
    return any(w.x0 < x + half and w.x1 > x - half for w in line)


def find_gutter(words: list[Word], width: float) -> float | None:
    """x of a vertical strip near the middle that most lines leave empty and that splits the
    words into two substantial columns; None for single-column pages. Up to 20% of lines may
    cross it: titles and full-width paragraphs on otherwise two-column pages."""
    if len(words) < MIN_WORDS:
        return None
    lines = _group_lines(words)
    best: tuple[int, int, float] | None = None  # (crossing lines, -balance, x)
    x = width * 0.35
    while x <= width * 0.65:
        crossing = sum(_crosses(ln, x) for ln in lines)
        if crossing <= 0.2 * len(lines):
            split = [w for ln in lines if not _crosses(ln, x) for w in ln]
            left = sum(w.x1 <= x for w in split)
            right = len(split) - left
            if min(left, right) >= 0.25 * len(words):
                cand = (crossing, -min(left, right), x)
                if best is None or cand < best:
                    best = cand
        x += 2.0
    return best[2] if best else None


def page_text(page: ParsedPage) -> str:
    """Reading-order text: full-width lines as they are; each run of two-column lines is read
    left column first, then right."""
    words = body_words(page)
    gutter = find_gutter(words, page.width)
    if gutter is None:
        text = words_to_text(words).replace("\n", " ")
        return re.sub(r"\s+", " ", text).strip()
    parts: list[str] = []
    run: list[list[Word]] = []

    def flush() -> None:
        if run:
            flat = [w for ln in run for w in ln]
            parts.append(words_to_text([w for w in flat if w.x1 <= gutter]))
            parts.append(words_to_text([w for w in flat if w.x0 >= gutter]))
            run.clear()

    for ln in _group_lines(words):
        if _crosses(ln, gutter):
            flush()
            parts.append(" ".join(w.text for w in sorted(ln, key=lambda w: w.x0)))
        else:
            run.append(ln)
    flush()
    text = " ".join(p.replace("\n", " ") for p in parts if p)
    return re.sub(r"\s+", " ", text).strip()


@dataclass(frozen=True)
class NarrativePage:
    page_no: int
    section: str


def find_narrative_pages(pages: list[ParsedPage]) -> list[NarrativePage]:
    """Pages under a narrative title, continuing until another heading or a stop title."""
    out: list[NarrativePage] = []
    current: str | None = None
    run = 0
    for page in pages:
        head = heading(page)
        title = NARRATIVE_TITLES.search(head)
        if title:
            current, run = section_name(title.group(0)), 0
        elif current:
            first = _first_heading_line(page)
            if STOP_TITLES.search(head) or (
                first and not NARRATIVE_TITLES.search(first) and len(page.words) >= MIN_WORDS
            ):
                current = None
        if current is None:
            continue
        run += 1
        if run > MAX_SECTION_PAGES:
            current = None
            continue
        if len(page.words) >= MIN_WORDS:
            out.append(NarrativePage(page.page_no, current))
    return out


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """Split at sentence ends where possible; consecutive chunks overlap a little so a fact
    split across a boundary is still retrievable."""
    if len(text) <= size:
        return [text] if text else []
    sentences = re.split(r"(?<=[.!?])\s+", text)
    chunks: list[str] = []
    cur = ""
    for s in sentences:
        while len(s) > size:  # a run-on "sentence" (tables, lists): hard split
            head, s = s[:size], s[size - overlap :]
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(head)
        if len(cur) + len(s) + 1 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:].split(" ", 1)[-1] if overlap else ""
        cur = f"{cur} {s}".strip()
    if cur:
        chunks.append(cur)
    return chunks


@dataclass(frozen=True)
class Chunk:
    page_no: int
    chunk_index: int
    section: str
    text: str

    @property
    def content_sha(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()


def build_chunks(pages: list[ParsedPage]) -> list[Chunk]:
    by_no = {p.page_no: p for p in pages}
    chunks = []
    for np_ in find_narrative_pages(pages):
        for i, text in enumerate(chunk_text(page_text(by_no[np_.page_no]))):
            chunks.append(Chunk(np_.page_no, i, np_.section, text))
    return chunks


@dataclass
class IndexSummary:
    document_id: str
    pages: int
    chunks: int
    model: str


def index_document(document_id: str, *, conn, store, embedder) -> IndexSummary:
    """Replace this document's chunks for the current embedding model (idempotent)."""
    from apc.parse.service import load_parsed

    chunks = build_chunks(load_parsed(store, document_id))
    vectors = embedder.embed_documents([c.text for c in chunks], document_id=document_id)
    with conn.transaction():
        conn.execute(
            "DELETE FROM ops.narrative_chunk WHERE document_id = %s AND embedding_model = %s",
            (document_id, embedder.model),
        )
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO ops.narrative_chunk (document_id, page_no, chunk_index, section,
                       text, content_sha, embedding, embedding_model)
                   VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s)""",
                [
                    (
                        document_id,
                        c.page_no,
                        c.chunk_index,
                        c.section,
                        c.text,
                        c.content_sha,
                        _vector_literal(v),
                        embedder.model,
                    )
                    for c, v in zip(chunks, vectors, strict=True)
                ],
            )
    pages = len({c.page_no for c in chunks})
    log.info("indexed %s: %d chunks from %d pages", document_id, len(chunks), pages)
    return IndexSummary(document_id, pages, len(chunks), embedder.model)


def _vector_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"
