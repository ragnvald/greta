"""Orchestrates the analysis, with time estimates, resumability and cancel."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from . import config, contents, extract, gap, instructions, lang, lawtext, llm, pdf_text, search, wording
from .config import DATA_DIR, load_settings, model_for
from .db import note_model
from .pdf_text import is_scanned, load_pages

LOCK_PATH = DATA_DIR / "run.lock"

CHUNKING = "sections-1"    # bump when pdf_text.chunk_pages changes what a chunk is
STEPS = ["requirements", "scope", "commitments", "facts", "summary", "applicability", "gap"]
# Two phases. The law steps depend only on the law: they are done once and reused for
# every ESIA that is ever compared with it. The ESIA steps are done per report.
LAW_STEPS = ("requirements", "scope")
ESIA_STEPS = ("commitments", "facts", "summary", "applicability", "gap")
# The table and the numbering have a step more in each part: the reading of the pages that are
# only a picture of text. It is not one of the steps above: it is not marked as done, its
# readings are kept with the file, and doing an analysis again does not read them again.
SCAN_STEPS = ("law_scans", "esia_scans")
TABLE_LAW = ("law_scans", *LAW_STEPS)
# Last comes a step that takes no part in the analysis, and only when the user has asked for it
# (Reporting setup): the count of tables, maps, photographs and figures. Like the readings of scanned
# pages, its answers are kept with the file.
COUNT_STEP = "contents"
TABLE_ESIA = ("esia_scans", *ESIA_STEPS, COUNT_STEP)
TABLE_STEPS = (*TABLE_LAW, *TABLE_ESIA)
STEP_LABELS = {step: wording.step_label(step) for step in TABLE_STEPS}     # "1. …" to "10. …"
TESSERACT_PAGE_SECONDS = 0.5   # a scanned page for the text recognition program, four at a time (a guess)
ROLE = {"scope": "reason", "requirements": "extract", "commitments": "extract", "facts": "extract",
        "summary": "reason", "applicability": "reason", "gap": "reason"}


def steps_again(force: bool = False, laws_only: bool = False, reread_laws: bool = False) -> set[str]:
    """The steps a run with these choices does from the start, asking the model anew
    instead of reusing its stored answers (see `Pipeline.run`)."""
    again_laws = reread_laws or (force and laws_only)
    again_esias = force and not laws_only
    return set(LAW_STEPS if again_laws else ()) | set(ESIA_STEPS if again_esias else ())


class Cancelled(Exception):
    pass


def _sig(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def fmt_duration(sec: float) -> str:
    sec = int(round(sec))
    if sec < 90:
        return f"{sec} s"
    m = sec // 60
    return f"{m} min" if m < 90 else f"{m // 60} h {m % 60:02d} min"


# ==================================================================== runner
# What a law was read with, per language of the documents, before that was part of its mark: the
# words that open a piece of a law to the model (`req_gate`) and GRETA's standard instruction as the
# model gets it. While they are these, the mark says nothing of them, so that what was read before
# stands. Another filter or another standard wording gives another mark, and the laws are due.
# These values are history: never change them to make a law "read" again.
LAW_READ_WITH = {"en": "7867656eccf0538f", "nb": "b7b6638739821a9b"}


def law_read_with() -> str:
    """'' while a law is read with the filter and the standard instruction it always was read with."""
    language = lang.current()
    how = _sig(language.req_gate, language.instruct(instructions.get("requirements").standard))
    return "" if how == LAW_READ_WITH.get(language.code) else "r" + how


def text_sig(doc, step: str = "requirements", size: int | None = None) -> str:
    """Extraction is valid for this file, this way of cutting it into chunks and this
    rule for accepting a quote — and for this definition of what is extracted (instruction
    and filter). Text that OCR added to the file's own counts too.

    What a law is read with was not part of its mark at first. Each such thing is named only
    when it is not what it was then (`instructions.mark`, `law_read_with`, the size of a piece),
    so a law read before is not read again because the mark says more. A guideline or a standard
    is read with an instruction of its own and without the filter: its mark carries both in full.
    `size`: how long a piece of text is in the run that asks; None: as the settings file has it."""
    sig = f"{doc['sha']}:{CHUNKING}:q{pdf_text.QUOTE_RULES}"
    if step == "commitments":
        sig += ":" + _sig(instructions.current("commitments"), lang.current().commit_gate, extract.COMMIT_MIN_HITS,
                          extract.ANNEX_NOTE)
    elif config.is_guidance(doc):
        sig += ":g" + _sig(instructions.current("guidance"), extract.GUIDE_VERSION)
    else:
        if instructions.mark("requirements"):      # the user worded the instruction anew
            sig += ":" + instructions.mark("requirements")
        if law_read_with():                        # GRETA's own filter or standard wording is another
            sig += ":" + law_read_with()
    if lang.mark():                                # the documents are read as another language than English:
        sig += ":" + lang.mark()                   # other headings, other words that mark a duty, another instruction
    size = size or config.chunk_chars()
    if size != config.DEFAULTS["llm"]["chunk_chars"]:
        sig += f":c{size}"
    mark = pdf_text.ocr_mark(doc["sha"])
    return f"{sig}:{mark}" if mark else sig


def facts_sig(doc) -> str:
    mark = pdf_text.ocr_mark(doc["sha"])           # scanned pages read since: the facts may be on them
    return _sig(doc["sha"], instructions.current("facts"), instructions.current("profile"), extract.profile_words(),
                extract.PROFILE_VERSION, *([mark, extract.PROFILE_ANNEX] if mark else []))


_hints: dict[tuple, tuple | None] = {}       # (file, reading of scanned pages, language) → `extract.reads_as_guidance`


def guidance_hint(doc) -> tuple[int, int] | None:
    """For a document that is read as a law: (words of advice, words of duty) when it reads like a
    guideline or a standard, so that the user can be told. GRETA never changes how a document is
    read by itself. Kept per file: finding out means going through the whole text."""
    if config.is_guidance(doc):
        return None
    key = (doc["sha"], pdf_text.ocr_mark(doc["sha"]), lang.current().code)
    if key not in _hints:
        pages = load_pages(doc["relpath"], doc["sha"])
        if not pages:                       # unreadable just now: ask again next time
            return None
        _hints[key] = extract.reads_as_guidance(pages)
    return _hints[key]


_ITEM_COLS = {"requirements": ("page", "section", "quote", "text", "topic", "addressee", "rtype"),
              "commitments": ("page", "quote", "text", "topic", "ctype")}      # what an extracted item consists of


class Busy(RuntimeError):
    """Another analysis is running in this working folder."""


def _process_runs(pid: int) -> bool:
    """Is there a process with this number? True also when that cannot be told."""
    if os.name == "posix":
        try:
            os.kill(pid, 0)                       # signal 0: only asks whether the process exists
        except ProcessLookupError:
            return False
        except (OSError, OverflowError):
            pass
        return True
    import ctypes                                  # on Windows os.kill would not ask after a process, but end it
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid & 0xFFFFFFFF)       # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() != 87       # ERROR_INVALID_PARAMETER: there is no such process
    try:
        code = wintypes.DWORD()
        return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259     # STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


class RunLock:
    """One analysis at a time per working folder: the GUI and the command line share
    one database, and two runs writing the same tables would garble both.

    The lock is a small file holding the owner's process id; its timestamp is
    refreshed after every model call. A lock whose owner has died, or that shows no sign of
    life for longer than any model call can take, is taken over."""

    def __init__(self, path: Path | None = None, stale_s: float = 1500):
        self.path, self.stale_s, self.held = Path(path or LOCK_PATH), stale_s, False

    def _owner_alive(self) -> bool:
        try:
            age = time.time() - self.path.stat().st_mtime
        except OSError:
            return False
        if age > self.stale_s:
            return False
        try:
            pid = int(self.path.read_text().split()[0])
        except (OSError, ValueError, IndexError):
            return True                       # just created, not written yet
        return pid == os.getpid() or _process_runs(pid)

    def in_use(self) -> bool:
        """Is an analysis running in this working folder, in this program or another?"""
        return self.path.exists() and self._owner_alive()

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._owner_alive():
                    raise Busy("Another analysis is already running in this folder. Wait until it has "
                               "finished, or close the other GRETA window, and try again.")
                try:
                    self.path.unlink()
                except OSError:
                    pass
                continue
            with os.fdopen(fd, "w") as f:
                f.write(f"{os.getpid()} {time.strftime('%Y-%m-%d %H:%M:%S')}")
            self.held = True
            return
        raise Busy("Could not start: the file data/run.lock is in the way. Try again.")

    def touch(self) -> None:
        if self.held:
            try:
                os.utime(self.path)
            except OSError:
                pass

    def release(self) -> None:
        if self.held:
            self.held = False
            try:
                self.path.unlink()
            except OSError:
                pass


class Pipeline:
    """Rule for every step: talk to the model first, keep the answers in memory, then
    write them in ONE short transaction. Nothing holds the database while the model is
    thinking, so the GUI (another connection) can always write, and an interrupted
    step leaves the previous results untouched."""

    def __init__(self, con, settings: dict | None = None,
                 on_progress: Callable[[str, int, int, str], None] | None = None,
                 on_log: Callable[[str], None] | None = None,
                 cancel: threading.Event | None = None):
        self.con = con
        self.s = settings or load_settings()
        self.progress = on_progress or (lambda *a: None)
        self.log = on_log or (lambda m: None)
        self.cancel = cancel or threading.Event()
        self.workers = max(1, int(self.s["llm"].get("parallel_calls", 1)))
        self.fresh_steps: set[str] = set()     # steps of a forced re-run: stored model answers are not reused
        self._lock: RunLock | None = None
        self._of: tuple[int, int] | None = None    # "(3/13)" while laws are prepared one at a time
        self._scans_done: set[int] = set()         # documents whose scanned pages were looked at in this run

    # ---------------------------------------------------------------- helpers
    def _check(self):
        if self.cancel.is_set():
            raise Cancelled()

    def _text_sig(self, doc, step: str = "requirements") -> str:
        """The mark of a document's reading, for pieces of text as long as this run cuts them."""
        return text_sig(doc, step, self.s["llm"].get("chunk_chars"))

    def state_ok(self, doc_id, step, sig) -> bool:
        r = self.con.execute("SELECT sha FROM step_state WHERE doc_id=? AND step=?", (doc_id, step)).fetchone()
        return bool(r and r["sha"] == sig)

    def _set_state(self, doc_id, step, sig):
        self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)", (doc_id, step, sig))
        self.con.commit()

    def _note_model(self, did, step: str, role: str) -> None:
        note_model(self.con, did, step, role, self.s["llm"], model_for(self.s, role))

    def _question(self, role: str, system: str, user: str, reuse: bool):
        """One question, asked from a thread of its own, that Stop breaks off."""
        with llm.breakable(self.cancel.is_set):
            return llm.call_json(role, system, user, settings=self.s, reuse=reuse)

    def _run_calls(self, step: str, jobs: list[tuple], role: str, label: str = "", reuse: bool = True):
        """jobs: [(system, user, payload)] → yields (payload, data) as they finish."""
        total, n = len(jobs), 0
        self.progress(step, 0, total, label)
        if not jobs:
            return
        reuse = reuse and step not in self.fresh_steps
        with ThreadPoolExecutor(self.workers) as ex:
            futs = {ex.submit(self._question, role, sy, us, reuse): p for sy, us, p in jobs}
            try:
                for f in as_completed(futs):
                    self._check()
                    n += 1
                    data = f.result()          # LLMError propagates and aborts the run
                    if self._lock:
                        self._lock.touch()
                    self.progress(step, n, total, label)
                    yield futs[f], data
            finally:
                for g in futs:                  # no-op when all finished
                    g.cancel()

    def _ask(self, step: str, items: list, size: int, system: str, prompt_fn, parse_fn, label: str,
             key=lambda it: it["key"], wanted=lambda it: True) -> tuple[dict, list]:
        """Ask about `items` in batches → ({key: answer}, items still unanswered).

        Whatever the model leaves out of an answer is asked for once more, in smaller
        batches and without reusing a stored answer. Otherwise an incomplete answer
        would come back from the store unchanged on every re-run, and "run again"
        could never repair it.

        `wanted`: the items whose answers will be used. The batches are made of all the
        items, so that a question that was asked before is asked in the same words (and its
        stored answer serves); a batch without a wanted item is not asked at all."""
        answers, pending = {}, list(items)
        for attempt in range(2):
            if not pending:
                break
            n = size if attempt == 0 else max(1, size // 2)
            batches = [pending[j:j + n] for j in range(0, len(pending), n)]
            jobs = [(system, prompt_fn(b), b) for b in batches if any(map(wanted, b))]
            for batch, data in self._run_calls(step, jobs, ROLE[step], label, reuse=attempt == 0):
                res = parse_fn(data) if data is not None else {}
                for it in batch:
                    if key(it) in res:
                        answers[key(it)] = res[key(it)]
            pending = [it for it in pending if key(it) not in answers and wanted(it)]
        return {key(it): answers[key(it)] for it in items if wanted(it) and key(it) in answers}, pending

    def _doc(self, did):
        return self.con.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()

    def _usable(self, doc) -> bool:
        pages = load_pages(doc["relpath"], doc["sha"])
        scanned = is_scanned(pages)          # also true when the file could not be read at all
        if doc["pages"] != len(pages) or bool(doc["scanned"]) != scanned:
            self.con.execute("UPDATE documents SET pages=?, chars=?, scanned=? WHERE id=?",
                             (len(pages), sum(map(len, pages)), int(scanned), doc["id"]))
            self.con.commit()
        return not scanned

    def _usable_docs(self, ids, announce=False) -> list:
        out = []
        for did in ids:
            doc = self._doc(did)
            if doc is None:                  # removed from the folder since it was ticked
                continue
            if self._usable(doc):
                out.append(doc)
            elif announce:
                text = wording.NO_TEXT if scans_readable() else wording.NO_TEXT_NO_OCR
                self.log("SKIP " + text.format(title=doc["title"]))
        return out

    def read_scans(self, ids, step: str = "law_scans") -> None:
        """First in each part of a run: read the pages that are only a picture of text (scanned
        annexes, or a whole scanned document) with the reader chosen in the settings — the
        OCR program, or a model that can read pictures. The text joins the document's own,
        so every step sees it, and the document's signature changes, so what was extracted
        without it is done again. No database transaction is involved. The program needs
        a second or two per page; a model reads each page twice, some seconds each time.

        Progress is told as `step`, in model calls when a model reads and in pages otherwise."""
        by = pdf_text.read_by()
        per_page = 2 if by else 1
        for did in ids:
            doc = self._doc(did)
            if doc is None or did in self._scans_done:
                continue
            self._check()
            self._scans_done.add(did)
            if self._lock:
                self._lock.touch()                   # every page of the file is looked at, once
            hidden = pdf_text.unseen(doc["relpath"], doc["sha"], self.cancel.is_set)
            self._check()
            if hidden:
                self.log("  WARNING: " + wording.unseen_warning(doc["title"], sorted(hidden)))

            def tick(done, total, title=doc["title"]):
                if self._lock:
                    self._lock.touch()               # a long scanned document must not look like a dead run
                self.progress(step, done * per_page, total * per_page, title[:60])
            res = pdf_text.ensure_ocr(doc["relpath"], doc["sha"], self.cancel.is_set, self.workers, tick)
            self._check()                            # pages broken off by Stop are not pages that could not be read
            if not res:
                continue
            if self._lock:
                self._lock.touch()
            if "no_program" in res:
                self.log(wording.ocr_missing(doc["title"], res["no_program"], res.get("lacks", "")))
                continue
            if "cannot_see" in res:
                self.log(wording.model_blind(doc["title"], res["cannot_see"], res["model"]))
                continue
            r = pdf_text.reading(pdf_text.page_states(doc["relpath"], doc["sha"]), by)
            self.log(wording.ocr_log(doc["title"], r, len(res["pages"])))
            if wording.poor(r):
                self.log("WARNING: " + wording.poor_reading(doc["title"], r))
            if res.get("failed"):
                self.log(f"  {res['failed']} scanned pages could not be processed — run again to retry")

    def step_contents(self, eia_ids) -> None:
        """Count what is on every page of each ESIA report, where that has been asked for. A model
        that does not see pictures, or stops answering, costs the counts and nothing else: the
        analysis is done, and the run goes on to its end, where the reports are written."""
        if not self.s.get("report", {}).get("count_contents"):
            return
        model, can = model_for(self.s, "extract"), None
        for doc in self._usable_docs(eia_ids):
            self._check()
            _n, todo = contents.waiting(doc["relpath"], doc["sha"], self.s)
            if not todo:
                continue
            if can is None:
                try:
                    can = contents.sees(self.s)
                except llm.LLMError as e:
                    self.log("WARNING: " + wording.count_failed(model, str(e)))
                    return
            if not can:
                self.log("WARNING: " + wording.count_blind(model))
                return

            def tick(done, total, title=doc["title"]):
                if self._lock:
                    self._lock.touch()
                self.progress(COUNT_STEP, done, total, title[:60])
            try:
                res = contents.count(doc["relpath"], doc["sha"], self.s, self.cancel.is_set, self.workers, tick)
            except llm.LLMError as e:
                self.log("WARNING: " + wording.count_stopped(doc["title"], model, str(e)))
                return
            self._check()
            _model, pages = contents.kept(doc["sha"], self.s)
            self.log(wording.count_log(doc["title"], contents.totals(pages), res["failed"]))

    def _label(self, doc, i, n) -> str:
        i, n = self._of or (i, n)
        return f"{doc['title'][:60]} ({i}/{n})"

    # ------------------------------------------------------------ steps 2 and 5: reading a law, reading an ESIA
    def _replaced(self, table: str, did: int) -> None:
        """The items of a document are about to be replaced, so everything built on the
        old ones is void. Called inside the transaction that replaces them.

        A law: its clauses' applicability and gap rows go, for every ESIA, and those
        ESIAs lose their "analysis complete" marks — their reports say so until they
        are analysed again. An ESIA: its findings go (their evidence is being replaced)."""
        if table == "requirements":
            old = "SELECT id FROM requirements WHERE doc_id=?"
            eias = [r[0] for r in self.con.execute(
                f"SELECT DISTINCT eia_id FROM applicability WHERE req_id IN ({old})", (did,))]
            for t in ("applicability", "gaps"):
                self.con.execute(f"DELETE FROM {t} WHERE req_id IN ({old})", (did,))
            for e in eias:
                self.con.execute("DELETE FROM step_state WHERE doc_id=? AND step IN ('applicability', 'gap')", (e,))
            self.con.execute("DELETE FROM step_state WHERE doc_id=? AND step IN ('scope', 'method')", (did,))
        else:
            self.con.execute("DELETE FROM gaps WHERE eia_id=?", (did,))
            self.con.execute("DELETE FROM step_state WHERE doc_id=? AND step='gap'", (did,))

    def _language_check(self, doc, pieces: int) -> None:
        """A document in another language than the one chosen under Settings is read with the
        wrong word lists: little or nothing of it is shown to the model, and the result looks
        like a document with nothing in it. Say so, where the user reads what the run did."""
        chosen = lang.current()
        looks = lang.guess(" ".join(load_pages(doc["relpath"], doc["sha"])[:12]))
        if looks and looks != chosen.code:
            self.log("  WARNING: " + wording.language_mismatch(doc["title"], lang.get(looks).name, chosen.name))
        elif not pieces:
            self.log("  WARNING: " + wording.nothing_to_ask(doc["title"], chosen.name))

    def _extract_items(self, step, docs, plan_fn, how, insert):
        """`how(doc)` → (the function that reads an answer, the name of the list in the answer)."""
        for i, doc in enumerate(docs, 1):
            self._check()
            did = doc["id"]
            if self.state_ok(did, step, self._text_sig(doc, step)):
                continue
            plan = plan_fn(self.s, doc)
            parse_fn, key = how(doc)
            guide = step == "requirements" and config.is_guidance(doc)
            self.log(f"{step.capitalize()} ← {doc['title']} ({len(plan)} pieces of text"
                     + (", read as a guideline or standard" if guide else "") + ")")
            self._language_check(doc, len(plan))
            hint = guidance_hint(doc) if step == "requirements" else None
            if hint:
                self.log("  NOTE: " + wording.reads_as_guidance(doc["title"], *hint))
            found, failed, rejected = {}, 0, 0
            jobs = [(sy, us, (n, c)) for n, (c, sy, us) in enumerate(plan)]
            for (n, chunk), data in self._run_calls(step, jobs, "extract", self._label(doc, i, len(docs))):
                if data is None:
                    failed += 1
                    continue
                found[n] = parse_fn(data, chunk)
                rejected += len(llm.rows(data, key)) - len(found[n])
            rows, seen = [], set()
            for n in sorted(found):            # document order, whatever order the answers arrived in
                for r in found[n]:
                    k = (r["page"], r["quote"][:80])
                    if k not in seen:
                        seen.add(k)
                        rows.append(r)
            mine = " AND COALESCE(source, 'text')='text'" if step == "commitments" else ""   # not the facts step's rows
            # If reading again gave exactly what is stored, nothing is replaced, and nothing that was
            # built on it is void: a new rule that changes nothing for a document costs it nothing.
            cols = _ITEM_COLS[step]
            have = [tuple(r) for r in self.con.execute(
                f"SELECT {', '.join(cols)} FROM {step} WHERE doc_id=?{mine} ORDER BY id", (did,))]
            same = not failed and have == [tuple(r[c] for c in cols) for r in rows]
            if not same:
                self._replaced(step, did)      # one short transaction from here to the commit
                self.con.execute(f"DELETE FROM {step} WHERE doc_id=?{mine}", (did,))
                for r in rows:
                    insert(did, r)
            if not failed:
                self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)",
                                 (did, step, self._text_sig(doc, step)))
            self._note_model(did, step, "extract")
            self.con.commit()
            msg = f"  {len(rows)} {step}" + (" — the same as before, so earlier results stand" if same and have else "")
            if rejected:
                msg += f"; {rejected} dropped (quote not found verbatim in the text)"
            if failed:
                msg += f"; {failed} pieces gave unusable output — run again to retry them"
            self.log(msg)

    def step_requirements(self, reg_ids):
        ins = lambda did, r: self.con.execute(
            "INSERT INTO requirements(doc_id,page,section,quote,text,topic,addressee,rtype) VALUES(?,?,?,?,?,?,?,?)",
            (did, r["page"], r["section"], r["quote"], r["text"], r["topic"], r["addressee"], r["rtype"]))
        def how(doc):                       # a guideline's answer has a list of another name
            key = extract.requirements_key(doc)
            return (lambda data, chunk: extract.parse_requirements(data, chunk, key)), key
        self._extract_items("requirements", self._usable_docs(reg_ids, True), extract.plan_requirements, how, ins)

    def step_commitments(self, eia_ids):
        ins = lambda did, r: self.con.execute(
            "INSERT INTO commitments(doc_id,page,quote,text,topic,ctype) VALUES(?,?,?,?,?,?)",
            (did, r["page"], r["quote"], r["text"], r["topic"], r["ctype"]))
        self._extract_items("commitments", self._usable_docs(eia_ids, True), extract.plan_commitments,
                            lambda doc: (extract.parse_commitments, "commitments"), ins)

    # ---------------------------------------------------------------- step 3: what an ESIA must answer
    def scope_inputs(self, doc):
        rows = self.con.execute(
            """SELECT r.*, d.title AS law FROM requirements r JOIN documents d ON d.id=r.doc_id
               WHERE r.doc_id=? AND r.addressee!='authority' ORDER BY r.id""", (doc["id"],)).fetchall()
        reqs = [dict(r, key=f"r{r['id']}") for r in rows]
        return reqs, _sig(doc["sha"], [r["id"] for r in reqs], instructions.current("scope"), instructions.current("general"))

    def step_scope(self, reg_ids):
        """Once per law: is this a duty an ESIA is expected to answer, a general
        cooperation duty, or an operational/administrative one? Only the first are compared.
        Then: how each of them is compared with a report (`_sort_methods`)."""
        docs = self._usable_docs(reg_ids)
        for i, doc in enumerate(docs, 1):
            self._check()
            reqs, sig = self.scope_inputs(doc)
            label = self._label(doc, i, len(docs))
            if self.state_ok(doc["id"], "scope", sig):
                self._sort_methods(doc, label)
                continue
            first, missed = self._ask("scope", reqs, extract.SCOPE_BATCH, instructions.current("scope"),
                                      extract.scope_prompt, extract.parse_scope, label)
            scope = {r["key"]: (first[r["key"]][0] if r["key"] in first else r["scope"]) for r in reqs}
            # second, narrow question for the "esia" ones only: generic cooperation duty or not
            esia = [r for r in reqs if scope[r["key"]] == "esia"]
            generic, missed2 = self._ask("scope", esia, extract.SCOPE_BATCH, instructions.current("general"),
                                         extract.scope_prompt, extract.parse_general, label)
            # What the model left out twice is asked once more, one requirement to a question. What
            # is still left is compared with the report, to be safe: a law must become ready in one
            # run, and a model asked at temperature 0 would only answer the same way again (some
            # newer Claude models are asked without it, `llm._post_anthropic`).
            if missed:
                more, missed = self._ask("scope", missed, 1, instructions.current("scope"),
                                         extract.scope_prompt, extract.parse_scope, label)
                first.update(more)
            if missed2:
                more, missed2 = self._ask("scope", missed2, 1, instructions.current("general"),
                                          extract.scope_prompt, extract.parse_general, label)
                generic.update(more)
            unsorted = {r["key"] for r in missed}
            failed = len(missed) + len(missed2)
            # the second part rests on this one: sorting again sorts that again too
            self.con.execute("DELETE FROM step_state WHERE doc_id=? AND step='method'", (doc["id"],))
            for r in reqs:                     # one short transaction
                k = r["key"]
                if k in first:
                    self.con.execute("UPDATE requirements SET scope=?, scope_reason=? WHERE id=?",
                                     ("general" if generic.get(k) else first[k][0], first[k][1], r["id"]))
                elif generic.get(k):
                    self.con.execute("UPDATE requirements SET scope='general' WHERE id=?", (r["id"],))
                elif k in unsorted:              # not sorted: compared with the report, to be safe
                    self.con.execute("UPDATE requirements SET scope='esia', scope_reason=? WHERE id=?",
                                     (wording.UNSORTED_REASON, r["id"]))
            self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)",
                             (doc["id"], "scope", sig))
            self._note_model(doc["id"], "scope", ROLE["scope"])
            self.con.commit()
            n = {k: self.con.execute("SELECT COUNT(*) FROM requirements WHERE doc_id=? AND addressee!='authority' AND scope=?",
                                     (doc["id"], k)).fetchone()[0] for k in ("esia", "general")}
            self.log(f"Scope ← {doc['title']}: {n['esia']} of {len(reqs)} are ESIA matters, {n['general']} general or conditional duties"
                     + (f"; {wording.not_sorted(failed)}" if failed else ""))
            self._sort_methods(doc, label)

    def method_inputs(self, doc):
        """The requirements whose way of comparison is decided, and the mark of that work."""
        rows = self.con.execute(
            """SELECT r.*, d.title AS law FROM requirements r JOIN documents d ON d.id=r.doc_id
               WHERE r.doc_id=? AND r.addressee!='authority' AND r.scope IN ('esia', 'general') ORDER BY r.id""",
            (doc["id"],)).fetchall()
        reqs = [dict(r, key=f"r{r['id']}") for r in rows]
        chosen = [(r["id"], r["method"]) for r in reqs if r["method_own"]]
        return reqs, _sig(doc["sha"], [r["id"] for r in reqs], chosen, instructions.current("method"),
                          instructions.current("terms"), search.SEARCH_VERSION)

    def _sort_methods(self, doc, label: str) -> None:
        """How each requirement of a law is compared with a report — with what the proponent
        promises, or looked up in the report's own text — and, for the latter, the words to
        search for. Both depend on the law only, so they are found once."""
        reqs, sig = self.method_inputs(doc)
        if self.state_ok(doc["id"], "method", sig):
            return
        answers, missed = self._ask("scope", [r for r in reqs if not r["method_own"]], search.METHOD_BATCH,
                                    instructions.current("method"), search.method_prompt, search.parse_method, label)
        if missed:                              # once more, one to a question; what is left is compared with commitments
            more, missed = self._ask("scope", missed, 1, instructions.current("method"), search.method_prompt,
                                     search.parse_method, label)
            answers.update(more)
        method = {r["key"]: (r["method"] if r["method_own"] else answers.get(r["key"])) for r in reqs}
        look = [r for r in reqs if method[r["key"]] == search.REPORT]
        terms, missed2 = self._search_words([r for r in look if not r["terms_own"]], label)
        failed = len(missed)
        for r in reqs:                          # one short transaction
            m = method[r["key"]]
            if m is None:
                continue
            words = json.dumps(terms.get(r["key"], []), ensure_ascii=False) if m == search.REPORT else None
            # words of the user's own stay as they are (read now, not as they were when the model was asked)
            self.con.execute("UPDATE requirements SET method=?, terms=CASE WHEN terms_own THEN terms ELSE ? END WHERE id=?",
                             (m, words, r["id"]))
            if m == search.REPORT and r["scope"] == "general":
                # what the report must contain is never a general duty that no report answers
                self.con.execute("UPDATE requirements SET scope='esia' WHERE id=?", (r["id"],))
        self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)",
                         (doc["id"], "method", sig))
        self._note_model(doc["id"], "method", ROLE["scope"])
        self.con.commit()
        self.log(f"Method ← {doc['title']}: {len(look)} of {len(reqs)} ask what a report must contain and are looked "
                 f"up in its text" + (f"; {wording.method_not_sorted(failed)}" if failed else "")
                 + (f"; no search words for {len(missed2)}, which are searched by their own words" if missed2 else ""))

    def _search_words(self, reqs: list[dict], label: str) -> tuple[dict, list]:
        """One question per requirement → ({key: words}, requirements without them)."""
        words, pending = {}, list(reqs)
        system = instructions.current("terms")
        for attempt in range(2):
            if not pending:
                break
            jobs = [(system, search.terms_prompt(r), r) for r in pending]
            for r, data in self._run_calls("scope", jobs, ROLE["scope"], label, reuse=attempt == 0):
                got = search.parse_terms(data)
                if got:
                    words[r["key"]] = got
            pending = [r for r in pending if r["key"] not in words]
        return words, pending

    # ------------------------------------------------------------ steps 6 and 7: facts and summary
    def step_facts(self, eia_ids):
        docs = self._usable_docs(eia_ids)
        for i, doc in enumerate(docs, 1):
            self._check()
            did = doc["id"]
            if self.state_ok(did, "facts", facts_sig(doc)):
                continue
            self.log(f"Facts ← {doc['title']}")
            pages = load_pages(doc["relpath"], doc["sha"])
            # two questions: who/what/where (opening pages), and what the project physically does
            # and uses (passages from the whole report) — the second feeds the applicability filter
            annex = extract.annex_pages(doc["relpath"], doc["sha"])
            jobs = [(instructions.current("facts"), extract.facts_prompt(pages), "facts"),
                    (instructions.current("profile"), extract.profile_prompt(pages, annex=annex), "profile")]
            res = dict(self._run_calls("facts", jobs, "extract", self._label(doc, i, len(docs))))
            facts = extract.parse_facts(res.get("facts"))
            profile = extract.parse_profile(res.get("profile"), pages)
            coords = extract.find_coordinates(pages)
            self.con.execute("DELETE FROM facts WHERE doc_id=?", (did,))
            for k, v in facts.items():
                self.con.execute("INSERT OR REPLACE INTO facts(doc_id,key,value) VALUES(?,?,?)", (did, k, v))
            for k, v in profile.items():
                self.con.execute("INSERT OR REPLACE INTO facts(doc_id,key,value,page) VALUES(?,?,?,?)",
                                 (did, f"profile.{k}", v["text"], v["page"]))
            # A characteristic with a quote that really stands in the report is also evidence
            # ("connected to the public sewer" answers a duty to connect to one): it joins the
            # report's statements as one that is already in place. The findings built on the
            # previous set are void.
            self._replaced("commitments", did)
            self.con.execute("DELETE FROM commitments WHERE doc_id=? AND source='profile'", (did,))
            for k, v in profile.items():
                if v["page"]:
                    self.con.execute("INSERT INTO commitments(doc_id,page,quote,text,topic,ctype,source) VALUES(?,?,?,?,?,?,?)",
                                     (did, v["page"], v["quote"], v["text"], extract.PROFILE_TOPIC[k], "in_place", "profile"))
            for c in coords:
                self.con.execute("INSERT OR REPLACE INTO facts(doc_id,key,value,page) VALUES(?,?,?,?)",
                                 (did, "coordinates", c["value"], c["page"]))
            done = bool(facts) and res.get("profile") is not None
            if done:
                self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)",
                                 (did, "facts", facts_sig(doc)))
            self._note_model(did, "facts", ROLE["facts"])
            self.con.commit()
            if not done:
                self.log("  facts incomplete (model output unusable) — run again to retry")

    def facts_of(self, did) -> tuple[dict, list[dict]]:
        rows = self.con.execute("SELECT key, value, page FROM facts WHERE doc_id=?", (did,)).fetchall()
        facts = {r["key"]: r["value"] for r in rows if r["key"] != "coordinates"}
        coords = [{"value": r["value"], "page": r["page"]} for r in rows if r["key"] == "coordinates"]
        return facts, coords

    def summary_sig(self, doc) -> str:
        facts, coords = self.facts_of(doc["id"])
        basic = {k: v for k, v in facts.items() if not k.startswith("profile.")}
        own = instructions.mark("summary")           # as for the laws: only a wording of the user's own counts,
        return _sig(doc["sha"], basic, coords, *([own] if own else []), *([lang.mark()] if lang.mark() else []))   # or another language

    def step_summary(self, eia_ids):
        docs = self._usable_docs(eia_ids)
        for i, doc in enumerate(docs, 1):
            self._check()
            did = doc["id"]
            sig = self.summary_sig(doc)
            if self.state_ok(did, "summary", sig):
                continue
            self.log(f"Summary ← {doc['title']}")
            facts, coords = self.facts_of(did)
            facts = {k: v for k, v in facts.items() if not k.startswith("profile.")}
            us = extract.summary_prompt(facts, coords, load_pages(doc["relpath"], doc["sha"]))
            res = list(self._run_calls("summary", [(instructions.current("summary"), us, None)], "reason", self._label(doc, i, len(docs))))
            data = res[0][1] if res else None
            text = str(data.get("summary") or "").strip() if isinstance(data, dict) else ""
            if text:
                self.con.execute("INSERT OR REPLACE INTO summaries(doc_id,text) VALUES(?,?)", (did, text))
                self._note_model(did, "summary", ROLE["summary"])
                self._set_state(did, "summary", sig)
            else:
                self.log("  no summary produced — run again to retry")

    # ---------------------------------------------------------------- step 8: which requirements apply
    def universe(self, reg_ids) -> list[dict]:
        """Requirements screened for applicability: selected laws, duties that are not an
        authority's, not operational/administrative ones (unclassified = kept).
        "general" compliance duties are screened too, but never compared."""
        if not reg_ids:
            return []
        q = ",".join("?" * len(reg_ids))
        rows = self.con.execute(
            f"""SELECT r.*, d.title AS law, d.standing FROM requirements r JOIN documents d ON d.id=r.doc_id
                WHERE r.doc_id IN ({q}) AND r.addressee!='authority'
                  AND COALESCE(r.scope, 'esia')!='outside' ORDER BY r.id""", reg_ids).fetchall()
        return [dict(r, key=f"r{r['id']}") for r in rows]

    @staticmethod
    def _apart(items: list, of=lambda it: it) -> list[list]:
        """The requirements of the laws, and those of the guidelines and standards, each by
        themselves. The model is asked about the two apart, so that every question about a law is
        word for word the one a run without the guidelines asks: adding a guideline to a run then
        changes nothing in what is found for the laws. `of(item)` is the requirement of an item."""
        return [part for part in ([it for it in items if not config.is_guidance(of(it))],
                                  [it for it in items if config.is_guidance(of(it))]) if part]

    def brief_of(self, did) -> str:
        facts, _ = self.facts_of(did)
        summ = self.con.execute("SELECT text FROM summaries WHERE doc_id=?", (did,)).fetchone()
        return gap.project_brief(facts, summ["text"] if summ else "")

    def applic_sig(self, did, reqs) -> str:
        look = [r["id"] for r in reqs if r["method"] == search.REPORT]
        doc = self._doc(did)      # what is set aside is looked at again in the report's own text, which counts too
        again = [instructions.current("aside"), search.ASIDE_VERSION, search.SEARCH_VERSION, doc["sha"],
                 pdf_text.ocr_mark(doc["sha"]), lang.mark(), lawtext.VERSION]
        return _sig(self.brief_of(did), [r["id"] for r in reqs], instructions.current("applicability"),
                    instructions.current("laws"), *([look, gap.APPLIC_REPORT_NOTE] if look else []), *again)

    def _look_again(self, doc, reqs: list[dict], label: str) -> dict[str, dict]:
        """Requirements the screen set aside, asked about once more on passages of the report itself
        (`search.ASIDE_SYSTEM`) → {key: {"quote", "page"}} for those the report shows to concern the
        project. One for which no answer can be used, asked twice, stays as the screen left it."""
        language = lang.current()
        index = search.Index(search.passages(load_pages(doc["relpath"], doc["sha"]), language), language)
        annex = extract.annex_pages(doc["relpath"], doc["sha"])
        law = lawtext.in_folder(self.con)
        system = instructions.current("aside")
        in_pages = lambda hits: sorted(hits, key=lambda c: (c.p_from, c.p_to))
        pending = [(r, in_pages(hits[:search.ASIDE])) for r in reqs for hits in [index.ranked(r, [])] if hits]
        back = {}
        for attempt in range(2):
            if not pending:
                break
            jobs = [(system, search.find_prompt(r, hits, annex, search.ANNEX_NOTE), (r, hits)) for r, hits in pending]
            answered = set()
            for (r, hits), data in self._run_calls("applicability", jobs, ROLE["applicability"], label, reuse=attempt == 0):
                v = search.parse_aside(data, hits, law)
                if v:
                    answered.add(r["key"])
                    if v["concerns"]:
                        back[r["key"]] = v
            pending = [(r, hits) for r, hits in pending if r["key"] not in answered]
        self.log("  " + wording.looked_again(len(reqs), len(back)))
        return back

    def step_applicability(self, reg_ids, eia_ids):
        reqs = self.universe(reg_ids)
        docs = self._usable_docs(eia_ids)
        for i, doc in enumerate(docs, 1):
            self._check()
            did = doc["id"]
            sig = self.applic_sig(did, reqs)
            if self.state_ok(did, "applicability", sig):
                continue
            label = self._label(doc, i, len(docs))
            brief = self.brief_of(did)
            self.log(f"Applicability → {doc['title']} ({len(reqs)} requirements)")
            failed = 0

            # (i) whole laws: one call for the laws and one for the guidelines (when there are two
            # or more of them), removes e.g. a pesticides act for a quarry
            by_law: dict[int, list[dict]] = {}
            for r in reqs:
                by_law.setdefault(r["doc_id"], []).append(r)
            laws = [{"key": f"L{lid}", "id": lid, "title": rs[0]["law"], "n": len(rs), "standing": rs[0]["standing"],
                     "samples": [x["text"] for x in rs[:: max(1, len(rs) // 3)][:3]]} for lid, rs in by_law.items()]
            out_laws: dict[int, str] = {}
            for group in self._apart(laws):             # the laws among themselves, the guidelines among themselves
                if len(group) < 2:
                    continue
                res = list(self._run_calls("applicability", [(instructions.current("laws"), gap.law_prompt(brief, group), None)], "reason", label))
                verdict = gap.parse_laws(res[0][1]) if res and res[0][1] is not None else {}
                if not verdict:
                    failed += 1
                for l in group:
                    ok, why = verdict.get(l["key"].lower(), (True, ""))
                    if not ok:
                        out_laws[l["id"]] = why
                        self.log(f"  law set aside: {l['title']} — {why}")

            # (ii) clause by clause for the remaining laws
            rest = [r for r in reqs if r["doc_id"] not in out_laws]
            # Requirements about what the report must contain are screened apart, with a note. The others
            # are asked in the same batches as ever, so that what was decided about them stands.
            about_content = lambda r: r["method"] == search.REPORT
            answers, content = {}, {}
            for part in self._apart(rest):
                got, missed = self._ask("applicability", part, gap.APPLIC_BATCH, instructions.current("applicability"),
                                        lambda b: gap.applic_prompt(brief, b), gap.parse_applic, label,
                                        wanted=lambda r: not about_content(r))
                answers.update(got)
                failed += len(missed)
                got, missed = self._ask("applicability", [r for r in part if about_content(r)], gap.APPLIC_BATCH,
                                        instructions.current("applicability"),
                                        lambda b: gap.applic_prompt(brief, b, gap.APPLIC_REPORT_NOTE),
                                        gap.parse_applic, label)
                content.update(got)
                failed += len(missed)
            # looking costs little and silence decides nothing: only a clear "no" sets aside
            answers.update({k: (("yes", "Not excluded: " + why) if a == "unclear" else (a, why))
                            for k, (a, why) in content.items()})

            # (iii) what was set aside clause by clause is looked at once more, on the report's own words; not
            # what is about the report's content, which the comparison searches for anyway
            doubted = [r for r in rest if not about_content(r) and r["scope"] != "general"
                       and answers.get(r["key"], ("",))[0] == "no"]
            if doubted:
                for k, v in self._look_again(doc, doubted, label + " · looking again").items():
                    answers[k] = ("unclear", wording.back_after_all(answers[k][1], v["quote"], v["page"]))

            self.con.execute("DELETE FROM applicability WHERE eia_id=?", (did,))      # one short transaction
            for r in reqs:
                a, why = (("no", gap.LAW_REASON_PREFIX + out_laws[r["doc_id"]]) if r["doc_id"] in out_laws
                          else answers.get(r["key"], ("unclear", "not assessed")))
                self.con.execute("INSERT OR REPLACE INTO applicability VALUES(?,?,?,?)", (did, r["id"], a, why))
            self.con.execute("DELETE FROM gaps WHERE eia_id=? AND req_id IN "
                             "(SELECT req_id FROM applicability WHERE eia_id=? AND applies='no')", (did, did))
            if any(r["method"] == search.REPORT and r["doc_id"] not in out_laws
                   and answers.get(r["key"], ("",))[0] == "no" for r in reqs):
                # whether such a requirement stays aside is for the comparison to find out, so it is due again
                self.con.execute("DELETE FROM step_state WHERE doc_id=? AND step='gap'", (did,))
            if not failed:
                self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)",
                                 (did, "applicability", sig))
            self._note_model(did, "applicability", ROLE["applicability"])
            self.con.commit()
            na = self.con.execute("SELECT COUNT(*) FROM applicability WHERE eia_id=? AND applies='no'", (did,)).fetchone()[0]
            nu = self.con.execute("SELECT COUNT(*) FROM applicability WHERE eia_id=? AND applies='unclear'", (did,)).fetchone()[0]
            self.log(f"  {na} of {len(reqs)} set aside as not applicable, {nu} undetermined"
                     + (f"; {failed} not assessed — run again" if failed else ""))

    # ---------------------------------------------------------------- step 9: the comparison
    def compares_undetermined(self) -> bool:
        """Are the requirements it could not be decided about compared too (Reporting setup)?"""
        return bool(self.s.get("report", {}).get("compare_undetermined", True))

    def gap_inputs(self, did, reqs, anew: bool = False):
        """→ (the requirements to compare, the commitments, the mark of this comparison). `anew`:
        the comparison is to be done from the start."""
        app, why = {}, {}
        for row in self.con.execute("SELECT req_id, applies, reason FROM applicability WHERE eia_id=?", (did,)):
            app[row["req_id"]], why[row["req_id"]] = row["applies"], row["reason"] or ""
        # Requirements judged applicable are compared. So are those the screening left undetermined:
        # listed only, a requirement that does apply and is not met would never be seen. Their findings
        # are marked `uncertain` here and are kept apart in the report, in none of its figures. General
        # compliance duties (allow inspection, produce records…) are reported once as a block instead of
        # as one finding each.
        todo = [dict(r, uncertain=app[r["id"]] == "unclear") for r in reqs
                if app.get(r["id"]) in ("yes", "unclear") and r["scope"] != "general"]
        if not self.compares_undetermined():
            # What was compared before stays in, unless the analysis is done from the start: a finished
            # analysis is then not due because of the choice, and nothing that was found is discarded.
            had = set() if anew else {r[0] for r in self.con.execute("SELECT req_id FROM gaps WHERE eia_id=?", (did,))}
            todo = [r for r in todo if not r["uncertain"] or r["id"] in had]
        # A requirement about content that the screening judged not to apply ("no", or "found" when an
        # earlier comparison found it all the same) is searched for too. Not those of a whole law set aside.
        aside = [dict(r, screened_out=why[r["id"]].split(wording.PART_FOUND)[0]) for r in reqs
                 if r["method"] == search.REPORT and r["scope"] != "general" and app.get(r["id"]) in ("no", "found")
                 and not why[r["id"]].startswith(gap.LAW_REASON_PREFIX)]
        todo += aside
        law = lawtext.in_folder(self.con)      # a report that repeats a law has promised nothing by it
        cms = [dict(c, key=f"c{c['id']}") for c in
               self.con.execute("SELECT * FROM commitments WHERE doc_id=? ORDER BY id", (did,))
               if not law.holds(c["quote"])]
        parts = [[r["id"] for r in todo], [c["id"] for c in cms], instructions.current("gap"), gap.RETRIEVER_VERSION]
        look = [(r["id"], r["terms"]) for r in todo if r["method"] == search.REPORT]
        if look:      # these rest on the report's own text as well
            doc = self._doc(did)
            parts += [look, instructions.current("find"), search.SEARCH_VERSION, doc["sha"],
                      pdf_text.ocr_mark(doc["sha"]), lang.mark(), instructions.current("check"),
                      [r["id"] for r in aside], lawtext.VERSION]
        return todo, cms, _sig(*parts)

    def _note_wording(self, did) -> None:
        """Which instructions were the user's own wording when this report was analysed. When the
        comparison is reached, every step before it has been done with the wordings in force (a
        step with another wording is due, and is done first), so they are the ones the findings
        rest on. The report says so, and says when they have been changed since (`report.collect`)."""
        self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)",
                         (did, "wording", json.dumps(instructions.state(), sort_keys=True)))
        self.con.commit()

    def _note_laws(self, did, reg_ids) -> None:
        """Which laws this analysis was made against. A law that gives nothing to compare leaves no
        trace in the findings, and the report has to be able to name it (`report.collect`). The file
        is noted with the number, which a document added later could be given again."""
        laws = [[d["id"], d["relpath"]] for d in (self._doc(i) for i in sorted(reg_ids)) if d is not None]
        self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)",
                         (did, "laws", json.dumps(laws)))
        self.con.commit()

    def step_gap(self, reg_ids, eia_ids):
        reqs = self.universe(reg_ids)
        docs = self._usable_docs(eia_ids)
        for i, doc in enumerate(docs, 1):
            self._check()
            did = doc["id"]
            todo, cms, sig = self.gap_inputs(did, reqs, anew="gap" in self.fresh_steps)
            if self.state_ok(did, "gap", sig):
                self._note_wording(did)               # still the analysis of the wordings in force
                self._note_laws(did, reg_ids)
                continue
            look = [r for r in todo if r["method"] == search.REPORT]
            compare = [r for r in todo if r["method"] != search.REPORT]
            aside = {r["id"]: r["screened_out"] for r in look if "screened_out" in r}
            self.log(f"Gap analysis → {doc['title']} ({len(compare)} requirements vs {len(cms)} commitments"
                     + (f", {len(look)} looked up in the report's text" if look else "")
                     + (f", {len(aside)} of them judged not to apply" if aside else "") + ")")
            doubtful = sum(1 for r in todo if r.get("uncertain"))
            if doubtful:
                self.log("  " + wording.uncertain_compared(doubtful))
            if not self.compares_undetermined():
                unsure = {r[0] for r in self.con.execute(
                    "SELECT req_id FROM applicability WHERE eia_id=? AND applies='unclear'", (did,))}
                skipped = sum(1 for r in reqs if r["id"] in unsure and r["scope"] != "general") - doubtful
                if skipped:
                    self.log("  " + wording.uncertain_skipped(skipped))
            repeated = self.con.execute("SELECT COUNT(*) FROM commitments WHERE doc_id=?", (did,)).fetchone()[0] - len(cms)
            if repeated:
                self.log("  " + wording.law_words_left_out(repeated))
            if compare and not cms:
                self.log("  WARNING: no commitments were extracted from this report — every requirement compared with "
                         "them will show as missing.")
            ret = gap.Retriever(cms)
            pairs, rows = [], []
            for r in (x for x in todo if "screened_out" not in x):
                cands = ret.top(r)
                if cands:      # also those looked up in the text: they keep their place in the batches (`_ask`)
                    pairs.append((r, cands))
                elif r["method"] != search.REPORT:      # nothing even remotely related → missing, no model call needed
                    rows.append((did, r["id"], "missing", "medium", "[]", "No related commitment was found in the report.",
                                 search.PROMISE, None, None, None, None))
            answers, missed = {}, []
            # The undetermined are asked about by themselves, after the others: every question about a
            # requirement that applies is then word for word the one asked without them.
            sure = [p for p in pairs if not p[0].get("uncertain")]
            unsure = [p for p in pairs if p[0].get("uncertain")]
            for part in self._apart(sure, of=lambda p: p[0]) + self._apart(unsure, of=lambda p: p[0]):
                got, left = self._ask("gap", part, gap.GAP_BATCH, instructions.current("gap"), gap.gap_prompt, gap.parse_gap,
                                      self._label(doc, i, len(docs)), key=lambda p: p[0]["key"],
                                      wanted=lambda p: p[0]["method"] != search.REPORT)
                answers.update(got)
                missed += left
            for r, cands in pairs:
                g = answers.get(r["key"])
                if not g:
                    continue
                offered = {c["key"]: c["id"] for c in cands}   # only evidence the model was shown
                cids = [offered[x] for x in g["commitments"] if x in offered]
                status = g["status"]
                if status == "covered" and not cids:
                    status = "partial"   # "covered" needs evidence
                if status == "missing":
                    cids = []
                pages = {c["key"]: c["page"] for c in cands}
                rows.append((did, r["id"], status, "low" if status == "covered" else g["severity"],
                             json.dumps(cids), gap.tidy_rationale(g["rationale"], pages), search.PROMISE, None, None, None,
                             None))
            overturned, partly = [], {}
            if look:
                found, unfound = self._look_up(doc, look, self._label(doc, i, len(docs)))
                for row in found:
                    if row[1] not in aside:
                        rows.append(row)
                    elif row[2] == "covered" and not row[10]:     # found whole: listed, with the screening's reason
                        overturned.append(row[1])
                        rows.append((*row[:5], wording.found_though_screened(row[5], aside[row[1]]), *row[6:]))
                    elif row[2] != "missing":   # part of it, or a doubted quote: never a gap of what does not apply
                        partly[row[1]] = row[8]
                missed = missed + unfound
                if aside:
                    self.log(f"  {len(overturned)} of {len(aside)} judged not to apply were found in the report and are listed"
                             + (f"; {len(partly)} more are partly there and stay set aside" if partly else ""))
            self.con.execute("UPDATE applicability SET applies='no' WHERE eia_id=? AND applies='found'", (did,))   # one short transaction
            self.con.executemany(
                "UPDATE applicability SET applies=?, reason=? WHERE eia_id=? AND req_id=?",
                [("found" if rid in overturned else "no",
                  base + (wording.part_found(partly[rid]) if rid in partly else ""), did, rid) for rid, base in aside.items()])
            self.con.execute("DELETE FROM gaps WHERE eia_id=?", (did,))
            self.con.executemany(
                "INSERT OR REPLACE INTO gaps(eia_id, req_id, status, severity, commitment_ids, rationale, method, quote, "
                "page, looked, doubt) VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
            # "Finished" only if nothing was left out here AND the screening before it was complete:
            # a requirement that was never screened was never compared either.
            screened = self.state_ok(did, "applicability", self.applic_sig(did, reqs))
            if not missed and screened:
                self.con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)", (did, "gap", sig))
            self._note_model(did, "gap", ROLE["gap"])
            self._note_wording(did)
            self._note_laws(did, reg_ids)
            self.con.commit()
            if missed:
                self.log(f"  {len(missed)} requirements not assessed — run again to retry")

    def _look_up(self, doc, reqs: list[dict], label: str) -> tuple[list, list]:
        """Requirements about what the report must contain: each is searched for in the report's
        own text, and the best passages are judged. The quote behind a "covered" is asked about
        by itself. What is not found, or only in part, or with a quote that did not show the
        matter, gets a second look at the next passages. → (rows for `gaps`, requirements not
        judged)."""
        language = lang.current()
        index = search.Index(search.passages(load_pages(doc["relpath"], doc["sha"]), language), language)
        annex = extract.annex_pages(doc["relpath"], doc["sha"])
        law = lawtext.in_folder(self.con)
        order = {r["key"]: index.ranked(r, json.loads(r["terms"] or "[]")) for r in reqs}
        in_pages = lambda hits: sorted(hits, key=lambda c: (c.p_from, c.p_to))
        first, missed = self._judge_passages(
            [(r, in_pages(order[r["key"]][:search.TOP])) for r in reqs if order[r["key"]]], annex, label, law)
        self._check_quotes(reqs, first, label + " · checking quotes")
        again = []
        for r in reqs:
            v, rest = first.get(r["key"]), order[r["key"]][search.TOP:]
            if v and (v["status"] != "covered" or v.get("doubt")) and rest:
                keep = [v["where"]] if v["where"] is not None else []
                again.append((r, in_pages(keep + rest[:search.SECOND - len(keep)])))
        second, missed2 = self._judge_passages(again, annex, label + " · a second look", law)
        self._check_quotes(reqs, second, label + " · checking quotes")
        looked_twice = {r["key"]: hits for r, hits in again}
        rows, unjudged = [], list(missed) + list(missed2)
        left_out = {r["key"] for r in unjudged}
        for r in reqs:
            k = r["key"]
            if k in left_out:
                continue
            hits = order[k][:search.TOP] + looked_twice.get(k, [])
            looked = sorted({p for c in hits for p in range(c.p_from, c.p_to + 1)})
            v = first.get(k)
            if v is None:                            # no passage holds any of the words: no model call needed
                rows.append((doc["id"], r["id"], "missing", "medium", "[]",
                             "No passage of the report deals with any word of this matter.", search.REPORT, None, None, "[]",
                             None))
                continue
            other = second.get(k)
            # more found is better; of two alike, the one whose quote was not doubted
            strength = lambda x: (search.RANK[x["status"]], not x.get("doubt"))
            if other and strength(other) > strength(v):
                v = other
            why = v["rationale"]
            if v["status"] == "missing" and v["said"] != "missing":
                why = wording.ONLY_LAW_WORDS if v["law"] else "No passage that shows this could be quoted word for word from the report."
            elif v.get("doubt") is not None:
                why = wording.quote_doubted(why, v["doubt"])
            rows.append((doc["id"], r["id"], v["status"], "low" if v["status"] == "covered" else v["severity"], "[]",
                         why, search.REPORT, v["quote"] or None, v["page"], json.dumps(looked),
                         None if v.get("doubt") is None else 1))
        return rows, unjudged

    def _check_quotes(self, reqs: list[dict], verdicts: dict, label: str) -> None:
        """Each "covered" is asked about once more, by its quote alone: does this sentence show the
        matter? If not, the judgement is marked (`doubt`: why) — it is not lowered.
        An answer that cannot be used leaves the judgement, and says that it was not checked."""
        system = instructions.current("check")
        pending = [(r, verdicts[r["key"]]) for r in reqs
                   if r["key"] in verdicts and verdicts[r["key"]]["status"] == "covered"]
        for attempt in range(2):
            if not pending:
                break
            jobs = [(system, search.check_prompt(r, v), (r, v)) for r, v in pending]
            for (r, v), data in self._run_calls("gap", jobs, ROLE["gap"], label, reuse=attempt == 0):
                got = search.parse_check(data)
                if got is None:
                    continue
                v["checked"] = True
                if not got[0]:
                    v["doubt"] = got[1]
            pending = [(r, v) for r, v in pending if not v.get("checked")]
        for _r, v in pending:
            v["rationale"] = wording.quote_not_checked(v["rationale"])

    def _judge_passages(self, items: list, annex: set, label: str, law=None) -> tuple[dict, list]:
        """[(requirement, passages)] → ({key: judgement}, requirements without a usable one).
        An unusable answer is asked for once more. So is an answer whose quote does not stand
        in the passages, or repeats a law: without a quote of the report's own, the requirement
        counts as missing."""
        system = instructions.current("find")
        prompt = lambda r, hits: search.find_prompt(r, hits, annex, search.ANNEX_NOTE)
        verdicts, pending = {}, list(items)
        for attempt in range(2):
            if not pending:
                break
            jobs = [(system, prompt(r, hits), (r, hits)) for r, hits in pending]
            for (r, hits), data in self._run_calls("gap", jobs, ROLE["gap"], label, reuse=attempt == 0):
                v = search.parse_find(data, hits, law)
                if v:
                    verdicts[r["key"]] = v
            pending = [(r, hits) for r, hits in pending if r["key"] not in verdicts]
        unquoted = [(r, hits) for r, hits in items if r["key"] in verdicts
                    and verdicts[r["key"]]["said"] != "missing" and verdicts[r["key"]]["page"] is None]
        if unquoted:
            retry = lambda v: (search.RETRY_LAW if v["law"] else search.RETRY).format(quote=v["asked"][:300])
            jobs = [(system, prompt(r, hits) + retry(verdicts[r["key"]]), (r, hits)) for r, hits in unquoted]
            for (r, hits), data in self._run_calls("gap", jobs, ROLE["gap"], label + " · quoting again"):
                v = search.parse_find(data, hits, law)
                if v:
                    verdicts[r["key"]] = v
        return verdicts, [r for r, _hits in pending]

    # ----------------------------------------------------------- orchestration
    def law_status(self, doc) -> str:
        """Where a law stands in the preparation phase:
        'ready' (read and sorted), 'read' (requirements extracted, sorting pending), 'new'."""
        if not self.state_ok(doc["id"], "requirements", self._text_sig(doc)):
            return "new"
        _reqs, sig = self.scope_inputs(doc)
        if not self.state_ok(doc["id"], "scope", sig):
            return "read"
        _reqs, sig = self.method_inputs(doc)
        return "ready" if self.state_ok(doc["id"], "method", sig) else "read"

    @lang.held()        # one language of the documents from the first question to the last, whatever is saved meanwhile
    def run(self, reg_ids: list[int], eia_ids: list[int], force: bool = False, laws_only: bool = False,
            reread_laws: bool = False) -> bool:
        """Returns True when the run completed, False when it was cancelled. Raises Busy
        when another analysis is running in the same working folder.

        `laws_only` runs the preparation phase alone (read and sort the laws); no ESIA
        is needed for it. A full run prepares any law that is not ready yet first.

        Doing something again from the start means asking the model anew instead of
        reusing stored answers. `force` does that for the ESIA steps (for the laws when
        `laws_only`); `reread_laws` does it for the laws. Without `reread_laws` a run
        never re-reads a law that is ready — that is always a deliberate choice."""
        lock = RunLock(stale_s=max(1500.0, 2.5 * float(self.s["llm"].get("timeout_s", 600))))
        lock.acquire()
        self._lock = lock
        try:
            with llm.breakable(self.cancel.is_set):         # also what the run itself asks, between the steps
                self._scans_done = set()
                self.read_scans(list(reg_ids), "law_scans")
                fresh = steps_again(force, laws_only, reread_laws)
                again_laws, again_esias = bool(fresh & set(LAW_STEPS)), bool(fresh & set(ESIA_STEPS))
                if fresh:
                    self.fresh_steps = fresh
                    for d in (list(reg_ids) if again_laws else []) + (list(eia_ids) if again_esias else []):
                        self.con.execute("DELETE FROM step_state WHERE doc_id=?", (d,))
                    self.con.commit()
                # Part 1 — the laws, one at a time: each becomes "ready" as soon as it is done,
                # so a cancelled run keeps every law it finished.
                laws = [d for d in (self._doc(i) for i in reg_ids) if d is not None]
                todo = [d for d in laws if self.law_status(d) != "ready"]
                if not laws:
                    pass
                elif not todo:
                    self.log(f"Preparing the laws — nothing to do: {wording.n_laws(len(laws), 'all')} ready.")
                elif len(todo) == len(laws):
                    self.log(f"Preparing the laws — {wording.n_laws(len(todo))} to read.")
                else:
                    self.log(f"Preparing the laws — {len(todo)} of {wording.n_laws(len(laws))} to read; "
                             f"the other {len(laws) - len(todo)} are ready and are not read again.")
                for n, d in enumerate(todo, 1):
                    self._check()
                    self._of = (n, len(todo))
                    self.step_requirements([d["id"]])
                    self.step_scope([d["id"]])
                self._of = None
                if not laws_only:                  # Part 2 — each ESIA against the prepared laws
                    self.log(f"Analysing the ESIAs — {wording.n_esias(len(eia_ids))} against {wording.n_laws(len(laws))}.")
                    for fn in (lambda: self.read_scans(eia_ids, "esia_scans"), lambda: self.step_commitments(eia_ids), lambda: self.step_facts(eia_ids),
                               lambda: self.step_summary(eia_ids), lambda: self.step_applicability(reg_ids, eia_ids),
                               lambda: self.step_gap(reg_ids, eia_ids), lambda: self.step_contents(eia_ids)):
                        self._check()
                        fn()
                self.log("COMPLETED: Laws prepared — they are ready for any ESIA." if laws_only else "COMPLETED: Analysis")
                return True
        except (Cancelled, llm.Stopped):
            self.con.rollback()
            self.log("CANCELLED: " + ("Preparing the laws" if laws_only else "Analysis")
                     + " — finished documents are kept; run again to continue.")
            return False
        except BaseException:
            self.con.rollback()   # never leave a half-written document behind
            raise
        finally:
            self.fresh_steps = set()
            self._lock = self._of = None
            lock.release()


_NO_SETTINGS = {"llm": {"parallel_calls": 1}}       # enough for status questions; language and piece size come from the file


def law_status(con, doc) -> str:
    """'ready' | 'read' | 'new' — cheap enough to call for every row of a list."""
    return Pipeline(con, _NO_SETTINGS).law_status(doc)


def esia_status(con, doc) -> str:
    """'analysed' (the comparison has finished and its mark has not been taken away; the mark is
    not checked here against the settings and wordings in force), 'started' (something was extracted,
    or the mark was taken away because what the results rested on changed), or 'new'."""
    did = doc["id"]
    if con.execute("SELECT 1 FROM step_state WHERE doc_id=? AND step='gap'", (did,)).fetchone():
        return "analysed"
    for table, col in (("commitments", "doc_id"), ("facts", "doc_id"), ("gaps", "eia_id")):
        if con.execute(f"SELECT 1 FROM {table} WHERE {col}=? LIMIT 1", (did,)).fetchone():
            return "started"
    return "new"


def scans_readable() -> bool:
    """Is there a reader for scanned pages: the chosen model, or the OCR program?"""
    return bool(pdf_text.read_by() or pdf_text.ocr_engine())


# =================================================================== estimate
@dataclass
class StepEstimate:
    step: str
    calls: int = 0
    cached: int = 0
    chars: int = 0          # of the calls that still have to run
    seconds: float = 0.0
    approx: bool = False
    unit: str = "model call"      # what `calls` counts: "page" for scanned pages read by the OCR program
    done: int = 0           # documents for which this step is finished and still valid
    of: int = 0             # documents the step concerns (ticked, readable)
    found: dict = field(default_factory=dict)      # what the step has produced so far, in numbers (`found`)


@dataclass
class Estimate:
    """What is done and what is left for the ticked documents: the table on the Analysis tab."""
    steps: list[StepEstimate] = field(default_factory=list)
    measured: bool = False
    warnings: list[str] = field(default_factory=list)
    laws_total: int = 0        # ticked laws that can be read
    laws_ready: int = 0        # … of which prepared already
    esias_total: int = 0       # ticked ESIA reports that can be read
    esias_todo: int = 0        # … of which something is still to do for this set of laws

    @property
    def seconds(self) -> float:
        return sum(s.seconds for s in self.steps)

    @property
    def law_seconds(self) -> float:      # preparation phase (once per law)
        return sum(s.seconds for s in self.steps if s.step in TABLE_LAW)

    @property
    def esia_seconds(self) -> float:     # per-ESIA phase
        return sum(s.seconds for s in self.steps if s.step in TABLE_ESIA)


# The steps that ask the model about one document in several rounds (a first question, a second
# look, a check of each quote, what was left out asked again). How many calls a round takes is
# known only when the round before it has answered, so these are the steps whose figures are
# approximate. Each round counts its own calls from nought (`_run_calls`).
SEVERAL_ROUNDS = ("scope", "applicability", "gap")


class CallCount:
    """How many calls have been answered for the document in progress, over all the rounds of
    its step. Without it the count a window shows would start over inside a step, and what is
    left would be counted down by the last round alone."""

    def __init__(self):
        self.step, self.base, self.label, self.before, self.last = None, "", "", 0, 0

    def take(self, step: str, label: str, done: int, total: int) -> tuple[bool, int, int]:
        """One report from a run (`Pipeline.progress`). → (another step or another document,
        calls answered for it so far, and of how many, as far as the round in progress tells)."""
        new = step != self.step or not (label == self.base or label.startswith(self.base + " · "))
        if new:
            self.step, self.base, self.before = step, label, 0
        elif label != self.label or done < self.last:        # the same document, asked about once more
            self.before += self.last
        self.label, self.last = label, done
        return new, self.before + done, self.before + total


def counted_down(left: int, seconds: float, done: int, total: int, at: int | None, whole: bool) -> tuple[int, float]:
    """Model calls and seconds left in the step that is running, between two looks at the
    whole (`estimate` is worked out once per document of a run; a call comes back every
    few seconds). `left` and `seconds` are the step's figures from the last look, `done`
    of `total` the calls of the document in progress, `at` how far that document had come
    at the last look (None: not looked at since it began).

    What the last look holds of that document differs. Where stored answers count as kept
    (the steps asked in one round, in an ordinary run) it left out the calls answered by then, so only the
    calls since are taken off. Where they do not (`whole`: a step done from the start, and
    the approximate steps, `SEVERAL_ROUNDS`) it holds the whole document, so all its calls are taken
    off. Never below what the document in progress still needs."""
    now = total - done
    now = max(now, left) if at is None else max(now, left - (done if whole else done - at))
    now = max(now, 0)
    return now, (seconds * now / left if left else 0.0)


REQS_PER_CHUNK = 1.2      # ESIA-relevant developer requirements a gated chunk yields on average
APPLICABLE_SHARE = 0.5    # share that survives the applicability filter
ASIDE_SHARE = 0.2         # share set aside clause by clause and asked about again (57 of 255, Atlantia)
REPORT_SHARE = 0.3        # share looked up in the report's text, before a law is sorted (a guess)
CHECKS_PER_LOOK = 0.8     # short questions about a quote, per requirement looked up (measured, small hydropower)
LOOK_CALLS = 1.5          # model calls per requirement looked up: one look, often a second (measured, small hydropower)


def found(con, reg_ids: list[int], eia_ids: list[int]) -> dict[str, dict]:
    """What each step has produced so far for these laws and ESIA reports, in numbers.
    The ESIA figures are sums over the reports and count only requirements of these laws,
    split the way the Results tab splits them (compared / set aside / undetermined / general)."""
    out: dict[str, dict] = {s: {} for s in STEPS}
    rq, eq = ",".join("?" * len(reg_ids)), ",".join("?" * len(eia_ids))
    if reg_ids:
        n = {"authority": 0, "esia": 0, "general": 0, "outside": 0, "unsorted": 0}
        for r in con.execute(f"""SELECT CASE WHEN addressee='authority' THEN 'authority' ELSE COALESCE(scope, 'unsorted') END,
                                        COUNT(*) FROM requirements WHERE doc_id IN ({rq}) GROUP BY 1""", reg_ids):
            n[r[0]] = n.get(r[0], 0) + r[1]
        out["requirements"] = {"n": sum(n.values())}
        look = con.execute(f"SELECT COUNT(*) FROM requirements WHERE doc_id IN ({rq}) AND addressee!='authority' "
                           "AND method='report'", reg_ids).fetchone()[0]
        out["scope"] = dict(n, n=sum(n.values()), report=look)
    if eia_ids:
        out["commitments"] = dict(con.execute(
            f"SELECT COUNT(*) AS n, COALESCE(SUM(ctype='in_place'), 0) AS in_place FROM commitments WHERE doc_id IN ({eq})",
            eia_ids).fetchone())
    if reg_ids and eia_ids:
        a = {"compare": 0, "general": 0, "set_aside": 0, "unclear": 0}
        for r in con.execute(f"""SELECT CASE WHEN a.applies='no' THEN 'set_aside' WHEN r.scope='general' THEN 'general'
                                             WHEN a.applies IN ('yes', 'found') THEN 'compare' ELSE 'unclear' END, COUNT(*)
                                 FROM applicability a JOIN requirements r ON r.id=a.req_id
                                 WHERE a.eia_id IN ({eq}) AND r.doc_id IN ({rq}) GROUP BY 1""", [*eia_ids, *reg_ids]):
            a[r[0]] = r[1]
        out["applicability"] = a
        g = {"covered": 0, "partial": 0, "missing": 0}        # not the findings on what is undetermined
        for r in con.execute(f"""SELECT g.status, COUNT(*) FROM gaps g JOIN requirements r ON r.id=g.req_id
                                 LEFT JOIN applicability a ON a.eia_id=g.eia_id AND a.req_id=g.req_id
                                 WHERE g.eia_id IN ({eq}) AND r.doc_id IN ({rq}) AND COALESCE(a.applies,'')!='unclear'
                                 GROUP BY 1""", [*eia_ids, *reg_ids]):
            if r[0] in g:
                g[r[0]] = r[1]
        out["gap"] = g
    return out


def choice_costs(con, reg_ids: list[int], eia_ids: list[int], settings: dict | None = None) -> dict:
    """What the two choices of the Reporting setup tab that take the model's time would cost for what
    is ticked, whatever they are set to now: the seconds still needed to compare the undetermined, and
    the pages still to be counted with the seconds for them. `unscreened`: ESIA reports for which it is
    not yet known which requirements are undetermined."""
    settings = copy.deepcopy(settings or load_settings())
    settings["report"] = {**settings.get("report", {}), "compare_undetermined": True, "count_contents": True}
    on = {s.step: s for s in estimate(con, reg_ids, eia_ids, settings).steps}
    settings["report"]["compare_undetermined"] = False
    off = {s.step: s for s in estimate(con, reg_ids, eia_ids, settings).steps}
    screened = on["applicability"]
    return {"esias": screened.of, "unscreened": screened.of - screened.done,
            "undetermined_seconds": max(on["gap"].seconds - off["gap"].seconds, 0.0),
            "pages": on[COUNT_STEP].calls, "page_seconds": on[COUNT_STEP].seconds}


def estimate(con, reg_ids: list[int], eia_ids: list[int], settings: dict | None = None,
             again: Iterable[str] = (), running: bool = False) -> Estimate:
    """What is done, and the model calls and time still needed. Exact for requirements, commitments
    and facts (the real prompts are built and looked up in the cache); a flat figure for the summary;
    approximate for the steps asked in several rounds (`SEVERAL_ROUNDS`) until their inputs exist.
    Every step also says for how many documents it is finished and still valid (`done` of `of`)
    and what it has produced (`found`), so that the table has something to say after a run, when
    nothing is left.

    `again` are the steps a run does from the start (`steps_again`): the model is asked
    anew, so its stored answers do not count as kept. Before such a run (`running` false)
    every ticked document is still to do in those steps, whatever is finished now; once it
    is `running` the run has removed the marks, and the ones it has set since stand."""
    again = set(again)
    redo_laws, redo_esias = (not running and bool(again & set(k)) for k in (LAW_STEPS, ESIA_STEPS))
    settings = settings or load_settings()
    p = Pipeline(con, settings)
    est = Estimate()
    rates = {r: llm.seconds_per_1k_chars(settings, r) for r in ("extract", "reason")}
    est.measured = all(m for _, m in rates.values())
    S = {s: StepEstimate(s) for s in TABLE_STEPS}
    by, engine = pdf_text.read_by(), scans_readable()
    per_page = 2 * llm.seconds_per_picture(settings)[0] / p.workers if by else 0.0     # a model reads a page twice

    def add(step, system, user):
        e = S[step]
        e.calls += 1
        if step not in again and llm.is_cached(settings, ROLE[step], system, user):
            e.cached += 1
        else:
            e.chars += len(system) + len(user)

    def scans(step, doc, r, waiting):
        """The step that reads the scanned pages: every ticked document, readable yet or not."""
        e = S[step]
        states = pdf_text.page_states(doc["relpath"], doc["sha"])
        pictures = states.count(pdf_text.PICTURE)
        n = {"read": len(r["ocr"]), "left": len(r["unsure"]), "pictures": pictures,
             "scanned": len(r["ocr"]) + len(r["unsure"]) + len(r["not_read"]) + pictures,
             "stuck": len(r["not_read"]) - waiting}
        e.found = {k: e.found.get(k, 0) + v for k, v in n.items()}
        e.of += 1
        e.done += not r["not_read"]
        e.unit = "model call" if by else "page"
        e.calls += waiting * (2 if by else 1)
        e.seconds += waiting * (per_page if by else TESSERACT_PAGE_SECONDS)

    def usable(ids, scan_step):
        out = []
        for did in ids:
            doc = p._doc(did)
            if doc is None:                  # removed from the folder since it was ticked
                continue
            pages = load_pages(doc["relpath"], doc["sha"])
            r = pdf_text.reading(pdf_text.page_states(doc["relpath"], doc["sha"]), by)
            blind = by and pdf_text.reader_blind()             # the model was tried and does not read pictures
            waiting = len(r["not_read"]) if engine and not blind else 0      # scanned pages the next run will read
            scans(scan_step, doc, r, waiting)
            if blind and r["not_read"]:
                est.warnings.append(wording.model_blind(doc["title"], len(r["not_read"]), by))
            if is_scanned(pages):
                if waiting:
                    est.warnings.append(wording.ocr_waiting(doc["title"], waiting, True, by, waiting * per_page))
                else:
                    est.warnings.append((wording.NO_TEXT if engine else wording.NO_TEXT_NO_OCR).format(title=doc["title"]))
                continue
            if waiting:
                est.warnings.append(wording.ocr_waiting(doc["title"], waiting, False, by, waiting * per_page))
            elif r["not_read"] and not blind:
                est.warnings.append(wording.ocr_missing(doc["title"], len(r["not_read"])))
            if wording.poor(r):
                est.warnings.append(wording.poor_reading(doc["title"], r))
            elif r["unsure"]:
                est.warnings.append(wording.ocr_unsure(doc["title"], r["unsure"], by))
            hidden = pdf_text.unseen(doc["relpath"], doc["sha"])
            if hidden:
                est.warnings.append(wording.unseen_warning(doc["title"], sorted(hidden)))
            hint = guidance_hint(doc) if doc["kind"] == "regulation" else None
            if hint:                         # added as a law, reads like a guideline: the user decides
                est.warnings.append(wording.reads_as_guidance(doc["title"], *hint))
            out.append(doc)
        return out

    counting = bool(settings.get("report", {}).get("count_contents"))
    regs, eias = usable(reg_ids, "law_scans"), usable(eia_ids, "esia_scans")
    est.laws_total, est.esias_total = len(regs), len(eias)
    est.laws_ready = 0 if redo_laws else sum(1 for d in regs if p.law_status(d) == "ready")
    numbers = found(con, [d["id"] for d in regs], [d["id"] for d in eias])
    for s in STEPS:
        S[s].of, S[s].found = len(regs if s in LAW_STEPS else eias), numbers[s]
    n_reqs, reqs_known = 0, True
    for doc in regs:
        read = p.state_ok(doc["id"], "requirements", p._text_sig(doc))
        S["requirements"].done += read
        if read:
            n_reqs += con.execute("SELECT COUNT(*) FROM requirements WHERE doc_id=? AND addressee!='authority' "
                                  "AND COALESCE(scope,'esia')!='outside'", (doc["id"],)).fetchone()[0]
            if not redo_laws:
                continue
        reqs_known = False
        plan = extract.plan_requirements(settings, doc)
        for _c, sy, us in plan:
            add("requirements", sy, us)
        if not read:
            n_reqs += int(REQS_PER_CHUNK * len(plan))
    n_cmp = n_reqs                       # general compliance duties are screened but not compared
    for doc in regs:
        n_cmp -= con.execute("SELECT COUNT(*) FROM requirements WHERE doc_id=? AND addressee!='authority' "
                             "AND scope='general'", (doc["id"],)).fetchone()[0]
    for doc in regs:                       # step 3: scope classification still to do?
        if p.state_ok(doc["id"], "requirements", p._text_sig(doc)):
            rs, sig = p.scope_inputs(doc)
            sorted_ = p.state_ok(doc["id"], "scope", sig)
            marked = sorted_ and p.state_ok(doc["id"], "method", p.method_inputs(doc)[1])
            S["scope"].done += marked
            if marked and not redo_laws:
                continue
            n = 0 if sorted_ and not redo_laws else math.ceil(len(rs) * 1.5 / extract.SCOPE_BATCH)   # two passes
            size = len(rs)
            S["scope"].approx = True
        else:   # ~2 developer requirements per chunk before scoping
            size = 2 * len(extract.plan_requirements(settings, doc))
            n = math.ceil(size * 1.5 / extract.SCOPE_BATCH)
            S["scope"].approx = True
        reqs_known = False                 # the comparable set is not final yet
        sorting, words = math.ceil(size / search.METHOD_BATCH), math.ceil(size * REPORT_SHARE)
        S["scope"].calls += n + sorting + words
        S["scope"].chars += (n + sorting) * 7000 + words * 1000

    reqs = p.universe([d["id"] for d in regs]) if reqs_known else None
    n_look = sum(con.execute("SELECT COUNT(*) FROM requirements WHERE doc_id=? AND addressee!='authority' "
                             "AND method='report'", (d["id"],)).fetchone()[0] for d in regs)
    for doc in eias:
        did = doc["id"]
        com_done = p.state_ok(did, "commitments", p._text_sig(doc, "commitments"))
        facts_done, sum_done = p.state_ok(did, "facts", facts_sig(doc)), p.state_ok(did, "summary", p.summary_sig(doc))
        app_done = reqs is not None and p.state_ok(did, "applicability", p.applic_sig(did, reqs))
        for step, ok in (("commitments", com_done), ("facts", facts_done), ("summary", sum_done), ("applicability", app_done)):
            S[step].done += ok
        if redo_esias or not com_done:
            for _c, sy, us in extract.plan_commitments(settings, doc):
                add("commitments", sy, us)
        if redo_esias or not facts_done:
            pages = load_pages(doc["relpath"], doc["sha"])
            add("facts", instructions.current("facts"), extract.facts_prompt(pages))
            add("facts", instructions.current("profile"),
                extract.profile_prompt(pages, annex=extract.annex_pages(doc["relpath"], doc["sha"])))
        if redo_esias or not sum_done:
            S["summary"].calls += 1
            S["summary"].chars += 4000
        if redo_esias or not app_done:
            n = 1 + math.ceil(n_reqs / gap.APPLIC_BATCH)
            second = math.ceil(n_reqs * ASIDE_SHARE)      # one each for those the screen sets aside
            S["applicability"].calls += n + second
            S["applicability"].chars += n * 5000 + second * 9000
            S["applicability"].approx = True
        est.esias_todo += 1
        uncounted = bool(counting and contents.waiting(doc["relpath"], doc["sha"], settings)[1])
        current = False
        if app_done and com_done:
            todo, _cms, sig = p.gap_inputs(did, reqs)
            compared = p.state_ok(did, "gap", sig)
            if redo_esias:
                todo = p.gap_inputs(did, reqs, anew=True)[0]
            S["gap"].done += compared
            current = compared and not redo_esias
            if current:
                est.esias_todo -= not uncounted          # everything is done and current for this ESIA
                continue
            looked = sum(1 for r in todo if r["method"] == search.REPORT)
            compared_with = len(todo) - looked
            doubtful = sum(1 for r in todo if r.get("uncertain") and r["method"] != search.REPORT)
        else:
            share = n_look / n_cmp if n_cmp and n_look else 0.0
            looked = n_cmp * APPLICABLE_SHARE * share
            compared_with = n_cmp * APPLICABLE_SHARE - looked
            doubtful = 0
        # the undetermined are asked about in batches of their own
        n = math.ceil((compared_with - doubtful) / gap.GAP_BATCH) + math.ceil(doubtful / gap.GAP_BATCH)
        m = math.ceil(looked * LOOK_CALLS)
        c = math.ceil(looked * CHECKS_PER_LOOK)
        S["gap"].calls += n + m + c
        S["gap"].chars += n * 6000 + m * 13500 + c * 2800
        S["gap"].approx = True

    if counting:
        e = S[COUNT_STEP]
        e.of = len(eias)
        pages: dict = {}
        for doc in eias:
            _n, todo = contents.waiting(doc["relpath"], doc["sha"], settings)
            e.calls += len(todo)
            e.done += not todo
            for kind, n in contents.totals(contents.kept(doc["sha"], settings)[1]).items():
                pages[kind] = pages.get(kind, 0) + n
        e.found = pages
        e.seconds = e.calls * llm.seconds_per_page_look(settings) / p.workers
    for s in TABLE_STEPS:
        e = S[s]
        if s == COUNT_STEP and not counting:         # not asked for: no line in the table
            continue
        if s not in SCAN_STEPS and s != COUNT_STEP:
            e.seconds = e.chars / 1000 * rates[ROLE[s]][0] / p.workers
        est.steps.append(e)
    return est
