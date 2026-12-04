"""SQLite store for documents and extracted items."""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

from .config import DB_PATH, EIA_DIR, GUIDANCE, LAW, REGS_DIR, ROOT, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL, relpath TEXT UNIQUE NOT NULL,
  sha TEXT, title TEXT, pages INTEGER, chars INTEGER, scanned INTEGER DEFAULT 0,
  selected INTEGER DEFAULT 1, added TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS requirements(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id INTEGER NOT NULL, page INTEGER, section TEXT,
  quote TEXT, text TEXT, topic TEXT, addressee TEXT, rtype TEXT);
CREATE TABLE IF NOT EXISTS commitments(
  id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id INTEGER NOT NULL, page INTEGER,
  quote TEXT, text TEXT, topic TEXT, ctype TEXT);
CREATE TABLE IF NOT EXISTS facts(
  doc_id INTEGER NOT NULL, key TEXT NOT NULL, value TEXT, page INTEGER,
  PRIMARY KEY(doc_id, key, value));
CREATE TABLE IF NOT EXISTS summaries(doc_id INTEGER PRIMARY KEY, text TEXT);
CREATE TABLE IF NOT EXISTS applicability(
  eia_id INTEGER NOT NULL, req_id INTEGER NOT NULL, applies TEXT, reason TEXT,
  PRIMARY KEY(eia_id, req_id));
CREATE TABLE IF NOT EXISTS gaps(
  eia_id INTEGER NOT NULL, req_id INTEGER NOT NULL, status TEXT, severity TEXT,
  commitment_ids TEXT, rationale TEXT, PRIMARY KEY(eia_id, req_id));
CREATE TABLE IF NOT EXISTS step_state(
  doc_id INTEGER NOT NULL, step TEXT NOT NULL, sha TEXT, done TEXT,
  PRIMARY KEY(doc_id, step));
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    ensure_dirs()
    con = sqlite3.connect(path or DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=15000")
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(requirements)")}
    if "scope" not in cols:      # added 2026-11-23: esia | general | outside (NULL = not classified yet)
        con.execute("ALTER TABLE requirements ADD COLUMN scope TEXT")
        con.execute("ALTER TABLE requirements ADD COLUMN scope_reason TEXT")
    if "source" not in {r[1] for r in con.execute("PRAGMA table_info(commitments)")}:
        # added 2026-11-23: NULL/'text' = extracted from the running text; 'profile' = a project
        # characteristic with a verified quote, written by the facts step
        con.execute("ALTER TABLE commitments ADD COLUMN source TEXT")
    if "method" not in cols:
        # added 2026-11-28: how a requirement is compared with a report — 'promise' (with its
        # commitments) or 'report' (looked up in its text, with the search words in `terms`);
        # `method_own` = 1 when the user chose it
        for column in ("method TEXT", "method_own INTEGER", "terms TEXT"):
            con.execute(f"ALTER TABLE requirements ADD COLUMN {column}")
    if "method" not in {r[1] for r in con.execute("PRAGMA table_info(gaps)")}:
        # … and, for a requirement looked up in the report: the passage quoted, its page, and
        # the pages that were looked at
        for column in ("method TEXT", "quote TEXT", "page INTEGER", "looked TEXT"):
            con.execute(f"ALTER TABLE gaps ADD COLUMN {column}")
    if "terms_own" not in {r[1] for r in con.execute("PRAGMA table_info(requirements)")}:
        con.execute("ALTER TABLE requirements ADD COLUMN terms_own INTEGER")     # 1 = the search words are the user's
    if "doubt" not in {r[1] for r in con.execute("PRAGMA table_info(gaps)")}:
        con.execute("ALTER TABLE gaps ADD COLUMN doubt INTEGER")    # 1 = asked about by itself, the quote did not show it
    if "standing" not in {r[1] for r in con.execute("PRAGMA table_info(documents)")}:
        # added 2026-11-30, for a document in regulations/: NULL or 'law' = a law or a regulation,
        # 'guidance' = a guideline or a standard (`config.LAW`, `GUIDANCE`; the user says which)
        con.execute("ALTER TABLE documents ADD COLUMN standing TEXT")
    return con


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def doc_abspath(relpath: str) -> Path:
    return ROOT / relpath


def clear_derived(con, doc_id: int) -> None:
    # A law that analysed ESIAs were compared with is going or changing: those analyses lose
    # their "finished" marks, so that their reports say they are not complete.
    for (eia,) in con.execute("SELECT DISTINCT a.eia_id FROM applicability a JOIN requirements r ON r.id=a.req_id "
                              "WHERE r.doc_id=?", (doc_id,)).fetchall():
        con.execute("DELETE FROM step_state WHERE doc_id=? AND step IN ('applicability', 'gap')", (eia,))
    for t, col in (("requirements", "doc_id"), ("commitments", "doc_id"),
                   ("facts", "doc_id"), ("summaries", "doc_id"),
                   ("applicability", "eia_id"), ("gaps", "eia_id"),
                   ("step_state", "doc_id")):
        con.execute(f"DELETE FROM {t} WHERE {col}=?", (doc_id,))
    # A changed/removed regulation invalidates every project's judgement on its
    # clauses. (Ids are AUTOINCREMENT, so a stale row can never attach to a new
    # requirement — this is tidiness, not correctness.)
    for t in ("applicability", "gaps"):
        con.execute(f"DELETE FROM {t} WHERE req_id NOT IN (SELECT id FROM requirements)")
    con.commit()


def scan_folders(con) -> dict:
    """Sync `documents` with the files in regulations/ and eia/.

    A file that was renamed or moved within its folder (same content, new name) keeps
    everything that was extracted from it — file names are the titles shown in the
    reports, so tidying them up must not cost an hour of reading."""
    ensure_dirs()
    on_disk: dict[str, tuple[str, str, str]] = {}            # relpath → (kind, sha, title)
    for kind, folder in (("regulation", REGS_DIR), ("eia", EIA_DIR)):
        for p in sorted(folder.rglob("*")):
            if p.suffix.lower() != ".pdf" or p.name.startswith(".") or not p.is_file():
                continue
            try:
                on_disk[str(p.relative_to(ROOT))] = (kind, file_sha(p), p.stem)
            except OSError:
                continue                                     # unreadable right now: leave its row alone
    known = {r["relpath"]: r for r in con.execute("SELECT id, relpath, sha, kind FROM documents").fetchall()}
    gone = {}                                                # (kind, sha) → row whose file is no longer there
    for rel, row in known.items():
        if rel not in on_disk and not (ROOT / rel).exists():
            gone.setdefault((row["kind"], row["sha"]), row)
    added = changed = renamed = 0
    for rel, (kind, sha, title) in on_disk.items():
        row = known.get(rel)
        if row is None:
            old = gone.pop((kind, sha), None)
            if old is not None:
                con.execute("UPDATE documents SET relpath=?, title=? WHERE id=?", (rel, title, old["id"]))
                renamed += 1
            else:
                con.execute("INSERT INTO documents(kind, relpath, sha, title) VALUES(?,?,?,?)", (kind, rel, sha, title))
                added += 1
        elif row["sha"] != sha:
            clear_derived(con, row["id"])
            con.execute("UPDATE documents SET sha=?, pages=NULL, chars=NULL WHERE id=?", (sha, row["id"]))
            changed += 1
    for row in gone.values():
        clear_derived(con, row["id"])
        con.execute("DELETE FROM documents WHERE id=?", (row["id"],))
    con.commit()
    return {"added": added, "changed": changed, "removed": len(gone), "renamed": renamed}


def folder_fingerprint() -> tuple:
    """Names, sizes and times of the PDFs in the two folders — cheap to take, and different
    whenever a file has been added, replaced, renamed or removed outside GRETA."""
    ensure_dirs()
    out = []
    for folder in (REGS_DIR, EIA_DIR):
        for p in sorted(folder.rglob("*")):
            try:
                if p.suffix.lower() == ".pdf" and not p.name.startswith(".") and p.is_file():
                    st = p.stat()
                    out.append((str(p.relative_to(ROOT)), st.st_size, st.st_mtime_ns))
            except OSError:
                continue
    return tuple(out)


def note_model(con, doc_id: int, step: str, role: str, llm: dict, model: str) -> None:
    """Which model did a step's work on a document, and where it was reached: kept with the results, so
    that a report can name it whatever is chosen under Settings by the time it is written. Part of the
    caller's transaction."""
    con.execute("INSERT OR REPLACE INTO step_state(doc_id, step, sha) VALUES(?,?,?)",
                (doc_id, "model:" + step, json.dumps([role, llm.get("provider", ""), llm.get("base_url", ""), model])))


def noted_model(con, doc_id: int, step: str) -> list[str] | None:
    """[role, provider, address, model] as `note_model` kept it; None when nothing usable was noted."""
    row = con.execute("SELECT sha FROM step_state WHERE doc_id=? AND step=?", (doc_id, "model:" + step)).fetchone()
    try:
        noted = json.loads(row[0]) if row else None
    except (ValueError, TypeError):
        return None
    return noted if isinstance(noted, list) and len(noted) == 4 and all(isinstance(x, str) for x in noted) else None


def pending_losses(con) -> dict:
    """Documents GRETA has results for whose file is gone (and not merely renamed), or has
    been replaced by a different file: what the next scan would discard. The GUI asks
    before that happens, and never does it on its own."""
    ensure_dirs()
    on_disk = {}
    for folder in (REGS_DIR, EIA_DIR):
        for p in folder.rglob("*"):
            if p.suffix.lower() == ".pdf" and not p.name.startswith(".") and p.is_file():
                try:
                    on_disk[str(p.relative_to(ROOT))] = file_sha(p)
                except OSError:
                    pass
    shas = set(on_disk.values())
    gone, replaced = [], []
    for r in con.execute("SELECT id, relpath, sha, title FROM documents").fetchall():
        same_file = on_disk.get(r["relpath"]) == r["sha"]
        if same_file or (r["relpath"] not in on_disk and r["sha"] in shas):      # untouched, or only renamed
            continue
        if con.execute("SELECT (SELECT COUNT(*) FROM requirements WHERE doc_id=?) + "
                       "(SELECT COUNT(*) FROM commitments WHERE doc_id=?)", (r["id"], r["id"])).fetchone()[0]:
            (replaced if r["relpath"] in on_disk else gone).append(r["title"])
    return {"gone": gone, "replaced": replaced}


def import_files(paths: list[str], kind: str) -> list[Path]:
    """Copy user-selected PDFs into the regulations/ or eia/ folder."""
    ensure_dirs()
    dest = REGS_DIR if kind == "regulation" else EIA_DIR
    out = []
    for src in paths:
        s = Path(src)
        t = dest / s.name
        n = 1
        while t.exists() and file_sha(t) != file_sha(s):
            t = dest / f"{s.stem} ({n}){s.suffix}"
            n += 1
        if not t.exists():
            shutil.copy2(s, t)
        out.append(t)
    return out


def removal_effects(con, doc_id: int) -> tuple[bool, int]:
    """What goes with a document if it is removed: has anything been read from it, and (for a
    law) how many ESIA reports have results that rest on it."""
    read = any(con.execute(f"SELECT 1 FROM {t} WHERE {col}=? LIMIT 1", (doc_id,)).fetchone()
               for t, col in (("requirements", "doc_id"), ("commitments", "doc_id"), ("facts", "doc_id"),
                              ("summaries", "doc_id"), ("gaps", "eia_id")))
    used = con.execute("SELECT COUNT(DISTINCT a.eia_id) FROM applicability a JOIN requirements r "
                       "ON r.id=a.req_id WHERE r.doc_id=?", (doc_id,)).fetchone()[0]
    return read, used


def remove_document(con, doc_id: int) -> None:
    """Take a document off the lists, with everything that was read from it. The file itself is
    the caller's to move away first: one that stays in the folder is listed again by the next scan."""
    clear_derived(con, doc_id)
    con.execute("DELETE FROM documents WHERE id=?", (doc_id,))
    con.commit()


def set_standing(con, doc_id: int, standing: str) -> bool:
    """Say what a document in regulations/ is: a law or a regulation (`LAW`), or a guideline or a
    standard (`GUIDANCE`). The two are read in different ways, so the document is due to be read
    again (its mark no longer fits), and the reports that were compared with it lose their
    "finished" mark until that is done. Nothing read from it is discarded here: that is for the
    reading to do. Returns whether anything changed."""
    if standing not in (LAW, GUIDANCE):
        raise ValueError(standing)
    row = con.execute("SELECT standing FROM documents WHERE id=? AND kind='regulation'", (doc_id,)).fetchone()
    if row is None or (row["standing"] or LAW) == standing:
        return False
    con.execute("UPDATE documents SET standing=? WHERE id=?", (standing, doc_id))
    used = {r[0] for r in con.execute("SELECT DISTINCT a.eia_id FROM applicability a JOIN requirements r "
                                      "ON r.id=a.req_id WHERE r.doc_id=?", (doc_id,))}
    for eia, noted in con.execute("SELECT doc_id, sha FROM step_state WHERE step='laws'").fetchall():
        try:                                    # … and those that noted it as a law of their run,
            ids = {x[0] for x in json.loads(noted or "[]")}      # though nothing of it was compared
        except (ValueError, TypeError, IndexError):
            ids = set()
        if doc_id in ids:
            used.add(eia)
    for eia in used:
        con.execute("DELETE FROM step_state WHERE doc_id=? AND step='gap'", (eia,))
    con.commit()
    return True


def set_method(con, req_id: int, method: str) -> None:
    """The user's choice of how one requirement is compared with a report: 'promise' or 'report'.
    Reports whose analysis took the requirement in lose their "finished" mark."""
    con.execute("UPDATE requirements SET method=?, method_own=1 WHERE id=?", (method, req_id))
    _unfinish_comparisons(con, req_id)
    con.commit()


def set_terms(con, req_id: int, words: list[str] | None) -> None:
    """The words by which one requirement is looked up in a report: the user's own, or (None)
    GRETA's again, which are made when the law is next prepared."""
    if words is None:
        con.execute("UPDATE requirements SET terms=NULL, terms_own=0 WHERE id=?", (req_id,))
        con.execute("DELETE FROM step_state WHERE step='method' AND doc_id IN "
                    "(SELECT doc_id FROM requirements WHERE id=?)", (req_id,))
    else:
        con.execute("UPDATE requirements SET terms=?, terms_own=1 WHERE id=?",
                    (json.dumps(words, ensure_ascii=False), req_id))
    _unfinish_comparisons(con, req_id)
    con.commit()


def _unfinish_comparisons(con, req_id: int) -> None:
    """Reports whose analysis took the requirement in are no longer finished."""
    con.execute("DELETE FROM step_state WHERE step='gap' AND doc_id IN "
                "(SELECT eia_id FROM applicability WHERE req_id=?)", (req_id,))


def documents(con, kind: str | None = None) -> list[sqlite3.Row]:
    if kind:
        return con.execute("SELECT * FROM documents WHERE kind=? ORDER BY title", (kind,)).fetchall()
    return con.execute("SELECT * FROM documents ORDER BY kind, title").fetchall()


def set_selected(con, doc_id: int, selected: bool) -> None:
    con.execute("UPDATE documents SET selected=? WHERE id=?", (int(selected), doc_id))
    con.commit()
