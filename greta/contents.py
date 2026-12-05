"""What is on the pages of an ESIA report: how many tables, maps, photographs and figures.

A model that can read pictures is shown every page and asked, once, what is there. Nothing of
this takes part in the analysis: the counts describe the form of a report and say nothing of its
quality. It is a choice on the Reporting setup tab, off unless the user turns it on.

What a model said of a file is kept beside the file's text, one file for each model and
instruction, so that a page is asked about once. Pages whose answer cannot be used are not
kept and are asked about again by the next run."""
from __future__ import annotations

import copy
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import llm, pdf_text
from .config import model_for, write_text_atomic

VERSION = 1              # bump when an answer is read differently
PX = 1400                # longest side of the picture of a page
KINDS = ("tables", "maps", "photos", "figures")
MAIN = ("text", "table", "map", "photo", "figure", "other")
MOST = 60                # more of one kind on one page is not a count
BATCH = 8                # pages asked about between two looks at Stop, and between two savings

# The question as it was measured (docs/article/evidence.md), sent as one message with the picture and
# with no instruction beside it: change the words or the way, and measure again.
PROMPT = """You see one scanned page of an environmental impact assessment report. Describe what is on it.
main: the one thing that takes up most of the page, one of "text", "table", "map", "photo", "figure", "other".
 - "figure" is a chart, graph, diagram, flow chart or technical drawing that is not a map.
 - "other" is a blank page, a divider or title page, or something that fits none of the others.
tables, maps, photos, figures: how many of each are on the page (0 if none). A box of running text is not a table. Logos, stamps and signatures are not counted.
Answer with JSON only: {"main": "...", "tables": 0, "maps": 0, "photos": 0, "figures": 0}"""


def tag(settings: dict) -> str:
    """Which model is asked, and with which instruction — answers of different ones are kept apart."""
    payload = json.dumps([VERSION, settings["llm"]["provider"], model_for(settings, "extract"), PROMPT, PX])
    return hashlib.sha256(payload.encode()).hexdigest()[:12]


def _file(sha: str, which: str) -> Path:
    return pdf_text.text_dir() / f"{sha}.contents{VERSION}.{which}.json"


def _load(path: Path) -> tuple[str, dict]:
    """→ (the model that answered, {page number as text: its answer})."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pages = data["pages"]
        return str(data.get("model") or ""), pages if isinstance(pages, dict) else {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "", {}


def parse(data) -> dict | None:
    """A model's answer about one page, or None when it cannot be used."""
    if not isinstance(data, dict):
        return None
    main = str(data.get("main") or "").strip().lower()
    if main not in MAIN:
        return None
    out = {"main": main}
    for kind in KINDS:
        value = data.get(kind)
        try:
            n = int(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if isinstance(value, bool) or not 0 <= n <= MOST:
            return None
        out[kind] = n
    return out


def totals(pages: dict) -> dict:
    """The counts over the pages answered for: of each kind, how many there are and on how many pages."""
    good = [p for p in (parse(v) for v in pages.values()) if p]
    out = {"counted": len(good)}
    for kind in KINDS:
        out[kind] = sum(p[kind] for p in good)
        out[f"{kind}_pages"] = sum(1 for p in good if p[kind])
    return out


def waiting(relpath: str, sha: str, settings: dict) -> tuple[int, list[int]]:
    """→ (pages of the file, the numbers of those the model chosen now has not answered for)."""
    n = len(pdf_text.load_pages(relpath, sha))
    _model, pages = _load(_file(sha, tag(settings)))
    return n, [i for i in range(1, n + 1) if not parse(pages.get(str(i)))]


def kept(sha: str, settings: dict) -> tuple[str, dict]:
    """The answers to show for a file: of the model chosen now, else the newest there are.
    → (the model, its answers); ("", {}) when no page has been counted."""
    model, pages = _load(_file(sha, tag(settings)))
    if pages:
        return model, pages
    try:
        others = sorted(pdf_text.text_dir().glob(f"{sha}.contents{VERSION}.*.json"),
                        key=lambda p: p.stat().st_mtime_ns, reverse=True)
    except OSError:
        others = []
    for path in others:
        model, pages = _load(path)
        if pages:
            return model, pages
    return "", {}


def sees(settings: dict) -> bool:
    """Does the model that reads the documents read the test picture? Raises LLMError when it
    cannot be reached or refuses pictures."""
    asked = copy.deepcopy(settings)
    asked["llm"]["models"]["ocr"] = model_for(settings, "extract")
    return pdf_text.model_sees(asked)[0]


def count(relpath: str, sha: str, settings: dict, cancelled=lambda: False, workers: int = 1, tick=None) -> dict:
    """Ask about every page that has no answer yet. → {"asked": pages answered now, "failed":
    pages whose answer could not be used}. `tick(done, total)` is called as the pages come in.
    A model that cannot be reached raises `llm.LLMError`, after what was answered has been kept."""
    _n, todo = waiting(relpath, sha, settings)
    if not todo:
        return {"asked": 0, "failed": 0}
    path = _file(sha, tag(settings))
    model = model_for(settings, "extract")
    _model, pages = _load(path)
    workers = max(1, workers)
    asked = failed = done = 0
    stopped: list[Exception] = []

    def ask(png: bytes):
        try:
            with llm.breakable(cancelled):
                for _attempt in range(2):
                    answer = parse(llm.look_json("extract", PROMPT, png, settings=settings))
                    if answer:
                        return answer
        except llm.Stopped:
            pass
        except llm.LLMError as e:
            stopped.append(e)
        return None

    if tick:
        tick(0, len(todo))
    for a in range(0, len(todo), BATCH):
        if cancelled() or stopped:
            break
        numbers = todo[a:a + BATCH]
        pictures = pdf_text.page_pictures(relpath, numbers, PX)
        with ThreadPoolExecutor(workers) as ex:
            answers = list(ex.map(lambda png: ask(png) if png else None, pictures))
        for number, answer in zip(numbers, answers):
            if answer:
                pages[str(number)] = answer
                asked += 1
            else:
                failed += 1
        done += len(numbers)
        try:
            pdf_text.text_dir(create=True)
            write_text_atomic(path, json.dumps({"model": model, "pages": pages}))
        except OSError:
            pass
        if tick:
            tick(done, len(todo))
    if stopped:
        raise stopped[0]
    return {"asked": asked, "failed": failed}
