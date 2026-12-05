"""The report: GAP report as PDF (reportlab) and Word (python-docx)."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape

from . import __version__, contents, extract, instructions, lang, lawtext, pdf_text, wording
from .config import (FINDING_ORDERS, GUIDANCE, REPORTS_DIR, load_settings, logo_file, model_for, parts_in_order,
                     report_parts)
from .db import noted_model
from .extract import PROFILE_LABELS
from .gap import LAW_REASON_PREFIX as LAW_PREFIX

STATUS_ORDER = {"missing": 0, "partial": 1, "covered": 2}
UPRIGHT = ("about", "overview", "result")      # parts on upright pages; the others are tables, on landscape pages
SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
STATUS_COLORS = {"missing": "#C0392B", "partial": "#E0A100", "covered": "#2E8B57", "n/a": "#7F8C8D"}
QUOTES_SHOWN = 3          # of the evidence of one finding
FACT_LABELS = [
    ("project_name", "Project name"), ("document_title", "Document title"),
    ("proponent", "Proponent / responsible party"), ("consultant", "Prepared by (consultant)"),
    ("sector", "Sector"), ("purpose", "Purpose"), ("location", "Location"),
    ("district_or_region", "District / region"), ("country", "Country"),
    ("area_size", "Area"), ("scale_or_capacity", "Scale / capacity"),
    ("report_date", "Report date"), ("approving_authority", "Approving authority"),
]


def in_order(findings: list[dict], order: str) -> list[dict]:
    """The findings as the report and the Results tab show them: always by status, then as chosen
    on the Reporting setup tab (`order`, one of `FINDING_ORDERS`). What the choice leaves level follows law by
    law, and in the order the requirements stand in each law."""
    def quoted(f):                       # the first page of the ESIA among the quotes that are shown
        return min((e["page"] for e in f["evidence"][:QUOTES_SHOWN] if e.get("page")), default=None)
    chosen = {"severity": lambda f: (not (f["doubt"] or f["unseen"]), SEV_ORDER.get(f["severity"], 1)),
              "law": lambda f: (),
              "page": lambda f: (quoted(f) is None, quoted(f) or 0),
              "topic": lambda f: (f["topic"],)}[order]
    return sorted(findings, key=lambda f: (STATUS_ORDER[f["status"]], *chosen(f),
                                           f["law"].casefold(), f["rpage"] or 0, f["req_id"]))


def group_of(order: str, f: dict) -> str:
    """The heading a finding stands under where the findings are grouped ('' where they are not)."""
    if order == "law":
        return named(f["law"], f["guide"])
    if order == "topic":
        return f["topic"].replace("_", " ").capitalize()
    return ""


def has_part(d: dict, key: str) -> bool:
    """Is there anything for this part to say? The others are written whatever the analysis found."""
    if key == "general":
        return bool(d["general"])
    if key == "aside":
        return bool(d["not_applicable"] or d["laws_out"] or d["profile"])
    if key == "undetermined":
        return bool(d["undetermined"])
    return True


def written(d: dict) -> list[str]:
    """The parts a report is written with after its front page, in their order."""
    return [k for k in [*d["parts"], "method"] if has_part(d, k)]


def how_to_read(d: dict) -> list[tuple[tuple[str, str], list[tuple[str, str]]]]:
    """The two tables of the page that says how the report is read: its parts, and a finding."""
    parts = wording.how_sections(written(d), d["numbers"], bool(d.get("guide")), bool(d["uncertain"]))
    return [(wording.HOW_SECTIONS, parts), (wording.HOW_FINDING, wording.how_finding(bool(d.get("n_looked_all"))))]


def collect(con, eia_id: int, settings: dict | None = None) -> dict:
    settings = settings or load_settings()
    doc = con.execute("SELECT * FROM documents WHERE id=?", (eia_id,)).fetchone()
    every = {r["key"]: r["value"] for r in con.execute(
        "SELECT key, value FROM facts WHERE doc_id=? AND key!='coordinates'", (eia_id,))}
    facts = {k: v for k, v in every.items() if not k.startswith("profile.")}
    profile = [(PROFILE_LABELS[k], every[f"profile.{k}"]) for k in PROFILE_LABELS if f"profile.{k}" in every]
    coords = [(r["value"], r["page"]) for r in con.execute(
        "SELECT value, page FROM facts WHERE doc_id=? AND key='coordinates'", (eia_id,))]
    summ = con.execute("SELECT text FROM summaries WHERE doc_id=?", (eia_id,)).fetchone()
    commit = {c["id"]: dict(c) for c in con.execute("SELECT * FROM commitments WHERE doc_id=?", (eia_id,))}
    rows = con.execute("""SELECT g.*, r.text AS req, r.quote AS rquote, r.section, r.page AS rpage,
                                 r.topic, r.method_own, r.terms_own, d.title AS law, d.standing,
                                 a.applies, a.reason AS applies_why
                          FROM gaps g JOIN requirements r ON r.id=g.req_id
                          JOIN documents d ON d.id=r.doc_id
                          LEFT JOIN applicability a ON a.eia_id=g.eia_id AND a.req_id=g.req_id
                          WHERE g.eia_id=?""", (eia_id,)).fetchall()
    hidden = pdf_text.unseen(doc["relpath"], doc["sha"])      # text of the ESIA that cannot be seen on its pages
    findings = []
    for r in rows:
        f = dict(r)
        f["evidence"] = [commit[i] for i in json.loads(r["commitment_ids"] or "[]") if i in commit]
        if f["method"] == "report":          # looked up in the report's text: the passage quoted is the evidence
            f["evidence"] = [{"quote": f["quote"], "page": f["page"], "text": ""}] if f["quote"] else []
            f["looked"] = json.loads(f["looked"] or "[]")
        for e in f["evidence"]:
            e["unseen"] = pdf_text.quotes_unseen(e.get("quote"), e.get("page"), hidden)
        f["unseen"] = any(e["unseen"] for e in f["evidence"])
        f["guide"] = f["standing"] == GUIDANCE
        f["uncertain"] = f["applies"] == "unclear"       # compared although it could not be decided whether it applies
        findings.append(f)
    order = (settings.get("report") or {}).get("finding_order")
    order = order if order in FINDING_ORDERS else FINDING_ORDERS[0]
    findings = in_order(findings, order)
    # What comes of a guideline or a standard is kept apart from what the laws require: it has a
    # part of its own in the report and figures of its own, and is in none of the figures for the laws.
    # So is what was found on requirements it could not be decided about.
    every = findings
    doubtful = [f for f in every if f["uncertain"]]
    guided = [f for f in every if f["guide"] and not f["uncertain"]]
    findings = [f for f in every if not f["guide"] and not f["uncertain"]]
    tally_of = lambda guide: {k: sum(1 for f in doubtful if f["guide"] == guide and f["status"] == k) for k in STATUS_ORDER}
    apart = lambda r: dict(r, guide=r["standing"] == GUIDANCE)
    na_all = [apart(r) for r in con.execute("""SELECT a.reason, a.applies, r.text AS req, r.section, r.topic, d.title AS law, d.standing
        FROM applicability a JOIN requirements r ON r.id=a.req_id JOIN documents d ON d.id=r.doc_id
        WHERE a.eia_id=? AND a.applies='no' ORDER BY d.title, r.id""", (eia_id,))]
    na = [n for n in na_all if not n["reason"].startswith(LAW_PREFIX)]      # clause-level
    laws_out: dict[str, dict] = {}                                          # whole laws
    for n in na_all:
        if n["reason"].startswith(LAW_PREFIX):
            e = laws_out.setdefault(n["law"], {"law": n["law"], "reason": n["reason"][len(LAW_PREFIX):], "n": 0,
                                               "guide": n["guide"]})
            e["n"] += 1
    regs = [dict(r) for r in con.execute(
        "SELECT DISTINCT d.title, d.sha, d.relpath, d.standing FROM requirements r JOIN documents d ON d.id=r.doc_id "
        "JOIN applicability a ON a.req_id=r.id WHERE a.eia_id=? ORDER BY d.title", (eia_id,))]
    counts = {k: sum(1 for f in findings if f["status"] == k) for k in STATUS_ORDER}
    n_looked = sum(1 for f in findings if f["method"] == "report")      # not compared with commitments
    counts["n/a"] = sum(1 for n in na_all if not n["guide"])
    undetermined = [apart(r) for r in con.execute("""SELECT a.reason, r.id AS req_id, r.text AS req, r.section, r.topic, r.page AS rpage, d.title AS law, d.standing
        FROM applicability a JOIN requirements r ON r.id=a.req_id JOIN documents d ON d.id=r.doc_id
        WHERE a.eia_id=? AND a.applies='unclear' AND COALESCE(r.scope,'esia')!='general'
        ORDER BY d.title, r.id""", (eia_id,))]
    unclear = sum(1 for u in undetermined if not u["guide"])
    # General compliance duties of the laws that apply: one block, not one finding each.
    general: dict[str, dict] = {}
    for r in con.execute("""SELECT r.text AS req, r.section, r.page AS rpage, d.title AS law, d.standing
        FROM applicability a JOIN requirements r ON r.id=a.req_id JOIN documents d ON d.id=r.doc_id
        WHERE a.eia_id=? AND a.applies!='no' AND r.scope='general' ORDER BY d.title, r.id""", (eia_id,)):
        general.setdefault(r["law"], {"law": r["law"], "items": [], "guide": r["standing"] == GUIDANCE})["items"].append(dict(r))
    n_general = sum(len(g["items"]) for g in general.values() if not g["guide"])
    # How the selected laws were narrowed down (for the method section), and the guidelines and standards.
    selected, idle, unscreened = _laws_of(con, eia_id)

    def funnel_of(ids):
        out = {"extracted": 0, "authority": 0, "outside": 0}
        if ids:
            q = ",".join("?" * len(ids))
            out["extracted"] = con.execute(f"SELECT COUNT(*) FROM requirements WHERE doc_id IN ({q})", ids).fetchone()[0]
            out["authority"] = con.execute(f"SELECT COUNT(*) FROM requirements WHERE doc_id IN ({q}) AND addressee='authority'", ids).fetchone()[0]
            out["outside"] = con.execute(f"SELECT COUNT(*) FROM requirements WHERE doc_id IN ({q}) AND addressee!='authority' AND scope='outside'", ids).fetchone()[0]
        return out

    reg_ids = [x["id"] for x in selected if not x["guide"]]
    funnel = funnel_of(reg_ids)
    guide_ids = [x["id"] for x in selected if x["guide"]]
    guide = None
    if guide_ids:
        guide = {"findings": guided, "selected": len(guide_ids), **funnel_of(guide_ids),
                 "counts": {k: sum(1 for f in guided if f["status"] == k) for k in STATUS_ORDER},
                 "na": sum(1 for n in na_all if n["guide"]), "unclear": sum(1 for u in undetermined if u["guide"]),
                 "uncertain": tally_of(True),
                 "general": sum(len(g["items"]) for g in general.values() if g["guide"])}
    # Complete and current? Not if applicable requirements were never compared (the model
    # left them out), or if the "analysis finished" mark is gone because a law or the
    # report itself was read again afterwards.
    pending = con.execute("""SELECT COUNT(*) FROM applicability a JOIN requirements r ON r.id=a.req_id
        WHERE a.eia_id=? AND a.applies='yes' AND COALESCE(r.scope,'esia')!='general'
          AND NOT EXISTS (SELECT 1 FROM gaps g WHERE g.eia_id=a.eia_id AND g.req_id=a.req_id)""", (eia_id,)).fetchone()[0]
    finished = con.execute("SELECT 1 FROM step_state WHERE doc_id=? AND step='gap'", (eia_id,)).fetchone() is not None
    incomplete = ""
    if pending or unscreened or not finished:
        why = (f"{pending} applicable requirements have not been compared yet." if pending else
               "A law was removed or read again, or the report was read again, after this analysis, or the analysis "
               "was interrupted, so some laws may be missing from it.")
        incomplete = f"This analysis is not complete. {why} Run the analysis again before relying on this report."
    assessed = len(findings)
    cov = (counts["covered"] + 0.5 * counts["partial"]) / assessed * 100 if assessed else 0.0
    # How the pages were read: scanned pages read by OCR or by a model, pages that could not be read, and
    # laws whose text was made by OCR when the paper was scanned.
    by = pdf_text.read_by()
    reading = pdf_text.reading(pdf_text.page_states(doc["relpath"], doc["sha"]), by)
    # Were the scanned pages read the same way when this was analysed? If the reader was
    # changed since, the pages listed here are not the ones the findings were made from.
    then = con.execute("SELECT sha FROM step_state WHERE doc_id=? AND step='commitments'", (eia_id,)).fetchone()
    was = re.search(r":(ocr:\w+)$", (then["sha"] if then else "") or "")
    if then and not incomplete and (was.group(1) if was else "") != pdf_text.ocr_mark(doc["sha"]):
        incomplete = ("This analysis is out of date. The scanned pages of the report are read differently now than "
                      "when it was analysed (see Settings, “Scanned pages”), so what is said here about the pages "
                      "that were read does not describe it. Run the analysis again before relying on this report.")
    # Was the model instructed in GRETA's standard words? The analysis notes the user's own
    # wordings when it reaches the comparison (`Pipeline._note_wording`).
    noted = con.execute("SELECT sha FROM step_state WHERE doc_id=? AND step='wording'", (eia_id,)).fetchone()
    try:
        own = json.loads(noted["sha"]) if noted and noted["sha"] else {}
    except ValueError:
        own = {}
    own = own if isinstance(own, dict) else {}
    if finished and not incomplete and own != instructions.state():       # another wording, or another language
        incomplete = wording.INSTRUCTIONS_CHANGED_SINCE
    # Statements that only repeat a law are no evidence. An analysis made before GRETA looked for
    # them may still rest findings on them: it is out of date.
    law_words = lawtext.in_folder(con)
    repeats = {i for i, c in commit.items() if law_words.holds(c["quote"])}
    rests = any(law_words.holds(f["quote"]) if f["method"] == "report"
                else repeats & set(json.loads(f["commitment_ids"] or "[]")) for f in every)
    if rests and not incomplete:
        incomplete = wording.LAW_WORDS_SINCE
    scanned_laws = []
    for r in regs:
        law = pdf_text.reading(pdf_text.page_states(r["relpath"], r["sha"]), by)
        if law["pages"] and law["scan"] + len(law["ocr"]) >= 0.5 * law["pages"]:
            scanned_laws.append(r["title"])
    code = own.get("language", lang.DEFAULT)
    documents = _documents(con, dict(doc), reading, [x["id"] for x in selected], {x["law"] for x in idle},
                           lang.get(code), by)
    roles, assumed = _model_roles(con, eia_id, [x["id"] for x in selected], settings, by if reading["ocr"] else "")
    chosen = report_parts(settings)              # the parts of the report as set up, in their order
    d = {"doc": dict(doc), "documents": documents, "contents": _contents(dict(doc), reading, settings), "facts": facts, "profile": profile, "coords": coords, "summary": summ["text"] if summ else "",
            "findings": findings, "n_looked": n_looked,
            "guide": guide,                 # what came of the guidelines and standards; None when none was selected
            "n_looked_all": sum(1 for f in every if f["method"] == "report"), "n_compared_all": len(every),
            "n_selected": len(reg_ids), "idle": idle,
            "language": own.get("language", lang.DEFAULT),                      # as it was when this was analysed
            "finding_order": order,
            "n_own_method": sum(1 for f in every if f["method_own"]),
            "n_own_words": sum(1 for f in every if f["terms_own"] and f["method"] == "report"), "n_doubt": sum(1 for f in every if f["doubt"]), "not_applicable": na, "laws_out": list(laws_out.values()), "regs": regs, "counts": counts,
            "unclear": unclear, "undetermined": undetermined,
            "uncertain": doubtful, "uncertain_counts": tally_of(False),      # findings on the undetermined
            "general": list(general.values()), "n_general": n_general, "incomplete": incomplete, "funnel": funnel, "coverage": cov, "n_commitments": len(commit),
            "law_word_pages": [commit[i]["page"] for i in sorted(repeats)],
            "unseen_pages": sorted(hidden), "n_unseen": sum(1 for f in every if f["unseen"]),
            "reading": reading, "scanned_laws": scanned_laws, "own_instructions": [k for k in instructions.ORDER if k in own],
            "settings": settings, "date": dt.date.today().isoformat(),
            "model_roles": roles, "models_assumed": assumed,
            "parts": chosen, "numbers": wording.section_numbers(chosen)}
    # those chosen away that would have had something to say; the report names them
    d["left_out"] = [k for k in parts_in_order((settings.get("report") or {}).get("parts"))
                     if k != "about" and k not in chosen and has_part(d, k)]
    return d


# The steps a model does, with its role: on each law, and on the ESIA report.
LAW_WORK = (("requirements", "extract"), ("scope", "reason"), ("method", "reason"))
ESIA_WORK = (("commitments", "extract"), ("facts", "extract"), ("summary", "reason"), ("applicability", "reason"),
             ("gap", "reason"))
ROLES = ("extract", "reason", "ocr")


def _model_roles(con, eia_id: int, law_ids: list[int], settings: dict, reader: str) -> tuple[list[tuple], bool]:
    """The models of a report, (name, what it did, provider, address) for each, and whether any of them
    is only assumed. The model of a step is noted as the step is done (`db.note_model`); for work done
    without a note, by an earlier GRETA, the one chosen now is named."""
    llm = settings["llm"]
    now = (llm.get("provider", ""), llm.get("base_url", ""))
    found: dict[tuple, set] = {}
    assumed = False
    work = [(i, *w) for i in law_ids for w in LAW_WORK] + [(eia_id, *w) for w in ESIA_WORK]
    for doc_id, step, role in work:
        noted = noted_model(con, doc_id, step)
        if noted is None:
            if not con.execute("SELECT 1 FROM step_state WHERE doc_id=? AND step=?", (doc_id, step)).fetchone():
                continue                                   # not done
            noted, assumed = [role, *now, model_for(settings, role)], True
        role, provider, address, name = noted
        found.setdefault((name, provider, address), set()).add(role)
    if not found:                                          # nothing done yet
        for role in ("extract", "reason"):
            found.setdefault((model_for(settings, role), *now), set()).add(role)
    if reader:                                             # a reading by another reader makes the report out of date
        found.setdefault((reader, *now), set()).add("ocr")
    models = [(name, [x for x in ROLES if x in did], provider, address)
              for (name, provider, address), did in found.items() if name]
    return sorted(models, key=lambda m: ROLES.index(m[1][0])), assumed


def models_text(d: dict, details=None) -> list[str]:
    """A paragraph on each model of the report (section 7). `details` asks the service about a
    model (llm.model_details); it is asked once per report, when the report is written, and only
    of the service chosen under Settings."""
    from urllib.parse import urlparse
    from . import llm
    s = d["settings"]["llm"]
    ask = details or llm.model_details
    out = []
    for name, roles, provider, address in d["model_roles"]:
        local = (urlparse(address or "").hostname or "").lower() in ("localhost", "127.0.0.1", "::1")
        here = (provider, address) == (s.get("provider", ""), s.get("base_url", ""))
        out.append(wording.model_paragraph(name, roles, provider, local, ask(s, name) if here else None, asked=here))
    return out


def _contents(esia: dict, reading: dict, settings: dict) -> dict | None:
    """What a model counted on the pages of the ESIA report (`contents`); None when none were."""
    model, pages = contents.kept(esia["sha"], settings)
    t = contents.totals(pages)
    return {"model": model, "pages": reading["pages"], **t} if t["counted"] else None


def _contents_rows(c: dict) -> list[list[str]]:
    return [[label, wording.num(c[kind]), wording.page_share(c[f"{kind}_pages"], c["counted"])]
            for kind, label in wording.CONTENTS_ROWS]


def _documents(con, esia: dict, reading: dict, law_ids: list[int], idle: set[str], language, by: str) -> list[dict]:
    """The account of each document of the analysis (section 7): the ESIA report, then the laws,
    guidelines and standards it was made against. Each: title, what it was read as, the pages
    read, what was found, and notes for the reviewer — what GRETA otherwise says only while it
    runs (a law that reads like a guideline, a document in another language than the one chosen)
    and what it knows of the pages. `language` is the one the analysis was made in."""
    out = []

    def notes(d, r, kind, n):
        step = "commitments" if kind == "eia" else "requirements"
        read = con.execute("SELECT 1 FROM step_state WHERE doc_id=? AND step=?", (d["id"], step)).fetchone()
        pages = pdf_text.load_pages(d["relpath"], d["sha"]) if not d["scanned"] else []
        text = " ".join(pages[:12])
        looks = lang.guess(text) if text else None
        is_law = kind == "law"
        return wording.doc_notes(
            unreadable=bool(d["scanned"]), left_out=r["unsure"] + r["not_read"], kind=kind, poor_read=wording.poor(r),
            scanned=kind != "eia" and bool(r["pages"]) and r["scan"] + len(r["ocr"]) >= 0.5 * r["pages"],
            advice=extract.reads_as_guidance(pages, language) if is_law and pages else None,
            looks=lang.get(looks).name if looks and looks != language.code else "", chosen=language.name,
            nothing=bool(read) and not d["scanned"] and n == 0,        # read, and nothing in it: not merely not read yet
            idle=d["title"] in idle, unseen=sorted(pdf_text.unseen(d["relpath"], d["sha"])))

    n = con.execute("SELECT COUNT(*) FROM commitments WHERE doc_id=?", (esia["id"],)).fetchone()[0]
    out.append({"title": esia["title"], "read_as": wording.READ_AS["eia"], "pages": wording.doc_pages(reading),
                "found": wording.doc_found("eia", n), "notes": notes(esia, reading, "eia", n)})
    if law_ids:
        q = ",".join("?" * len(law_ids))
        for d in con.execute(f"SELECT * FROM documents WHERE id IN ({q}) ORDER BY title", law_ids).fetchall():
            d = dict(d)
            r = pdf_text.reading(pdf_text.page_states(d["relpath"], d["sha"]), by)
            kind = "guidance" if d["standing"] == GUIDANCE else "law"
            n = con.execute("SELECT COUNT(*) FROM requirements WHERE doc_id=?", (d["id"],)).fetchone()[0]
            compared = con.execute("SELECT COUNT(*) FROM gaps g JOIN requirements r ON r.id=g.req_id "
                                   "WHERE g.eia_id=? AND r.doc_id=?", (esia["id"], d["id"])).fetchone()[0]
            out.append({"title": d["title"], "read_as": wording.READ_AS[kind], "pages": wording.doc_pages(r),
                        "found": wording.doc_found(kind, n, compared), "notes": notes(d, r, kind, n)})
    return out


def _laws_of(con, eia_id: int) -> tuple[list[dict], list[dict], int]:
    """The laws, guidelines and standards an analysis was made against (id, and `guide` for one
    that is not a law); those of them from which nothing was compared with the report, each with
    where its requirements went; and how many requirements have never been screened for this report.

    The laws are those noted by the analysis (`Pipeline._note_laws`) and those that have
    requirements screened for the report: an analysis made before the note has only the latter."""
    noted = con.execute("SELECT sha FROM step_state WHERE doc_id=? AND step='laws'", (eia_id,)).fetchone()
    try:
        chosen = {(i, path) for i, path in json.loads(noted["sha"])} if noted and noted["sha"] else set()
    except (ValueError, TypeError):
        chosen = set()
    screened = {r[0] for r in con.execute(
        "SELECT DISTINCT r.doc_id FROM applicability a JOIN requirements r ON r.id=a.req_id WHERE a.eia_id=?", (eia_id,))}
    compared = {r[0] for r in con.execute(
        "SELECT DISTINCT r.doc_id FROM gaps g JOIN requirements r ON r.id=g.req_id WHERE g.eia_id=?", (eia_id,))}
    laws = [r for r in con.execute("SELECT id, title, relpath, standing FROM documents WHERE kind='regulation' ORDER BY title")
            if r["id"] in screened or (r["id"], r["relpath"]) in chosen]
    idle, unscreened = [], 0
    for law in laws:
        if law["id"] in compared:
            continue
        went = dict.fromkeys(wording.IDLE_KINDS, 0)
        for r in con.execute("""SELECT r.addressee, r.scope, a.applies, a.reason FROM requirements r
                LEFT JOIN applicability a ON a.req_id=r.id AND a.eia_id=? WHERE r.doc_id=?""", (eia_id, law["id"])):
            if r["addressee"] == "authority":
                kind = "authority"
            elif r["scope"] == "outside":
                kind = "outside"
            elif r["applies"] == "no":
                kind = "law" if (r["reason"] or "").startswith(LAW_PREFIX) else "na"
            elif r["applies"] is not None and r["scope"] == "general":
                kind = "general"
            elif r["applies"] == "unclear":
                kind = "unclear"
            else:
                kind = "pending"
                unscreened += r["applies"] is None
            went[kind] += 1
        idle.append({"law": law["title"], "went": went, "guide": law["standing"] == GUIDANCE})
    return [{"id": law["id"], "guide": law["standing"] == GUIDANCE} for law in laws], idle, unscreened


def default_path(d: dict, ext: str) -> Path:
    """One file per ESIA document — the id keeps two reports on the same project apart."""
    name = re.sub(r"[^A-Za-z0-9 _.-]+", "", project_title(d)).strip()[:70] or "report"
    return REPORTS_DIR / f"GAP report - {name} [{d['doc']['id']}].{ext}"


def project_title(d: dict) -> str:
    return d["facts"].get("project_name") or d["facts"].get("document_title") or d["doc"]["title"]


def _logo(org: dict) -> Path | None:
    return logo_file(org)


GENERAL_INTRO = ("The laws that apply to this project also contain duties that no ESIA report answers, because "
                 "they bind the proponent whatever the report says or arise only if something happens later: to "
                 "cooperate with the authorities (allow inspection, produce records), to obey orders and notices if "
                 "any are issued, to bear the cost if damage occurs, and rules on what applications and licences must "
                 "contain. They were not compared item by item. A reviewer may want one general commitment to "
                 "comply with each law.")
ASIDE_INTRO = ("These requirements were screened out because the project's activities do not trigger them. "
               "Review the reasons — a wrong exclusion is itself a gap.")
PROFILE_INTRO = ("What the report says the project does and uses. The screening relied on these characteristics: if "
                 "one of them is wrong, requirements may have been set aside, or kept, wrongly.")


def _gen_src(i) -> str:
    return f"{i['section'] + ', ' if i['section'] else ''}p.{i['rpage']}"


_HA = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(ha|hectares?)\b(?!\s*\(?[^)]{0,20}km)", re.I)


def with_km2(text: str) -> str:
    """Areas in hectares are always followed by km² in parentheses."""
    def add(m):
        km2 = float(m.group(1).replace(",", "")) / 100
        return f"{m.group(0)} ({km2:,.3g} km²)" if km2 < 1000 else f"{m.group(0)} ({km2:,.0f} km²)"
    return _HA.sub(add, text or "")


def statuses_text(d: dict) -> str:
    """What the three statuses mean, with their figures."""
    c = d["counts"]
    compared = c["covered"] + c["partial"] + c["missing"]
    looked = d.get("n_looked", 0)
    if looked and looked == compared:          # nothing was compared with commitments: say what was done
        return wording.looked_statuses(c)
    return (f"Covered ({c['covered']}): the report contains a commitment, or a statement that the thing is already "
            f"in place, that answers the requirement. "
            f"Partial ({c['partial']}): a related commitment exists but leaves out part of what the law asks, or is "
            f"too vague to hold the proponent to. Missing ({c['missing']}): no commitment on the matter was found; "
            f"the matter may still be handled in a permit or another document, so each one is a question to the "
            f"proponent rather than proof of non-compliance.")


def finding_caveats(d: dict) -> list[str]:
    """What the reader has to know to take the findings for what they are."""
    out = []
    if d.get("n_looked_all", d.get("n_looked", 0)):
        out.append(wording.looked_caveat(d["numbers"]))
    if d.get("n_doubt"):
        out.append(wording.doubt_note(d["n_doubt"]))
    return out


def page_caveats(d: dict, here: bool = False) -> list[str]:
    """What the reader has to know about the pages and the instructions. `here`: said in the method
    section itself, which lists what was read."""
    out = []
    unread = wording.unread_caveat(d["reading"])
    if unread and not here:
        out.append(f"{unread} {wording.section(d['numbers'], 'method').capitalize()} lists what was read.")
    by_model = wording.model_read_note(d["reading"])
    if by_model:
        out.append(by_model + " Such a page is marked “scanned page” where a finding quotes it.")
    unseen = wording.unseen_caveat(d.get("unseen_pages", []), d.get("n_unseen", 0))
    if unseen:
        out.append(unseen)
    own = wording.own_instructions_note(d.get("own_instructions") or [])
    if own:
        out.append(own)
    return out


def coverage_text(d: dict) -> str:
    c = d["counts"]
    return (f"Indicative coverage is {d['coverage']:.0f}% (covered = 1, partial = ½, of "
            f"{c['covered'] + c['partial'] + c['missing']}). It shows how much of the applicable law the report speaks "
            f"to, not how well the project will perform, and it depends on which laws were selected for the run.")


def glance_text(d: dict) -> list[str]:
    """Plain-language reading of the result: where the total comes from, what
    the statuses mean, and where the gaps concentrate."""
    c, fu, fs, n = d["counts"], d["funnel"], d["findings"], d["numbers"]
    compared = c["covered"] + c["partial"] + c["missing"]
    n_laws = d["n_selected"]
    listed = wording.section(n, "general")
    p1 = (f"The total of {compared} requirements is what remains of the {fu['extracted']} requirements extracted from "
          f"the {n_laws} selected laws after four filters: {fu['authority']} bind only authorities, {fu['outside']} are "
          f"administrative duties an ESIA is not expected to answer (fees, formalities), {c['n/a']} do not apply to "
          f"this project, and {d['n_general']} are general or conditional duties"
          f"{f' listed once in {listed}' if listed else ', which this report does not list'}. "
          f"{wording.undetermined_further(d['unclear'], d['uncertain_counts'], n)} "
          + wording.compared_how(compared, d.get("n_looked", 0), d["n_commitments"]))
    gaps = [f for f in fs if f["status"] != "covered"]
    g = d.get("guide")
    laws = bool(n_laws or not g)               # a review against guidelines and standards only has no figures for laws
    out = [p1, statuses_text(d)] if laws else [wording.NO_LAWS]
    if d["idle"]:
        out.insert(1, wording.nothing_compared_note([x["law"] for x in d["idle"]], n_laws + (g["selected"] if g else 0),
                                                    bool(g), n))
    out += finding_caveats(d)
    if gaps:
        high = [f for f in gaps if f["severity"] == "high"]
        def top(key, most=3):
            cnt: dict[str, int] = {}
            for f in gaps:
                cnt[f[key]] = cnt.get(f[key], 0) + 1
            return sorted(cnt.items(), key=lambda kv: -kv[1])[:most]
        by_law = "; ".join(f"{k} ({v})" for k, v in top("law"))
        topics = ", ".join(f"{k.replace('_', ' ')} ({v})" for k, v in top("topic"))
        out.append(f"Of the {len(gaps)} missing or partial requirements, {len(high)} are rated high severity (a "
                   f"missing permit, or risk of serious or irreversible harm) and should be read first. Most gaps "
                   f"come from: {by_law}. The topics with most gaps are {topics}.")
    if laws:
        out.append(coverage_text(d))
    if g:
        out.append(wording.guide_glance(g, n))
    return out + page_caveats(d)


def findings_headings(d: dict) -> tuple[str, str, str]:
    """The three headings of the findings. "No commitment found" is not said of a requirement
    that was looked up in the report's text."""
    n = d["numbers"]["findings"]
    missing = (f"{n}.1 Missing — not found in the report" if d.get("n_looked")
               else f"{n}.1 Missing — no commitment found")
    return missing, f"{n}.2 Partially addressed", f"{n}.3 Covered"


def cover_intro(d: dict) -> str:
    looked = d.get("n_looked_all", d.get("n_looked"))
    if "findings" not in d["parts"]:             # a report without the findings does not promise a list of them
        return ("This report is on a comparison of what the law requires of the project with what the ESIA commits to"
                f"{' and contains' if looked else ''}.")
    if not looked:
        return COVER_INTRO
    return ("This report compares what the law requires of the project with what the ESIA commits to and contains, "
            "and lists the requirements the ESIA does not answer, or answers only in part.")


def steps_text(d: dict) -> str:
    """Method section: what was done, step by step, numbered as on the Analysis tab."""
    n = wording.STEP_NUMBER
    return (f"Steps, numbered as in GRETA: ({n['law_scans']}) pages of the regulations that are only a picture of text "
            f"read; ({n['requirements']}) requirements extracted from the regulations; ({n['scope']}) these sorted into "
            f"ESIA matters, general or conditional duties, or neither; ({n['esia_scans']}) such pages of the report read; "
            f"({n['commitments']}) commitments, and statements that something is already in place, extracted from the "
            f"report; ({n['facts']}) project facts; ({n['summary']}) summary; ({n['applicability']}) requirements screened "
            f"for applicability, and those set aside looked at once more in the report's own text; ({n['gap']}) "
            "requirements compared with the most similar commitments and statements in the report by an AI model. "
            "This report was then written. Quotes are verified against the source text."
            + (" " + wording.looked_method(d["n_looked_all"]) if d.get("n_looked_all") else ""))


def source_line(d: dict, f) -> tuple[str, str]:
    """Where a requirement of the findings comes from (law and place) and, in a report where
    something was looked up in the text, how this finding was arrived at ('' otherwise)."""
    src = f"{f['law']}{', ' + f['section'] if f['section'] else ''}, p.{f['rpage']}"
    return src, (wording.checked_by(f["method"]) if d.get("n_looked_all") else "")


def limits_text(d: dict) -> list[str]:
    """Method section: the reviewer's own choices, and how far the ways of checking have been tried."""
    code = d.get("language", lang.DEFAULT)
    own = wording.own_choices(d.get("n_own_method", 0), d.get("n_own_words", 0))
    return ([own] if own else []) + wording.tried(code, lang.get(code).name, d.get("n_looked_all", 0),
                                                  d.get("n_compared_all", 0), bool(d.get("guide")))


def status_marks(f) -> str:
    """What stands under the status of a finding: its severity, and a mark for a doubted quote."""
    return (f["severity"] + (f"\n{wording.CHECK_QUOTE}" if f["doubt"] else "")
            + (f"\n{wording.UNSEEN_MARK}" if f.get("unseen") else ""))


def not_compared(d: dict) -> list[dict]:
    """The undetermined requirements without a finding: those of an analysis made before they were
    compared, and any the model left unanswered."""
    done = {f["req_id"] for f in d["uncertain"]}
    return [u for u in d["undetermined"] if u["req_id"] not in done]


def named(title: str, guide: bool) -> str:
    """A document as a table names it: one that is not a law says so."""
    return f"{title} ({wording.GUIDE_MARK})" if guide else title


def funnel_text(d: dict, examples: bool = True) -> list[str]:
    """Method section: how the requirements of the laws were narrowed down, and those of the
    guidelines and standards."""
    fu, g, out = d["funnel"], d.get("guide"), []
    listed = wording.section(d["numbers"], "general")
    general = (f"general or conditional duties listed in {listed} without comparison" if listed else
               "general or conditional duties, which are not compared and are not listed in this report")
    if d["n_selected"] or not g:
        out.append(f"From the selected laws {fu['extracted']} requirements were extracted. {fu['authority']} bind only "
                   f"authorities and {fu['outside']} are operational or administrative duties an ESIA is not expected "
                   f"to answer{' (fees, formalities, trade rules)' if examples else ''}; these were left out. Of the rest, "
                   f"{d['counts']['n/a']} were set aside as not applicable to this project, {d['unclear']} are "
                   f"undetermined{wording.uncertain_note(d['uncertain_counts'])} and {d['n_general']} are {general}.")
    if g:
        out.append(wording.guide_method(g, d["numbers"]))
    return out


def laws_text(d: dict) -> list[str]:
    """Method section: the laws something was compared from, the guidelines and standards, and
    the selected documents nothing was compared from. The last begin at `wording.IDLE_HEADING`."""
    idle = {x["law"] for x in d["idle"]}
    used = [r["title"] for r in d["regs"] if r["title"] not in idle and r["standing"] != GUIDANCE]
    guides = [r["title"] for r in d["regs"] if r["title"] not in idle and r["standing"] == GUIDANCE]
    out = ["Regulations used: " + ("; ".join(used) or "—")]
    if guides:
        out.append(wording.GUIDES_USED + "; ".join(guides))
    if d["idle"]:
        out.append(wording.IDLE_HEADING)
        out += [wording.idle_law(named(x["law"], x["guide"]), x["went"], d["numbers"]) for x in d["idle"]]
    return out


def moved_to_method(d: dict) -> list[str]:
    """What the result at a glance would have said and no report goes without, for a report that
    is set up without that part."""
    if "result" in d["parts"]:
        return []
    laws = bool(d["n_selected"] or not d.get("guide"))
    return (([statuses_text(d), coverage_text(d)] if laws else [wording.NO_LAWS])
            + finding_caveats(d) + page_caveats(d, here=True))


def chosen_away(d: dict) -> list[str]:
    """Method section: which parts the report was set up without."""
    note = wording.left_out_note([wording.PART_NAMES[k] for k in d["left_out"]])
    return [note] if note else []


def reading_text(d: dict) -> list[str]:
    """Method section: which pages of the ESIA were read and how, and which laws are scans."""
    r, out = d["reading"], []
    lines = wording.reading_lines(r)
    if lines:
        out.append("What was read of the ESIA. " + " ".join(lines))
    elif r["no_text"]:
        out.append(f"What was read of the ESIA. The report has {r['pages']} pages; {r['typed'] + r['scan']} contain "
                   f"text and were read, {r['no_text']} have no running text (pictures, maps, drawings or blank pages).")
    elif r["pages"]:
        out.append(f"What was read of the ESIA. All {r['pages']} pages contain text and were read.")
    out.append(wording.scanned_laws_note(d["scanned_laws"]))
    out.append(wording.law_words_note(d.get("law_word_pages", [])))
    return [x for x in out if x]


def cover_blocks(d: dict) -> list[tuple[str, list[tuple[str, str]]]]:
    """Front page at a glance: what was reviewed, who reviewed it, the outcome."""
    f, org, c, g = d["facts"], d["settings"]["org"], d["counts"], d.get("guide")
    compared = c["covered"] + c["partial"] + c["missing"]
    idle_guides = sum(1 for x in d["idle"] if x["guide"])
    laws = bool(d["n_selected"] or not g)       # a review against guidelines and standards only: no figures for laws
    place = ", ".join(x for x in (f.get("location"), f.get("district_or_region"), f.get("country")) if x)
    blocks = [
        ("The ESIA under review", [
            ("Project", project_title(d)),
            ("Submitted by (proponent)", f.get("proponent", "")),
            ("Prepared by (consultant)", f.get("consultant", "")),
            ("Date of the ESIA report", f.get("report_date", "")),
            ("Sector", f.get("sector", "")),
            ("Location", place[:160]),
            ("Document reviewed", d["doc"]["title"])]),
        ("The review", [
            ("Reviewing institution", org.get("name", "")),
            ("Department", org.get("department", "")),
            ("Country", org.get("country", "")),
            ("Reviewed by", org.get("prepared_by", "")),
            ("Date of review", d["date"]),
            ("Documents read as", lang.get(d.get("language", lang.DEFAULT)).name),
            ("Compared against", wording.compared_against(d["n_selected"], len(d["idle"]) - idle_guides,
                                                          g["selected"] if g else 0, idle_guides, d["numbers"]))]),
        ("Outcome at a glance", [
            ("Requirements compared", str(compared) if laws else ""),
            ("Covered / partial / missing", f"{c['covered']} / {c['partial']} / {c['missing']}" if laws else ""),
            ("Indicative coverage", f"{d['coverage']:.0f}%" if laws else ""),
            ("Applicability undetermined: covered / partial / missing",
             " / ".join(str(d["uncertain_counts"][k]) for k in ("covered", "partial", "missing")) + " (kept apart)"
             if sum(d["uncertain_counts"].values()) else ""),
            ("Guidelines and standards: covered / partial / missing",
             f"{g['counts']['covered']} / {g['counts']['partial']} / {g['counts']['missing']} (kept apart)" if g else "")]),
    ]
    return [(h, [(k, v) for k, v in rows if v]) for h, rows in blocks]


COVER_ABOUT = ("GRETA (Gap and Risk Evaluation Tool for environmental Assessments) is a tool for reviewers of "
               "environmental and social impact assessments. It reads the selected laws and extracts what they "
               "require of a project, reads the ESIA and extracts what the proponent commits to, and compares the "
               "two with the help of an AI language model. Every finding cites the law and the page in the ESIA so "
               "that it can be checked. The report supports the review; it does not replace the reviewer's "
               "judgement and is not legal advice.")

COVER_INTRO = ("This report compares what the law requires of the project with what the ESIA commits to, "
               "and lists the requirements the ESIA does not answer, or answers only in part.")


EVIDENCE_CHARS = 300
TALLY_GUIDES = "Guidelines and standards (kept apart: not counted in the figures for the laws)"


def _quoted(e) -> str:
    """The report's own words, in quotation marks. What the model made of them (`text`) is never
    shown as a quote: a paraphrase can change a figure or a unit. A cut is marked."""
    quote = " ".join((e.get("quote") or "").split())
    if not quote:                                     # nothing to quote: no quotation marks
        return " ".join(e["text"].split())[:EVIDENCE_CHARS]
    if len(quote) > EVIDENCE_CHARS:
        quote = quote[:EVIDENCE_CHARS].rsplit(" ", 1)[0] + " …"
    return f"“{quote}”"


def _ev_text(f, max_items=QUOTES_SHOWN, scanned=()) -> str:
    """What the ESIA says, with the page. A page whose text was read from a scan says so:
    that is where a misread word is possible, and where the reader should look."""
    page = lambda e: (f"p.{e['page']}" + (", scanned page" if e["page"] in scanned else "")
                      + (f", {wording.UNSEEN_PLACE}" if e.get("unseen") else ""))
    said = "; ".join(f"{_quoted(e)} ({page(e)})" for e in f["evidence"][:max_items])
    return said or wording.looked_on(f.get("looked") or [])


DISCLAIMER = ("This report was produced with AI assistance. Requirements and commitments are "
              "extracted from the uploaded documents and compared automatically; every item cites its "
              "source page but should be verified by a qualified reviewer before it is relied upon. "
              "The report is not legal advice.")


# ===================================================================== PDF
def build_pdf(con, eia_id: int, out: Path | None = None) -> Path:
    from reportlab.graphics.shapes import Drawing, Rect
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib.pagesizes import landscape
    from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepInFrame, KeepTogether, NextPageTemplate, PageBreak,
                                    PageTemplate, Paragraph, Spacer, Table, TableStyle)

    d = collect(con, eia_id)
    org = d["settings"]["org"]
    title = project_title(d)
    out = out or default_path(d, "pdf")
    out.parent.mkdir(parents=True, exist_ok=True)

    ss = getSampleStyleSheet()
    H1 = ParagraphStyle("H1", parent=ss["Heading1"], fontSize=17, spaceBefore=14, spaceAfter=6)
    H2 = ParagraphStyle("H2", parent=ss["Heading2"], fontSize=13, spaceBefore=10, spaceAfter=4)
    B = ParagraphStyle("B", parent=ss["BodyText"], fontSize=10.5, leading=14, alignment=TA_LEFT)
    S = ParagraphStyle("S", parent=B, fontSize=9, leading=11)
    Sb = ParagraphStyle("Sb", parent=S, fontName="Helvetica-Bold")
    P = lambda t, st=S: Paragraph(escape(str(t)), st)

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 8.5)
        canvas.setFillColor(colors.grey)
        canvas.drawString(18 * mm, 10 * mm, (org.get("report_footer") or org.get("name") or "GAP analysis report")[:110])
        canvas.drawRightString(canvas._pagesize[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
        canvas.restoreState()

    grid = TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey)])
    head_bg = ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#ECEFF1"))

    def table(data, widths):
        t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
        t.setStyle(TableStyle(grid.getCommands() + [head_bg]))
        return t

    story = []
    logo = _logo(org)
    if logo:
        try:
            from reportlab.lib.utils import ImageReader
            w, h = ImageReader(str(logo)).getSize()
            sc = min(55 * mm / w, 25 * mm / h)
            story.append(Image(str(logo), w * sc, h * sc, hAlign="LEFT"))
        except Exception:
            pass
    story += [Spacer(1, 18 * mm),
              Paragraph("GAP Analysis Report", ParagraphStyle("T", parent=ss["Title"], alignment=TA_LEFT, fontSize=27, leading=31)),
              Paragraph("Legal requirements versus ESIA/EIA commitments", ParagraphStyle("st", parent=B, fontSize=13, leading=16, textColor=colors.grey)),
              Spacer(1, 10 * mm), Paragraph(escape(title), ParagraphStyle("pt", parent=ss["Heading1"], fontSize=19))]
    story += [Spacer(1, 3 * mm), Paragraph(cover_intro(d), B)]

    def warning():
        t = Table([[Paragraph(f"<b>Note.</b> {escape(d['incomplete'])}", B)]], colWidths=[170 * mm])
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 1, colors.HexColor("#1E2A2E")),
                               ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#ECEFF1")),
                               ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        return [Spacer(1, 2 * mm), t, Spacer(1, 2 * mm)]

    if d["incomplete"]:
        story += warning()
    for head, rows in cover_blocks(d):
        t = Table([[P(a, Sb), P(b, S)] for a, b in rows], colWidths=[50 * mm, 120 * mm])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey)]))
        story += [Paragraph(head, H2), t]
    numbers = d["numbers"]
    H = lambda key: Paragraph(wording.section_heading(numbers, key), H1)

    # ------------------------------------------------------------ the parts on upright pages
    # What GRETA is and how its report is read, the project overview, and the result at a glance,
    # each on a page of its own: the facts in two columns, the counts in one row, and a page shrunk
    # only if it has more to say than it holds. (Two of them on one page meant shrinking nearly
    # every report until it was hard to read.) The other parts are tables, on landscape pages.
    def about_part():
        flow = [Paragraph("About GRETA", H1), Paragraph(COVER_ABOUT, B), Paragraph(wording.HOW_TO_READ, H2)]
        for heads, rows in how_to_read(d):
            flow += [table([[P(h, Sb) for h in heads]] + [[P(a, Sb), P(b, S)] for a, b in rows], [46, 124]),
                     Spacer(1, 3 * mm)]
        return flow + [Paragraph(escape(wording.ORDER_TEXT[d["finding_order"]]), B), Spacer(1, 1.5 * mm),
                       Paragraph(escape(wording.HOW_PAGES), B)]

    def overview_part():
        flow = [H("overview")]
        value = lambda k: with_km2(d["facts"][k]) if k == "area_size" else d["facts"][k]
        wide_keys = ("project_name", "document_title", "purpose", "location")
        wide = [(lbl, value(k)) for k, lbl in FACT_LABELS if k in d["facts"] and k in wide_keys]
        small = [(lbl, value(k)) for k, lbl in FACT_LABELS if k in d["facts"] and k not in wide_keys]
        if d["coords"]:
            wide.append(("Coordinates found", "; ".join(f"{v} (p.{p})" for v, p in d["coords"][:5])))
        rows, spans = [], []
        for lbl, v in wide[:4]:                                   # long values: the full width
            spans.append(("SPAN", (1, len(rows)), (3, len(rows))))
            rows.append([P(lbl, Sb), P(v, S), "", ""])
        for a in range(0, len(small), 2):                         # short values: two to a row
            pair = small[a:a + 2] + [("", "")]
            rows.append([P(pair[0][0], Sb), P(pair[0][1], S), P(pair[1][0], Sb), P(pair[1][1], S)])
        for lbl, v in wide[4:]:
            spans.append(("SPAN", (1, len(rows)), (3, len(rows))))
            rows.append([P(lbl, Sb), P(v, S), "", ""])
        if rows:
            t = Table(rows, colWidths=[36 * mm, 49 * mm, 36 * mm, 49 * mm])
            t.setStyle(TableStyle(grid.getCommands() + spans))
            flow.append(t)
        return flow + [Paragraph("Summary", H2),
                       Paragraph(escape(with_km2(d["summary"]) or "No summary available."), B)]

    def tally(c, na, unclear, general, bar=True):
        """The counts in one row, under a bar that shows their shares."""
        compared = sum(c[k] for k in ("covered", "partial", "missing"))
        dr = Drawing(170 * mm, 11 * mm if bar else 1 * mm)
        x = 0
        for k in ("covered", "partial", "missing") if bar else ():
            w = 170 * mm * c[k] / max(compared, 1)
            if w:
                dr.add(Rect(x, 2 * mm, w, 8 * mm, fillColor=colors.HexColor(STATUS_COLORS[k]), strokeColor=colors.white))
            x += w
        heads = ["Covered", "Partial", "Missing", "Total compared", "Not applicable", "Undetermined", "General / conditional"]
        nums = [c["covered"], c["partial"], c["missing"], compared, na, unclear, general]
        t = Table([[P(h, Sb) for h in heads], [P(n, Sb if i == 3 else S) for i, n in enumerate(nums)]],
                  colWidths=[w * mm for w in (22, 20, 21, 24, 25, 31, 27)])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#ECEFF1")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                               ("LINEAFTER", (3, 0), (3, -1), 0.75, colors.HexColor("#1E2A2E"))]))
        return [dr, t]

    def result_part():
        c, g = d["counts"], d.get("guide")
        flow = [H("result")]
        if d["n_selected"] or not g:
            flow += tally(c, c["n/a"], d["unclear"], d["n_general"])
        if g:           # under the figures for the laws and apart from them; alone when no law was selected
            flow += [Spacer(1, 1.5 * mm), Paragraph(TALLY_GUIDES, Sb),
                     *tally(g["counts"], g["na"], g["unclear"], g["general"], bar=not d["n_selected"])]
        flow += [Paragraph(wording.right_of_line(numbers, bool(d["uncertain"])), S), Spacer(1, 2 * mm)]
        if d["incomplete"]:
            flow += warning()
        for para in glance_text(d):
            flow += [Paragraph(escape(para), B), Spacer(1, 1.5 * mm)]
        return flow

    # ------------------------------------------------------------ the parts that are tables, on landscape pages
    def findings_table(items, heading, intro=""):
        if not items:
            return []
        flow = [Paragraph(heading, H2)]
        if intro:
            flow.append(Paragraph(escape(intro), B))
        data = [[P("Requirement", Sb), P("Status", Sb), P("ESIA says", Sb), P("Assessment", Sb)]]
        groups, last = [], ""             # the rows that name a group
        for f in items:
            group = group_of(d["finding_order"], f)
            if group != last:
                groups.append(len(data))
                data.append([P(group, Sb), "", "", ""])
                last = group
            src, how = source_line(d, f)
            under = " · ".join(x for x in (named(src, f["guide"] and f["uncertain"]), f["topic"].replace("_", " ")) if x)
            if f["uncertain"]:
                how = " — ".join(x for x in (how, wording.why_uncertain(f["applies_why"])) if x)
            data.append([
                [P(f["req"], S), Paragraph(f"<font color='#7F8C8D'>{escape(under)}</font>"
                                           + (f"<br/><font color='#4A5A56'><i>{escape(how)}</i></font>" if how else ""), S)],
                [Paragraph(f"<font color='{STATUS_COLORS[f['status']]}'><b>{f['status'].upper()}</b></font><br/>"
                           + escape(status_marks(f)).replace("\n", "<br/>"), S)],
                P(_ev_text(f, scanned=d["reading"]["ocr"]), S), P(f["rationale"], S)])
        t = table(data, [85, 20, 80, 76])
        t.setStyle(TableStyle([c for r in groups for c in (
            ("SPAN", (0, r), (-1, r)), ("BACKGROUND", (0, r), (-1, r), colors.HexColor("#F4F6F7")),
            ("NOSPLIT", (0, r), (-1, r + 1)))]))          # a heading never stands alone at the foot of a page
        return flow + [t]

    def findings_part():
        flow = [H("findings")]
        for st, head in zip(("missing", "partial", "covered"), findings_headings(d)):
            flow += findings_table([f for f in d["findings"] if f["status"] == st], head)
        if d.get("guide"):      # one table, the missing first: apart from what the laws require
            flow += findings_table(d["guide"]["findings"], wording.guide_heading(numbers), wording.guide_intro(numbers))
        return flow

    def general_part():
        data = [[P("Law", Sb), P("Duty", Sb), P("Source", Sb)]]
        for g in d["general"]:
            for j, i in enumerate(g["items"]):
                data.append([P(named(g["law"], g["guide"]) if j == 0 else "", S), P(i["req"], S), P(_gen_src(i), S)])
        return [H("general"), Paragraph(GENERAL_INTRO, B), table(data, [60, 163, 38])]

    def aside_part():
        flow = [H("aside"), Paragraph(ASIDE_INTRO, B)]
        sub = iter(f"{numbers['aside']}.{i}" for i in (1, 2, 3))
        if d["profile"]:
            flow += [Paragraph(f"{next(sub)} Project characteristics the screening relied on", H2),
                     Paragraph(PROFILE_INTRO, B), Spacer(1, 1 * mm),
                     table([[P("Characteristic", Sb), P("What the report says", Sb)]]
                           + [[P(a, Sb), P(with_km2(b), S)] for a, b in d["profile"]], [70, 191])]
        if d["laws_out"]:
            flow += [Paragraph(f"{next(sub)} Whole laws judged not relevant to this project", H2),
                     table([[P("Law", Sb), P("Requirements", Sb), P("Reason", Sb)]]
                           + [[P(named(l["law"], l["guide"]), S), P(l["n"], S), P(l["reason"], S)] for l in d["laws_out"]],
                           [100, 28, 133])]
        if d["not_applicable"]:
            flow += [Paragraph(f"{next(sub)} Individual requirements", H2),
                     table([[P("Requirement", Sb), P("Source", Sb), P("Reason", Sb)]]
                           + [[P(x["req"], S), P(named(f"{x['law']} {x['section']}", x["guide"]), S), P(x["reason"], S)]
                              for x in d["not_applicable"]], [120, 60, 81])]
        return flow

    def undetermined_part():
        left = not_compared(d)
        flow = [H("undetermined")]
        if d["uncertain"]:
            flow.append(Paragraph(escape(wording.uncertain_intro(numbers)), B))
            flow += findings_table(d["uncertain"], f"Compared, apart from the rest ({len(d['uncertain'])})")
        if left:
            if d["uncertain"]:
                flow.append(Paragraph(wording.NOT_COMPARED_HEADING, H2))
            flow += [Paragraph(escape(wording.NOT_COMPARED_INTRO), B),
                     table([[P("Requirement", Sb), P("Source", Sb), P("Why undetermined", Sb)]]
                           + [[P(x["req"], S), P(named(f"{x['law']} {x['section']}, p.{x['rpage']}", x["guide"]), S),
                               P(x["reason"], S)] for x in left], [120, 60, 81])]
        return flow

    def method_part():
        used = laws_text(d)
        split = used.index(wording.IDLE_HEADING) if d["idle"] else len(used)
        said = lambda paras: [x for para in paras for x in (Paragraph(escape(para), B), Spacer(1, 2 * mm))]
        return [H("method"),
                *said(chosen_away(d) + funnel_text(d)),
                Paragraph(escape(steps_text(d)), B),
                Spacer(1, 2 * mm),
                *said(limits_text(d) + moved_to_method(d) + reading_text(d)),
                *[Paragraph(escape(line), B) for line in used[:split]],
                *([KeepTogether([Paragraph(escape(line), B) for line in used[split:]])]        # the heading stays
                  if d["idle"] else []),                                                       # with its laws
                KeepTogether([                    # the heading never stands alone at the foot of a page
                    Paragraph(wording.DOCS_HEADING, H2), Paragraph(escape(wording.DOCS_INTRO), B), Spacer(1, 1 * mm),
                    table([[P(h, Sb) for h in wording.DOCS_COLUMNS]]
                          + [[P(x["title"], S), P(x["read_as"], S), P(x["pages"], S), P(x["found"], S),
                              Paragraph("<br/>".join(escape(n) for n in x["notes"]) or "—", S)] for x in d["documents"]],
                          [72, 30, 32, 36, 91])]),
                *([Spacer(1, 3 * mm), KeepTogether([
                      Paragraph(wording.CONTENTS_HEADING, H2),
                      Paragraph(escape(wording.contents_intro(d["contents"]["model"], d["contents"]["counted"],
                                                              d["contents"]["pages"])), B), Spacer(1, 1 * mm),
                      table([[P(h, Sb) for h in wording.CONTENTS_COLUMNS]]
                            + [[P(v, S) for v in row] for row in _contents_rows(d["contents"])], [181, 40, 40]),
                      Spacer(1, 1 * mm), Paragraph(escape(wording.CONTENTS_LIMITS), B)])] if d["contents"] else []),
                Spacer(1, 3 * mm),
                KeepTogether([Paragraph(wording.MODELS_HEADING, H2),
                              Paragraph(escape(wording.models_intro(d["models_assumed"])), B), Spacer(1, 1 * mm)]),
                *said(models_text(d)),
                Paragraph(escape(wording.produced_with(__version__)), B),
                Spacer(1, 2 * mm), Paragraph(f"<i>{escape(DISCLAIMER)}</i>", B)]

    parts = {"about": about_part, "overview": overview_part, "result": result_part, "findings": findings_part,
             "general": general_part, "aside": aside_part, "undetermined": undetermined_part, "method": method_part}
    upright = True                       # as the front page is
    for key in written(d):
        wide = key not in UPRIGHT
        if wide == upright:              # the pages turn
            story += [NextPageTemplate("landscape" if wide else "portrait"), PageBreak()]
        elif key != "method":            # every part opens a page; the method follows on the tables before it
            story.append(PageBreak())
        story += parts[key]() if wide else [KeepInFrame(170 * mm, 254 * mm, parts[key](), mode="shrink")]
        upright = not wide
    pdf = BaseDocTemplate(str(out), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                          bottomMargin=18 * mm, title=f"GAP report – {title}",
                          author=org.get("prepared_by") or org.get("name") or "GRETA")
    def tpl(name, size):
        fr = Frame(18 * mm, 18 * mm, size[0] - 36 * mm, size[1] - 34 * mm, id=name, leftPadding=0, rightPadding=0)
        return PageTemplate(id=name, frames=[fr], onPage=footer, pagesize=size)
    pdf.addPageTemplates([tpl("portrait", A4), tpl("landscape", landscape(A4))])
    pdf.build(story)
    return out


# ==================================================================== Word
def build_docx(con, eia_id: int, out: Path | None = None) -> Path:
    from docx import Document
    from docx.enum.section import WD_ORIENT, WD_SECTION
    from docx.shared import Mm, Pt, RGBColor

    d = collect(con, eia_id)
    org = d["settings"]["org"]
    title = project_title(d)
    out = out or default_path(d, "docx")
    out.parent.mkdir(parents=True, exist_ok=True)

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    for side in ("left_margin", "right_margin"):
        setattr(sec, side, Mm(18))
    doc.styles["Normal"].font.size = Pt(11)
    for name, size in (("Title", 29), ("Heading 1", 15), ("Heading 2", 14)):    # headings a point above Word's, title three
        doc.styles[name].font.size = Pt(size)
    if org.get("report_footer") or org.get("name"):
        sec.footer.paragraphs[0].text = org.get("report_footer") or org["name"]
    logo = _logo(org)
    if logo:
        try:
            doc.add_picture(str(logo), width=Mm(45))
        except Exception:
            pass
    doc.add_heading("GAP Analysis Report", 0)
    doc.add_paragraph("Legal requirements versus ESIA/EIA commitments")
    doc.add_heading(title, 1)
    doc.add_paragraph(cover_intro(d))
    if d["incomplete"]:
        doc.add_paragraph().add_run(f"Note. {d['incomplete']}").bold = True
    for head, rows in cover_blocks(d):
        doc.add_heading(head, 2)
        for k, v in rows:
            p = doc.add_paragraph()
            p.add_run(f"{k}: ").bold = True
            p.add_run(v)
    numbers = d["numbers"]
    heading = lambda key: doc.add_heading(wording.section_heading(numbers, key), 1)
    colors_ = {"missing": RGBColor(0xC0, 0x39, 0x2B), "partial": RGBColor(0xB0, 0x80, 0x00),
               "covered": RGBColor(0x2E, 0x8B, 0x57)}

    def grid(headers, rows):
        t = doc.add_table(rows=1, cols=len(headers))
        t.style = "Light Grid"
        for i, h in enumerate(headers):
            t.rows[0].cells[i].text = h
        for row in rows:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = str(v)

    def about_part():
        doc.add_heading("About GRETA", 1)
        doc.add_paragraph(COVER_ABOUT)
        doc.add_heading(wording.HOW_TO_READ, 2)
        for heads, rows in how_to_read(d):
            t = doc.add_table(rows=0, cols=2)
            t.style = "Light List"
            for row in (heads, *rows):
                cells = t.add_row().cells
                for cell, text, width in zip(cells, row, (46, 128)):
                    cell.width = Mm(width)
                    cell.paragraphs[0].add_run(text).font.size = Pt(9.5)
            doc.add_paragraph()
        doc.add_paragraph(wording.ORDER_TEXT[d["finding_order"]])
        doc.add_paragraph(wording.HOW_PAGES)

    def overview_part():
        heading("overview")
        t = doc.add_table(rows=0, cols=2)
        t.style = "Light List"
        for k, lbl in FACT_LABELS:
            if k in d["facts"]:
                r = t.add_row().cells
                r[0].text, r[1].text = lbl, with_km2(d["facts"][k]) if k == "area_size" else d["facts"][k]
        if d["coords"]:
            r = t.add_row().cells
            r[0].text, r[1].text = "Coordinates found", "; ".join(f"{v} (p.{p})" for v, p in d["coords"][:5])
        doc.add_heading("Summary", 2)
        doc.add_paragraph(with_km2(d["summary"]) or "No summary available.")

    def tally(c, na, unclear, general, what):
        t = doc.add_table(rows=1, cols=2)
        t.style = "Light List"
        t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Status", what
        for lbl, v in (("Covered", c["covered"]), ("Partial", c["partial"]), ("Missing", c["missing"]),
                       ("Total compared with the report", c["covered"] + c["partial"] + c["missing"]),
                       ("Not compared: set aside as not applicable", na),
                       ("Not counted: applicability undetermined" + wording.see_section(numbers, "undetermined"), unclear),
                       ("Not compared: general and conditional duties", general)):
            r = t.add_row().cells
            r[0].text, r[1].text = lbl, str(v)

    def result_part():
        c, g = d["counts"], d.get("guide")
        heading("result")
        if d["n_selected"] or not g:
            tally(c, c["n/a"], d["unclear"], d["n_general"], "Requirements")
        if g:
            doc.add_paragraph().add_run(TALLY_GUIDES).bold = True
            tally(g["counts"], g["na"], g["unclear"], g["general"], "Provisions")
        if d["incomplete"]:
            doc.add_paragraph().add_run(f"Note. {d['incomplete']}").bold = True
        for para in glance_text(d):
            doc.add_paragraph(para)

    def findings_table(items, head, intro):
        if not items:
            return
        doc.add_heading(head, 2)
        if intro:
            doc.add_paragraph(intro)
        t = doc.add_table(rows=1, cols=4)
        t.style = "Light Grid"
        for i, h in enumerate(("Requirement", "Status", "ESIA says", "Assessment")):
            t.rows[0].cells[i].text = h
        groups, last = [], ""             # the rows that name a group
        for f in items:
            group = group_of(d["finding_order"], f)
            if group != last:
                cells = t.add_row().cells
                across = cells[0].merge(cells[3])
                across.text = ""
                across.paragraphs[0].add_run(group).bold = True
                across.paragraphs[0].paragraph_format.keep_with_next = True
                groups.append(len(t.rows) - 1)
                last = group
            r = t.add_row().cells
            src, how = source_line(d, f)
            src = named(src, f["guide"] and f["uncertain"])
            if f["uncertain"]:
                how = " — ".join(x for x in (how, wording.why_uncertain(f["applies_why"])) if x)
            r[0].text = f"{f['req']}\n[{src}]" + (f"\n{how}" if how else "")
            r[1].text = ""
            run = r[1].paragraphs[0].add_run(f"{f['status'].upper()}\n{status_marks(f)}")
            run.bold = True
            run.font.color.rgb = colors_[f["status"]]
            r[2].text = _ev_text(f, scanned=d["reading"]["ocr"])
            r[3].text = f["rationale"]
        for i, row in enumerate(t.rows):
            if i not in groups:
                for cell, w in zip(row.cells, (85, 20, 80, 76)):
                    cell.width = Mm(w)

    def findings_part():
        heading("findings")
        for st, head in zip(("missing", "partial", "covered"), findings_headings(d)):
            findings_table([f for f in d["findings"] if f["status"] == st], head, "")
        if d.get("guide"):      # one table, the missing first: apart from what the laws require
            findings_table(d["guide"]["findings"], wording.guide_heading(numbers), wording.guide_intro(numbers))

    def general_part():
        heading("general")
        doc.add_paragraph(GENERAL_INTRO)
        t = doc.add_table(rows=1, cols=3)
        t.style = "Light Grid"
        for i, h in enumerate(("Law", "Duty", "Source")):
            t.rows[0].cells[i].text = h
        for group in d["general"]:
            for j, i in enumerate(group["items"]):
                r = t.add_row().cells
                r[0].text, r[1].text, r[2].text = (named(group["law"], group["guide"]) if j == 0 else ""), i["req"], _gen_src(i)

    def aside_part():
        heading("aside")
        doc.add_paragraph(ASIDE_INTRO)
        sub = iter(f"{numbers['aside']}.{i}" for i in (1, 2, 3))
        if d["profile"]:
            doc.add_heading(f"{next(sub)} Project characteristics the screening relied on", 2)
            doc.add_paragraph(PROFILE_INTRO)
            grid(("Characteristic", "What the report says"), [(a, with_km2(b)) for a, b in d["profile"]])
        if d["laws_out"]:
            doc.add_heading(f"{next(sub)} Whole laws judged not relevant to this project", 2)
            grid(("Law", "Requirements", "Reason"), [(named(l["law"], l["guide"]), l["n"], l["reason"]) for l in d["laws_out"]])
        if d["not_applicable"]:
            doc.add_heading(f"{next(sub)} Individual requirements", 2)
            grid(("Requirement", "Source", "Reason"),
                 [(x["req"], named(f"{x['law']} {x['section']}", x["guide"]), x["reason"]) for x in d["not_applicable"]])

    def undetermined_part():
        left = not_compared(d)
        heading("undetermined")
        if d["uncertain"]:
            doc.add_paragraph(wording.uncertain_intro(numbers))
            findings_table(d["uncertain"], f"Compared, apart from the rest ({len(d['uncertain'])})", "")
        if left:
            if d["uncertain"]:
                doc.add_heading(wording.NOT_COMPARED_HEADING, 2)
            doc.add_paragraph(wording.NOT_COMPARED_INTRO)
            grid(("Requirement", "Source", "Why undetermined"),
                 [(x["req"], named(f"{x['law']} {x['section']}, p.{x['rpage']}", x["guide"]), x["reason"]) for x in left])

    def method_part():
        heading("method")
        for para in chosen_away(d) + funnel_text(d, examples=False):
            doc.add_paragraph(para)
        doc.add_paragraph(steps_text(d))
        for para in limits_text(d) + moved_to_method(d) + reading_text(d):
            doc.add_paragraph(para)
        for line in laws_text(d):
            doc.add_paragraph(line)
        doc.add_heading(wording.DOCS_HEADING, 2)
        doc.add_paragraph(wording.DOCS_INTRO)
        t = doc.add_table(rows=1, cols=len(wording.DOCS_COLUMNS))
        t.style = "Light Grid"
        for i, h in enumerate(wording.DOCS_COLUMNS):
            t.rows[0].cells[i].text = h
        for x in d["documents"]:
            r = t.add_row().cells
            r[0].text, r[1].text, r[2].text, r[3].text = x["title"], x["read_as"], x["pages"], x["found"]
            r[4].text = "\n".join(x["notes"]) or "—"
        if d["contents"]:
            c = d["contents"]
            doc.add_heading(wording.CONTENTS_HEADING, 2)
            doc.add_paragraph(wording.contents_intro(c["model"], c["counted"], c["pages"]))
            t = doc.add_table(rows=1, cols=len(wording.CONTENTS_COLUMNS))
            t.style = "Light Grid"
            for row, values in zip([t.rows[0], *[t.add_row() for _ in wording.CONTENTS_ROWS]],
                                   [wording.CONTENTS_COLUMNS, *_contents_rows(c)]):
                for cell, value in zip(row.cells, values):
                    cell.text = value
            doc.add_paragraph(wording.CONTENTS_LIMITS)
        doc.add_heading(wording.MODELS_HEADING, level=2)
        doc.add_paragraph(wording.models_intro(d["models_assumed"]))
        for para in models_text(d):
            doc.add_paragraph(para)
        doc.add_paragraph(wording.produced_with(__version__))
        p = doc.add_paragraph(DISCLAIMER)
        p.runs[0].italic = True

    def turn(orient, w, h):          # upright pages, and for the parts that are tables, landscape pages
        sc = doc.add_section(WD_SECTION.NEW_PAGE)
        sc.orientation, sc.page_width, sc.page_height = orient, Mm(w), Mm(h)

    parts = {"about": about_part, "overview": overview_part, "result": result_part, "findings": findings_part,
             "general": general_part, "aside": aside_part, "undetermined": undetermined_part, "method": method_part}
    upright, before = True, "front"
    for key in written(d):
        wide = key not in UPRIGHT
        if wide == upright:              # the pages turn
            turn(*((WD_ORIENT.LANDSCAPE, 297, 210) if wide else (WD_ORIENT.PORTRAIT, 210, 297)))
        elif before in ("front", "about") or key == "about":      # these two have a page to themselves
            doc.add_page_break()
        parts[key]()
        upright, before = not wide, key
    doc.save(out)
    return out
