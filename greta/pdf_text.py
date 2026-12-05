"""PDF → page text (PyMuPDF), caching and chunking.

A page that is only a picture of text — a scanned annex inside an otherwise typed report,
or a whole scanned document — is read by the reader chosen in the settings (`scan_reader`):
the OCR program Tesseract on this computer, or a model that can read pictures
(`ensure_ocr`). Every page has a state that says where its text came from, so that a report
can tell its reader what was read and what was not (`page_states`)."""
from __future__ import annotations

import csv
import difflib
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz  # PyMuPDF

from . import lang, llm
from .config import CACHE_DIR, ROOT, load_settings, model_for, write_text_atomic

SCANNED_CHARS_PER_PAGE = 150  # below this average, the PDF is treated as scanned
THIN = 150                    # a page with fewer characters than this has no text of its own to speak of

# Where the text of a page came from.
TEXT = "text"            # typed: the text is in the PDF
SCAN = "scan"            # the text lies over a picture of the page: somebody's OCR made it when the paper was scanned
OCR = "ocr"              # a picture only; read here with OCR, and the reading is trusted
UNSURE = "unsure"        # a picture only; OCR found words but is not sure of them (handwriting, a poor scan): not used
PICTURE = "picture"      # a picture only, with next to no words on it: a photo, a map, a drawing
NOT_READ = "not_read"    # a picture only, and OCR has not been done (no program installed, or no run yet)
EMPTY = "empty"          # nothing on the page to read

# When an OCR reading is trusted. Measured on the text-less pages of four ESIAs (2026-11-23): typed annexes
# read at a mean word confidence of 90-96, filled-in forms 73-78, handwritten attendance lists 29-53.
OCR_MIN_CONF = 80.0
OCR_MIN_WORDS = 40       # fewer words than this on a whole page: a caption, a legend, a title block
OCR_DPI = 300
# A page on which hardly a word was read is a picture, a map or a blank page — or writing that the
# reader could make nothing of, which must not vanish among the pictures. Writing and forms are a
# little dark on much white; a map or a photo is dark over far more of the page.
INK_PX = 400                  # longest side of the picture the page is measured on
INK_DARK = 200                # shades of grey, of 255: darker than this is not paper
INK_MIN = 0.005               # share of the page: less is a blank page, or next to one
INK_MAX = 0.06                # more is a drawing, a map or a photo. Set on a handful of pages: to be measured
# The language data the OCR program reads with is that of the language of the documents
# (`lang.Language.tesseract`: "eng", "nor"). `OCR_LANGS`: what an app that carries the program
# must carry of data, one for every language in the library (tools/build_*.py).
OCR_LANGS = tuple(x.tesseract for x in lang.ALL.values())
# A model does not say how sure it is, so it reads every page twice, from two different
# pictures of it, and the page is used when the two readings say the same (`both`).
# The second picture is the same page made smaller on a white sheet: everything lies
# elsewhere and is smaller, so a word the model guesses comes out differently. (A smaller
# picture alone is not enough: a model that scales every picture to one size sees the same
# thing twice, and repeated a wrong reading of a handwritten list word for word.)
# Measured on the 51 text-less pages of four ESIAs (2026-11-23) with a general model
# (qwen3.6:35b) and a small page-reading model (LightOnOCR-2, 1B): typed pages, also poorly
# scanned or in two languages, and printed forms agree at 0.95-1.00; handwritten lists at
# 0.92 and below for both models. The limit sits at the top of that gap.
MODEL_PX = 1568          # longest side of both pictures
MODEL_MARGIN = 0.10      # white margin on every side of the second, as a share of the page
MODEL_MIN_AGREE = 0.95
UNREAD = "[?]"           # stands where the two readings have different words
QUOTE_RULES = 2          # bump when locate_quote accepts or rejects differently: stored items are checked again
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)       # Windows: no console window per page
_PDF_LOCK = threading.RLock()       # PyMuPDF is not thread-safe, and the window and a run both open files


@dataclass
class Chunk:
    text: str       # includes [[PAGE n]] markers
    p_from: int
    p_to: int


def _text_dir(create: bool = False) -> Path:
    d = CACHE_DIR / "text"
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


text_dir = _text_dir             # where what is read or said of a file is kept (`contents` uses it)


def page_pictures(relpath: str, numbers: list[int], px: int) -> list[bytes | None]:
    """A colour picture (PNG) of each of these pages, `px` on its longest side; None for a page
    that cannot be drawn."""
    out: list[bytes | None] = []
    try:
        with _PDF_LOCK, fitz.open(ROOT / relpath) as pdf:      # drawing pages is not thread-safe: one at a time
            for n in numbers:
                try:
                    page = pdf[n - 1]
                    zoom = px / max(page.rect.width, page.rect.height, 1)
                    out.append(page.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png"))
                except Exception:
                    out.append(None)
    except Exception:
        pass
    return out + [None] * (len(numbers) - len(out))


def _cache_file(sha: str) -> Path:
    return _text_dir() / f"{sha}.v3.json"       # v3: the pages, and what kind of page each one is


def _ocr_file(sha: str, tag: str = "") -> Path:
    """What was read on the picture-only pages: by the OCR program (no tag), or by a
    model (`tag` says which one and with which instruction — each reader has its own file)."""
    return _text_dir() / (f"{sha}.ocr1.{tag}.json" if tag else f"{sha}.ocr1.json")


def _raw_file(sha: str, tag: str, page: int) -> Path:
    """What the reader answered for one page, as it answered: in a folder beside the readings,
    one file a page, so that the readings themselves stay small."""
    return _ocr_file(sha, tag).with_suffix(".raw") / f"p{page:04d}.json"


def _keep_raw(sha: str, tag: str, page: int, how: dict, answers: list[str] | None) -> None:
    """Keep the reader's own answers. The text GRETA uses is plain; here stays what that loses:
    from the program the place of every word on the picture and how sure it is of it (its TSV),
    from a model the headings and tables as it wrote them. A model answers twice, the second
    time about the page laid on a sheet with a margin. Nothing reads these files yet, so one
    that cannot be written stops nothing."""
    if not answers:
        return
    f = _raw_file(sha, tag, page)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(f, json.dumps({**how, "page": page, "answers": answers}))
    except OSError:
        pass


def _clean(t: str) -> str:
    t = unicodedata.normalize("NFKC", t or "")  # ligatures ﬁ/ﬂ → fi/fl
    t = re.sub(r"-\n(?=[a-zß-öø-ÿ])", "", t)    # de-hyphenate line breaks (also before æ, ø, å, é …)
    return re.sub(r"[ \t]+", " ", t).strip()


def _image_cover(page) -> float:
    """Share of the page that its largest picture covers."""
    area, best = abs(page.rect) or 1.0, 0.0
    try:
        for img in page.get_images(full=True):
            for r in page.get_image_rects(img[0]):
                best = max(best, abs(r & page.rect) / area)
    except Exception:
        pass
    return best


def _layer(relpath: str, sha: str) -> tuple[list[str], list[str]]:
    """The text that is in the PDF itself, and for every page what kind of page it is:
    'text' (typed), 'scan' (text over a picture of the page), 'image' (a picture, no
    text) or 'empty'. ([], []) when the file cannot be read at all."""
    cf = _cache_file(sha)
    try:
        data = json.loads(cf.read_text(encoding="utf-8"))
        pages, kinds = data["pages"], data["kinds"]
        if (isinstance(pages, list) and isinstance(kinds, list) and len(pages) == len(kinds)
                and all(isinstance(p, str) for p in pages)):
            return pages, kinds
    except (OSError, ValueError, KeyError, TypeError):
        pass                                        # no file yet, or a half-written one: read the PDF
    pages, kinds = [], []
    try:
        with _PDF_LOCK, fitz.open(ROOT / relpath) as pdf:
            if pdf.needs_pass:
                return [], []
            for page in pdf:
                t = _clean(page.get_text("text"))
                cover = _image_cover(page)
                pages.append(t)
                if len(t) >= THIN:
                    kinds.append(SCAN if cover >= 0.8 else TEXT)
                else:
                    kinds.append("image" if cover >= 0.1 else EMPTY)
    except Exception:
        return [], []
    try:
        _text_dir(create=True)
        write_text_atomic(cf, json.dumps({"pages": pages, "kinds": kinds}))
    except OSError:
        pass
    return pages, kinds


# ---------------------------------------------------------- text that cannot be seen
# A PDF can hold text that nobody sees who looks at the page: white on white, switched off,
# under a box, cut off, too small to read. GRETA reads it like any other and its quote check finds it,
# so who writes a report could put words in it that its reader never meets (tried 2026-12-02:
# white, switched-off and half-point text were all read, and accepted as quotations). It is not
# taken out: the text layer of a scanned page is rightly switched-off text. It is found, and said.
UNSEEN_VERSION = 1       # bump when what counts as unseen changes: files are looked at again
UNSEEN_PT = 2.0          # type smaller than this cannot be read on the page
UNSEEN_FAINT = 24        # shades of grey, of 255: where nothing differs by this much, nothing is seen
UNSEEN_MIN = 20          # fewer such characters on a page are not worth a warning (a stray mark, a spacer)
UNSEEN_PX = 4000         # the longest side of the picture a very large page is looked at in


def _span_text(span) -> str:
    return "".join(chr(c[0]) for c in span["chars"])


def _stands_out(pix, samples: bytes, box) -> bool | None:
    """Does anything stand out where `box` lies in the picture of the page? None: off the picture."""
    inset = 0.15 * min(box.width, box.height)          # a little in from the edges: the lines above and below
    x0, y0 = max(int(box.x0 + inset), 0), max(int(box.y0 + inset), 0)
    x1, y1 = min(int(box.x1 - inset) + 1, pix.width), min(int(box.y1 - inset) + 1, pix.height)
    if x0 >= x1 or y0 >= y1:
        return None
    low, high = 255, 0
    for y in range(y0, y1):
        row = samples[y * pix.stride + x0: y * pix.stride + x1]
        low, high = min(low, min(row)), max(high, max(row))
        if high - low >= UNSEEN_FAINT:
            return True
    return False


def _unseen_on(page) -> list[str]:
    """The pieces of text on a page that cannot be seen when the page is looked at. Seen is text
    that is large enough to read and where something stands out in the picture of the page. Text
    that is switched off (as in the text layer of a scanned page) is let be where something
    stands there for it to stand for, unless that is other words that can be seen."""
    spans = [s for s in page.get_texttrace() if _span_text(s).strip()]
    if not spans:
        return []
    zoom = min(1.0, UNSEEN_PX / max(page.rect.width, page.rect.height, 1))
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY)
    samples = pix.samples
    to_picture = page.rotation_matrix * fitz.Matrix(zoom, zoom)
    seen, hidden, off = [], [], []              # seen: (place, words) of painted text that can be seen
    for s in spans:
        box = fitz.Rect(s["bbox"])
        there = _stands_out(pix, samples, box * to_picture)
        if there is None:
            continue
        if s["size"] < UNSEEN_PT:
            hidden.append(s)
        elif s["type"] == 3 or s["opacity"] < 0.05:
            off.append((s, box, there))
        elif there:
            seen.append((box, _norm(_span_text(s))))
        else:
            hidden.append(s)
    for s, box, there in off:
        over = " ".join(words for place, words in seen if abs(place & box) >= 0.5 * abs(box))
        if not there or (over and _norm(_span_text(s)) not in over):
            hidden.append(s)
    return [_span_text(s) for s in sorted(hidden, key=lambda s: s["seqno"])]


def unseen(relpath: str, sha: str, cancelled=lambda: False) -> dict[int, str]:
    """{page number: the text on it that cannot be seen}, for the pages that hold enough of it to
    be worth saying. Every page is drawn for it, so it is worked out once for a file and kept
    beside its text. {} also for a file that cannot be read, and when the work was cancelled
    (then nothing is kept)."""
    cf = _text_dir() / f"{sha}.unseen{UNSEEN_VERSION}.json"
    try:
        return {int(n): str(t) for n, t in json.loads(cf.read_text(encoding="utf-8"))["pages"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass                                        # not looked at yet, or a half-written file
    out: dict[int, str] = {}
    try:
        with _PDF_LOCK:
            pdf = fitz.open(ROOT / relpath)
        try:
            if pdf.needs_pass:
                return {}
            for i in range(len(pdf)):
                if cancelled():
                    return {}
                with _PDF_LOCK:                     # page by page: others get their turn in between
                    try:
                        found = _unseen_on(pdf[i])
                    except Exception:               # a page that cannot be drawn
                        continue
                if sum(len("".join(t.split())) for t in found) >= UNSEEN_MIN:
                    out[i + 1] = _clean("\n".join(found))
        finally:
            with _PDF_LOCK:
                pdf.close()
    except Exception:
        return {}
    try:
        _text_dir(create=True)
        write_text_atomic(cf, json.dumps({"pages": out}))
    except OSError:
        pass
    return out


def quotes_unseen(quote: str, page: int | None, hidden: dict[int, str]) -> bool:
    """Does a quotation from `page` rest on text that cannot be seen there (`unseen`)? It does
    when it stands in that text, or holds a whole line of it. A quotation may run on to the next
    page, and one cut short with "…" is looked at piece by piece."""
    if not page or not hidden:
        return False
    lines = [x for n in (page, page + 1) for x in hidden.get(n, "").split("\n") if x]
    if not lines:
        return False
    text, whole = _norm(" ".join(lines)), _norm(quote or "")
    pieces = [p for p in (_norm(x) for x in _ELLIPSIS.split(quote or "")) if len(p) >= 12]
    return (any(p in text for p in pieces) or _fuzzy_on_page(whole, text)
            or any(len(x) >= UNSEEN_MIN and x in whole for x in map(_norm, lines)))


# ------------------------------------------------------------------------ OCR
_ENGINE: dict[str, str] = {}
_SEES: dict[str, bool] = {}          # reader tag → did the model read the test picture (asked once per session)


def scan_reader() -> dict:
    """Who reads the pages that are only a picture — the choice on the Settings page:
    {"kind": "tesseract", "tag": "", "name": ""}, or {"kind": "model", "tag": which model
    and which instruction, "name": the model, "settings": the settings it is reached with}."""
    s = load_settings()
    name = model_for(s, "ocr")
    if s["llm"]["scan_reader"] == "model" and name:           # the tag: which model, which instruction, which pictures
        tag = f"{llm.reader_tag(s)}-{MODEL_PX}-{round(100 * MODEL_MARGIN)}"
        return {"kind": "model", "tag": tag, "name": name, "settings": s}
    # The program reads with the data of one language: what it read as English is not what it
    # reads as Norwegian, so each language other than English keeps its readings in a file of its own.
    data = lang.current().tesseract
    return {"kind": "tesseract", "tag": "" if data == "eng" else data, "name": ""}


def read_by() -> str:
    """The model that reads the scanned pages; '' when the OCR program does."""
    return scan_reader()["name"]


def reader_blind() -> bool:
    """True when the chosen model was shown the test picture in this session and did not read it."""
    return _SEES.get(scan_reader()["tag"] or "-") is False


OCR_EXE = "tesseract.exe" if sys.platform == "win32" else "tesseract"


def _carried() -> Path | None:
    base = getattr(sys, "_MEIPASS", "")
    exe = Path(base) / "ocr" / OCR_EXE
    return exe if base and exe.is_file() else None


def carried() -> bool:
    """Does this copy of GRETA carry the OCR program itself? The built apps do (tools/build_mac.py
    and tools/build_windows.py put it in ocr/, with the data of every language in `OCR_LANGS`
    beside it)."""
    return _carried() is not None


def find_tesseract() -> str | None:
    """Path of the OCR program, or None when it is not installed. An app that carries the program
    uses its own, whatever else is installed, so that it reads the same on every computer."""
    own = _carried()
    if own:
        return str(own)
    exe = shutil.which("tesseract")
    if exe:
        return exe
    # A GUI started from the desktop has a short PATH, and the Windows installer does not touch
    # PATH at all: it installs for everyone in Program Files, or for one user under AppData.
    for cand in ("/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract", "/usr/bin/tesseract",
                 r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                 os.path.join(os.environ.get("LOCALAPPDATA") or "-", "Programs", "Tesseract-OCR", "tesseract.exe")):
        if os.path.isfile(cand):
            return cand
    return None


def _tess_env(exe: str) -> dict | None:
    """What the program is started with. The carried one must be told where its language data
    is: the folder it was built to look in is on the computer it was built on."""
    data = Path(exe).parent / "tessdata"
    return {**os.environ, "TESSDATA_PREFIX": str(data)} if data.is_dir() else None


def _probe(exe: str) -> tuple[str, frozenset[str]]:
    """The program's name with its version, and the languages it has data for; ('', none) when it does not start."""
    if exe not in _ENGINE:
        try:
            run = lambda *a: subprocess.run([exe, *a], capture_output=True, text=True, timeout=30, env=_tess_env(exe),
                                            encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
            v, langs = run("--version"), run("--list-langs")
            name = ((v.stdout or v.stderr).strip().split("\n") or [""])[0].strip()
            _ENGINE[exe] = (name[:1].upper() + name[1:], frozenset((langs.stdout + "\n" + langs.stderr).split()))
        except (OSError, subprocess.SubprocessError):
            _ENGINE[exe] = ("", frozenset())
    return _ENGINE[exe]


def ocr_program() -> str:
    """'Tesseract 5.5.2' when the program is there and starts, whatever languages it reads; else ''."""
    exe = find_tesseract()
    return _probe(exe)[0] if exe else ""


def ocr_engine(language: lang.Language | None = None) -> str:
    """'Tesseract 5.5.2' — or '' when the program is missing or cannot read the language of the
    documents (the one chosen under Settings, or the one named)."""
    exe = find_tesseract()
    if not exe:
        return ""
    name, reads = _probe(exe)
    return name if (language or lang.current()).tesseract in reads else ""


def _tesseract(exe: str, png: Path, data: str | None = None) -> dict | None:
    """Read one picture of a page → {"text", "conf", "words", "raw"}; None when the program failed.
    `conf` is the mean confidence of the words (0-100), the measure of whether to trust it.
    `raw` is what the program wrote, a table with every word, its place and its confidence.
    `data`: the language data to read with; the language of the documents when not named."""
    data = data or lang.current().tesseract
    try:
        r = subprocess.run([exe, str(png), "stdout", "-l", data, "--psm", "3", "tsv"], capture_output=True,
                           text=True, timeout=300, env=_tess_env(exe),
                           encoding="utf-8", errors="replace", creationflags=_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    lines: dict[tuple, list[str]] = {}
    confs: list[float] = []
    for row in csv.DictReader(io.StringIO(r.stdout), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = (row.get("text") or "").strip()
        try:
            conf = float(row.get("conf") or -1)
            key = (int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))
        except (KeyError, ValueError, TypeError):
            continue
        if conf < 0 or not word:
            continue
        lines.setdefault(key, []).append(word)
        if re.search(r"[A-Za-z]{2}", word):
            confs.append(conf)
    text = "\n".join(" ".join(ws) for _k, ws in sorted(lines.items()))
    return {"text": _clean(text), "conf": round(sum(confs) / len(confs), 1) if confs else 0.0, "words": len(confs),
            "raw": [r.stdout]}


# ---- a model as the reader
_WORD = re.compile(r"[^\W_]+")
_TAGS = re.compile(r"</?(?:table|thead|tbody|tr|td|th|br|p|div|span|b|i|u|em|strong|sup|sub|h[1-6])\b[^>]*>", re.I)


def _tidy(text: str) -> str:
    """A model's reading as plain text. Models that are made for reading pages answer in
    Markdown or HTML: headings with #, **bold**, tables with | and tags. None of that is
    on the page, and it would end up inside quotes."""
    out = []
    for line in _TAGS.sub(" ", text or "").splitlines():
        line = line.strip()
        if re.fullmatch(r"[-*_=|:\s]{3,}", line):                 # a rule, or the line under a table's heading
            continue
        line = re.sub(r"^#{1,6}\s+", "", line)                     # a heading
        line = re.sub(r"(\*\*|__|`)", "", line)                    # bold, code
        if line.startswith("|") or line.endswith("|") or " | " in line:
            line = " ".join(c.strip() for c in line.strip("|").split("|") if c.strip())     # a table row
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def test_picture() -> tuple[bytes, str]:
    """A picture of two typed lines holding a number nobody can guess. A model that
    returns the number has seen the picture; one that cannot read pictures has not."""
    code = "".join(secrets.choice("23456789") for _ in range(6))
    with fitz.open() as doc:
        page = doc.new_page(width=620, height=200)
        page.insert_text((40, 75), "GRETA reading test", fontsize=24)
        page.insert_text((40, 130), f"Permit number {code} was issued in Lilongwe.", fontsize=18)
        return page.get_pixmap(dpi=120, colorspace=fitz.csGRAY).tobytes("png"), code


def _on_a_sheet(pix) -> bytes:
    """The picture of a page, laid on a white sheet with a margin all round (PNG)."""
    dx, dy = round(pix.width * MODEL_MARGIN), round(pix.height * MODEL_MARGIN)
    sheet = fitz.Pixmap(pix.colorspace, fitz.IRect(0, 0, pix.width + 2 * dx, pix.height + 2 * dy), False)
    sheet.clear_with(255)
    pix.set_origin(dx, dy)
    sheet.copy(pix, pix.irect)
    return sheet.tobytes("png")


def model_sees(settings: dict) -> tuple[bool, str]:
    """Show the model the test picture → (it read the number, what it wrote). Raises
    LLMError when the model cannot be reached or refuses the picture outright."""
    png, code = test_picture()
    said = llm.read_picture(png, settings=settings, max_tokens=300)
    return code in re.sub(r"\D", "", said), said


def both(first: str, again: str) -> tuple[str, float]:
    """What two readings of a page agree on, and how far they agree (0-1): the share of the
    words, in order, that both have. Two honest readings of a clear page agree almost
    entirely; where a model guesses, it guesses differently from a different picture.
    The text is the first reading with every stretch that the second has differently
    replaced by [?]: a word that came out two ways is a word the model guessed, and a
    guess must not be quoted as the document."""
    toks = list(_WORD.finditer(first or ""))
    wa, wb = [m.group().lower() for m in toks], _WORD.findall((again or "").lower())
    if not wa or not wb:
        return "", 0.0
    sm = difflib.SequenceMatcher(None, wa, wb, autojunk=False)
    out, pos = [], 0
    for op, i1, i2, _j1, _j2 in sm.get_opcodes():
        if op in ("replace", "delete"):
            out += [first[pos:toks[i1].start()], UNREAD]
            pos = toks[i2 - 1].end()
    text = "".join(out) + first[pos:]
    return re.sub(r"\[\?\](?:[^\S\n]*\[\?\])+", UNREAD, text), sm.ratio()


def runaway(text: str) -> bool:
    """Did the model go round in circles? Small page-reading models do on a page they
    cannot make sense of: the same line 285 times, or one word without end."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    words = _WORD.findall((text or "").lower())
    return bool((lines and Counter(lines).most_common(1)[0][1] >= 25)
                or (len(words) >= 300 and len(set(words)) < 0.08 * len(words)))


def _model_reading(settings: dict, pics: tuple[bytes, ...]) -> dict:
    """One page read by a model, once from each picture of it. `conf` is how far the
    readings agree (0-100) — a model does not say how sure it is, so this stands in.
    Both readings are kept, so the rule can change without asking the model again.
    A reading that ran on until it was stopped, or went round in circles, is no reading:
    the page counts as not readable, however alike two such answers may be."""
    got, raw, lost = [], [], False
    for png in pics:
        if lost:                                      # the first was no reading: no second is asked for
            got.append("")
            continue
        info: dict = {}
        answer = llm.read_picture(png, settings=settings, info=info)
        raw.append(info.get("raw", answer))
        got.append(_clean(_tidy(answer)))
        lost = bool(info.get("cut")) or runaway(got[-1])
    first, again = got
    text, ratio = ("", 0.0) if lost else both(first, again)
    return {"text": text, "first": first, "again": again, "conf": round(100 * ratio, 1),
            "words": len([w for w in _WORD.findall(first) if len(w) > 1]), **({"lost": True} if lost else {}),
            "raw": raw}


def _ocr_store(sha: str, tag: str | None = None) -> dict:
    """The readings kept for a file, by the reader in the settings (or the one named)."""
    try:
        pages = json.loads(_ocr_file(sha, scan_reader()["tag"] if tag is None else tag).read_text(encoding="utf-8"))["pages"]
        return pages if isinstance(pages, dict) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def ink_share(page) -> float:
    """The share of a page that is darker than paper, 0-1."""
    zoom = INK_PX / max(page.rect.width, page.rect.height, 1)
    shades = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY).samples
    return round(len(shades.translate(None, bytes(range(INK_DARK, 256)))) / max(len(shades), 1), 4)


ECHO_WORDS = 8                # so many words in a row from the instruction: the model has repeated it


def _runs(text: str) -> set[tuple]:
    words = _WORD.findall((text or "").lower())
    return {tuple(words[i:i + ECHO_WORDS]) for i in range(len(words) - ECHO_WORDS + 1)}


def _echo(entry) -> bool:
    """Did a model answer with its instruction instead of the page? A small page-reading model
    does that on some pages, and does it both times, so the two answers agree."""
    if not isinstance(entry, dict) or "again" not in entry:       # the OCR program is given no instruction
        return False
    asked = _runs(llm.READ_SYSTEM) | _runs(llm.READ_USER + " " + llm.READ_SYSTEM)
    return any(asked & _runs(str(entry.get(k) or "")) for k in ("text", "first", "again"))


def _few_words(entry) -> bool:
    try:
        return int(entry.get("words", 0)) < OCR_MIN_WORDS
    except (AttributeError, TypeError, ValueError):
        return False


def _measure(relpath: str, store: dict) -> bool:
    """Note the ink on every page that gave hardly a word and has not been measured (also on
    readings made before pages were measured). True when something was added."""
    want = [k for k, e in store.items() if str(k).isdigit() and (_few_words(e) or _echo(e)) and "ink" not in e]
    if not want:
        return False
    added = False
    try:
        with _PDF_LOCK, fitz.open(ROOT / relpath) as pdf:
            for k in want:
                if 0 < int(k) <= pdf.page_count:
                    store[k]["ink"] = ink_share(pdf[int(k) - 1])
                    added = True
    except Exception:                                     # the file has gone or cannot be drawn: as before
        pass
    return added


def _unread_writing(entry: dict) -> bool:
    """Of a page that gave hardly a word: does it hold writing that was not read?"""
    again = [w for w in _WORD.findall(str(entry.get("again") or "")) if len(w) > 1]
    if entry.get("lost") or len(again) >= OCR_MIN_WORDS:     # a model that ran on, or read much the second time
        return True
    ink = entry.get("ink")
    if ink is None or not INK_MIN <= float(ink) <= INK_MAX:
        return False
    return "again" not in entry or float(entry.get("conf", 0)) < 100 * MODEL_MIN_AGREE   # a model that read the few words twice alike has read the page


def _judge(entry) -> str:
    if not isinstance(entry, dict):
        return NOT_READ
    try:
        if _echo(entry):                            # nothing of the page was read, however alike the answers
            ink = entry.get("ink")
            return PICTURE if ink is not None and float(ink) < INK_MIN else UNSURE      # blank, or to be looked at
        if int(entry.get("words", 0)) < OCR_MIN_WORDS:
            return UNSURE if _unread_writing(entry) else PICTURE
        need = 100 * MODEL_MIN_AGREE if "again" in entry else OCR_MIN_CONF     # read twice by a model, or once by the program
        return OCR if float(entry.get("conf", 0)) >= need and isinstance(entry.get("text"), str) else UNSURE
    except (TypeError, ValueError):
        return NOT_READ


def ensure_ocr(relpath: str, sha: str, cancelled=lambda: False, workers: int = 1, tick=None) -> dict | None:
    """Read the pages that are only a picture, once per reader; the readings are kept with
    the file's other text. Returns None when there is nothing to do, {"no_program": n} when
    n pages wait for a program that is not installed, {"cannot_see": n, "model": name}
    when the chosen model does not read pictures, else {"pages": [numbers read just now],
    "failed": n}. A page is read whether or not its reading will be trusted — `read`
    decides that, so the rule can change without reading the pictures again.
    `tick(done, total)` is called as the pages come in. A model that cannot be reached
    raises LLMError, after what was read so far has been kept."""
    who = scan_reader()
    _pages, kinds = _layer(relpath, sha)
    store = _ocr_store(sha, who["tag"])
    todo = [i for i, k in enumerate(kinds) if k == "image" and str(i + 1) not in store]
    if _measure(relpath, store):                 # readings from before: kept with what the page looks like
        try:
            head = json.loads(_ocr_file(sha, who["tag"]).read_text(encoding="utf-8"))
            write_text_atomic(_ocr_file(sha, who["tag"]), json.dumps({**head, "pages": store}))
        except (OSError, ValueError, TypeError):
            pass
    if not todo:
        return None
    by_model = who["kind"] == "model"
    if by_model:
        if who["tag"] not in _SEES:
            _SEES[who["tag"]] = model_sees(who["settings"])[0]
        if not _SEES[who["tag"]]:
            return {"cannot_see": len(todo), "model": who["name"]}
        step, pool = max(1, workers), max(1, workers)            # a model call takes seconds: look for Cancel often
        head = {"engine": who["name"], "px": MODEL_PX, "margin": MODEL_MARGIN}
    else:
        exe = find_tesseract() if ocr_engine() else None
        if not exe:                                              # no program, or one without this language's data
            return {"no_program": len(todo), **({"lacks": lang.current().name} if ocr_program() else {})}
        step, pool = 16, 4                                       # the program itself runs as separate processes
        head = {"engine": ocr_engine(), "dpi": OCR_DPI, "lang": lang.current().tesseract}
    done: list[int] = []
    stopped: list[Exception] = []
    if tick:
        tick(0, len(todo))                                       # said at once: the first pages take a while

    def read_one(pic):
        try:
            with llm.breakable(cancelled):
                return _model_reading(who["settings"], pic) if by_model else _tesseract(exe, pic)
        except llm.Stopped:
            return None
        except llm.LLMError as e:
            stopped.append(e)
            return None

    with tempfile.TemporaryDirectory(prefix="greta-ocr-") as tmp:
        for a in range(0, len(todo), step):
            if cancelled() or stopped:
                break
            pics: list[tuple[int, object]] = []
            try:
                with _PDF_LOCK, fitz.open(ROOT / relpath) as pdf:   # drawing pages is not thread-safe: one at a time
                    for i in todo[a:a + step]:
                        page = pdf[i]
                        side = max(page.rect.width, page.rect.height, 1)
                        draw = lambda zoom: page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY)
                        if by_model:
                            pics.append((i, (draw(MODEL_PX / side).tobytes("png"),
                                             _on_a_sheet(draw(MODEL_PX / side / (1 + 2 * MODEL_MARGIN))))))
                        else:
                            png = Path(tmp) / f"{i}.png"
                            draw(min(OCR_DPI / 72, 4200 / side)).save(png)      # the limit: a huge drawing
                            pics.append((i, png))
            except Exception:
                break
            with ThreadPoolExecutor(pool) as ex:
                got = list(ex.map(lambda ip: read_one(ip[1]), pics))
            for (i, pic), entry in zip(pics, got):
                if isinstance(pic, Path):
                    pic.unlink(missing_ok=True)
                if entry is not None:
                    entry = dict(entry)
                    _keep_raw(sha, who["tag"], i + 1, {**head, "format": "answer" if by_model else "tsv"},
                              entry.pop("raw", None))
                    store[str(i + 1)] = entry
                    done.append(i + 1)
            _measure(relpath, store)
            try:
                _text_dir(create=True)
                write_text_atomic(_ocr_file(sha, who["tag"]), json.dumps({**head, "pages": store}))
            except OSError:
                pass
            if tick:
                tick(min(a + step, len(todo)), len(todo))
    if stopped:
        raise stopped[0]
    return {"pages": done, "failed": len(todo) - len(done)}


def reading_stamp(sha: str) -> tuple:
    """Changes when the readings of a file change — also when no page of them can be used."""
    try:
        st = _ocr_file(sha, scan_reader()["tag"]).stat()
        return st.st_mtime_ns, st.st_size
    except OSError:
        return ()


def ocr_mark(sha: str) -> str:
    """Which pages have their text from OCR, and from which reader — part of a document's
    signature: when OCR adds text, what was extracted before is out of date. '' when OCR
    added nothing, so documents without scanned pages keep the signature they had."""
    tag = scan_reader()["tag"]
    got = sorted(int(p) for p, e in _ocr_store(sha, tag).items() if str(p).isdigit() and _judge(e) == OCR)
    return "ocr:" + hashlib.sha256(json.dumps([tag, got] if tag else got).encode()).hexdigest()[:10] if got else ""


def read(relpath: str, sha: str) -> tuple[list[str], list[str]]:
    """Text of every page, and the state of every page (the constants at the top)."""
    pages, kinds = _layer(relpath, sha)
    if "image" not in kinds:
        return pages, kinds
    store = _ocr_store(sha)
    pages, states = list(pages), list(kinds)
    for i, kind in enumerate(kinds):
        if kind == "image":
            states[i] = _judge(store.get(str(i + 1)))
            if states[i] == OCR:
                pages[i] = store[str(i + 1)]["text"]
    return pages, states


def load_pages(relpath: str, sha: str) -> list[str]:
    """Text of every page. An empty list means the file could not be read at all
    (damaged, password-protected, missing) — callers treat that like a scanned PDF:
    the document is skipped with a warning instead of stopping everything."""
    return read(relpath, sha)[0]


def page_states(relpath: str, sha: str) -> list[str]:
    return read(relpath, sha)[1]


def reading(states: list[str], by: str = "") -> dict:
    """How a document was read, in counts and page numbers — what a report tells its
    reader about the pages behind it (the sentences are in `wording`). `by` names the
    model that reads the scanned pages (`read_by()`); '' = the OCR program."""
    nums = lambda state: [i for i, s in enumerate(states, 1) if s == state]
    return {"pages": len(states), "typed": len(nums(TEXT)), "scan": len(nums(SCAN)), "ocr": nums(OCR),
            "unsure": nums(UNSURE), "not_read": nums(NOT_READ), "no_text": len(nums(PICTURE)) + len(nums(EMPTY)),
            "by": by}


def is_scanned(pages: list[str]) -> bool:
    if not pages:
        return True
    return sum(len(p) for p in pages) / len(pages) < SCANNED_CHARS_PER_PAGE


# A line that opens a new section ("PART IV", "Section 12", "4.2 Waste management", "§ 5") is
# recognised by the words and letters of the language of the documents: `re_heading` of the
# language library.
_SENT_END = re.compile(r"[.;:!?][\"”’)\]]?\s*$")


def _wrap(line: str, width: int = 1200) -> list[str]:
    """Some PDFs give a whole page as one line. No line may be longer than a chunk."""
    if len(line) <= width:
        return [line]
    out, cur = [], ""
    for word in line.split(" "):
        while len(word) > width:                         # no spaces at all
            out.append(word[:width])
            word = word[width:]
        if cur and len(cur) + len(word) + 1 > width:
            out.append(cur)
            cur = word
        else:
            cur = f"{cur} {word}" if cur else word
    return out + [cur] if cur else out


def _units(pages: list[str], heading: re.Pattern) -> list[list[tuple[int, str]]]:
    """The document as one stream of (page, line), cut into sections at headings.
    Pages are only a property of each line, never a place to cut."""
    units: list[list[tuple[int, str]]] = []
    # Running headers/footers repeat on most pages and would sit in the middle of
    # any sentence that crosses a page break: leave them out.
    seen: dict[str, int] = {}
    for page in pages:
        for line in {l.strip() for l in page.split("\n")[:3] + page.split("\n")[-2:]}:
            seen[line] = seen.get(line, 0) + 1
    running = {l for l, n in seen.items() if l and len(pages) >= 6 and n >= 0.5 * len(pages)}
    for i, page in enumerate(pages, 1):
        for line in page.split("\n"):
            if not line.strip() or line.strip() in running:
                continue
            if not units or heading.match(line):
                units.append([])
            units[-1] += [(i, part) for part in _wrap(line)]
    return units


def _split_unit(unit: list[tuple[int, str]], max_chars: int) -> list[list[tuple[int, str]]]:
    """A section longer than one chunk: cut where a sentence ends, never inside one
    (unless a single run of lines without any sentence end exceeds the limit, e.g. a table)."""
    parts, cur, size, last_safe = [], [], 0, 0
    for pl in unit:
        n = len(pl[1]) + 1
        if cur and size + n > max_chars:
            cut = last_safe or len(cur)
            parts.append(cur[:cut])
            cur = cur[cut:]
            size, last_safe = sum(len(l) + 1 for _, l in cur), 0
        cur.append(pl)
        size += n
        if _SENT_END.search(pl[1]):
            last_safe = len(cur)
    if cur:
        parts.append(cur)
    return parts


def chunk_pages(pages: list[str], max_chars: int = 6000, min_chars: int = 400,
                language: lang.Language | None = None) -> list[Chunk]:
    """Chunks that follow the document's own structure: whole sections are packed
    together up to `max_chars` and the cut always falls before a heading. Over-long
    sections are cut at sentence ends. A sentence or clause that runs over a page
    break therefore stays in one chunk; [[PAGE n]] markers inside the text keep the
    page of every line. A piece too small to stand alone (a cover, a short last
    section) joins its neighbour rather than being lost; only a document that is
    near-empty as a whole yields nothing."""
    budget = max_chars - 40           # room for page markers
    pieces: list[list[tuple[int, str]]] = []
    for u in _units(pages, (language or lang.current()).re_heading):
        size = sum(len(l) + 1 for _, l in u)
        pieces += [u] if size <= budget else _split_unit(u, budget)
    groups: list[list[tuple[int, str]]] = []            # one list of lines per chunk
    size = 0
    for piece in pieces:
        n = sum(len(l) + 1 for _, l in piece)
        if not groups or size + n > budget:
            groups.append([])
            size = 0
        groups[-1] += piece
        size += n

    weight = lambda g: sum(len(re.sub(r"\W", "", l)) for _, l in g)
    merged: list[list[tuple[int, str]]] = []
    carry: list[tuple[int, str]] = []                   # a small opening piece waits for the next one
    for g in groups:
        g = carry + g
        carry = []
        if weight(g) >= min_chars:
            merged.append(g)
        elif merged:
            merged[-1] += g                              # a short tail joins the chunk before it
        else:
            carry = g

    chunks: list[Chunk] = []
    for g in merged:
        out, page = [], None
        for pg, line in g:
            if pg != page:
                out.append(f"[[PAGE {pg}]]")
                page = pg
            out.append(line)
        chunks.append(Chunk("\n".join(out) + "\n", g[0][0], g[-1][0]))
    return chunks


_PAGE_RE = re.compile(r"\[\[PAGE (\d+)\]\]")


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKC", s).lower()).strip()


def _fuzzy_on_page(q: str, page_text: str, min_ratio: float = 0.9) -> bool:
    """Near-verbatim match: tolerates a repaired typo, a dropped marginal note
    or a skipped sub-clause letter, but not a paraphrase.

    Token blocks locate the best window; a character-level ratio decides.
    """
    qt, pt = q.split(), page_text.split()
    if len(qt) < 8 or len(pt) < 8:
        return False
    blocks = [b for b in difflib.SequenceMatcher(None, qt, pt, autojunk=False).get_matching_blocks() if b.size]
    if not blocks:
        return False
    span = int(len(qt) * 1.4) + 4
    best, best_lo = 0, 0
    for b in blocks:
        got = sum(x.size for x in blocks if b.b <= x.b < b.b + span)
        if got > best:
            best, best_lo = got, b.b
    if best < 0.7 * len(qt):
        return False
    lo = max(0, best_lo - 3)
    window = " ".join(pt[lo: lo + span])
    m = difflib.SequenceMatcher(None, q, window, autojunk=False)
    matched = sum(b.size for b in m.get_matching_blocks())
    return matched / len(q) >= min_ratio


_ELLIPSIS = re.compile(r"\.{3,}|…")
ELIDED_MIN = 30         # what is left of an elided quote must still be this many characters of the source
ELIDED_SPAN = 2500      # …and its pieces must lie this close together: one section, not a tour of the chapter


def _elided(quote: str, pages: list[tuple[int, str]], min_chars: int = ELIDED_MIN,
            max_span: int = ELIDED_SPAN) -> int | None:
    """A quote the model shortened with "…" (it does so with one in twenty). Accepted when
    every piece between the dots stands word for word in the text, in the same order and
    close together: nothing in it was invented, something was left out and marked as left
    out. Returns the page on which the first piece begins.

    `pages` is [(page number, normalised text)] of one chunk."""
    if not _ELLIPSIS.search(quote):
        return None
    parts = [p for p in (_norm(x) for x in _ELLIPSIS.split(quote)) if p]
    if len(parts) < 2 or sum(map(len, parts)) < min_chars or max(map(len, parts)) < 12:
        return None
    text, starts = "", []                          # the chunk as one string; where each page begins in it
    for no, t in pages:
        if t:
            starts.append((len(text), no))
            text += t + " "
    best = None                                    # (span, start) of the tightest stretch holding all pieces
    at = text.find(parts[0])
    while at >= 0:
        pos = at + len(parts[0])
        for p in parts[1:]:
            j = text.find(p, pos)
            if j < 0:
                pos = -1
                break
            pos = j + len(p)
        if pos < 0:
            break                                  # the rest is missing after this start, so after any later one too
        if best is None or pos - at < best[0]:
            best = (pos - at, at)
        at = text.find(parts[0], at + 1)
    if best is None or best[0] > max_span:
        return None
    return [no for off, no in starts if off <= best[1]][-1]


def _plain(word: str) -> str:
    return re.sub(r"\W", "", word.lower())


def page_picture(path: Path, page: int, quote: str = "", zoom: float = 2.0) -> tuple[bytes, int, float | None]:
    """Page `page` (from 1) of a PDF as a picture, the words of `quote` marked on it →
    (PNG, pages in the file, how far down the page the first mark is, 0 to 1, or None when nothing
    was marked). A page that is only a picture has no words to mark. Nothing is saved to the file. Raises when the page cannot be drawn."""
    with _PDF_LOCK, fitz.open(path) as doc:
        total = len(doc)
        pg = doc[page - 1]
        words = [w for w in pg.get_text("words") if _plain(w[4])]
        asked = [p for p in map(_plain, quote.split()) if p]
        marked = []
        if asked and words:
            found = difflib.SequenceMatcher(None, [_plain(w[4]) for w in words], asked, autojunk=False)
            least = min(5, len(asked))              # a shorter run of the same words is chance
            marked = [words[i] for block in found.get_matching_blocks() if block.size >= least
                      for i in range(block.a, block.a + block.size)]
        lines: dict[tuple, fitz.Rect] = {}          # one stroke of the pen per line
        for w in marked:
            lines[w[5], w[6]] = lines.get((w[5], w[6]), fitz.Rect(w[:4])) | fitz.Rect(w[:4])
        for rect in lines.values():
            pg.add_highlight_annot(rect)
        down = min(r.y0 for r in lines.values()) / (pg.rect.height or 1) if lines else None
        return pg.get_pixmap(matrix=fitz.Matrix(zoom, zoom)).tobytes("png"), total, down


def same_words(quote: str, text: str) -> bool:
    """Does `quote` stand in `text`, whitespace and punctuation apart?"""
    q = _norm(quote)
    return len(q) >= 12 and q in _norm(text)


def locate_quote(quote: str, chunk: Chunk) -> int | None:
    """Return the page where `quote` stands in the chunk: word for word (whitespace and punctuation
    apart), or nearly so: with its middle left out (the first and last 50 characters on one page, or
    pieces around “…”, `_elided`), or at least 90 % alike (`_fuzzy_on_page`).

    None if the quote cannot be verified against the chunk — such items are
    rejected as likely hallucinations.
    """
    q = _norm(quote)
    if len(q) < 12:
        return None
    # Walk page blocks so the page is derived from text position, not the LLM.
    pieces = _PAGE_RE.split(chunk.text)   # ['', '3', text, '4', text...]
    for j in range(1, len(pieces) - 1, 2):
        if q in _norm(pieces[j + 1]):
            return int(pieces[j])
    # Quote may straddle a page break: check whole chunk, assign first page.
    whole = _norm(_PAGE_RE.sub(" ", chunk.text))
    if q in whole:
        for n in (60, 30, 15):            # the page on which the quote begins
            for j in range(1, len(pieces) - 1, 2):
                if q[:n] in _norm(pieces[j + 1]):
                    return int(pieces[j])
        return chunk.p_from
    # Models often elide the middle ("…") or trim a word. Accept when both the
    # opening and the closing 50 characters occur on the same page, in order.
    if len(q) >= 110:
        head, tail = q[:50], q[-50:]
        for j in range(1, len(pieces) - 1, 2):
            t = _norm(pieces[j + 1])
            a = t.find(head)
            if a >= 0 and t.find(tail, a) >= 0:
                return int(pieces[j])
    page = _elided(quote, [(int(pieces[j]), _norm(pieces[j + 1])) for j in range(1, len(pieces) - 1, 2)])
    if page is not None:
        return page
    for j in range(1, len(pieces) - 1, 2):
        if _fuzzy_on_page(q, _norm(pieces[j + 1])):
            return int(pieces[j])
    return None
