"""End-to-end tests of the pipeline with a fake model and fake PDFs (no LLM, no files)."""
import copy
import re
import sqlite3

import pytest

from greta import config, contents, db, extract, gap, instructions, lawtext, llm, pdf_text, pipeline, report, wording

REAL_CALL_JSON = llm.call_json               # as it is before any test puts a stand-in in its place

FILLER = ("This part describes the background of the instrument and the institutions it concerns. "
          "It has no operative content and is included for completeness of the text only. ") * 3
LAW_A = ["PART I\n1. Permits\nA developer shall obtain an environmental permit before construction starts. "
         "The Authority shall keep a register of permits.\n2. Waste\n"
         "A developer shall store hazardous waste in bunded containers. An applicant shall pay the prescribed fee.\n"
         "3. Inspection\nA developer shall allow inspectors to enter the site at any reasonable time.\n" + FILLER]
LAW_B = ["PART I\n1. Dams\nThe owner of a dam shall commission a dam safety inspection every two years.\n"
         "2. Noise\nAn operator shall keep noise below the prescribed limit at the site boundary.\n" + FILLER]
ESIA = ["4.1 Mitigation\nThe proponent will obtain an environmental permit before construction. "
        "The proponent will store hazardous waste in bunded containers. Dust will be suppressed with water. "
        "Monitoring will be carried out every month.\n" + FILLER]
# A guideline: it says "should" where the laws say "shall", and has none of the words of a duty.
GUIDE = ["1. Scoping\nThe assessment should describe the baseline for noise and dust at the site. "
         "The proponent should store hazardous waste in bunded containers. "
         "The proponent should keep a register of complaints. "
         "Governments should adopt screening criteria for such projects. "
         "It is recommended that the study team should visit the site in both seasons.\n" + FILLER]
PAGES = {"shaA": LAW_A, "shaB": LAW_B, "shaE": ESIA}
SETTINGS = copy.deepcopy(config.DEFAULTS)
SETTINGS["llm"].update(parallel_calls=1, models={"extract": "fake", "reason": "fake"})


class FakeModel:
    """Answers each kind of prompt the way a well-behaved model would; `skip` lists
    ids it leaves out of its first answer (to test the follow-up question), `never` ids it
    leaves out of every answer (a model at temperature 0 that does the same every time)."""

    def __init__(self):
        self.calls, self.skip, self.hook, self.fresh, self.users, self.systems = [], set(), None, [], [], {}
        self.never = set()
        self.concerns = ("", "")      # (a word of a requirement, the sentence quoted for it)

    KINDS = {"requirements": "req", "guidance": "guide", "commitments": "commit", "scope": "scope", "general": "general", "facts": "facts",
             "profile": "profile", "summary": "summary", "laws": "law", "applicability": "applic", "gap": "gap",
             "method": "method", "terms": "terms", "find": "find", "check": "check", "aside": "aside"}

    def __call__(self, role, system, user, *, settings=None, max_tokens=3000, **kw):
        # Which instruction this is, is told by the sentence that fixes the form of the answer: it
        # is in GRETA's standard wording and in every wording of the user's own.
        kind = next(self.KINDS[i.key] for i in instructions.every() if i.keep in system)
        self.systems[kind] = system
        self.calls.append(kind)
        self.users.append((kind, user))
        if kw.get("reuse") is False:
            self.fresh.append(kind)                    # asked anew, a stored answer was not accepted
        if self.hook:
            self.hook(kind)
        rows = re.findall(r"^([rcL]\d+) \| (.*)$", user, re.M)
        drop = lambda ids: [i for i in ids if i[0] not in self.never
                            and not (i[0] in self.skip and not self.skip.discard(i[0]))]
        if kind == "req":
            return {"requirements": [
                {"quote": s, "section": "", "requirement": s, "topic": "waste" if "waste" in s else "permits_licensing",
                 "addressee": "authority" if s.startswith("The Authority") else "developer", "type": "other"}
                for s in re.findall(r"[A-Z][^.\n]*\bshall\b[^.\n]*\.", user)]}
        if kind == "guide":           # what a guideline asks for: every sentence that says "should"
            return {"provisions": [
                {"quote": s, "section": "", "provision": s, "topic": "waste" if "waste" in s else "other",
                 "addressee": "authority" if s.startswith("Governments") else "developer", "type": "other"}
                for s in re.findall(r"[A-Z][^.\n]*\bshould\b[^.\n]*\.", user)]}
        if kind == "commit":
            return {"commitments": [{"quote": s, "commitment": s, "topic": "waste" if "waste" in s else "permits_licensing",
                                     "type": "mitigation"} for s in re.findall(r"[A-Z][^.\n]*\bwill\b[^.\n]*\.", user)]}
        if kind == "scope":
            return {"results": [{"id": i, "scope": "outside" if "fee" in t else "esia", "reason": "x"} for i, t in drop(rows)]}
        if kind == "method":          # what "shall describe" asks for is in the report itself; the rest is done
            return {"results": [{"id": i, "kind": "content" if "describe" in t else "action"} for i, t in drop(rows)]}
        if kind == "terms":
            return {"terms": [w for w in ("noise", "dust", "baseline", "water") if w in user.lower()] or ["nothing"]}
        if kind == "find":            # covered by the first sentence that says "is described"
            hit = re.search(r"[A-Z][^.\n]*\bis described\b[^.\n]*\.", user)
            return {"status": "covered" if hit else "missing", "quote": hit.group(0) if hit else "",
                    "severity": "medium", "rationale": "ok" if hit else "nothing on this"}
        if kind == "check":
            return {"shows": "yes", "reason": "it says so"}
        if kind == "aside":           # what is set aside concerns the project only where a test says so
            word, said = self.concerns
            hit = word and word in user.split("PASSAGES:")[0]
            return {"concerns": "yes" if hit else "no", "quote": said if hit else "", "reason": "x"}
        if kind == "general":
            return {"results": [{"id": i, "generic": "inspectors" in t} for i, t in drop(rows)]}
        if kind == "facts":
            return {"project_name": "Test Quarry", "proponent": "ACME Ltd", "area_size": "12 hectares"}
        if kind == "profile":
            return {"water_supply": {"statement": "Water comes from the public utility.", "quote": ""},
                    "wastewater": {"statement": "not stated", "quote": ""},
                    "land": {"statement": "Leased; nobody is displaced.", "quote": "Dust will be suppressed with water"}}
        if kind == "summary":
            return {"summary": "A small quarry <5 km from town, run by ACME & Sons."}
        if kind == "law":
            return {"results": [{"id": i, "relevant": "yes", "reason": "general"} for i, _ in rows]}
        if kind == "applic":
            return {"results": [{"id": i, "applies": "no" if "dam" in t else "yes", "reason": "x"} for i, t in drop(rows)]}
        out = []
        for block in user.split("\n\n"):
            rid = re.match(r"REQUIREMENT (r\d+)", block).group(1)
            if rid in self.skip:
                self.skip.discard(rid)
                continue
            cands = re.findall(r"^  (c\d+) \(p\.", block, re.M)
            hit = cands and ("permit" in block.split("\n")[0] or "waste" in block.split("\n")[0])
            out.append({"id": rid, "status": "covered" if hit else "missing", "commitments": cands[:1] if hit else [],
                        "rationale": "ok" if hit else "nothing on this", "severity": "low" if hit else "medium"})
        return {"results": out}


@pytest.fixture
def env(tmp_path, monkeypatch):
    con = db.connect(tmp_path / "t.db")
    for i, kind, sha, title in ((1, "regulation", "shaA", "Law A"), (2, "regulation", "shaB", "Law B"), (3, "eia", "shaE", "ESIA E")):
        con.execute("INSERT INTO documents(id, kind, relpath, sha, title) VALUES(?,?,?,?,?)", (i, kind, f"{sha}.pdf", sha, title))
    con.commit()
    fake = FakeModel()
    for mod in (pipeline, extract, pdf_text):
        monkeypatch.setattr(mod, "load_pages", lambda relpath, sha: PAGES[sha])
    monkeypatch.setattr(lawtext, "_laws", {})                                    # the same file names, other texts
    monkeypatch.setattr(pdf_text, "ensure_ocr", lambda *a, **k: None)            # no scanned pages unless a test says so
    monkeypatch.setattr(pdf_text, "page_states", lambda relpath, sha: ["text"] * len(PAGES[sha]))
    monkeypatch.setattr(extract, "page_states", pdf_text.page_states)
    monkeypatch.setattr(pdf_text, "ocr_mark", lambda sha: "")
    monkeypatch.setattr(pdf_text, "unseen", lambda *a, **k: {})          # no hidden text unless a test says so
    monkeypatch.setattr(llm, "call_json", fake)
    monkeypatch.setattr(llm, "is_cached", lambda *a, **k: False)
    monkeypatch.setattr(pipeline, "LOCK_PATH", tmp_path / "run.lock", raising=False)
    return con, fake, tmp_path


def run(con, regs=(1, 2), eias=(3,), **kw):
    log = []
    ok = pipeline.Pipeline(con, SETTINGS, on_log=log.append).run(list(regs), list(eias), **kw)
    return ok, log


def scalar(con, sql, *args):
    return con.execute(sql, args).fetchone()[0]


def test_full_run_resume_and_report(env):
    con, fake, tmp = env
    ok, _ = run(con)
    assert ok
    assert scalar(con, "SELECT COUNT(*) FROM requirements") == 7
    by_scope = dict(con.execute("SELECT COALESCE(scope, addressee), COUNT(*) FROM requirements GROUP BY 1").fetchall())
    assert by_scope == {"esia": 4, "general": 1, "outside": 1, "authority": 1}
    assert scalar(con, "SELECT COUNT(*) FROM commitments WHERE doc_id=3 AND COALESCE(source, 'text')='text'") == 4
    assert con.execute("SELECT text, page, ctype FROM commitments WHERE source='profile'").fetchall()[0][:] == \
        ("Leased; nobody is displaced.", 1, "in_place")           # a characteristic with a verified quote is evidence
    assert scalar(con, "SELECT COUNT(*) FROM applicability WHERE eia_id=3") == 5          # esia + general
    assert scalar(con, "SELECT COUNT(*) FROM applicability WHERE eia_id=3 AND applies='no'") == 1   # the dam
    gaps = dict(con.execute("SELECT status, COUNT(*) FROM gaps WHERE eia_id=3 GROUP BY 1").fetchall())
    assert gaps == {"covered": 2, "missing": 1}
    assert pipeline.Pipeline(con, SETTINGS).law_status(con.execute("SELECT * FROM documents WHERE id=1").fetchone()) == "ready"

    fake.calls.clear()
    assert run(con)[0] and fake.calls == []                 # nothing to do the second time

    d = report.collect(con, 3, SETTINGS)
    c, fu = d["counts"], d["funnel"]
    assert fu["extracted"] - fu["authority"] - fu["outside"] == c["covered"] + c["partial"] + c["missing"] + c["n/a"] + d["unclear"] + d["n_general"]
    assert d["n_general"] == 1 and not d["incomplete"]
    assert d["profile"] == [("Water supply", "Water comes from the public utility."),
                            ("Land, resettlement and compensation", "Leased; nobody is displaced.")]
    assert "profile." not in str(d["facts"]) and "public utility" in pipeline.Pipeline(con, SETTINGS).brief_of(3)
    assert report.build_pdf(con, 3, tmp / "r.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "r.docx").stat().st_size > 2000


def test_a_report_says_how_it_is_read_and_orders_the_findings_as_chosen(env, monkeypatch):
    import pymupdf
    from docx import Document
    con, fake, tmp = env
    assert run(con)[0]
    laws = {r[0] for r in con.execute("SELECT title FROM documents WHERE kind='regulation'")}
    for order in config.FINDING_ORDERS:
        chosen = copy.deepcopy(SETTINGS)
        chosen["report"]["finding_order"] = order
        monkeypatch.setattr(report, "load_settings", lambda s=chosen: s)
        pages = [" ".join(p.get_text().split()) for p in pymupdf.open(report.build_pdf(con, 3, tmp / f"{order}.pdf"))]
        assert "About GRETA" not in pages[0] and "About GRETA" in pages[1]       # a page of its own, and
        assert wording.HOW_TO_READ in pages[1] and "1. Project overview" in pages[2]        # only the one
        assert wording.ORDER_TEXT[order] in pages[1]
        word = Document(report.build_docx(con, 3, tmp / f"{order}.docx"))
        found = [t for t in word.tables if len(t.columns) == 4 and t.rows[0].cells[1].text == "Status"]
        rows = [r.cells[0].text for t in found for r in t.rows]
        assert found and bool(laws & set(rows)) == (order == "law")      # a heading for each law, when grouped


def test_the_report_gives_an_account_of_each_document(env, monkeypatch):
    con, fake, tmp = env
    before = report.collect(con, 3, SETTINGS)["documents"]
    assert [x["title"] for x in before] == ["ESIA E"] and before[0]["notes"] == []     # not read yet: no "nothing found"
    assert run(con)[0]
    docs = report.collect(con, 3, SETTINGS)["documents"]
    assert [x["title"] for x in docs] == ["ESIA E", "Law A", "Law B"]                  # the report first, then the laws
    assert [x["read_as"] for x in docs] == ["ESIA report", "Law", "Law"]
    assert docs[0]["found"] == "5 commitments" and docs[0]["pages"].endswith("read")
    assert all("requirement" in x["found"] for x in docs[1:]) and any("compared" in x["found"] for x in docs[1:])
    assert not any(x["notes"] for x in docs)                                           # nothing to remark on
    # what GRETA says only while it runs is said in the report too: a law that reads like a
    # guideline, a document that looks like another language than the one it was read as
    monkeypatch.setattr(extract, "reads_as_guidance", lambda pages, language=None: (300, 103))
    monkeypatch.setattr(report.lang, "guess", lambda text, least=40: "nb")
    docs = report.collect(con, 3, SETTINGS)["documents"]
    assert all(n.startswith("Read as a law, but reads like a guideline") for x in docs[1:] for n in x["notes"][1:])
    assert not any("guideline" in n for n in docs[0]["notes"])                        # never said of the ESIA
    assert all(x["notes"][0].startswith("Looks like Norwegian") for x in docs)
    assert report.build_pdf(con, 3, tmp / "r.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "r.docx").stat().st_size > 2000


def test_the_report_has_a_paragraph_on_each_model_and_says_greta_desktop(env, tmp_path):
    con, _fake, tmp = env
    assert run(con)[0]
    s = {**SETTINGS, "llm": {**SETTINGS["llm"], "provider": "ollama", "base_url": "http://localhost:11434",
                             "models": {"extract": "small:8b", "reason": "big:30b", "ocr": ""}}}
    d = report.collect(con, 3, s)
    # the models that did the work are named, whatever is chosen under Settings by now
    here = ("ollama", SETTINGS["llm"]["base_url"])
    assert d["model_roles"] == [("fake", ["extract", "reason"], *here)] and not d["models_assumed"]
    other = report.collect(con, 3, {**s, "llm": {**s["llm"], "base_url": "http://10.0.0.5:11434"}})
    para, = report.models_text(other, lambda llm, m: {"family": "never asked"})
    assert para.startswith("fake ") and "did not ask" in para and "never asked" not in para
    # work noted by no one, as an earlier GRETA left it: the models chosen now are named, and that is said
    con.execute("DELETE FROM step_state WHERE step LIKE 'model:%'")
    d = report.collect(con, 3, s)
    assert [m[:2] for m in d["model_roles"]] == [("small:8b", ["extract"]), ("big:30b", ["reason"])]
    assert d["models_assumed"] and wording.MODELS_ASSUMED in wording.models_intro(d["models_assumed"])
    asked = []
    told = {"small:8b": {"family": "qwen3", "parameter_size": "8B", "quantization_level": "Q4_K_M"}}
    paras = report.models_text(d, lambda llm, m: asked.append(m) or told.get(m))
    assert asked == ["small:8b", "big:30b"]
    assert paras[0].startswith("small:8b read the documents") and "8B parameters" in paras[0]
    assert "did not leave that computer" in paras[0] and "word for word" in paras[0]
    assert paras[1].startswith("big:30b made the judgements") and "did not tell GRETA" in paras[1]
    assert 3 <= paras[1].count(". ") + 1 <= 5
    same = report.collect(con, 3, {**s, "llm": {**s["llm"], "base_url": "http://10.0.0.5:11434",
                                                "models": {"extract": "one", "reason": "one", "ocr": ""}}})
    para, = report.models_text(same, lambda llm, m: None)
    assert "it also made the judgements" in para and "another computer" in para
    import docx
    from greta import __version__
    report.build_docx(con, 3, tmp_path / "m.docx")
    text = " ".join(p.text for p in docx.Document(tmp_path / "m.docx").paragraphs)
    assert "The language models" in text and f"Produced with GRETA desktop {__version__}" in text


def test_text_that_cannot_be_seen_is_named_before_a_run_and_in_the_report(env, monkeypatch):
    con, _fake, tmp = env
    plain = (run(con), report.collect(con, 3, SETTINGS))[1]
    assert not plain["unseen_pages"] and not any(f["unseen"] for f in plain["findings"])
    assert not any("cannot be seen" in line for line in report.glance_text(plain))
    secret = {1: "The proponent will store hazardous waste in bunded containers."}
    monkeypatch.setattr(pdf_text, "unseen", lambda relpath, sha, cancelled=lambda: False: secret if sha == "shaE" else {})
    ok, log = run(con)
    assert ok and sum("holds text that cannot be seen on page 1" in line for line in log) == 1
    assert any("cannot be seen" in w for w in pipeline.estimate(con, [1, 2], [3], SETTINGS).warnings)
    d = report.collect(con, 3, SETTINGS)
    marked = [f for f in d["findings"] if f["unseen"]]
    assert d["unseen_pages"] == [1] and d["n_unseen"] == len(marked) == 1
    assert marked[0]["status"] == "covered" and d["counts"] == plain["counts"]          # marked, never lowered
    assert wording.UNSEEN_MARK in report.status_marks(marked[0]) and wording.UNSEEN_PLACE in report._ev_text(marked[0])
    assert any("1 finding quotes such text" in line for line in report.glance_text(d))
    notes = {x["title"]: " ".join(x["notes"]) for x in d["documents"]}
    assert "cannot be seen" in notes["ESIA E"] and "cannot be seen" not in notes["Law A"]
    assert report.build_pdf(con, 3, tmp / "r.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "r.docx").stat().st_size > 2000


def test_the_table_says_what_is_done_also_when_nothing_is_left(env):
    """After a run nothing is left to do. The table on the Analysis tab then showed only noughts;
    every step now also says for how many documents it is finished and what it gave."""
    con, _fake, _ = env

    def steps(regs=(1, 2), eias=(3,)):
        return {s.step: s for s in pipeline.estimate(con, list(regs), list(eias), SETTINGS).steps}

    before = steps()
    assert list(before) == [s for s in pipeline.TABLE_STEPS if s != pipeline.COUNT_STEP] and before["requirements"].calls > 0
    assert all(s.done == 0 for k, s in before.items() if k in pipeline.STEPS)
    assert all(before[k].calls == 0 and before[k].done == before[k].of for k in pipeline.SCAN_STEPS)     # nothing scanned here
    assert (before["requirements"].of, before["gap"].of) == (2, 1) and not before["requirements"].found["n"]

    assert run(con, eias=(), laws_only=True)[0]
    mid = steps()
    assert mid["requirements"].done == mid["scope"].done == 2 and mid["requirements"].calls == 0
    assert mid["commitments"].done == mid["gap"].done == 0 and mid["commitments"].calls > 0
    assert mid["scope"].found == {"n": 7, "esia": 4, "general": 1, "outside": 1, "authority": 1, "unsorted": 0, "report": 0}

    assert run(con)[0]
    after = steps()
    assert all(s.calls == 0 and s.seconds == 0 and s.done == s.of for s in after.values())
    assert after["requirements"].found == {"n": 7}
    assert after["commitments"].found["n"] == scalar(con, "SELECT COUNT(*) FROM commitments WHERE doc_id=3")
    assert after["commitments"].found["in_place"] == scalar(con, "SELECT COUNT(*) FROM commitments WHERE ctype='in_place'") > 0
    assert after["applicability"].found == {"compare": 3, "general": 1, "set_aside": 1, "unclear": 0}
    assert after["gap"].found == {"covered": 2, "partial": 0, "missing": 1}
    d = report.collect(con, 3, SETTINGS)                    # the same split as the Results tab and the report
    assert after["applicability"].found == {"compare": sum(d["counts"][k] for k in ("covered", "partial", "missing")),
                                            "general": d["n_general"], "set_aside": d["counts"]["n/a"], "unclear": d["unclear"]}

    one = steps(regs=(1,))                                  # a law unticked: its requirements leave the figures,
    assert one["requirements"].of == one["requirements"].done == 1 and one["requirements"].found["n"] < 7
    assert one["applicability"].done == one["gap"].done == 0            # and the comparison is due for this set of laws
    assert sum(one["applicability"].found.values()) < 5 and one["commitments"].done == 1
    none = steps(regs=(), eias=())
    assert all(s.of == 0 and s.found == {} for s in none.values())


def test_work_that_is_done_again_counts_as_work_in_the_table(env, monkeypatch):
    """“Analyse the ticked ESIAs again” asks the model anew. During such a run the table said the model
    would not be asked at all: the answers of the first run were stored, and it counted them as kept."""
    con, _fake, _ = env
    assert run(con)[0]
    monkeypatch.setattr(llm, "is_cached", lambda *a, **k: True)       # every answer of that run is stored

    def look(**kw):
        est = pipeline.estimate(con, [1, 2], [3], SETTINGS, **kw)
        return est, {s.step: s for s in est.steps}

    esias, laws = pipeline.steps_again(force=True), pipeline.steps_again(reread_laws=True)
    assert esias == set(pipeline.ESIA_STEPS) and laws == set(pipeline.LAW_STEPS) and pipeline.steps_again() == set()
    assert pipeline.steps_again(force=True, laws_only=True) == laws          # as `Pipeline.run` has it

    est, st = look()
    assert all(s.calls == 0 for s in st.values()) and est.esias_todo == 0

    est, st = look(again=esias)                             # the box is ticked, the run not started
    assert est.esias_todo == 1 and est.laws_ready == 2 and est.esia_seconds > 0 and est.law_seconds == 0
    for step in pipeline.ESIA_STEPS:
        assert st[step].calls > 0 and st[step].cached == 0 and st[step].done == 1, step     # done now, and to do again
    assert st["requirements"].calls == st["scope"].calls == 0               # the laws are not read again for it

    est, st = look(again=laws)                              # reading the laws again: the comparison follows
    assert est.laws_ready == 0 and est.law_seconds > 0 and est.esias_todo == 1
    assert st["requirements"].calls > 0 and st["requirements"].cached == 0 and st["requirements"].done == 2
    assert st["scope"].calls > 0 and st["applicability"].calls > 0 and st["gap"].calls > 0
    assert st["commitments"].calls == 0                     # the ESIA itself is not read again

    con.execute("DELETE FROM step_state WHERE doc_id=3")    # what a run does first when it does the ESIA steps again
    con.commit()
    est, st = look(again=esias, running=True)
    assert st["commitments"].done == 0 and st["commitments"].calls > 0 and st["commitments"].cached == 0
    assert st["commitments"].seconds > 0 and st["facts"].cached == 0
    est, st = look()                                        # the same state without "again": the answers are kept
    assert st["commitments"].calls == st["commitments"].cached > 0 and st["commitments"].seconds == 0
    assert wording.step_left(st["commitments"].calls, st["commitments"].cached)[0] == wording.KEPT

    pipeline.Pipeline(con, SETTINGS)._set_state(3, "commitments", pipeline.text_sig(con.execute(
        "SELECT * FROM documents WHERE id=3").fetchone(), "commitments"))
    est, st = look(again=esias, running=True)               # a mark the run has set since stands
    assert st["commitments"].done == 1 and st["commitments"].calls == 0 and st["facts"].calls > 0


def test_laws_can_be_prepared_without_an_esia(env):
    con, fake, _ = env
    ok, log = run(con, eias=(), laws_only=True)
    assert ok and set(fake.calls) == {"req", "scope", "general", "method"}
    assert scalar(con, "SELECT COUNT(*) FROM step_state WHERE step IN ('requirements', 'scope')") == 4
    fake.calls.clear()
    run(con)                                               # the ESIA run reuses the prepared laws
    assert "req" not in fake.calls and "scope" not in fake.calls and "gap" in fake.calls


def test_nothing_holds_the_database_while_the_model_is_thinking(env):
    """Ticking a document in the GUI (another connection) must never wait for a model call."""
    con, fake, tmp = env
    other = sqlite3.connect(tmp / "t.db", timeout=0.2, check_same_thread=False)
    blocked = []

    def tick(kind):
        try:
            other.execute("UPDATE documents SET selected=1 WHERE id=3")
            other.commit()
        except sqlite3.OperationalError:
            blocked.append(kind)
    fake.hook = tick
    assert run(con)[0]
    assert blocked == []


def test_skipped_answers_are_asked_for_again(env):
    con, fake, _ = env
    run(con, eias=(), laws_only=True)
    ids = [f"r{r[0]}" for r in con.execute("SELECT id FROM requirements WHERE scope='esia' ORDER BY id")]
    fake.skip = {ids[0], ids[1]}                            # left out of the first applicability and gap answers
    ok, log = run(con)
    assert ok and not any("run again" in line for line in log)
    assert scalar(con, "SELECT COUNT(*) FROM applicability WHERE eia_id=3 AND reason='not assessed'") == 0
    assert scalar(con, "SELECT COUNT(*) FROM gaps WHERE eia_id=3") == 3
    assert not report.collect(con, 3, SETTINGS)["incomplete"]


def test_a_law_is_ready_in_one_run_although_the_model_never_sorts_some_requirements(env):
    con, fake, _ = env
    run(con, regs=(1,), eias=(), laws_only=True)
    ids = [r[0] for r in con.execute("SELECT id FROM requirements WHERE doc_id=1 ORDER BY id")]
    con.execute("DELETE FROM step_state WHERE doc_id=1 AND step IN ('scope', 'method')")
    con.execute("UPDATE requirements SET scope=NULL, scope_reason=NULL, method=NULL WHERE doc_id=1")
    con.commit()
    fake.never = {f"r{ids[0]}"}                     # never sorted, never given a way of checking
    fake.calls.clear()
    ok, log = run(con, regs=(1,), eias=(), laws_only=True)
    law = con.execute("SELECT * FROM documents WHERE id=1").fetchone()
    assert ok and pipeline.Pipeline(con, SETTINGS).law_status(law) == "ready"            # not stuck as "read"
    assert not any("run again" in line for line in log)
    assert any("could not be sorted by the model and is compared with the report" in line for line in log)
    row = con.execute("SELECT scope, scope_reason, method FROM requirements WHERE id=?", (ids[0],)).fetchone()
    assert row["scope"] == "esia" and row["scope_reason"] == wording.UNSORTED_REASON      # compared, to be safe
    assert fake.calls.count("scope") >= 3                                                  # it was asked alone too
    fake.calls.clear()
    assert run(con, regs=(1,), eias=(), laws_only=True)[0] and fake.calls == []            # and not asked again


def test_reading_a_law_again_marks_earlier_results_out_of_date(env, monkeypatch):
    con, fake, _ = env
    run(con)
    assert not report.collect(con, 3, SETTINGS)["incomplete"]
    run(con, regs=(1,), eias=(), laws_only=True, force=True)     # Law A read again with the same outcome:
    assert not report.collect(con, 3, SETTINGS)["incomplete"]    # nothing was replaced, the analysis stands
    monkeypatch.setitem(PAGES, "shaA", [LAW_A[0] + "4. Noise\nA developer shall keep a noise log.\n"])
    run(con, regs=(1,), eias=(), laws_only=True, force=True)     # read again, and this time it reads differently
    d = report.collect(con, 3, SETTINGS)
    assert d["incomplete"]
    assert scalar(con, "SELECT COUNT(*) FROM gaps WHERE req_id NOT IN (SELECT id FROM requirements)") == 0
    run(con)
    assert not report.collect(con, 3, SETTINGS)["incomplete"]


def test_only_one_run_at_a_time(env):
    con, fake, tmp = env
    lock = pipeline.RunLock(tmp / "run.lock")
    lock.acquire()
    with pytest.raises(pipeline.Busy):
        run(con)
    lock.release()
    assert run(con)[0]


def test_parsers_survive_any_json():
    for bad in (5, True, "text", None, [], {}, {"results": 3}, {"results": "x"}, [1, 2], {"requirements": {"quote": "x"}}):
        assert gap.parse_applic(bad) == {} and gap.parse_gap(bad) == {} and gap.parse_laws(bad) == {}
        assert extract.parse_scope(bad) == {} and extract.parse_general(bad) == {} and extract.parse_facts(bad) == {}
    assert gap.parse_applic({"results": [{"id": 12, "applies": "YES"}]}) == {"r12": ("yes", "")}
    assert extract.parse_scope({"results": [{"id": " R7 ", "scope": "outside"}]}) == {"r7": ("outside", "")}
    assert gap.parse_gap({"results": [{"id": "9", "status": "covered", "commitments": [4, "C5"]}]})["r9"]["commitments"] == ["c4", "c5"]


def test_reading_the_laws_again_in_a_full_run(env, monkeypatch):
    con, fake, _ = env
    run(con)
    fake.calls.clear()
    ok, log = run(con, reread_laws=True)                # both parts in one go: laws from the start, then the ESIA
    assert ok and fake.calls.count("req") == 2 and "scope" in fake.calls and "commit" not in fake.calls
    assert fake.fresh.count("req") == 2 and "gap" not in fake.fresh        # the laws anew; the ESIA steps may reuse
    assert "gap" not in fake.calls                      # the laws read the same as before, so the comparison stands
    assert not report.collect(con, 3, SETTINGS)["incomplete"]
    monkeypatch.setitem(PAGES, "shaB", [LAW_B[0] + "3. Dust\nAn operator shall suppress dust on haul roads.\n"])
    fake.calls.clear()
    ok, log = run(con, reread_laws=True)                # a law that reads differently is compared again
    assert ok and "gap" in fake.calls and "commit" not in fake.calls and not report.collect(con, 3, SETTINGS)["incomplete"]
    fake.calls.clear()
    assert run(con)[0] and fake.calls == []             # the choice does not stick
    run(con, force=True)                                # "analyse the ESIAs again" leaves the laws alone
    assert "req" not in fake.calls and "scope" not in fake.calls and "commit" in fake.calls


def test_a_scanned_annex_is_read_marked_and_reported(env, monkeypatch):
    """Scanned pages read by OCR join the report's text: what was extracted before is done
    again, the model is told which pages are an annex, and the report says what was read."""
    con, fake, tmp = env
    assert run(con)[0]
    d = report.collect(con, 3, SETTINGS)
    assert d["reading"]["ocr"] == [] and "All 1 pages" in report.reading_text(d)[0]

    annex = ("ANNEX 1: Approval\nThe Council will allow the proponent to build on the plot. "
             "Development permission will be valid for two years. The plan will be kept by the Council.\n")
    monkeypatch.setitem(PAGES, "shaE", ESIA + [annex, ""])
    state = {"shaE": ["text", "ocr", "unsure"]}
    monkeypatch.setattr(pdf_text, "page_states", lambda relpath, sha: state.get(sha, ["text"] * len(PAGES[sha])))
    monkeypatch.setattr(extract, "page_states", pdf_text.page_states)
    monkeypatch.setattr(pdf_text, "ocr_mark", lambda sha: "ocr:abc" if sha == "shaE" else "")
    monkeypatch.setattr(pdf_text, "ensure_ocr", lambda rel, sha, *a: {"pages": [2, 3], "failed": 0} if sha == "shaE" else None)
    fake.calls.clear(), fake.users.clear()
    ok, log = run(con)
    assert ok and "req" not in fake.calls and "commit" in fake.calls and "profile" in fake.calls     # the laws are untouched
    assert any(line.startswith("Scanned pages ← ESIA E: 1 read by text recognition; 1 could not be read reliably (page 3)")
               for line in log)
    asked = [u for k, u in fake.users if k == "commit"]
    assert asked and all(u.startswith("NOTE: page(s) 2 of this text are scanned annexes") for u in asked)
    assert scalar(con, "SELECT COUNT(*) FROM commitments WHERE doc_id=3 AND page=2") == 3
    d = report.collect(con, 3, SETTINGS)
    assert d["reading"]["ocr"] == [2] and d["reading"]["unsure"] == [3] and not d["incomplete"]
    assert "page 2." in report.reading_text(d)[0] and "page 3" in report.glance_text(d)[-1]
    assert report.build_pdf(con, 3, tmp / "r2.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "r2.docx").stat().st_size > 2000
    est = pipeline.estimate(con, [1, 2], [3], SETTINGS)
    assert any("page 3 could not be read reliably" in w for w in est.warnings)
    fake.calls.clear()
    assert run(con)[0] and fake.calls == []                 # and then it is settled


def test_a_law_that_is_a_scan_is_named_in_the_report(env, monkeypatch):
    con, fake, _ = env
    monkeypatch.setattr(pdf_text, "page_states", lambda relpath, sha: ["scan" if sha == "shaA" else "text"] * len(PAGES[sha]))
    assert run(con)[0]
    d = report.collect(con, 3, SETTINGS)
    assert d["scanned_laws"] == ["Law A"] and "Law A" in report.reading_text(d)[-1]


def test_reading_again_with_the_same_outcome_replaces_nothing(env, monkeypatch):
    """A changed rule (here: for accepting quotes) makes every document be checked again. Where
    the outcome is the same, the items keep their identity and what was built on them stands."""
    con, fake, _ = env
    run(con)
    before = [tuple(r) for r in con.execute("SELECT id, quote FROM requirements ORDER BY id")]
    monkeypatch.setattr(pdf_text, "QUOTE_RULES", pdf_text.QUOTE_RULES + 1)
    fake.calls.clear()
    ok, log = run(con)
    assert ok and set(fake.calls) == {"req", "commit"}          # read again; nothing sorted, screened or compared again
    assert [tuple(r) for r in con.execute("SELECT id, quote FROM requirements ORDER BY id")] == before
    assert sum("the same as before" in line for line in log) == 3 and not report.collect(con, 3, SETTINGS)["incomplete"]


def test_scanned_pages_read_by_a_model_are_named_and_a_change_of_reader_is_noticed(env, monkeypatch):
    """The reader of scanned pages is a choice. A model as reader is named in the log, in the estimate and
    in the report; one that cannot read pictures is said to be so; and a report made before the reader
    was changed says that it is out of date."""
    con, fake, tmp = env
    annex = ("ANNEX 1: Approval\nThe Council will allow the proponent to build on the plot. "
             "Development permission will be valid for two years. The plan will be kept by the Council.\n")
    monkeypatch.setitem(PAGES, "shaE", ESIA + [annex, ""])
    monkeypatch.setattr(pdf_text, "scan_reader", lambda: {"kind": "model", "tag": "m1", "name": "eyes:7b", "settings": SETTINGS})
    state = {"shaE": ["text", "not_read", "not_read"]}
    monkeypatch.setattr(pdf_text, "page_states", lambda relpath, sha: state.get(sha, ["text"] * len(PAGES[sha])))
    monkeypatch.setattr(extract, "page_states", pdf_text.page_states)
    est = pipeline.estimate(con, [1, 2], [3], SETTINGS)             # before the run: what the model will have to read
    assert any("2 scanned pages will be read by the model eyes:7b when the run starts, which takes about 48 seconds" in w for w in est.warnings)
    assert sum(s.seconds for s in est.steps if s.step in pipeline.SCAN_STEPS) == 48
    reading = {s.step: s for s in est.steps}["esia_scans"]          # its own step in the table, in model calls
    assert (reading.calls, reading.unit, reading.of, reading.done) == (4, "model call", 1, 0)
    assert reading.found == {"read": 0, "left": 0, "pictures": 0, "scanned": 2, "stuck": 0}

    monkeypatch.setattr(pdf_text, "ensure_ocr", lambda rel, sha, *a: {"cannot_see": 2, "model": "eyes:7b"} if sha == "shaE" else None)
    ok, log = run(con)                                              # a model that turns out not to read pictures
    assert ok and any("the model eyes:7b did not read the test picture" in line for line in log)
    d = report.collect(con, 3, SETTINGS)
    assert d["reading"]["not_read"] == [2, 3] and "the model eyes:7b has not read them" in report.reading_text(d)[0]

    def reads(rel, sha, cancelled=None, workers=1, tick=None):      # … and one that does
        if sha != "shaE":
            return None
        state["shaE"] = ["text", "ocr", "unsure"]
        tick(2, 2)
        return {"pages": [2, 3], "failed": 0}
    monkeypatch.setattr(pdf_text, "ensure_ocr", reads)
    monkeypatch.setattr(pdf_text, "ocr_mark", lambda sha: "ocr:m1" if sha == "shaE" and state["shaE"][1] == "ocr" else "")
    seen = []
    ok = pipeline.Pipeline(con, SETTINGS, on_log=log.append, on_progress=lambda *a: seen.append(a)).run([1, 2], [3])
    assert ok and ("esia_scans", 4, 4, "ESIA E") in seen          # two pages, each read twice
    assert any(line.startswith("Scanned pages ← ESIA E: 1 read by the model eyes:7b; 1 were not read the same way twice (page 3)")
               for line in log)
    d = report.collect(con, 3, SETTINGS)
    assert d["reading"]["by"] == "eyes:7b" and not d["incomplete"]
    assert "read by the model eyes:7b: page 2." in report.reading_text(d)[0]
    assert "Page 2 of the report is a scan read by the model eyes:7b" in report.glance_text(d)[-1]
    assert report._ev_text({"evidence": [{"text": "n", "quote": "x", "page": 2}, {"text": "n", "quote": "y", "page": 1}]},
                           scanned=d["reading"]["ocr"]) == "“x” (p.2, scanned page); “y” (p.1)"
    assert report.build_pdf(con, 3, tmp / "m.pdf").stat().st_size > 2000

    # The reader is changed to the program, which has read nothing: the report on screen is no longer the one that was analysed.
    monkeypatch.setattr(pdf_text, "scan_reader", lambda: {"kind": "tesseract", "tag": "", "name": ""})
    state["shaE"] = ["text", "not_read", "not_read"]
    d = report.collect(con, 3, SETTINGS)
    assert d["incomplete"].startswith("This analysis is out of date.") and d["reading"]["by"] == ""


def test_an_instruction_in_the_users_own_words_is_used_and_the_report_says_so(env):
    con, fake, tmp = env
    assert run(con)[0]
    assert fake.systems["gap"] == gap.GAP_SYSTEM                       # the standard wording, word for word
    d = report.collect(con, 3, SETTINGS)
    assert d["own_instructions"] == [] and not d["incomplete"]

    own = gap.GAP_SYSTEM + "\nA plan to monitor covers a duty to monitor."
    assert instructions.save("gap", own)
    # Nothing was discarded by saving; the report made before says it is no longer up to date …
    assert scalar(con, "SELECT COUNT(*) FROM gaps WHERE eia_id=3") == 3
    assert report.collect(con, 3, SETTINGS)["incomplete"] == wording.INSTRUCTIONS_CHANGED_SINCE
    # … and the next run does the comparison again, and only the comparison, with the new wording.
    fake.calls.clear()
    assert run(con)[0]
    assert set(fake.calls) == {"gap"} and fake.systems["gap"] == own
    d = report.collect(con, 3, SETTINGS)
    assert d["own_instructions"] == ["gap"] and not d["incomplete"]
    assert any("Comparison (gap analysis)" in line for line in report.glance_text(d))

    # Back to the standard: due again, and the note is gone when it has been done.
    assert instructions.reset("gap")
    assert report.collect(con, 3, SETTINGS)["incomplete"] == wording.INSTRUCTIONS_CHANGED_SINCE
    fake.calls.clear()
    assert run(con)[0]
    assert set(fake.calls) == {"gap"} and fake.systems["gap"] == gap.GAP_SYSTEM
    d = report.collect(con, 3, SETTINGS)
    assert d["own_instructions"] == [] and not d["incomplete"]


def test_another_wording_for_reading_the_laws_makes_the_laws_due_again(env):
    con, fake, tmp = env
    assert run(con)[0]
    p = pipeline.Pipeline(con, SETTINGS)
    law = con.execute("SELECT * FROM documents WHERE id=1").fetchone()
    assert p.law_status(law) == "ready"
    ids = [r[0] for r in con.execute("SELECT id FROM requirements ORDER BY id")]

    assert instructions.save("requirements", extract.REQ_SYSTEM + "\nInclude duties to keep records.")
    assert p.law_status(law) != "ready"                                 # a law is read again only for this reason
    fake.calls.clear()
    assert run(con)[0]
    assert "req" in fake.calls and "Include duties to keep records." in fake.systems["req"]
    # The stand-in model found the same requirements, so nothing built on them was done again …
    assert [r[0] for r in con.execute("SELECT id FROM requirements ORDER BY id")] == ids
    assert "gap" not in fake.calls and p.law_status(law) == "ready"
    # … and the report still says in whose words the laws were read.
    d = report.collect(con, 3, SETTINGS)
    assert d["own_instructions"] == ["requirements"] and not d["incomplete"]


# ---------------------------------------- requirements about what the report must contain
LAW_C = ["PART I\n1. Content\nA developer shall describe the existing noise levels in the report. "
         "A developer shall describe the dust sources in the report.\n"
         "2. Permits\nA developer shall obtain an environmental permit before construction starts.\n" + FILLER]
ESIA_C = ["3 Noise baseline\nThe existing noise level at the nearest house is described as 40 decibel.\n" + FILLER,
          "4 Mitigation\nThe proponent will obtain an environmental permit before construction. "
          "Monitoring will be carried out every month and staff will be informed.\n" + FILLER]


@pytest.fixture
def content(env, monkeypatch):
    con, fake, tmp = env
    monkeypatch.setitem(PAGES, "shaC", LAW_C)
    monkeypatch.setitem(PAGES, "shaF", ESIA_C)
    for i, kind, sha, title in ((4, "regulation", "shaC", "Law C"), (5, "eia", "shaF", "ESIA F")):
        con.execute("INSERT INTO documents(id, kind, relpath, sha, title) VALUES(?,?,?,?,?)", (i, kind, f"{sha}.pdf", sha, title))
    con.commit()
    return con, fake, tmp


def findings(con, eia=5):
    return {("noise" if "noise" in r["text"] else "dust" if "dust" in r["text"] else "permit"): r for r in con.execute(
        "SELECT g.*, r.text FROM gaps g JOIN requirements r ON r.id=g.req_id WHERE g.eia_id=?", (eia,))}


def test_what_the_report_must_contain_is_looked_up_in_its_own_text(content):
    con, fake, tmp = content
    assert run(con, regs=(4,), eias=(5,))[0]
    sorted_ = dict(con.execute("SELECT text LIKE '%describe%', method FROM requirements GROUP BY 1").fetchall())
    assert sorted_ == {0: "promise", 1: "report"}
    assert scalar(con, "SELECT COUNT(*) FROM requirements WHERE method='report' AND terms IS NOT NULL") == 2
    got = findings(con)
    assert (got["noise"]["status"], got["noise"]["method"], got["noise"]["page"]) == ("covered", "report", 1)
    assert "40 decibel" in got["noise"]["quote"] and got["noise"]["commitment_ids"] == "[]"
    assert got["dust"]["method"] == "report" and got["dust"]["quote"] != ""
    assert (got["permit"]["method"], got["permit"]["status"]) == ("promise", "covered")
    # the requirements about content are screened apart, with the note; the comparison with promises is not asked about them
    asked = [u for k, u in fake.users if k == "applic"]
    assert any("must CONTAIN" in u and "noise" in u and "permit before" not in u.split("REQUIREMENTS")[1] for u in asked)
    # (they keep their place in a batch with others, but no batch is asked for their sake alone)
    assert all("permit before" in u for k, u in fake.users if k == "gap")
    d = report.collect(con, 5, SETTINGS)
    assert d["n_looked"] == 2 and not d["incomplete"]
    assert "looked up in its own text" in report.glance_text(d)[0] and wording.LOOKED_CAVEAT in report.glance_text(d)
    noise = next(f for f in d["findings"] if "noise" in f["req"])
    assert "40 decibel" in report._ev_text(noise) and "(p.1)" in report._ev_text(noise)
    assert "searched the report's own text" in report.steps_text(d)
    assert report.findings_headings(d)[0].endswith("not found in the report") and "contains" in report.cover_intro(d)
    assert report.build_pdf(con, 5, tmp / "c.pdf").stat().st_size > 2000
    assert report.build_docx(con, 5, tmp / "c.docx").stat().st_size > 2000
    fake.calls.clear()
    assert run(con, regs=(4,), eias=(5,))[0] and fake.calls == []


def test_a_quote_that_is_not_in_the_report_is_asked_for_again_and_never_used(content, monkeypatch):
    con, fake, _ = content
    plain, asked = fake.__call__, []

    def invent(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "find" and "noise" in user.split("\n")[0]:
            asked.append(user)
            return {"status": "covered", "quote": "The noise was measured thoroughly all around the site.", "rationale": "yes"}
        return out
    monkeypatch.setattr(llm, "call_json", invent)
    assert run(con, regs=(4,), eias=(5,))[0]
    noise = findings(con)["noise"]
    assert (noise["status"], noise["quote"], noise["page"]) == ("missing", None, None)
    assert "could be quoted" in noise["rationale"]
    assert len(asked) == 2 and "does not stand word for word" in asked[1]
    d = report.collect(con, 5, SETTINGS)
    f = next(f for f in d["findings"] if "noise" in f["req"])
    assert f["evidence"] == [] and report._ev_text(f).startswith("— (looked at page")


def test_what_is_not_found_gets_a_second_look(content, monkeypatch):
    con, _fake, _ = content
    from greta import search
    monkeypatch.setattr(search, "TOP", 1)
    monkeypatch.setattr(search, "SECOND", 1)
    monkeypatch.setattr(search, "CHUNK", 300)
    monkeypatch.setattr(search, "MIN_CHUNK", 20)
    # the first passage by rank speaks much of noise and describes nothing
    monkeypatch.setitem(PAGES, "shaF", ["2 Noise\nNoise noise noise, existing noise levels and more noise levels are a concern.\n",
                                        "5 Baseline\nThe noise at the house is described as 40 decibel.\n"] + ESIA_C[1:])
    log = []
    p = pipeline.Pipeline(con, SETTINGS, on_log=log.append)
    p.run([4], [5])
    noise = findings(con)["noise"]
    assert (noise["status"], noise["page"]) == ("covered", 2)
    assert noise["looked"] == "[1, 2]"


def test_an_unusable_answer_leaves_the_analysis_unfinished(content, monkeypatch):
    con, fake, _ = content
    plain = fake.__call__
    monkeypatch.setattr(llm, "call_json", lambda role, system, user, **kw:
                        None if (plain(role, system, user, **kw), fake.calls[-1])[1] == "find" else plain(role, system, user, **kw))
    ok, log = run(con, regs=(4,), eias=(5,))
    assert ok and any("2 requirements not assessed" in line for line in log)
    assert scalar(con, "SELECT COUNT(*) FROM gaps WHERE eia_id=5") == 1          # the permit, compared with promises
    assert "not complete" in report.collect(con, 5, SETTINGS)["incomplete"]


def test_the_user_decides_how_a_requirement_is_compared(content):
    con, fake, _ = content
    assert run(con, regs=(4,), eias=(5,))[0]
    law = con.execute("SELECT * FROM documents WHERE id=4").fetchone()
    rid = scalar(con, "SELECT id FROM requirements WHERE text LIKE '%dust%'")
    db.set_method(con, rid, "promise")
    assert "not complete" in report.collect(con, 5, SETTINGS)["incomplete"]
    assert pipeline.law_status(con, law) == "read"                   # a moment's preparation is due
    fake.calls.clear()
    assert run(con, regs=(4,), eias=(5,))[0]
    assert pipeline.law_status(con, law) == "ready" and findings(con)["dust"]["method"] == "promise"
    assert scalar(con, "SELECT method || method_own FROM requirements WHERE id=?", rid) == "promise1"
    assert "req" not in fake.calls and "scope" not in fake.calls      # the law is not read again
    permit = scalar(con, "SELECT id FROM requirements WHERE text LIKE '%permit%'")
    db.set_method(con, permit, "report")
    assert run(con, regs=(4,), eias=(5,))[0]
    assert findings(con)["permit"]["method"] == "report"
    assert scalar(con, "SELECT COUNT(*) FROM requirements WHERE id=? AND terms IS NOT NULL", permit) == 1


def test_a_law_prepared_before_methods_were_known_is_sorted_without_being_read_again(content):
    con, fake, _ = content
    assert run(con, regs=(4,), eias=(), laws_only=True)[0]
    con.execute("DELETE FROM step_state WHERE step='method'")
    con.execute("UPDATE requirements SET method=NULL, terms=NULL")
    con.commit()
    law = con.execute("SELECT * FROM documents WHERE id=4").fetchone()
    assert pipeline.law_status(con, law) == "read"
    fake.calls.clear()
    assert run(con, regs=(4,), eias=(), laws_only=True)[0]
    assert set(fake.calls) == {"method", "terms"} and pipeline.law_status(con, law) == "ready"


def test_only_a_clear_no_sets_aside_what_the_report_must_contain(content, monkeypatch):
    con, fake, _ = content
    plain = fake.__call__

    def unsure(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "applic":
            out = {"results": [dict(r, applies="unclear") for r in out["results"]]}
        return out
    monkeypatch.setattr(llm, "call_json", unsure)
    assert run(con, regs=(4,), eias=(5,))[0]
    got = dict(con.execute("SELECT r.method, a.applies FROM applicability a JOIN requirements r ON r.id=a.req_id "
                           "WHERE a.eia_id=5").fetchall())
    assert got == {"report": "yes", "promise": "unclear"}
    assert scalar(con, "SELECT COUNT(*) FROM gaps WHERE eia_id=5 AND method='report'") == 2
    assert report.collect(con, 5, SETTINGS)["unclear"] == 1


def test_without_search_words_the_law_is_ready_and_the_requirement_is_still_looked_up(content, monkeypatch):
    con, fake, _ = content
    plain = fake.__call__

    def wordless(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        return None if fake.calls[-1] == "terms" else out
    monkeypatch.setattr(llm, "call_json", wordless)
    ok, log = run(con, regs=(4,), eias=(5,))
    assert ok and any("searched by their own words" in line for line in log)
    assert pipeline.law_status(con, con.execute("SELECT * FROM documents WHERE id=4").fetchone()) == "ready"
    assert findings(con)["noise"]["status"] == "covered"


def test_sorting_a_law_does_not_ask_about_the_other_requirements_in_new_words(content):
    """A law prepared by an earlier GRETA is sorted: what was decided about the duties that are
    compared with commitments must stand, so their questions are worded as before."""
    con, fake, _ = content
    con.execute("UPDATE requirements SET method=NULL")
    assert run(con, regs=(4,), eias=(), laws_only=True)[0]
    con.execute("UPDATE requirements SET method='promise', method_own=1")      # as it was: everything compared
    con.commit()
    assert run(con, regs=(4,), eias=(5,))[0]
    before = {(k, u) for k, u in fake.users if k in ("applic", "gap")}
    permit = findings(con)["permit"]["status"]
    for rid, in con.execute("SELECT id FROM requirements WHERE text LIKE '%describe%'").fetchall():
        db.set_method(con, rid, "report")
    fake.users.clear()
    assert run(con, regs=(4,), eias=(5,))[0]
    new = {(k, u) for k, u in fake.users if k in ("applic", "gap")} - before
    assert all("must CONTAIN" in u for _k, u in new) and findings(con)["permit"]["status"] == permit


def test_a_quote_that_does_not_show_the_matter_marks_the_finding_and_never_lowers_it(content, monkeypatch):
    con, fake, tmp = content
    plain, checked = fake.__call__, []

    def strict(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "check":
            checked.append(user)
            if "noise" in user.split("\n")[0]:
                return {"shows": "no", "reason": "It speaks of something else."}
        return out
    monkeypatch.setattr(llm, "call_json", strict)
    assert run(con, regs=(4,), eias=(5,))[0]
    got = findings(con)
    assert (got["noise"]["status"], got["noise"]["doubt"], got["noise"]["page"]) == ("covered", 1, 1)
    assert "40 decibel" in got["noise"]["quote"] and "Check the quote" in got["noise"]["rationale"]
    assert "something else)." in got["noise"]["rationale"]
    assert (got["dust"]["status"], got["dust"]["doubt"], got["permit"]["doubt"]) == ("covered", None, None)
    assert all("QUOTATION (page " in u and "PASSAGE:" in u for u in checked)
    assert not any("permit" in u.split("\n")[0] for u in checked)           # only what is looked up in the text
    d = report.collect(con, 5, SETTINGS)
    noise = next(f for f in d["findings"] if "noise" in f["req"])
    assert d["n_doubt"] == 1 and report.status_marks(noise) == "low\ncheck quote"
    assert wording.doubt_note(1) in report.glance_text(d)
    covered = [f for f in d["findings"] if f["status"] == "covered"]
    assert covered[0]["doubt"] == 1                                        # to be read first
    assert report.build_pdf(con, 5, tmp / "d.pdf").stat().st_size > 2000
    assert report.build_docx(con, 5, tmp / "d.docx").stat().st_size > 2000


def test_a_doubted_quote_is_replaced_by_a_better_one_from_the_next_passages(content, monkeypatch):
    con, fake, _ = content
    from greta import search
    monkeypatch.setattr(search, "TOP", 1)
    monkeypatch.setattr(search, "SECOND", 2)
    monkeypatch.setattr(search, "CHUNK", 300)
    monkeypatch.setattr(search, "MIN_CHUNK", 20)
    monkeypatch.setitem(PAGES, "shaF", ["2 Noise\nNoise noise noise: the matter of existing noise levels is described as important.\n",
                                        "5 Baseline\nThe noise at the house is described as 40 decibel.\n"] + ESIA_C[1:])
    plain = fake.__call__

    def judge(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "check" and "important" in user.split("PASSAGE:")[0]:
            return {"shows": "no", "reason": "It only says that the matter is important."}
        if fake.calls[-1] == "find" and "40 decibel" in user:       # the second look sees both: it quotes the better one
            return {"status": "covered", "quote": "The noise at the house is described as 40 decibel.", "rationale": "ok"}
        return out
    monkeypatch.setattr(llm, "call_json", judge)
    assert run(con, regs=(4,), eias=(5,))[0]
    noise = findings(con)["noise"]
    assert (noise["status"], noise["doubt"], noise["page"]) == ("covered", None, 2)


def test_a_quote_that_cannot_be_checked_stands_and_says_so(content, monkeypatch):
    con, fake, _ = content
    plain = fake.__call__

    def mute(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        return None if fake.calls[-1] == "check" else out
    monkeypatch.setattr(llm, "call_json", mute)
    assert run(con, regs=(4,), eias=(5,))[0]
    noise = findings(con)["noise"]
    assert noise["status"] == "covered" and "could not be checked" in noise["rationale"]
    assert "check" in fake.fresh                                           # asked once more before giving up


def screened_out(fake, monkeypatch, words=("noise", "dust")):
    """The screening says "no" to the requirements about content that name one of `words`."""
    plain = fake.__call__

    def no(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "applic" and "must CONTAIN" in user:
            lines = {i: t for i, t in re.findall(r"^(r\d+) \| (.*)$", user, re.M)}
            out = {"results": [dict(r, applies="no", reason="Not mentioned.") if any(w in lines[r["id"]] for w in words)
                               else r for r in out["results"]]}
        return out
    monkeypatch.setattr(llm, "call_json", no)


def test_what_is_judged_not_to_apply_is_still_searched_and_listed_when_found(content, monkeypatch):
    con, fake, tmp = content
    screened_out(fake, monkeypatch)
    # the report holds the noise level; of dust it says nothing
    monkeypatch.setitem(PAGES, "shaF", ESIA_C)
    plain = llm.call_json

    def no_dust(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "find" and "dust" in user.split("\n")[0]:
            return {"status": "missing", "quote": "", "severity": "medium", "rationale": "nothing on dust"}
        return out
    monkeypatch.setattr(llm, "call_json", no_dust)
    ok, log = run(con, regs=(4,), eias=(5,))
    assert ok and any("2 of them judged not to apply" in line for line in log)
    assert any("1 of 2 judged not to apply were found" in line for line in log)
    applies = dict(con.execute("SELECT CASE WHEN r.text LIKE '%noise%' THEN 'noise' WHEN r.text LIKE '%dust%' THEN 'dust' "
                               "ELSE 'permit' END, a.applies FROM applicability a JOIN requirements r ON r.id=a.req_id "
                               "WHERE a.eia_id=5").fetchall())
    assert applies == {"noise": "found", "dust": "no", "permit": "yes"}
    got = findings(con)
    assert set(got) == {"noise", "permit"} and got["noise"]["status"] == "covered"
    assert "judged that it does not apply (Not mentioned)" in got["noise"]["rationale"]
    d = report.collect(con, 5, SETTINGS)
    c, fu = d["counts"], d["funnel"]
    assert c["n/a"] == 1 and c["covered"] + c["partial"] + c["missing"] == 2 and not d["incomplete"]
    assert fu["extracted"] - fu["authority"] - fu["outside"] == 2 + c["n/a"] + d["unclear"] + d["n_general"]
    assert [x["req"] for x in d["not_applicable"]] and "dust" in d["not_applicable"][0]["req"]
    table = {s.step: s for s in pipeline.estimate(con, [4], [5], SETTINGS).steps}
    assert table["gap"].calls == 0 and table["applicability"].found == {"compare": 2, "general": 0, "set_aside": 1,
                                                                       "unclear": 0}
    fake.calls.clear()
    assert run(con, regs=(4,), eias=(5,))[0] and fake.calls == []           # and it stays done
    assert report.build_pdf(con, 5, tmp / "s.pdf").stat().st_size > 2000
    # screened again with the same outcome: what was found is looked for again, and nothing is counted twice
    con.execute("DELETE FROM step_state WHERE doc_id=5 AND step='applicability'")
    con.commit()
    assert run(con, regs=(4,), eias=(5,))[0] and "find" in fake.calls
    d = report.collect(con, 5, SETTINGS)
    assert d["counts"]["n/a"] == 1 and len(d["findings"]) == 2 and not d["incomplete"]


def test_a_law_set_aside_as_a_whole_is_not_searched_for(content, monkeypatch):
    con, fake, _ = content
    plain = fake.__call__

    def aside(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "law":
            return {"results": [{"id": "L4", "relevant": "no", "reason": "another trade"},
                                {"id": "L1", "relevant": "yes", "reason": "general"}]}
        return out
    monkeypatch.setattr(llm, "call_json", aside)
    assert run(con, regs=(1, 4), eias=(5,))[0]
    assert "find" not in fake.calls
    assert scalar(con, "SELECT COUNT(*) FROM applicability WHERE eia_id=5 AND applies='found'") == 0
    assert scalar(con, "SELECT COUNT(*) FROM gaps g JOIN requirements r ON r.id=g.req_id WHERE r.doc_id=4") == 0


def test_part_of_what_does_not_apply_never_becomes_a_gap_but_the_page_is_given(content, monkeypatch):
    con, fake, _ = content
    screened_out(fake, monkeypatch, words=("noise",))
    plain = llm.call_json

    def half(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "find" and "noise" in user.split("\n")[0]:
            return dict(out, status="partial")
        return out
    monkeypatch.setattr(llm, "call_json", half)
    ok, log = run(con, regs=(4,), eias=(5,))
    assert ok and any("0 of 1 judged not to apply" in line and "1 more are partly there" in line for line in log)
    assert "noise" not in findings(con)
    where = "SELECT a.applies, a.reason FROM applicability a JOIN requirements r ON r.id=a.req_id WHERE r.text LIKE '%noise%'"
    assert tuple(con.execute(where).fetchone()) == ("no", "Not mentioned." + wording.part_found(1))
    d = report.collect(con, 5, SETTINGS)
    assert d["counts"]["n/a"] == 1 and "see page 1" in d["not_applicable"][0]["reason"]
    con.execute("DELETE FROM step_state WHERE doc_id=5 AND step='gap'")        # compared again: said once, not twice
    con.commit()
    assert run(con, regs=(4,), eias=(5,))[0]
    assert con.execute(where).fetchone()["reason"].count("see page") == 1


def test_search_words_of_the_users_own_are_used_and_stay(content):
    con, fake, tmp = content
    assert run(con, regs=(4,), eias=(5,))[0]
    law = con.execute("SELECT * FROM documents WHERE id=4").fetchone()
    rid = scalar(con, "SELECT id FROM requirements WHERE text LIKE '%noise%'")
    row = "SELECT terms, terms_own FROM requirements WHERE id=?"
    db.set_terms(con, rid, ["decibel", "baseline"])
    assert "not complete" in report.collect(con, 5, SETTINGS)["incomplete"]
    assert pipeline.law_status(con, law) == "ready"                       # nothing about the law is to be done again
    fake.calls.clear()
    assert run(con, regs=(4,), eias=(5,))[0]
    assert "terms" not in fake.calls and tuple(con.execute(row, (rid,)).fetchone()) == ('["decibel", "baseline"]', 1)
    d = report.collect(con, 5, SETTINGS)
    assert (d["n_own_words"], d["n_own_method"], d["incomplete"]) == (1, 0, "")
    assert "the search words of 1 requirement" in report.limits_text(d)[0]
    # the law sorted again (another wording, or a changed choice): the words stay the user's
    dust = scalar(con, "SELECT id FROM requirements WHERE text LIKE '%dust%'")
    db.set_method(con, dust, "promise")
    db.set_method(con, rid, "promise")
    assert run(con, regs=(4,), eias=(5,))[0]
    assert tuple(con.execute(row, (rid,)).fetchone()) == ('["decibel", "baseline"]', 1)
    db.set_method(con, rid, "report")
    assert run(con, regs=(4,), eias=(5,))[0]
    assert tuple(con.execute(row, (rid,)).fetchone()) == ('["decibel", "baseline"]', 1)
    d = report.collect(con, 5, SETTINGS)
    assert d["n_own_method"] >= 1 and "how" in report.limits_text(d)[0]
    # … until GRETA's own are asked for: the law is prepared again and they are made
    db.set_terms(con, rid, None)
    assert pipeline.law_status(con, law) == "read" and tuple(con.execute(row, (rid,)).fetchone()) == (None, 0)
    assert run(con, regs=(4,), eias=(5,))[0]
    assert tuple(con.execute(row, (rid,)).fetchone()) == ('["noise"]', 0)


def test_a_report_says_how_each_finding_was_checked_in_which_language_and_how_far_that_is_tried(content):
    con, _fake, tmp = content
    assert run(con, regs=(4,), eias=(5,))[0]
    d = report.collect(con, 5, SETTINGS)
    marks = {("noise" if "noise" in f["req"] else "dust" if "dust" in f["req"] else "permit"): report.source_line(d, f)[1]
             for f in d["findings"]}
    assert marks == {"noise": "looked up in the report's text", "dust": "looked up in the report's text",
                     "permit": "compared with commitments"}
    assert d["language"] == "en" and ("Documents read as", "English") in report.cover_blocks(d)[1][1]
    said = " ".join(report.limits_text(d))
    assert "not been measured for documents in English" in said and "commitments has not been measured" in said
    norwegian = " ".join(report.limits_text(dict(d, language="nb")))
    assert "documents in" not in norwegian and "not been measured for other subjects" in norwegian
    from docx import Document
    word = Document(report.build_docx(con, 5, tmp / "m.docx"))
    text = "\n".join([p.text for p in word.paragraphs] + [c.text for t in word.tables for r in t.rows for c in r.cells])
    assert "Documents read as: English" in text and "compared with commitments" in text and "eight Norwegian" in text
    assert report.build_pdf(con, 5, tmp / "m.pdf").stat().st_size > 2000


def test_a_report_without_anything_looked_up_marks_no_finding_but_says_what_is_untried(env):
    con, _fake, _ = env
    assert run(con)[0]
    d = report.collect(con, 3, SETTINGS)
    assert all(report.source_line(d, f)[1] == "" for f in d["findings"])
    assert report.limits_text(d) == ["The comparison of requirements with commitments has not been measured against a "
                                     "reviewer's judgement."]


# ---------------------------------------- a report that repeats the law has promised nothing by it
def repeating_the_law(monkeypatch, fake, sentence):
    """A model that takes the law's sentence, quoted in the report, for a commitment."""
    monkeypatch.setitem(PAGES, "shaE", ["2 Legal framework\nThe Act provides: " + sentence + "\n" + ESIA[0]])
    plain = fake.__call__

    def taken(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "commit" and sentence in user:
            out["commitments"].append({"quote": sentence, "commitment": sentence, "topic": "waste", "type": "compliance"})
        return out
    monkeypatch.setattr(llm, "call_json", taken)


def test_a_law_quoted_in_the_report_is_never_evidence(env, monkeypatch):
    con, fake, tmp = env
    sentence = "A developer shall allow inspectors to enter the site at any reasonable time."
    repeating_the_law(monkeypatch, fake, sentence)
    ok, log = run(con)
    assert ok
    kept = scalar(con, "SELECT id FROM commitments WHERE quote=?", sentence)            # kept, for the reviewer to see
    assert wording.law_words_left_out(1) in "\n".join(log)
    assert all(f"c{kept} (" not in u for k, u in fake.users if k == "gap")              # never offered to the judge
    d = report.collect(con, 3, SETTINGS)
    assert d["law_word_pages"] == [1] and not d["incomplete"]
    assert any("repeats the wording of a law (page 1)" in x for x in report.reading_text(d))
    assert report.build_pdf(con, 3, tmp / "l.pdf").stat().st_size > 2000
    # an analysis made before GRETA looked for this rests a finding on it: the report says it is out of date
    con.execute("UPDATE gaps SET commitment_ids=? WHERE req_id=(SELECT MIN(req_id) FROM gaps)", (f"[{kept}]",))
    con.commit()
    assert report.collect(con, 3, SETTINGS)["incomplete"] == wording.LAW_WORDS_SINCE


def test_a_law_quoted_in_the_report_does_not_show_what_the_report_must_contain(content, monkeypatch):
    con, fake, _ = content
    quoted = "A developer shall describe the existing noise levels in the report."
    monkeypatch.setitem(PAGES, "shaF", ["2 Noise\nThe Act provides: " + quoted + "\n"] + ESIA_C)
    plain, asked = fake.__call__, []

    def takes_the_law(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "find" and "noise" in user.split("\n")[0]:
            asked.append(user)
            return {"status": "covered", "quote": quoted, "rationale": "yes"}
        return out
    monkeypatch.setattr(llm, "call_json", takes_the_law)
    assert run(con, regs=(4,), eias=(5,))[0]
    noise = findings(con)["noise"]
    assert (noise["status"], noise["quote"]) == ("missing", None)
    assert noise["rationale"] == wording.ONLY_LAW_WORDS
    assert len(asked) >= 2 and "wording of a law" in asked[1]


def test_a_selected_law_that_gives_nothing_to_compare_is_named_in_the_report(env, monkeypatch):
    """A convention binds states: every requirement read from it was an authority's, and the report
    did not say a word about it, as if it had never been selected."""
    con, fake, tmp = env
    monkeypatch.setitem(PAGES, "shaC", ["PART I\n1. Reports\nThe Authority shall publish a yearly report.\n" + FILLER])
    monkeypatch.setitem(PAGES, "shaD", ["PART I\n1. Purpose\nThis Act is about records.\n" + FILLER])
    for i, sha, title in ((6, "shaC", "Law C"), (7, "shaD", "Law D")):
        con.execute("INSERT INTO documents(id, kind, relpath, sha, title) VALUES(?,?,?,?,?)",
                    (i, "regulation", f"{sha}.pdf", sha, title))
    con.commit()
    assert run(con, regs=(1, 2, 6, 7))[0]
    d = report.collect(con, 3, SETTINGS)
    assert [x["law"] for x in d["idle"]] == ["Law C", "Law D"] and d["n_selected"] == 4 and not d["incomplete"]
    c, fu = d["counts"], d["funnel"]
    assert fu["extracted"] == 8 and fu["authority"] == 2        # Law C's requirement is counted, and where it went
    assert fu["extracted"] - fu["authority"] - fu["outside"] == c["covered"] + c["partial"] + c["missing"] + c["n/a"] + d["unclear"] + d["n_general"]
    assert any("Nothing from 2 of the 4 selected laws" in line and "Law C; Law D" in line for line in report.glance_text(d))
    assert report.laws_text(d) == ["Regulations used: Law A; Law B", wording.IDLE_HEADING,
                                   "Law C: of 1 requirement read, 1 binds only authorities.",
                                   "Law D: no requirement was read from it."]
    assert ("Compared against", "2 of 4 selected laws and regulations (see section 7)") in report.cover_blocks(d)[1][1]
    assert report.build_pdf(con, 3, tmp / "r.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "r.docx").stat().st_size > 2000

    fake.calls.clear()                                          # the laws chosen are noted also when nothing
    assert run(con, regs=(1, 2))[0] and fake.calls == []        # is compared anew
    d = report.collect(con, 3, SETTINGS)
    assert d["idle"] == [] and d["n_selected"] == 2 and report.laws_text(d) == ["Regulations used: Law A; Law B"]

    assert run(con, regs=(1, 2, 6))[0]
    con.execute("DELETE FROM documents WHERE id=6")             # removed, and its number given to another file
    con.execute("INSERT INTO documents(id, kind, relpath, sha, title) VALUES(6, 'regulation', 'new.pdf', 'shaD', 'New law')")
    con.commit()
    assert report.collect(con, 3, SETTINGS)["idle"] == []


def test_a_law_set_aside_as_a_whole_is_named_also_in_an_analysis_made_before_the_laws_were_noted(env, monkeypatch):
    con, fake, _ = env
    def nothing_of_law_b(role, system, user, **kw):
        out = fake(role, system, user, **kw)
        if fake.calls[-1] == "law":
            out["results"] = [dict(r, relevant="no" if r["id"] == "L2" else "yes") for r in out["results"]]
        return out
    monkeypatch.setattr(llm, "call_json", nothing_of_law_b)
    assert run(con)[0]
    con.execute("DELETE FROM step_state WHERE step='laws'")
    con.commit()
    d = report.collect(con, 3, SETTINGS)
    assert d["n_selected"] == 2 and [x["law"] for x in d["idle"]] == ["Law B"]
    assert report.laws_text(d)[-1] == ("Law B: of 2 requirements read, 2 were set aside with the whole law as not "
                                       "applicable (section 5).")


def test_a_guideline_is_read_in_full_with_an_instruction_of_its_own_and_kept_apart_in_the_report(env, monkeypatch):
    """A guideline says "should" where a law says "shall". Read as a law, no piece of it had the
    words of a duty, so the model saw nothing of it. Said to be a guideline, all of it is read,
    with another instruction, and what comes of it is in none of the figures for the laws."""
    con, fake, tmp = env
    monkeypatch.setitem(PAGES, "shaG", GUIDE)
    con.execute("INSERT INTO documents(id, kind, relpath, sha, title) VALUES(8, 'regulation', 'shaG.pdf', 'shaG', 'Guide G')")
    con.commit()
    row = lambda i: con.execute("SELECT * FROM documents WHERE id=?", (i,)).fetchone()
    ok, log = run(con, regs=(1, 2, 8))
    assert ok and scalar(con, "SELECT COUNT(*) FROM requirements WHERE doc_id=8") == 0 and "guide" not in fake.calls
    said = [line for line in log if "reads like a guideline" in line]
    assert len(said) == 1 and "Guide G" in said[0] and "6 times" in said[0]       # GRETA says so, and changes nothing
    assert any("Guide G" in w for w in pipeline.estimate(con, [1, 2, 8], [3], SETTINGS).warnings)
    before = report.collect(con, 3, SETTINGS)
    assert before["guide"] is None and [x["law"] for x in before["idle"]] == ["Guide G"] and not before["incomplete"]

    about_laws = {(kind, user) for kind, user in fake.users if kind in ("law", "applic", "gap")}
    fake.users.clear()

    assert db.set_standing(con, 8, config.GUIDANCE) and not db.set_standing(con, 8, config.GUIDANCE)
    assert pipeline.law_status(con, row(8)) != "ready" and pipeline.law_status(con, row(1)) == "ready"
    assert pipeline.esia_status(con, row(3)) != "analysed"                        # it rested on that document
    assert "not complete" in report.collect(con, 3, SETTINGS)["incomplete"]
    assert not any("Guide G" in w for w in pipeline.estimate(con, [1, 2, 8], [3], SETTINGS).warnings)

    fake.calls.clear()
    ok, log = run(con, regs=(1, 2, 8))
    assert ok and fake.calls.count("guide") == 1 and "req" not in fake.calls      # the laws are not read again
    assert fake.systems["guide"] == extract.GUIDE_SYSTEM and not any("reads like a guideline" in x for x in log)
    got = con.execute("SELECT addressee FROM requirements WHERE doc_id=8").fetchall()
    assert len(got) == 5 and [r[0] for r in got].count("authority") == 1
    assert pipeline.law_status(con, row(8)) == "ready"
    # The model is asked about the laws and about the guideline apart: every question about the laws
    # is word for word the one asked without the guideline (and so answered from what is stored).
    asked = {(kind, user) for kind, user in fake.users if kind in ("law", "applic", "gap")}
    assert about_laws and about_laws < asked
    assert not any("should" in user for _kind, user in about_laws)
    assert all("should" in user and "shall" not in user for _kind, user in asked - about_laws)

    d = report.collect(con, 3, SETTINGS)
    g = d["guide"]
    assert not d["incomplete"] and d["n_selected"] == 2 and g["selected"] == 1 and d["idle"] == []
    # the figures for the laws are what they were without it
    assert d["counts"] == before["counts"] and d["funnel"] == before["funnel"] and d["coverage"] == before["coverage"]
    assert [f["req"] for f in d["findings"]] == [f["req"] for f in before["findings"]]
    assert not any(f["guide"] for f in d["findings"]) and all(f["guide"] and f["law"] == "Guide G" for f in g["findings"])
    assert g["extracted"] == 5 and g["authority"] == 1 and g["counts"] == {"missing": 3, "partial": 0, "covered": 1}
    assert g["extracted"] - g["authority"] - g["outside"] == sum(g["counts"].values()) + g["na"] + g["unclear"] + g["general"]
    assert {f["method"] for f in g["findings"]} == {"report", None} or {f["method"] for f in g["findings"]} == {"report", "promise"}
    text = " ".join(report.glance_text(d))
    assert "kept apart from the laws" in text and "not a breach of the law" in text and "Indicative coverage" in text
    assert ("Compared against", "2 laws and regulations and 1 guideline or standard (listed in section 7)") \
        in report.cover_blocks(d)[1][1]
    assert report.laws_text(d) == ["Regulations used: Law A; Law B", "Guidelines and standards used: Guide G"]
    assert len(report.funnel_text(d)) == 2 and "read in full" in report.funnel_text(d)[1]
    assert any("guidelines and standards has not been measured" in x for x in report.limits_text(d))
    assert report.build_pdf(con, 3, tmp / "r.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "r.docx").stat().st_size > 2000

    # Said to be a law again: what was read from it as a guideline is not what a law's reading gives
    assert db.set_standing(con, 8, config.LAW) and pipeline.law_status(con, row(8)) != "ready"
    assert pipeline.esia_status(con, row(3)) != "analysed"


def test_a_review_against_guidelines_only_has_no_figures_for_laws(env, monkeypatch):
    con, _fake, tmp = env
    monkeypatch.setitem(PAGES, "shaG", GUIDE)
    con.execute("INSERT INTO documents(id, kind, relpath, sha, title, standing) "
                "VALUES(8, 'regulation', 'shaG.pdf', 'shaG', 'Guide G', 'guidance')")
    con.commit()
    assert run(con, regs=(8,))[0]
    d = report.collect(con, 3, SETTINGS)
    assert d["n_selected"] == 0 and d["findings"] == [] and len(d["guide"]["findings"]) == 4 and not d["incomplete"]
    text = report.glance_text(d)
    assert text[0] == wording.NO_LAWS and not any("Indicative coverage" in x or "selected laws after" in x for x in text)
    rows = dict(report.cover_blocks(d)[2][1])
    assert "Requirements compared" not in rows and rows["Guidelines and standards: covered / partial / missing"].startswith("1 / 0 / 3")
    assert ("Compared against", "1 guideline or standard (listed in section 7)") in report.cover_blocks(d)[1][1]
    assert report.build_pdf(con, 3, tmp / "r.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "r.docx").stat().st_size > 2000


def test_what_is_undetermined_is_compared_apart_and_counted_in_no_figure(env, monkeypatch):
    con, fake, tmp = env
    assert run(con)[0]
    asked = [u for kind, u in fake.users if kind == "gap"]
    before = report.collect(con, 3, SETTINGS)
    assert before["uncertain"] == [] and sum(before["uncertain_counts"].values()) == 0

    # the screen cannot decide about the waste requirement
    waste = scalar(con, "SELECT id FROM requirements WHERE text LIKE '%hazardous waste%'")
    plain = fake.__call__

    def unsure(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "applic":
            out = {"results": [dict(r, applies="unclear", reason="no tank is described") if r["id"] == f"r{waste}" else r
                               for r in out["results"]]}
        return out
    monkeypatch.setattr(llm, "call_json", unsure)
    con.execute("DELETE FROM step_state WHERE doc_id=3 AND step IN ('applicability', 'gap')")
    con.commit()
    fake.users.clear()
    ok, log = run(con)
    assert ok and any("compared apart" in line for line in log)
    # it is compared, by itself, and the question about the others no longer holds it
    questions = [u for kind, u in fake.users if kind == "gap"]
    assert sum(f"REQUIREMENT r{waste}" in u for u in questions) == 1
    assert all(u.count("REQUIREMENT r") == 1 for u in questions if f"REQUIREMENT r{waste}" in u)
    assert asked and not any(f"REQUIREMENT r{waste}" in u and u.count("REQUIREMENT r") > 1 for u in questions)

    d = report.collect(con, 3, SETTINGS)
    c, fu = d["counts"], d["funnel"]
    assert [f["req_id"] for f in d["uncertain"]] == [waste] and d["uncertain"][0]["status"] == "covered"
    assert waste not in [f["req_id"] for f in d["findings"]]
    assert c["covered"] == before["counts"]["covered"] - 1 and d["uncertain_counts"]["covered"] == 1 and d["unclear"] == 1
    assert fu["extracted"] - fu["authority"] - fu["outside"] == c["covered"] + c["partial"] + c["missing"] + c["n/a"] + d["unclear"] + d["n_general"]
    assert report.not_compared(d) == [] and not d["incomplete"]
    text = " ".join(report.glance_text(d))
    assert "It was compared" not in text and "1 covered, 0 partial, 0 missing" in text
    found = pipeline.found(con, [1, 2], [3])["gap"]
    assert found == {k: c[k] for k in ("covered", "partial", "missing")}
    assert report.build_pdf(con, 3, tmp / "u.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "u.docx").stat().st_size > 2000
    from docx import Document
    doc = Document(tmp / "u.docx")
    words = "\n".join([p.text for p in doc.paragraphs] + [x.text for t in doc.tables for r in t.rows for x in r.cells])
    assert wording.UNCERTAIN_INTRO in words and "Uncertain whether it applies: no tank is described" in words

    # an analysis made before: the requirement is listed with the reason, as it was
    con.execute("DELETE FROM gaps WHERE eia_id=3 AND req_id=?", (waste,))
    con.commit()
    old = report.collect(con, 3, SETTINGS)
    assert old["uncertain"] == [] and [u["req_id"] for u in report.not_compared(old)] == [waste]
    assert "compared with the report apart" not in " ".join(report.glance_text(old))
    assert report.build_pdf(con, 3, tmp / "o.pdf").stat().st_size > 2000
    assert report.build_docx(con, 3, tmp / "o.docx").stat().st_size > 2000


def test_a_new_wording_of_the_sorting_sorts_the_laws_again_and_does_not_read_them(env):
    con, fake, _ = env
    assert run(con, eias=(), laws_only=True)[0]
    assert instructions.save("general", instructions.get("general").standard + "\nBe strict.")
    fake.calls.clear()
    assert run(con, eias=(), laws_only=True)[0]
    assert {"scope", "general"} <= set(fake.calls) and "req" not in fake.calls


def test_a_lock_left_by_a_program_that_has_ended_is_taken_over(tmp_path):
    import subprocess
    import sys
    ended = subprocess.Popen([sys.executable, "-c", "pass"])
    ended.wait()
    running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        path = tmp_path / "run.lock"
        path.write_text(f"{running.pid} x")
        assert pipeline.RunLock(path).in_use() and running.poll() is None        # asking after it does not end it
        path.write_text(f"{ended.pid} x")
        del ended                                                                 # Windows keeps the number while it is held
        import gc
        gc.collect()
        lock = pipeline.RunLock(path)
        assert not lock.in_use()
        lock.acquire()
        lock.release()
    finally:
        running.kill()
        running.wait()


def test_what_is_set_aside_is_looked_at_again_and_comes_back_only_with_the_reports_words(env):
    con, fake, _ = env
    fake.concerns = ("dam", "The proponent will store hazardous waste in bunded containers.")
    ok, log = run(con)
    assert ok and "aside" in fake.calls
    back = con.execute("SELECT a.applies, a.reason, r.id FROM applicability a JOIN requirements r ON r.id=a.req_id "
                       "WHERE a.eia_id=3 AND r.text LIKE '%dam%'").fetchone()
    assert back["applies"] == "unclear" and "Set aside at first" in back["reason"] and "bunded containers" in back["reason"]
    assert scalar(con, "SELECT COUNT(*) FROM gaps WHERE eia_id=3 AND req_id=?", back["id"]) == 1        # compared
    d = report.collect(con, 3, SETTINGS)
    assert not d["incomplete"] and any(f["req_id"] == back["id"] for f in d["uncertain"])                # kept apart
    assert not any(f["req_id"] == back["id"] for f in d["findings"])
    assert any("looked at again in the report's text: 1 concerns the project after all" in line for line in log)
    fake.calls.clear()
    assert run(con)[0] and not fake.calls                              # nothing is asked a second time


def test_a_second_look_without_a_quote_of_the_report_leaves_the_requirement_set_aside(env):
    con, fake, _ = env
    fake.concerns = ("dam", "The proponent will raise a dam of forty metres across the river.")      # not in the report
    assert run(con)[0]
    assert scalar(con, "SELECT a.applies FROM applicability a JOIN requirements r ON r.id=a.req_id "
                       "WHERE a.eia_id=3 AND r.text LIKE '%dam%'") == "no"
    from greta import search
    hit = [pdf_text.Chunk("[[PAGE 1]]\nThe pit will be left open on 35 hectares at any time.", 1, 1)]
    said = "The pit will be left open on 35 hectares at any time."
    assert search.parse_aside({"concerns": "yes", "quote": said}, hit) == {"concerns": True, "quote": said, "page": 1}
    assert search.parse_aside({"concerns": "no", "quote": said}, hit)["concerns"] is False
    assert search.parse_aside({"concerns": "perhaps"}, hit) is None and search.parse_aside([], hit) is None


def _a_page_counter(monkeypatch, answers=None, sees=True):
    """A model that reads pictures: two tables and a photograph on the first page, text elsewhere."""
    asked = []

    def look(role, question, png, *, settings, max_tokens=300):
        asked.append(png)
        if answers is not None:
            return answers(png)
        first = png.endswith(b"1")
        return {"main": "table" if first else "text", "tables": 2 if first else 0, "maps": 0,
                "photos": 1 if first else 0, "figures": 0}
    monkeypatch.setattr(llm, "look_json", look)
    monkeypatch.setattr(contents, "sees", lambda settings: sees)
    monkeypatch.setattr(pdf_text, "page_pictures", lambda relpath, numbers, px: [f"{relpath} {n}".encode() for n in numbers])
    return asked


def _counting():
    s = copy.deepcopy(SETTINGS)
    s["report"]["count_contents"] = True
    return s


def test_the_pages_are_counted_only_when_asked_and_once(env, monkeypatch):
    con, _fake, tmp = env
    monkeypatch.setattr(pdf_text, "text_dir", lambda create=False: tmp)
    monkeypatch.setitem(PAGES, "shaE", ESIA + ["A second page of the report."])
    asked = _a_page_counter(monkeypatch)
    assert run(con)[0] and asked == []                                     # not asked for: no question
    assert "contents" not in [s.step for s in pipeline.estimate(con, [1, 2], [3], SETTINGS).steps]
    assert report.collect(con, 3, SETTINGS)["contents"] is None

    est = pipeline.estimate(con, [1, 2], [3], _counting())                 # analysed, but not counted: still to do
    row = {s.step: s for s in est.steps}["contents"]
    assert (row.calls, row.done, row.of, est.esias_todo) == (2, 0, 1, 1) and row.seconds > 0
    log, seen = [], []
    p = pipeline.Pipeline(con, _counting(), on_log=log.append, on_progress=lambda *a: seen.append(a))
    assert p.run([1, 2], [3]) and len(asked) == 2 and ("contents", 2, 2, "ESIA E") in seen
    assert any("2 tables, 0 maps, 1 photograph, 0 figures, on 2 pages" in line for line in log)
    assert p.run([1, 2], [3], force=True) and len(asked) == 2              # a page is asked about once
    est = pipeline.estimate(con, [1, 2], [3], _counting())
    row = {s.step: s for s in est.steps}["contents"]
    assert (row.calls, row.done, est.esias_todo) == (0, 1, 0)
    assert wording.step_done("contents", row.done, row.of, row.found)[0] == "1 of 1 report · 2 tables, 0 maps, 1 photograph, 0 figures"

    d = report.collect(con, 3, SETTINGS)                                   # shown although the tick is off by now
    c = d["contents"]
    assert (c["model"], c["counted"], c["tables"], c["tables_pages"], c["photos"]) == ("fake", 2, 2, 1, 1)
    import pymupdf
    from docx import Document
    text = " ".join(" ".join(pg.get_text().split()) for pg in pymupdf.open(report.build_pdf(con, 3, tmp / "c.pdf")))
    assert wording.CONTENTS_HEADING in text and "all 2 pages" in text
    word = Document(report.build_docx(con, 3, tmp / "c.docx"))
    rows = [[x.text for x in r.cells] for t in word.tables if t.rows[0].cells[1].text == "Number" for r in t.rows]
    assert ["Tables", "2", "1 (50 %)"] in rows


def test_a_model_that_cannot_count_costs_the_counts_and_nothing_else(env, monkeypatch):
    con, _fake, tmp = env
    monkeypatch.setattr(pdf_text, "text_dir", lambda create=False: tmp)
    asked = _a_page_counter(monkeypatch, sees=False)
    log = []
    assert pipeline.Pipeline(con, _counting(), on_log=log.append).run([1, 2], [3]) and asked == []
    assert any("did not read the test picture" in line for line in log) and scalar(con, "SELECT COUNT(*) FROM gaps") == 3
    # an answer that cannot be used is asked for twice, kept nowhere, and asked again by the next run
    asked = _a_page_counter(monkeypatch, answers=lambda png: {"main": "poem"})
    log.clear()
    p = pipeline.Pipeline(con, _counting(), on_log=log.append)
    assert p.run([1, 2], [3]) and len(asked) == 2 and any("could not be counted" in line for line in log)
    assert report.collect(con, 3, SETTINGS)["contents"] is None
    assert p.run([1, 2], [3]) and len(asked) == 4


def test_a_count_that_breaks_off_leaves_the_run_complete(env, monkeypatch):
    con, _fake, tmp = env
    monkeypatch.setattr(pdf_text, "text_dir", lambda create=False: tmp)
    monkeypatch.setitem(PAGES, "shaE", ESIA + ["A second page of the report."])

    def drops_out(png):
        if png.endswith(b"2"):
            raise llm.LLMError("Cannot reach the model server.")
        return {"main": "text", "tables": 0, "maps": 0, "photos": 0, "figures": 0}
    _a_page_counter(monkeypatch, answers=drops_out)
    log = []
    # the run is a completed one, so its reports are written; what was counted is kept
    assert pipeline.Pipeline(con, _counting(), on_log=log.append).run([1, 2], [3])
    assert scalar(con, "SELECT COUNT(*) FROM gaps") == 3 and log[-1] == "COMPLETED: Analysis"
    assert any(line.startswith("WARNING: ") and "stopped at ESIA E" in line for line in log)
    assert report.collect(con, 3, SETTINGS)["contents"]["counted"] == 1
    row = {s.step: s for s in pipeline.estimate(con, [1, 2], [3], _counting()).steps}["contents"]
    assert (row.calls, row.done) == (1, 0)


def test_an_answer_about_a_page_is_checked():
    good = {"main": "Map", "tables": "1", "maps": 2, "photos": 0, "figures": 0}
    assert contents.parse(good) == {"main": "map", "tables": 1, "maps": 2, "photos": 0, "figures": 0}
    for bad in (None, [], {}, {**good, "main": "poem"}, {**good, "maps": -1}, {**good, "maps": 1000},
                {**good, "maps": "many"}, {**good, "maps": True}, {k: v for k, v in good.items() if k != "figures"}):
        assert contents.parse(bad) is None
    t = contents.totals({"1": good, "2": {**good, "tables": 0}, "3": "?"})
    assert (t["counted"], t["tables"], t["tables_pages"], t["maps"], t["maps_pages"]) == (2, 1, 1, 4, 2)


def _unsure_about_waste(con, fake, monkeypatch) -> int:
    """From here on the screen cannot decide about the waste requirement. → its number."""
    waste = scalar(con, "SELECT id FROM requirements WHERE text LIKE '%hazardous waste%'")
    plain = fake.__call__

    def unsure(role, system, user, **kw):
        out = plain(role, system, user, **kw)
        if fake.calls[-1] == "applic":
            out = {"results": [dict(r, applies="unclear", reason="no tank is described") if r["id"] == f"r{waste}" else r
                               for r in out["results"]]}
        return out
    monkeypatch.setattr(llm, "call_json", unsure)
    return waste


def test_the_undetermined_are_compared_only_where_that_is_chosen(env, monkeypatch):
    con, fake, tmp = env
    assert run(con, eias=(), laws_only=True)[0]
    waste = _unsure_about_waste(con, fake, monkeypatch)
    listed = copy.deepcopy(SETTINGS)
    listed["report"]["compare_undetermined"] = False
    compared = lambda: {r[0] for r in con.execute("SELECT req_id FROM gaps WHERE eia_id=3")}
    log = []
    assert pipeline.Pipeline(con, listed, on_log=log.append).run([1, 2], [3])
    assert waste not in compared() and any("listed and not compared" in line for line in log)
    d = report.collect(con, 3, listed)
    assert d["uncertain"] == [] and [u["req_id"] for u in report.not_compared(d)] == [waste] and not d["incomplete"]
    assert pipeline.estimate(con, [1, 2], [3], listed).esias_todo == 0

    # chosen again: the comparison is due, and what it takes is said whatever is chosen
    assert pipeline.estimate(con, [1, 2], [3], SETTINGS).esias_todo == 1
    cost = pipeline.choice_costs(con, [1, 2], [3], listed)
    assert cost["esias"] == 1 and cost["unscreened"] == 0 and cost["undetermined_seconds"] > 0
    assert cost["pages"] == len(PAGES["shaE"])
    assert pipeline.Pipeline(con, SETTINGS).run([1, 2], [3]) and waste in compared()

    # turned off afterwards, nothing is due and nothing is discarded
    fake.calls.clear()
    assert pipeline.estimate(con, [1, 2], [3], listed).esias_todo == 0
    assert pipeline.Pipeline(con, listed).run([1, 2], [3]) and fake.calls == [] and waste in compared()
    assert pipeline.choice_costs(con, [1, 2], [3], listed)["undetermined_seconds"] == 0
    # an analysis done from the start follows the choice
    assert pipeline.Pipeline(con, listed).run([1, 2], [3], force=True) and waste not in compared()
    assert pipeline.estimate(con, [1, 2], [3], listed).esias_todo == 0


def _written(con, tmp, monkeypatch, parts=None, left_out=()):
    """The report of ESIA 3 set up so → (what was collected, the PDF's pages as text, and which are
    upright, the headings of the Word file)."""
    import pymupdf
    from docx import Document
    chosen = copy.deepcopy(SETTINGS)
    chosen["report"].update(parts=list(parts or config.REPORT_PARTS), left_out=list(left_out))
    monkeypatch.setattr(report, "load_settings", lambda: chosen)
    pdf = pymupdf.open(report.build_pdf(con, 3, tmp / "set.pdf"))
    pages = [" ".join(p.get_text().split()) for p in pdf]
    upright = [p.rect.height > p.rect.width for p in pdf]
    word = Document(report.build_docx(con, 3, tmp / "set.docx"))
    heads = [p.text for p in word.paragraphs if p.style.name == "Heading 1"]
    return report.collect(con, 3, chosen), pages, upright, heads


def test_a_report_is_written_with_the_parts_chosen_in_their_order(env, monkeypatch):
    con, fake, tmp = env
    assert run(con)[0]
    order = ["result", "findings", "overview", "about", "general", "aside", "undetermined"]
    d, pages, upright, heads = _written(con, tmp, monkeypatch, order, ["general"])
    assert d["numbers"] == {"result": 1, "findings": 2, "overview": 3, "aside": 4, "undetermined": 5, "method": 6}
    assert d["left_out"] == ["general"]
    assert heads[1:] == ["1. Result at a glance", "2. Findings", "3. Project overview", "About GRETA",
                         "4. Requirements set aside as not applicable", "6. Method and limitations"]
    at = lambda words: next(i for i, p in enumerate(pages) if words in p and i)
    found = [at("1. Result at a glance"), at("2. Findings"), at("3. Project overview"), at(wording.HOW_TO_READ),
             at("4. Requirements set aside"), at("6. Method and limitations")]
    assert found == sorted(found) and [upright[i] for i in found[:4]] == [True, False, True, True]
    assert not upright[found[4]] and not upright[found[5]]
    text = " ".join(pages)
    assert "2.1 Missing" in text and "section 7" not in text and "General and conditional duties Law" not in text
    assert "which this report does not list" in text and "(sections 4 and 5)" in text
    assert "This report was set up without this part: General and conditional duties." in text
    rows = report.how_to_read(d)[0][1]
    assert [r[0] for r in rows] == ["1 Result at a glance", "2 Findings", "3 Project overview",
                                    "4 Set aside as not applicable", "6 Method and limitations"]


def test_a_report_of_the_front_page_and_the_method_keeps_what_the_reader_must_know(env, monkeypatch):
    con, fake, tmp = env
    assert run(con)[0]
    d, pages, upright, heads = _written(con, tmp, monkeypatch, left_out=config.REPORT_PARTS)
    assert d["numbers"] == {"method": 1} and heads[1:] == ["1. Method and limitations"]
    assert upright[0] and not any(upright[1:]) and "1. Method and limitations" in pages[1]
    text = " ".join(pages)
    for said in ("listed in section 1", "This report was set up without these parts", "Project overview; Result at a glance",
                 "Covered (2): the report contains a commitment", "Indicative coverage is"):
        assert said in text, said
    assert "lists the requirements the ESIA does not answer" not in pages[0]
    # with the result in the report, the method does not say it a second time
    d, pages, _upright, _heads = _written(con, tmp, monkeypatch)
    assert report.moved_to_method(d) == [] and " ".join(pages).count("Indicative coverage is") == 1


class _SlowModel:
    """A model server on this computer that takes its time, and notes when the one who asked has gone."""

    def __init__(self):
        import select
        import socket
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.asked, self.left, self.over = [], [], threading.Event()
        me = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                me.asked.append(self.path)
                until = time.monotonic() + 30
                while time.monotonic() < until and not me.over.is_set():
                    if select.select([self.connection], [], [], 0.05)[0] and not self.connection.recv(1, socket.MSG_PEEK):
                        me.left.append(self.path)
                        return

            def log_message(self, *a):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def settings(self):
        s = copy.deepcopy(SETTINGS)
        s["llm"].update(provider="ollama", base_url=f"http://127.0.0.1:{self.server.server_address[1]}", parallel_calls=3,
                        timeout_s=600)
        s["llm"]["models"] = {"extract": "slow", "reason": "slow", "ocr": "", "embed": ""}
        return s

    def close(self):
        self.over.set()
        self.server.shutdown()
        self.server.server_close()


def test_stop_does_not_wait_for_the_model_to_answer(env, monkeypatch):
    import threading
    import time
    con, _fake, tmp = env
    monkeypatch.setattr(llm, "call_json", REAL_CALL_JSON)        # the real way of asking a model, not the stand-in
    monkeypatch.setattr(llm, "STATS_PATH", tmp / "stats.json")
    monkeypatch.setattr(llm, "_cache_path", lambda key: tmp / f"answer-{key}.json")
    model = _SlowModel()
    try:
        log = []
        p = pipeline.Pipeline(con, model.settings(), on_log=log.append)
        threading.Timer(1.0, p.cancel.set).start()
        began = time.monotonic()
        assert p.run([1, 2], [3]) is False                        # a run that was stopped, not one that went wrong
        assert time.monotonic() - began < 6                       # and not after the model's half a minute
        assert any(line.startswith("CANCELLED: ") for line in log)
        asked = len(model.asked)
        for _ in range(100):
            if len(model.left) == asked:
                break
            time.sleep(0.05)
        assert 0 < asked == len(model.left)                       # the server learns that nobody waits for any of it
        time.sleep(0.5)
        assert len(model.asked) == asked and not list(tmp.glob("answer-*"))     # nothing more is asked, nothing kept
    finally:
        model.close()


def test_stop_does_not_sit_out_the_wait_before_a_new_try(monkeypatch):
    import time
    waited = []
    monkeypatch.setattr(llm, "RETRY_WAITS", (30,))
    began = time.monotonic()
    with llm.breakable(lambda: time.monotonic() - began > 0.4), pytest.raises(llm.Stopped):
        llm._pause(30)
    assert time.monotonic() - began < 3
    monkeypatch.setattr(llm.time, "sleep", waited.append)
    llm._pause(7)                                               # outside a run nothing is different
    assert waited == [7]


def test_the_estimate_holds_with_several_reports_to_be_analysed(env, monkeypatch):
    con, _fake, _tmp = env
    con.execute("INSERT INTO documents(id, kind, relpath, sha, title) VALUES(4, 'eia', 'shaF.pdf', 'shaF', 'ESIA F')")
    con.commit()
    monkeypatch.setitem(PAGES, "shaF", ESIA)
    est = pipeline.estimate(con, [1, 2], [3, 4], SETTINGS)                  # two reports nothing is done for
    steps = {s.step: s for s in est.steps}
    assert est.esias_todo == 2 and steps["commitments"].calls >= 2 and steps["facts"].calls == 4
    assert run(con, eias=(3, 4))[0] and pipeline.estimate(con, [1, 2], [3, 4], SETTINGS).esias_todo == 0
    # asked what doing it again takes, before it is done (the ticks beside "Run analysis")
    for chosen in ((True, False, False), (False, False, True), (True, False, True)):
        est = pipeline.estimate(con, [1, 2], [3, 4], SETTINGS, again=pipeline.steps_again(*chosen))
        assert est.esias_todo == 2 and est.seconds > 0, chosen
