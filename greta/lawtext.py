"""Is a sentence taken from a report the law's own wording?

A report that quotes a law has promised nothing by it, and shows nothing by it. A model reading
the report can still take such a quotation for a commitment of the developer's ("A person shall
not … without approval"), and the law then counts as answered by its own words. The instruction
to the model asks for that to be left out; this is the check that does not depend on the model.

It is a word-for-word check against the laws in the working folder, chosen for the run or not. A
law that is not there cannot be recognised, and neither can a law retold in other words.
"""
from __future__ import annotations

from . import pdf_text

VERSION = 1             # part of the signature of a comparison that looked in the report's text
RUN = 6                 # words in a row that are looked for in the laws
MIN_WORDS = 8           # a shorter quotation says too little about where its words come from
SHARE = 0.8             # of a quotation's runs of words that must stand in a law

_laws: dict[tuple, frozenset] = {}      # (path, file, reading of scanned pages) → its runs of words


def _runs(text: str) -> list[tuple]:
    words = pdf_text._norm(text).split()
    return [tuple(words[i:i + RUN]) for i in range(len(words) - RUN + 1)]


def _of_law(relpath: str, sha: str) -> frozenset:
    key = (relpath, sha, pdf_text.ocr_mark(sha))
    if key not in _laws:
        pages = pdf_text.load_pages(relpath, sha)
        if not pages:                   # unreadable just now: ask again next time
            return frozenset()
        _laws[key] = frozenset(_runs(" ".join(pages)))
    return _laws[key]


class LawWords:
    def __init__(self, laws: list[frozenset]):
        self.laws = laws

    def holds(self, quote: str | None) -> bool:
        """Whether nearly all of `quote` stands word for word in a law. A quotation shortened
        with "…" is judged by its pieces."""
        parts = pdf_text._ELLIPSIS.split(quote or "")
        if sum(len(pdf_text._norm(p).split()) for p in parts) < MIN_WORDS:
            return False
        runs = [r for p in parts for r in _runs(p)]
        if not runs:
            return False
        return sum(any(r in law for law in self.laws) for r in runs) >= SHARE * len(runs)


def in_folder(con) -> LawWords:
    """The wording of every law in the working folder."""
    rows = con.execute("SELECT relpath, sha FROM documents WHERE kind='regulation'").fetchall()
    return LawWords([_of_law(r["relpath"], r["sha"]) for r in rows])
