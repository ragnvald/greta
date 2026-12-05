import copy
import json

from greta import config, extract, gap, llm, report
from greta.pdf_text import chunk_pages, locate_quote


def test_chunk_and_locate():
    pages = ["Intro text " * 60, "The licence holder shall submit an annual monitoring report to the Director. " * 8]
    ch = chunk_pages(pages, 1500)
    assert ch and all("[[PAGE" in c.text for c in ch)
    q = "The licence holder shall submit an annual monitoring report to the Director."
    hit = [locate_quote(q, c) for c in ch]
    assert 2 in hit
    assert all(locate_quote("a quote that does not occur anywhere in text", c) is None for c in ch)


def test_the_findings_of_a_status_follow_each_other_as_chosen():
    def f(n, status="partial", severity="medium", law="B Act", rpage=1, topic="water", page=None, doubt=None):
        return {"req_id": n, "status": status, "severity": severity, "law": law, "rpage": rpage, "topic": topic,
                "doubt": doubt, "unseen": False, "guide": False, "evidence": [{"page": page}] if page else []}
    found = [f(1, rpage=9, severity="high", page=30, topic="waste"),
             f(2, rpage=2, page=4),
             f(3, law="A Act", rpage=7, page=12, topic="air_quality"),
             f(4, law="A Act", rpage=3, severity="low", doubt=1, topic="waste"),
             f(5, status="covered", law="A Act", severity="high", page=1),
             f(6, status="missing", rpage=5)]
    ids = lambda order: [x["req_id"] for x in report.in_order(found, order)]
    assert ids("severity") == [6, 4, 1, 3, 2, 5]           # the doubted first, then by severity, then law and page
    assert ids("law") == [6, 4, 3, 2, 1, 5]
    assert ids("page") == [6, 2, 3, 1, 4, 5]               # by the ESIA's page; without a quotation last
    assert ids("topic") == [6, 3, 4, 1, 2, 5]
    assert [report.group_of(o, found[2]) for o in config.FINDING_ORDERS] == ["", "A Act", "", "Air quality"]
    odd = copy.deepcopy(config.DEFAULTS)
    odd["report"]["finding_order"] = "by mood"
    assert config._sanitise(odd)["report"]["finding_order"] == "severity"


def test_parse_json_variants():
    assert llm.parse_json('<think>x</think>```json\n{"a": 1}\n```') == {"a": 1}
    assert llm.parse_json('Sure! {"a": [1,2]} done') == {"a": [1, 2]}
    assert llm.parse_json("nope") is None


def test_coordinates():
    pages = ["Site at 15°23'45\"S 35°20'10\"E here", "UTM 725000 E 8300000 N", "lat -15.3875, 35.3361"]
    vals = [c["value"] for c in extract.find_coordinates(pages)]
    assert len(vals) == 3


def test_retriever_prefers_related():
    cms = [{"id": 1, "key": "c1", "page": 1, "text": "Dust will be suppressed by watering haul roads", "quote": "", "topic": "air_quality"},
           {"id": 2, "key": "c2", "page": 2, "text": "Workers will receive safety training", "quote": "", "topic": "labour_and_safety"}]
    top = gap.Retriever(cms).top({"text": "Operators shall control dust emissions from roads", "quote": "", "topic": "air_quality"})
    assert top and top[0]["key"] == "c1"


def test_parse_gap_defaults():
    r = gap.parse_gap({"results": [{"id": "r1", "status": "weird"}]})
    assert r["r1"]["status"] == "partial"


def test_fuzzy_quote_and_ligature():
    from greta.pdf_text import Chunk
    c = Chunk("[[PAGE 7]]\nEvery owner of a local registrable ﬁshing vessel who intends to use the vessel for "
              "ﬁshing shall apply to the Director for registration in the prescribed manner.\n", 7, 7)
    assert locate_quote("Every owner of a local registrable fishing vessel who intends to use the vessel for fishing "
                        "shall apply to the Director for registration", c) == 7
    # one repaired typo is tolerated, a paraphrase is not
    assert locate_quote("Every owner of a local registrable fishing vessel who intends to use the vesel for fishing "
                        "shall apply to the Director for registration", c) == 7
    assert locate_quote("Owners of fishing boats have to register them with the Director before going fishing "
                        "in the manner that is prescribed", c) is None


def test_grid_table_coordinates():
    vals = [c["value"] for c in extract.find_coordinates(["EASTINGS \nNORTHINGS \nA \n564000 \n8557000 \nB \n566000 \n8557000"])]
    assert vals[0] == "564000 E, 8557000 N (grid)" and len(vals) == 2


def test_tidy_rationale():
    out = gap.tidy_rationale("Commitments c1, c2 and c9 cover dust; c7 does not.", {"c1": 12, "c2": 30})
    assert "c1" not in out and "p.12" in out and ",," not in out


def test_parse_general():
    from greta.extract import parse_general, parse_scope
    assert parse_general({"results": [{"id": "r1", "generic": True}, {"id": "r2", "generic": False}, {"id": "r3"}]}) == {"r1": True, "r2": False}
    assert parse_scope({"results": [{"id": "r1", "scope": "general"}]})["r1"][0] == "esia"


def test_with_km2():
    from greta.report import with_km2
    assert with_km2("12.6 hectares") == "12.6 hectares (0.126 km²)"
    assert with_km2("covers 2,500 ha of land") == "covers 2,500 ha (25 km²) of land"
    assert with_km2("30 ha (0.3 km2)") == "30 ha (0.3 km2)"
    assert with_km2("40,000 tonnes; 122 bedrooms") == "40,000 tonnes; 122 bedrooms"


def test_coordinates_ignore_money_and_area_tables():
    from greta.extract import find_coordinates
    assert find_coordinates(["cost is MK2,500,000,000.00", "Kamtengo \n0.412 \n680,450 \n5.127 \n17,250,000", "rooms 8.250 7.480"]) == []
    assert find_coordinates(["GPS coordinates: -13.9626, 33.7741"])[0]["value"] == "-13.9626, 33.7741"
    assert find_coordinates(["site at 13.9626° S, 33.7741° E"])


def test_chunks_follow_sections_not_pages():
    from greta.pdf_text import chunk_pages, locate_quote
    filler = "The licensee shall keep the site tidy and shall report to the Authority every quarter. " * 6
    pages = ["PART I\n1.-(1) " + filler + "\n2.-(1) A person shall not discharge effluent into any water",
             "resource without a permit issued by the Authority under this Act.\n3.-(1) " + filler,
             "4.-(1) " + filler + "\n5.-(1) " + filler]
    ch = chunk_pages(pages, 1300, min_chars=50)
    assert len(ch) >= 2
    q = "A person shall not discharge effluent into any water resource without a permit issued by the Authority"
    hits = [locate_quote(q, c) for c in ch]
    assert hits.count(None) == len(ch) - 1 and 1 in hits          # whole in one chunk, page where it begins
    for c in ch:                                                   # every chunk starts at a section heading
        assert c.text.split("\n")[1].lstrip().startswith(("PART", "1.", "2.", "3.", "4.", "5."))


def test_laws_only_run_and_law_status(tmp_path, monkeypatch):
    """Phase A (prepare laws) runs without any ESIA and touches no ESIA step."""
    from greta import db, pipeline
    monkeypatch.setattr(pipeline, "LOCK_PATH", tmp_path / "run.lock")
    con = db.connect(tmp_path / "t.db")
    con.execute("INSERT INTO documents(id, kind, relpath, sha, title) VALUES(1, 'regulation', 'x.pdf', 'abc', 'Law')")
    p = pipeline.Pipeline(con, {"llm": {"parallel_calls": 1}})
    called = []
    for name in ("requirements", "scope", "commitments", "facts", "summary"):
        setattr(p, f"step_{name}", lambda ids, n=name: called.append(n))
    for name in ("applicability", "gap"):
        setattr(p, f"step_{name}", lambda r, e, n=name: called.append(n))
    assert p.run([1], [], laws_only=True) is True
    assert called == ["requirements", "scope"]
    called.clear()
    assert p.run([1], [2]) is True
    assert called == list(pipeline.STEPS)
    assert set(pipeline.LAW_STEPS) | set(pipeline.ESIA_STEPS) == set(pipeline.STEPS)
    doc = con.execute("SELECT * FROM documents WHERE id=1").fetchone()
    assert pipeline.Pipeline(con, {"llm": {"parallel_calls": 1}}).law_status(doc) == "new"
    con.execute("INSERT INTO step_state(doc_id, step, sha) VALUES(1, 'requirements', ?)", (pipeline.text_sig(doc),))
    assert pipeline.Pipeline(con, {"llm": {"parallel_calls": 1}}).law_status(doc) == "read"


def test_renamed_file_keeps_its_results(tmp_path, monkeypatch):
    from greta import db
    regs, eias = tmp_path / "regulations", tmp_path / "eia"
    for name in ("ROOT", "REGS_DIR", "EIA_DIR"):
        monkeypatch.setattr(db, name, {"ROOT": tmp_path, "REGS_DIR": regs, "EIA_DIR": eias}[name])
    monkeypatch.setattr(db, "ensure_dirs", lambda: [d.mkdir(exist_ok=True) for d in (regs, eias)])
    con = db.connect(tmp_path / "t.db")
    (regs / "scan0042.pdf").write_bytes(b"%PDF law text")
    (regs / "other.pdf").write_bytes(b"%PDF other law")
    assert db.scan_folders(con)["added"] == 2
    did = con.execute("SELECT id FROM documents WHERE title='scan0042'").fetchone()[0]
    con.execute("INSERT INTO requirements(doc_id, quote, text) VALUES(?, 'q', 't')", (did,))
    con.commit()
    (regs / "scan0042.pdf").rename(regs / "Water Act 2018.pdf")           # tidy the title
    assert db.pending_losses(con)["gone"] == []
    r = db.scan_folders(con)
    assert (r["renamed"], r["added"], r["removed"]) == (1, 0, 0)
    assert con.execute("SELECT title FROM documents WHERE id=?", (did,)).fetchone()[0] == "Water Act 2018"
    assert con.execute("SELECT COUNT(*) FROM requirements WHERE doc_id=?", (did,)).fetchone()[0] == 1
    (regs / "Water Act 2018.pdf").unlink()                                # really removed
    assert db.pending_losses(con)["gone"] == ["Water Act 2018"]
    assert db.scan_folders(con)["removed"] == 1
    assert con.execute("SELECT COUNT(*) FROM requirements").fetchone()[0] == 0
    oid = con.execute("SELECT id FROM documents WHERE title='other'").fetchone()[0]
    con.execute("INSERT INTO requirements(doc_id, quote, text) VALUES(?, 'q', 't')", (oid,))
    con.commit()
    fp = db.folder_fingerprint()
    (regs / "other.pdf").write_bytes(b"%PDF other law, amended")          # replaced in place
    assert db.folder_fingerprint() != fp                                  # noticed without hashing anything
    assert db.pending_losses(con) == {"gone": [], "replaced": ["other"]}  # ... and not discarded without asking
    assert db.scan_folders(con)["changed"] == 1 and db.pending_losses(con) == {"gone": [], "replaced": []}
    from greta import wording
    q = wording.losses_question(["Old Act"], ["other"])
    assert "No longer in the folders:\n• Old Act" in q and "Replaced by a different file:\n• other" in q


def test_a_removed_document_takes_what_was_read_with_it(tmp_path):
    from greta import db
    con = db.connect(tmp_path / "t.db")
    for did, kind in ((1, "regulation"), (2, "eia"), (3, "regulation")):
        con.execute("INSERT INTO documents(id, kind, relpath, sha, title) VALUES(?,?,?,?,?)", (did, kind, f"{did}.pdf", str(did), str(did)))
    con.execute("INSERT INTO requirements(id, doc_id, quote, text) VALUES(10, 1, 'q', 't')")
    con.execute("INSERT INTO commitments(doc_id, quote, text) VALUES(2, 'q', 't')")
    con.execute("INSERT INTO applicability VALUES(2, 10, 'yes', 'r')")
    con.execute("INSERT INTO gaps(eia_id, req_id, status, severity, commitment_ids, rationale) "
                "VALUES(2, 10, 'missing', 'low', '[]', 'r')")
    for step in ("commitments", "applicability", "gap"):
        con.execute("INSERT INTO step_state(doc_id, step, sha) VALUES(2, ?, 's')", (step,))
    con.commit()
    assert db.removal_effects(con, 1) == (True, 1) and db.removal_effects(con, 3) == (False, 0)
    db.remove_document(con, 3)                                  # added by mistake, never read: nothing else changes
    assert con.execute("SELECT COUNT(*) FROM step_state").fetchone()[0] == 3
    db.remove_document(con, 1)                                  # a law the ESIA was compared with
    assert [r[0] for r in con.execute("SELECT id FROM documents")] == [2]
    for table in ("requirements", "applicability", "gaps"):
        assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert [r[0] for r in con.execute("SELECT step FROM step_state")] == ["commitments"]     # no longer "analysed"
    db.remove_document(con, 2)
    for table in ("documents", "commitments", "step_state"):
        assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_what_is_asked_before_a_document_is_removed():
    from greta import wording as w
    new = w.remove_question("Wrong file", "eia", True, False, 0, w.trash_name(False))
    assert "Remove this ESIA report?" in new and "moved from GRETA's eia folder to the Trash" in new
    assert "discarded" not in new and "reports folder" not in new and "untick" in new
    law = w.remove_question("Old Act", "regulation", True, True, 2, w.trash_name(True))
    assert "Recycle Bin" in law and "results of 2 ESIA reports. They must be analysed again" in law
    assert "results of 1 ESIA report. It must be analysed again, and the report says so" in w.remove_question("A", "regulation", True, True, 1, "Trash")
    gone = w.remove_question("A", "eia", False, True, 0, "Trash")
    assert "no longer in GRETA's eia folder" in gone and "and its findings, are discarded" in gone
    assert w.removed_note("A", True, True, "Trash") == "“A” was removed. The file is in the Trash."
    assert w.removed_note("A", True, False, "Trash").endswith("deleted.") and "from the list" in w.removed_note("A", False, False, "Trash")
    for text in (new, law, gone, w.REMOVE_RUNNING, w.trash_failed("Trash"), w.delete_failed("x")):
        assert not any(bad in text.lower() for bad in ("llm", "cache", "token", "pipeline", "chunk"))


def test_the_apps_own_files_are_the_same_on_windows_and_mac(tmp_path):
    """UTF-8 on both. Left to the machine, Windows writes its own encoding: one that cannot hold
    every character, and that the Mac — and GRETA's own reading — does not expect."""
    from greta import config
    text = json.dumps({"org": "Blåbærmyra tilsyn — 環境省"}, ensure_ascii=False)     # an invented body
    config.write_text_atomic(tmp_path / "x.json", text)
    assert (tmp_path / "x.json").read_bytes() == text.encode("utf-8")


def test_a_built_app_keeps_its_work_outside_itself(tmp_path):
    from greta import config
    code, user = tmp_path / "code", tmp_path / "user"
    assert config.working_folder(None, False, code, user) == code                         # started from the code
    assert config.working_folder(None, True, code, user) == user / "Documents" / "GRETA"  # the Mac app
    redirected = tmp_path / "OneDrive" / "Documents"
    assert config.working_folder(None, True, code, user, redirected) == redirected / "GRETA"
    assert config.working_folder(str(tmp_path / "x"), True, code, user) == tmp_path / "x"  # GRETA_HOME decides
    assert config.working_folder("", False, code, user) == code
    assert config.BUILT is False and config.HELP_DIR.name == "help"
    from greta import wording as w
    said = w.no_working_folder("/Users/x/Documents/GRETA", "Operation not permitted", True)
    assert "/Users/x/Documents/GRETA" in said and "Operation not permitted" in said and "Files and Folders" in said
    assert "System Settings" not in w.no_working_folder("/srv/greta", "Read-only file system", False)


def test_an_app_that_carries_the_ocr_program_uses_its_own(tmp_path, monkeypatch):
    import sys
    from greta import pdf_text as pt, wording as w
    assert pt.carried() is False                                   # started from the code: whatever is installed
    assert pt._tess_env("/opt/homebrew/bin/tesseract") is None     # one with no data beside it knows where its data is
    assert pt.OCR_EXE == ("tesseract.exe" if sys.platform == "win32" else "tesseract")
    (tmp_path / "ocr" / "tessdata").mkdir(parents=True)
    (tmp_path / "ocr" / pt.OCR_EXE).write_text("")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)       # as inside the built app
    own = str(tmp_path / "ocr" / pt.OCR_EXE)
    assert pt.carried() and pt.find_tesseract() == own
    assert pt._tess_env(own)["TESSDATA_PREFIX"] == str(tmp_path / "ocr" / "tessdata")
    assert "comes with GRETA" in w.ocr_status("Tesseract 5.5.2", True) and "is installed" in w.ocr_status("Tesseract 5.5.2")
    assert "Not installed" in w.ocr_status("", False)


def test_the_app_says_whose_it_is_and_under_which_licences():
    from pathlib import Path
    from greta import COPYRIGHT, SOURCE, wording as w
    built = w.page_text(w.about_licence(COPYRIGHT, SOURCE, True))
    for must in ("Ragnvald Larsen", "MIT licence", "Artifex", "GNU Affero General Public License, version 3",
                 "The Qt Company", "GNU Lesser General Public License, version 3", "pass it on", "source code of all of it",
                 w.ABOUT_FOLDER, "NOTICE.txt", SOURCE):
        assert must in built, must
    code = w.page_text(w.about_licence(COPYRIGHT, SOURCE, False))
    assert "MIT licence" in code and SOURCE in code and "inside the app" not in code and w.ABOUT_FOLDER not in code
    repo = Path(__file__).resolve().parent.parent
    licence = (repo / "LICENSE").read_text()
    assert licence.startswith("MIT License") and COPYRIGHT in licence          # the file and the window say the same
    # The documentation has a licence of its own, and the window, the guide, the README and the builds name the same one
    cc = (repo / "tools" / "licenses" / "CC-BY-4.0.txt").read_text(encoding="utf-8")
    assert cc.startswith("Attribution 4.0 International") and "Creative Commons Attribution 4.0 International Public License" in cc
    assert "Creative Commons Attribution 4.0 International" in built and "CC-BY-4.0.txt" in built
    assert "Creative Commons Attribution 4.0 International" in code and "CC-BY-4.0.txt" not in code
    guide = (repo / "greta" / "help" / "guide.html").read_text(encoding="utf-8")
    assert 'src="cc-by.png"' in guide and (repo / "greta" / "help" / "cc-by.png").is_file()
    readme = (repo / "README.md").read_text(encoding="utf-8")
    assert "creativecommons.org/licenses/by/4.0/" in readme and "greta/help/cc-by.png" in readme
    for build in ("build_mac.py", "build_windows.py"):
        assert 'DOCS_LICENCE = "CC-BY-4.0.txt"' in (repo / "tools" / build).read_text(encoding="utf-8")


def test_about_begins_with_the_disclaimer_then_the_licence_then_where_the_work_is():
    from greta import CONTACT, COPYRIGHT, SOURCE, wording as w
    pages = w.about_pages(COPYRIGHT, SOURCE, CONTACT, True, "/Users/x/Documents/GRETA")
    assert [title for title, _, _ in pages] == ["Disclaimer", w.ABOUT_LICENCE, w.ABOUT_WORK, "Behind GRETA"]
    last = w.page_text(pages[-1])                                              # the name, and what can be asked for
    for must in (w.ABOUT_NAME, "tribute to those who say outright what they mean", "Nothing is promised",
                 "It is not sold: nobody pays for it, or for the right to use it", "Questions about GRETA are welcome",
                 "can be reached on LinkedIn", CONTACT):
        assert must in last, must
    assert CONTACT.startswith("https://www.linkedin.com/in/") and "@" not in last    # no e-mail address is shown
    assert not any(sold in last.lower() for sold in ("course", "price", "advice", "consult"))   # nothing is offered for payment
    first = w.page_text(pages[0])
    for must in ("does not replace the reviewer's judgement", "not legal advice", "can be wrong", "can be checked",
                 "no warranty", "An independent project", "rests with the author"):
        assert must in first, must
    for title, lead, sections in pages:                                        # a page has something to say
        assert title and lead and sections and all(head and text for head, text in sections)
    assert "Help tab" in w.ABOUT_HELP                                           # how GRETA is used is told there


def test_the_app_says_where_the_users_work_is_kept():
    from greta import wording as w
    mac, win = "/Users/x/Documents/GRETA", r"C:\Users\x\OneDrive - Agency\Documents\GRETA"
    assert mac in w.working_folder_line(mac) and "keeps a copy" not in w.working_folder_line(mac)
    assert win in w.working_folder_line(win) and "OneDrive - Agency keeps a copy" in w.working_folder_line(win)
    page = w.about_work(win, True)                                              # the page of About
    assert ("The working folder", win) in page[2]                               # the folder by itself: shown as a path
    for must in (win, "settings", "API key", "OneDrive - Agency", "confidential", "sent to the service",
                 "Nothing of your work is inside the app", "delete the folder"):
        assert must in w.page_text(page), must
    code = w.page_text(w.about_work(mac, False))                                # from the code: no app to speak of
    assert mac in code and "inside the app" not in code and "OneDrive" not in code
    assert w.kept_with(r"C:\Users\x\OneDrive\Documents\GRETA") == "OneDrive"
    assert w.kept_with(r"C:\Users\x\OneDriver\Documents\GRETA") == ""           # a name that only begins like it


def test_settings_file_cannot_stop_the_program(tmp_path, monkeypatch):
    from greta import config
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    for content in ("[]", "{", '{"llm": "x", "org": 5}', '{"llm": {"models": null, "parallel_calls": "two", "timeout_s": -1, "provider": "x"}}'):
        (tmp_path / "settings.json").write_text(content)
        s = config.load_settings()
        assert config.model_for(s, "extract") == "" and s["llm"]["parallel_calls"] >= 1 and s["llm"]["timeout_s"] >= 10
        assert s["llm"]["provider"] in config.PROVIDERS and isinstance(s["org"]["name"], str)
    (tmp_path / "settings.json").write_text('{"llm": {"models": {"extract": "m1"}, "parallel_calls": 4}, "org": {"name": "Agency"}}')
    s = config.load_settings()
    assert config.model_for(s, "reason") == "m1" and s["llm"]["parallel_calls"] == 4 and s["org"]["name"] == "Agency"
    assert s["report"]["pdf_after_run"] is True                       # a PDF for each ESIA, unless the user says no
    for written, read in (('{"report": {"pdf_after_run": false}}', False), ('{"report": {"pdf_after_run": "no"}}', True),
                          ('{"report": 5}', True), ('{"report": {}}', True)):
        (tmp_path / "settings.json").write_text(written)
        assert config.load_settings()["report"]["pdf_after_run"] is read


def test_the_logo_is_gretas_own_copy_in_the_working_folder(tmp_path, monkeypatch):
    import json
    from greta import config, wording as w
    home, elsewhere = tmp_path / "GRETA", tmp_path / "Desktop"
    (home / "data").mkdir(parents=True)
    elsewhere.mkdir()
    for name, value in (("ROOT", home), ("DATA_DIR", home / "data"), ("SETTINGS_PATH", home / "data" / "settings.json")):
        monkeypatch.setattr(config, name, value)
    monkeypatch.setenv("GRETA_API_KEY", "a-key-from-the-environment")
    config.SETTINGS_PATH.write_text('{"llm": {"parallel_calls": 4}, "org": {"name": "Agency"}}', encoding="utf-8")
    chosen = elsewhere / "Agency Logo.PNG"
    chosen.write_bytes(b"a picture")
    assert config.keep_logo(chosen) == "data/logo.png"                # named relative to the working folder
    org = config.load_settings()["org"]
    assert org["logo_path"] == "data/logo.png" and org["name"] == "Agency"
    assert config.logo_file(org) == home / "data" / "logo.png"
    chosen.unlink()                                                   # the chosen file goes: the logo stays
    assert config.logo_file(org).read_bytes() == b"a picture"
    written = json.loads(config.SETTINGS_PATH.read_text(encoding="utf-8"))
    assert written["llm"] == {"parallel_calls": 4}                    # nothing else in the file is touched,
    assert "a-key-from-the-environment" not in json.dumps(written)    # and no key from the environment is written
    other = elsewhere / "new.jpg"
    other.write_bytes(b"another picture")
    assert config.keep_logo(other) == "data/logo.jpg" and not (home / "data" / "logo.png").exists()   # one logo, not two
    assert config.keep_logo(home / "data" / "logo.jpg") == "data/logo.jpg"                           # chosen from where it is kept
    assert (home / "data" / "logo.jpg").read_bytes() == b"another picture"
    assert config.keep_logo(None) == "" and not list((home / "data").glob("logo.*"))
    assert config.logo_file(config.load_settings()["org"]) is None
    # Settings from before: the file where the user had it is still found, and a missing one is no logo.
    old = elsewhere / "old.png"
    old.write_bytes(b"x")
    assert config.logo_file({"logo_path": str(old)}) == old and config.logo_file({"logo_path": str(elsewhere / "gone.png")}) is None
    assert "No logo" in w.logo_note("", False) and "Choose it again" in w.logo_note("data/logo.png", False)
    assert "its own copy" in w.logo_note("data/logo.png", True) and "can be moved or deleted" in w.logo_note("data/logo.png", True)


def test_unreadable_pdfs_and_odd_text_do_not_stop_anything(tmp_path, monkeypatch):
    import pymupdf
    from greta import pdf_text
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 not a pdf")
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "A person shall obtain a permit.")
    d.save(tmp_path / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret", owner_pw="o")
    for name in ("broken.pdf", "locked.pdf", "missing.pdf"):
        assert pdf_text.load_pages(name, "sha-" + name) == [] and pdf_text.is_scanned([])
    (tmp_path / "cache" / "text").mkdir(parents=True)
    (tmp_path / "cache" / "text" / "sha-cut.v3.json").write_text('{"pages": ["page one", "pa')     # half-written cache
    assert pdf_text.load_pages("missing.pdf", "sha-cut") == []
    # one enormous line is cut to size; a short last section is kept, not dropped
    assert max(len(c.text) for c in pdf_text.chunk_pages(["word " * 6000])) <= 6100
    tail = "A person who contravenes this Act commits an offence and is liable to a fine."
    chunks = pdf_text.chunk_pages(["1. Alpha\n" + "The holder shall keep records. " * 190 + "\n2. Offences\n" + tail], 6000)
    assert any(tail in c.text for c in chunks)
    assert pdf_text.chunk_pages(["Cover page"]) == []


def test_wording_singular_plural_and_edge_cases():
    from greta import wording as w
    assert w.law_status_text("new", 0) == "Not read yet"
    assert w.law_status_text("new", 64) == "Reading not finished · 64 requirements so far"
    assert w.law_status_text("read", 1) == "Read, not sorted yet · 1 requirement"
    assert w.law_status_text("ready", 118) == "Ready · 118 requirements"
    assert w.law_status_text("ready", 1) == "Ready · 1 requirement"
    assert w.law_status_text("ready", 0) == "Ready · no requirements found"
    assert w.esia_status_text("new", 0) == "Not analysed yet"
    assert w.esia_status_text("started", 212) == "Analysis not finished · 212 commitments so far"
    assert w.esia_status_text("analysed", 1) == "Analysed · 1 commitment"
    assert w.law_status_text("ready", 5, unreadable=True).startswith("⚠")
    assert w.laws_caption(0, 0, 0).startswith("No laws yet")
    assert w.laws_caption(5, 0, 0).startswith("No law is ticked")
    assert w.laws_caption(5, 5, 0).startswith("All 5 ticked laws are ready")
    assert w.laws_caption(1, 1, 0).startswith("The ticked law is ready")
    assert w.laws_caption(5, 5, 1).startswith("1 of 5 ticked laws is not ready. Prepare it")
    assert w.laws_caption(13, 13, 3).startswith("3 of 13 ticked laws are not ready. Prepare them")
    assert w.laws_caption(1, 1, 1).startswith("1 of 1 ticked law is not ready")
    assert "4 ready, 1 not ready yet" in w.selection_line(5, 4, 2) and "2 reports will be produced" in w.selection_line(5, 4, 2)
    assert "all ready" in w.selection_line(5, 5, 1) and "1 report will be produced" in w.selection_line(5, 5, 1)
    assert "none ready yet" in w.selection_line(13, 0, 0) and "No ESIA report ticked" in w.selection_line(13, 0, 0)
    assert w.selection_line(0, 0, 2).startswith("No law ticked.")
    assert "1</b> law ticked — not ready yet" in w.selection_line(1, 0, 1)
    assert [w.law_band_state(*a) for a in ((0, 0), (1, 1), (5, 5), (1, 0), (5, 4))] == \
        ["no law ticked", "the law is ready", "all 5 laws ready", "1 law to read", "1 of 5 laws to read"]
    assert [w.esia_band_state(*a) for a in ((0, 0), (1, 0), (2, 0), (2, 2), (1, 1), (2, 1))] == \
        ["no ESIA report ticked", "the ESIA report is up to date", "all 2 ESIA reports up to date",
         "2 ESIA reports to analyse", "1 ESIA report to analyse", "1 of 2 ESIA reports to analyse"]
    f = lambda *a: w.first_sentence(*a, "15 min", "18 min", "33 min")
    assert f(0, 0, 2, 2).startswith("Tick at least one law")
    assert "Preparing the laws: ≈ 15 min</b> for 13 laws" in f(13, 0, 0, 0)
    assert f(13, 13, 0, 0).startswith("All 13 ticked laws are ready. Tick an ESIA report")
    assert "Nothing left to do" in f(5, 5, 2, 0)
    assert "Run analysis: ≈ 18 min</b> for 2 ESIA reports. All 5 ticked laws are ready" in f(5, 5, 2, 2)
    assert "Run analysis: ≈ 33 min</b> — ≈ 15 min to prepare 1 law (done once), then ≈ 18 min for 2 ESIA reports" in f(5, 4, 2, 2)
    for text in (w.LAW_BAND, w.ESIA_BAND, w.rest_of_estimate(True), w.rest_of_estimate(False), f(5, 4, 2, 2)):
        assert not any(bad in text.lower() for bad in ("cache", "pipeline", "chunk", "llm", "token"))


def test_the_analysis_table_says_what_is_done_and_what_is_left():
    """One line per step: done so far (documents, and what the step gave) and still to do."""
    from greta import wording as w
    d, left = w.step_done, w.step_left
    assert d("requirements", 13, 13, {"n": 1068})[0] == "13 of 13 laws · 1\u00a0068 requirements"
    assert d("requirements", 1, 1, {"n": 1})[0] == "1 of 1 law · 1 requirement"
    assert d("requirements", 4, 5, {"n": 212})[0] == "4 of 5 laws · 212 requirements so far"      # one law still to read
    assert d("requirements", 0, 2, {"n": 0})[0] == "0 of 2 laws" and d("requirements", 0, 0)[0] == "—"
    cell, tip = d("scope", 13, 13, {"n": 1068, "esia": 302, "general": 85, "outside": 377, "authority": 304})
    assert cell == "13 of 13 laws · 302 an ESIA must answer, 85 general duties"
    assert "377 that no ESIA answers" in tip and "304 addressed to the authorities" in tip and "not sorted" not in tip
    assert "1 general duty" in d("scope", 1, 1, {"n": 3, "esia": 2, "general": 1})[0]
    assert "5 are not sorted yet" in d("scope", 0, 1, {"n": 9, "esia": 2, "unsorted": 5})[1]
    cell, tip = d("commitments", 4, 4, {"n": 1717, "in_place": 134})
    assert cell == "4 of 4 reports · 1\u00a0717 commitments" and "sums over the 4 ticked ESIA reports" in tip
    assert d("commitments", 1, 1, {"n": 695, "in_place": 9})[0] == "1 of 1 report · 695 commitments"
    assert "sums over" not in d("commitments", 1, 1, {"n": 695})[1]             # one report: nothing is added up
    assert d("facts", 2, 4)[0] == "2 of 4 reports" and "for 2 of the 4" in d("facts", 2, 4)[1]
    assert d("summary", 4, 4)[0] == "4 of 4 reports" and "Not finished" not in d("summary", 4, 4)[1]
    cell, tip = d("applicability", 4, 4, {"compare": 371, "general": 150, "set_aside": 974, "unclear": 53})
    assert cell == "4 of 4 reports · 371 to compare, 974 set aside, 53 undetermined" and "150 general duties" in tip
    assert d("applicability", 0, 1, {"compare": 0, "general": 0, "set_aside": 0, "unclear": 0})[0] == "0 of 1 report"
    assert d("gap", 4, 4, {"covered": 148, "partial": 118, "missing": 105})[0] == \
        "4 of 4 reports · 148 covered, 118 partial, 105 missing"
    assert d("gap", 0, 2, {"covered": 17, "partial": 12, "missing": 9})[0].endswith("9 missing so far")
    assert left(0)[0] == "—" and left(46)[0] == "46 model calls" and left(1)[0] == "1 model call"
    assert left(14, 0, True)[0] == "~14 model calls" and "Approximate" in left(14, 0, True)[1]
    assert left(46, 23)[0] == "23 model calls" and "23 more answers are kept" in left(46, 23)[1]
    assert left(46, 46)[0] == "reuse kept answers" and "Nothing is asked again" in left(46, 46)[1]
    t = w.step_time                                          # nothing left "—"; kept answers only "a moment"
    assert (t("", 0), t("", 46), t("8 min", 58), t("3 min", 14, True)) == ("—", "a moment", "8 min", "~3 min")
    assert w.num(5) == "5" and w.num(12345) == "12\u00a0345"
    texts = [w.STATUS_TITLE, *w.STATUS_COLUMNS, *left(46, 23, True), *left(46, 46), *left(0)]
    for step, found in (("requirements", {"n": 9}), ("scope", {"n": 9, "esia": 2, "unsorted": 1}), ("commitments", {"n": 5}),
                        ("facts", {}), ("summary", {}), ("applicability", {"compare": 2}), ("gap", {"missing": 1})):
        texts += d(step, 1, 2, found)
    assert not any(bad in t.lower() for t in texts for bad in ("cache", "pipeline", "chunk", "llm", "token"))


def test_the_table_counts_down_while_a_run_goes_on_and_the_end_is_said_clearly():
    from greta import pipeline, wording as w
    cd = pipeline.counted_down
    # A step done from the start, or an approximate one: the last look holds the whole document.
    assert cd(199, 1990.0, 0, 58, 0, True) == (199, 1990.0) and cd(199, 1990.0, 23, 58, 0, True)[0] == 176
    assert cd(199, 1990.0, 58, 58, 3, True) == (141, 1410.0)                 # the document is through: its 58 are off
    # An ordinary run, the steps asked in one round: the calls answered before the last look were left out of it already.
    assert cd(50, 500.0, 12, 58, 8, False) == (46, 460.0) and cd(50, 500.0, 8, 58, 8, False)[0] == 50
    assert cd(2, 20.0, 4, 27, 0, True)[0] == 23              # never below what the document in progress still needs
    assert cd(30, 300.0, 5, 58, None, False)[0] == 53        # a new document, not looked at yet: at least its own calls
    assert cd(0, 0.0, 3, 10, 0, True) == (7, 0.0) and cd(5, 50.0, 9, 9, 0, True) == (0, 0.0)

    assert w.step_running(1, 4, False, 23, 58) == "1 of 4 reports · in progress: 23 of 58 model calls"
    assert w.step_running(0, 1, True, 1, 1) == "0 of 1 law · in progress: 1 of 1 model call"
    # a step that asks in several rounds: only what is answered is said, and the count never starts over
    assert w.step_running(0, 1, False, 39, 42, rounds=True) == "0 of 1 report · in progress: 39 model calls answered"
    count, doc = pipeline.CallCount(), "Hospital EIA (1/1)"
    assert count.take("gap", doc, 0, 4) == (True, 0, 4) and count.take("gap", doc, 4, 4) == (False, 4, 4)
    assert count.take("gap", doc, 0, 20) == (False, 4, 24) and count.take("gap", doc, 20, 20) == (False, 24, 24)
    assert count.take("gap", doc + " · checking quotes", 0, 18) == (False, 24, 42)
    assert count.take("gap", doc + " · checking quotes", 15, 18) == (False, 39, 42)       # 39 answered, not "15 of 18"
    assert count.take("gap", doc + " · checking quotes", 2, 3)[1:] == (41, 42)           # asked again under the same name
    assert count.take("gap", "Quarry EIA (2/2)", 0, 6) == (True, 0, 6)                    # another document: from nought
    assert count.take("summary", "Quarry EIA (2/2)", 0, 1) == (True, 0, 1)                # another step: from nought
    assert cd(47, 470.0, 39, 42, 0, True)[0] == 8            # what is left counts every round of the document
    assert set(pipeline.SEVERAL_ROUNDS) <= set(pipeline.STEPS)
    assert w.total_state(302, True) == "~302 model calls" and w.total_state(0) == "nothing left to do"
    assert w.total_state(0, kept_only=True) == "reuse kept answers"
    assert w.total_state(285, True, percent=34) == "34 % done · ~285 model calls left" and w.total_state(0, percent=100) == "100 % done"

    head, rest = w.run_outcome("done", "14:02", "27 min", 13, 4, 4)
    assert head == "Analysis finished at 14:02"
    assert rest == ("It took 27 min. 4 ESIA reports were analysed against 13 laws. A PDF report was written for each. "
                    "The findings are on the Results tab.")
    assert "1 ESIA report was analysed against 1 law. The PDF report was written." in w.run_outcome("done", "9:00", "5 min", 1, 1, 1)[1]
    assert "PDF" not in w.run_outcome("done", "9:00", "5 min", 13, 4, None)[1]           # no reports were asked for
    assert "3 of 4 PDF reports were written" in w.run_outcome("done", "9:00", "5 min", 13, 4, 3)[1]
    head, rest = w.run_outcome("done", "11:30", "48 min", 13, 0, laws_only=True)
    assert head == "Laws prepared at 11:30" and "All 13 laws are ready" in rest and "ESIA report" not in rest
    assert "The law is ready" in w.run_outcome("done", "11:30", "4 min", 1, 0, laws_only=True)[1]
    head, rest = w.run_outcome("cancelled", "12:10", "16 min", 13, 4, 0)
    assert head == "Stopped by you at 12:10" and "ran for 16 min" in rest and "is kept" in rest
    head, rest = w.run_outcome("error", "12:10", "16 min", 13, 4, 0, error="Model error: no answer.")
    assert head == "Stopped at 12:10" and "Model error: no answer. Everything finished so far is kept" in rest
    for text in (w.TOTAL_BAND, w.step_running(1, 4, False, 2, 5), w.total_state(3, percent=5), *w.run_outcome("done", "1", "2", 3, 4, 4)):
        assert not any(bad in text.lower() for bad in ("cache", "pipeline", "chunk", "llm", "token"))


def test_next_step_at_the_foot_of_the_first_two_tabs():
    """The tabs carry no numbers; the foot of Documents and of Analysis says what comes next and where."""
    from greta import wording as w
    d = w.next_documents                          # (laws listed, ticked, ticked not ready, ESIAs listed, ticked)
    assert d(0, 0, 0, 0, 0)[1] == "" and "Add the laws" in d(0, 0, 0, 0, 0)[0]
    assert d(5, 0, 0, 2, 2) == ("Tick the laws the ESIA is to be checked against.", "")
    assert "Add the ESIA report" in d(5, 5, 0, 0, 0)[0] and d(5, 5, 0, 0, 0)[1] == ""          # nothing to do on Analysis yet
    assert "in the meantime" in d(5, 5, 2, 0, 0)[0] and d(5, 5, 2, 0, 0)[1] == "analysis"     # … unless laws wait to be read
    assert d(5, 5, 0, 2, 0) == ("Tick the ESIA report to analyse.", "")
    assert d(5, 5, 1, 2, 1)[1] == "analysis" and d(5, 5, 1, 2, 1)[0].startswith("Go on to the Analysis tab")
    a = w.next_analysis                           # (laws, ready, ESIAs, ESIAs with work left, running, laws only)
    assert a(0, 0, 2, None)[1] == "documents" and "Tick at least one law" in a(0, 0, 2, None)[0]
    assert a(5, 5, 0, None)[1] == "" and a(5, 5, 0, None)[0].startswith("The laws are ready.")
    assert a(5, 3, 0, None)[0].startswith("Press “Run analysis” to read the ticked laws") and a(5, 3, 0, None)[1] == ""
    assert a(5, 5, 2, None) == ("Working out what is left to do…", "")
    assert a(5, 5, 2, 1)[0].startswith("Press “Run analysis”") and a(5, 4, 2, 0)[1] == ""      # a law still to read
    assert a(5, 5, 2, 0)[1] == "results" and "Everything ticked is analysed" in a(5, 5, 2, 0)[0]
    assert a(5, 5, 2, 0, True)[1] == "" and "is running" in a(5, 5, 2, 0, True)[0]
    assert "laws are being read" in a(5, 3, 0, None, True, True)[0]
    assert set(w.GO) == {"documents", "analysis", "results"}


def test_profile_and_evidence_already_in_place():
    from greta import extract, gap
    pages = ["Contents\n" + "1.1 Water ........ 4\n" * 8,
             "2.4 Water supply\nThe lodge takes its water from the Riverbend Water Board through a metered pipe. " + "Filler text. " * 40,
             "2.5 Wastewater\nThe lodge is connected to the municipal sewer main. " + "More filler. " * 40]
    prompt = extract.profile_prompt(pages)
    assert "## water_supply" in prompt and "[p.2] …" in prompt and "Riverbend Water Board" in prompt and "sewer main" in prompt
    assert "## protected_areas\n(nothing found in the report)" in prompt and "[p.1]" not in prompt        # contents page skipped
    got = extract.parse_profile({"water_supply": {"statement": " Public  utility. ", "quote": "its water from the Riverbend Water Board through a metered pipe"},
                                 "wastewater": {"statement": "Goes to the sewer.", "quote": "a sentence that is not in the report at all"},
                                 "land": {"statement": "Not stated.", "quote": ""}, "vegetation": "Some trees are felled.", "x": "y"}, pages)
    assert got["water_supply"] == {"text": "Public utility.", "quote": "its water from the Riverbend Water Board through a metered pipe", "page": 2}
    assert got["wastewater"] == {"text": "Goes to the sewer.", "quote": "", "page": None}          # unverified quote: no evidence
    assert got["vegetation"]["text"] == "Some trees are felled." and "land" not in got and "x" not in got
    assert extract.parse_profile(["nonsense"]) == {} and set(extract.PROFILE_TOPIC) == set(extract.PROFILE_KEYS)
    brief = gap.project_brief({"sector": "Hotel", "profile.water_supply": "Public utility."}, "A hotel.")
    assert "- sector: Hotel" in brief and "PROJECT CHARACTERISTICS" in brief and "- water supply: Public utility." in brief
    assert "CHARACTERISTICS" not in gap.project_brief({"sector": "Hotel"}, "A hotel.")
    req = {"key": "r1", "topic": "water", "section": "", "text": "Drains must connect to a public sewer."}
    cands = [{"key": "c1", "page": 24, "text": "The complex is connected to the sewer line.", "ctype": "in_place"},
             {"key": "c2", "page": 60, "text": "Drains will be cleaned monthly.", "ctype": "mitigation"}]
    p = gap.gap_prompt([(req, cands)])
    assert "c1 (p.24) [already in place]: The complex" in p and "c2 (p.60): Drains will" in p
    from greta import lang
    assert len(lang.get("en").re_commit.findall("The hotel is connected to the sewer; approval was obtained; the council was consulted.")) >= 3


def test_ranking_bridges_the_vocabulary_of_law_and_report():
    from greta import gap
    cms = [{"id": i, "key": f"c{i}", "page": i, "quote": "", "topic": t, "ctype": k, "text": x} for i, (t, k, x) in enumerate([
        ("labour_and_safety", "mitigation", "The proponent will conduct risk assessments."),
        ("permits_licensing", "compliance", "The proponent will obtain the ESIA certificate from the Authority before any work begins."),
        ("water", "in_place", "The lodge is connected to the municipal sewer main."),
        ("air_quality", "mitigation", "Dust suppression by dampening will be applied on site."),
        ("other", "mitigation", "Workers will be trained."), ("other", "mitigation", "The site will be fenced."),
        ("waste", "mitigation", "Waste will be collected weekly."), ("noise", "mitigation", "Machinery will be fitted with silencers.")], 1)]
    r = gap.Retriever(cms)
    first = lambda text, topic="other": r.top({"text": text, "quote": "", "topic": topic})[0]["key"]
    assert first("The proponent must obtain an environmental and social impact assessment licence before carrying out a project.") == "c2"
    assert first("The developer must propose that drains connect to a public sewer.", "water") == "c3"
    assert first("The developer must not emit air pollutants into the atmosphere.") == "c4"
    assert r.top({"text": "Vessels must be registered with the harbour master.", "quote": "", "topic": "other"}) == []


def test_wording_for_doing_it_again_and_folder_changes():
    from greta import wording as w
    # doing it again is a tick beside "Run analysis" for each of the two parts, and the run asks first
    assert not hasattr(w, "again_notes") and set(w.REDO) == {"regulation", "eia"} and all("again" in t for t in w.REDO.values())
    both = w.reanalyse_ticked_question(2, 6, laws_again=True, others=1)
    assert "laws are read again first" in both and "1 ESIA report that is not ticked" in both and "not read again" not in both
    assert "those ticked are analysed in this run" in w.reread_question(1, 2, now=True)
    assert "“Prepare the laws”" in w.redo_part_off("regulation")
    many, one = w.reanalyse_ticked_question(3, 6), w.reanalyse_ticked_question(1, 1)
    assert many.startswith("Analyse 3 ESIA reports again from the start?") and "They are compared with the 6 laws ticked" in many
    assert one.startswith("Analyse 1 ESIA report again") and "It is compared with the 1 law ticked" in one
    assert "not read again" in many and "found in the reports earlier" in many and "found in the report earlier" in one
    assert w.band_now("1 of 6 laws to read", "1. Requirements") == "1 of 6 laws to read · now: 1. Requirements"
    q = w.reread_question(3, 2)
    assert q.startswith("Read 3 laws again from the start?") and "2 ESIA reports analysed against them" in q
    assert "analysed against" not in w.reread_question(1, 0) and "found in it earlier" in w.reread_question(1, 0)
    again = w.reanalyse_question(3)                                   # one ESIA again, from the Documents tab
    assert again.startswith("Analyse this ESIA report again") and "the 3 laws ticked" in again and "not read again" in again
    assert "the 1 law ticked" in w.reanalyse_question(1) and w.ANALYSE_AGAIN.endswith("…")
    assert w.folders_note(1, 0, 0, 0) == "The lists were updated: 1 added."
    assert w.folders_note(2, 1, 1, 0) == "The lists were updated: 2 added, 1 replaced, 1 renamed." and w.folders_note(0, 0, 0, 0) == ""
    for text in (w.LAWS_AGAIN_TIP, w.ESIAS_AGAIN_TIP, w.PDF_EACH_TIP, w.FOLDERS_BUSY, w.FOLDERS_GONE, many, q, both):
        assert not any(bad in text.lower() for bad in ("cache", "pipeline", "chunk", "llm", "token"))


def test_a_shortened_quote_is_accepted_only_if_every_piece_stands_in_the_text():
    from greta.pdf_text import Chunk, locate_quote
    law = ("[[PAGE 7]]\n12. Duties of a licence holder\nA holder of a licence shall— (a) keep records of all water abstracted; "
           "(b) install and maintain a meter approved by the Authority; and (c) submit the records to the Authority "
           "every quarter.\n[[PAGE 8]]\n13. Offences\nA person who abstracts water without a licence commits an offence.\n")
    ch = Chunk(law, 7, 8)
    assert locate_quote("A holder of a licence shall— ... (c) submit the records to the Authority every quarter.", ch) == 7
    assert locate_quote("A holder of a licence shall… install and maintain a meter… submit the records", ch) == 7
    # the pieces must come in the order of the text, and all of them must be there
    assert locate_quote("submit the records to the Authority every quarter ... A holder of a licence shall", ch) is None
    assert locate_quote("A holder of a licence shall— ... (c) publish the records in a newspaper every quarter.", ch) is None
    assert locate_quote("A holder... shall", ch) is None                                   # too little left to check
    # pieces from different ends of a long text are a collage, not a quote
    far = Chunk("[[PAGE 1]]\nThe developer shall prepare a plan for the site.\n" + "Filler sentence about nothing. " * 120
                + "\nThe plan must be approved by the Minister before work starts.\n", 1, 1)
    assert locate_quote("The developer shall prepare a plan ... approved by the Minister before work starts.", far) is None


def _scanned_pdf(path, pictures=2):
    """One typed page followed by pages that are only a picture of text."""
    import pymupdf
    d = pymupdf.open()
    first = d.new_page()
    first.insert_textbox(pymupdf.Rect(60, 60, 540, 780), "The proponent will obtain an environmental permit. " * 8, fontsize=11)
    pix = first.get_pixmap(dpi=150)
    for _ in range(pictures):
        pg = d.new_page()
        pg.insert_image(pymupdf.Rect(30, 30, 565, 812), pixmap=pix)
    d.save(path)


def test_pages_that_are_only_a_picture_are_read_by_ocr_and_judged(tmp_path, monkeypatch):
    from greta import pdf_text, wording
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    _scanned_pdf(tmp_path / "esia.pdf")
    assert pdf_text.page_states("esia.pdf", "s1") == ["text", "not_read", "not_read"] and pdf_text.ocr_mark("s1") == ""

    monkeypatch.setattr(pdf_text, "find_tesseract", lambda: None)             # no program: nothing is read, and it says so
    assert pdf_text.ensure_ocr("esia.pdf", "s1") == {"no_program": 2}

    typed = {"text": "Certificate of title. The plot is held under a lease of 99 years.", "conf": 94.0, "words": 120}
    scrawl = {"text": "Nme Sgnature Villge", "conf": 35.0, "words": 60}
    monkeypatch.setattr(pdf_text, "find_tesseract", lambda: "tesseract")
    monkeypatch.setattr(pdf_text, "ocr_engine", lambda: "Tesseract test")
    monkeypatch.setattr(pdf_text, "_tesseract", lambda exe, png: typed if png.name == "1.png" else scrawl)
    assert pdf_text.ensure_ocr("esia.pdf", "s1") == {"pages": [2, 3], "failed": 0}
    assert pdf_text.ensure_ocr("esia.pdf", "s1") is None                       # once per file
    pages, states = pdf_text.read("esia.pdf", "s1")
    assert states == ["text", "ocr", "unsure"]                                 # handwriting is not trusted, and not used
    assert pages[1].startswith("Certificate of title") and "Sgnature" not in pages[2]
    assert pdf_text.ocr_mark("s1").startswith("ocr:")                          # the signature of the document changes
    r = pdf_text.reading(states)
    assert r["ocr"] == [2] and r["unsure"] == [3] and r["typed"] == 1
    assert "page 2." in " ".join(wording.reading_lines(r)) and "page 3" in wording.unread_caveat(r)
    assert not pdf_text.is_scanned(pages)

    monkeypatch.setattr(pdf_text, "_tesseract", lambda exe, png: None)         # the program failed: asked again next time
    _scanned_pdf(tmp_path / "other.pdf", pictures=1)
    assert pdf_text.ensure_ocr("other.pdf", "s2") == {"pages": [], "failed": 1}
    assert pdf_text.page_states("other.pdf", "s2") == ["text", "not_read"]


def test_real_ocr_reads_a_typed_page(tmp_path, monkeypatch):
    import pytest
    from greta import pdf_text
    if not pdf_text.ocr_engine():
        pytest.skip("Tesseract is not installed")
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    _scanned_pdf(tmp_path / "esia.pdf", pictures=1)
    assert pdf_text.ensure_ocr("esia.pdf", "real") == {"pages": [2], "failed": 0}
    pages, states = pdf_text.read("esia.pdf", "real")
    assert states == ["text", "ocr"] and "environmental permit" in pages[1]
    kept = json.loads((tmp_path / "cache/text/real.ocr1.raw/p0002.json").read_text(encoding="utf-8"))
    assert kept["format"] == "tsv" and kept["answers"][0].split("\n")[0].split("\t")[-6:] == \
        ["left", "top", "width", "height", "conf", "text"]                       # every word with its place


def test_what_a_reader_answered_is_kept_as_it_came_and_the_text_is_as_before(tmp_path, monkeypatch):
    from greta import llm, pdf_text
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    _scanned_pdf(tmp_path / "esia.pdf", pictures=1)

    # A model: its two answers are kept to the letter, tables, empty cells and all.
    _model_reader(monkeypatch, tag="m3")
    answer = ("## 7. Water\n\n<table>\n  <tr>\n    <td>Nitrate</td>\n    <td></td>\n    <td>50</td>\n  </tr>\n</table>\n\n"
              + "The limit holds at the outfall of the plant. " * 12)
    as_given = "```markdown\n" + answer + "\n```"

    def model(png, *, settings=None, max_tokens=4000, info=None):
        if max_tokens == 300:
            return "Permit number 424242"
        info["raw"] = as_given
        return answer
    monkeypatch.setattr(llm, "read_picture", model)
    assert pdf_text.ensure_ocr("esia.pdf", "s1") == {"pages": [2], "failed": 0}
    pages, states = pdf_text.read("esia.pdf", "s1")
    assert states == ["text", "ocr"] and "<td>" not in pages[1] and "##" not in pages[1] and "Nitrate" in pages[1]
    kept = json.loads((tmp_path / "cache/text/s1.ocr1.m3.raw/p0002.json").read_text(encoding="utf-8"))
    assert kept["answers"] == [as_given, as_given]
    assert (kept["page"], kept["format"], kept["engine"]) == (2, "answer", "see-model")
    assert "raw" not in json.loads((tmp_path / "cache/text/s1.ocr1.m3.json").read_text(encoding="utf-8"))["pages"]["2"]

    # The program: what it wrote is kept, and the text is made from it as before.
    tsv = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n" + "".join(
        f"5\t1\t1\t1\t1\t{n}\t{40 * n}\t90\t35\t12\t96\tword{'abcdefghij'[n % 10]}\n" for n in range(1, 61))
    monkeypatch.setattr(pdf_text, "scan_reader", lambda: {"kind": "tesseract", "tag": "", "name": ""})
    monkeypatch.setattr(pdf_text, "find_tesseract", lambda: "tesseract")
    monkeypatch.setattr(pdf_text, "ocr_engine", lambda: "Tesseract test")
    monkeypatch.setattr(pdf_text, "_tess_env", lambda exe: None)
    monkeypatch.setattr(pdf_text.subprocess, "run", lambda *a, **k: type("R", (), {"returncode": 0, "stdout": tsv})())
    assert pdf_text.ensure_ocr("esia.pdf", "s1") == {"pages": [2], "failed": 0}
    assert pdf_text.read("esia.pdf", "s1")[0][1].startswith("wordb wordc")
    kept = json.loads((tmp_path / "cache/text/s1.ocr1.raw/p0002.json").read_text(encoding="utf-8"))
    assert kept["answers"] == [tsv] and (kept["format"], kept["engine"]) == ("tsv", "Tesseract test")
    assert "raw" not in json.loads((tmp_path / "cache/text/s1.ocr1.json").read_text(encoding="utf-8"))["pages"]["2"]

    # A raw answer that cannot be written does not cost the reading.
    _scanned_pdf(tmp_path / "other.pdf", pictures=1)
    (tmp_path / "cache/text/s2.ocr1.raw").write_text("a file where the folder should be", encoding="utf-8")
    assert pdf_text.ensure_ocr("other.pdf", "s2") == {"pages": [2], "failed": 0}
    assert pdf_text.page_states("other.pdf", "s2") == ["text", "ocr"]


def test_wording_for_scanned_pages():
    from greta import wording as w
    assert w.page_list([3, 1, 2, 7, 9, 10]) == "1–3, 7, 9–10" and w.page_list([5]) == "5"
    assert w.page_list(range(1, 60, 2)).endswith("and 16 more")
    none = {"pages": 10, "typed": 10, "scan": 0, "ocr": [], "unsure": [], "not_read": [], "no_text": 0}
    assert w.reading_lines(none) == [] and w.unread_caveat(none) == "" and w.reading_tip(none) == ""
    one = dict(none, typed=8, ocr=[4], unsure=[9])
    text = " ".join(w.reading_lines(one))
    assert "1 scanned page was read" in text and "page 4." in text and "1 page holds text" in text and "Check it by hand" in text
    assert "1 page of the report could not be read (page 9)" in w.unread_caveat(one) and "that page" in w.unread_caveat(one)
    many = dict(none, typed=5, not_read=[2, 3], no_text=3)
    assert "2 scanned pages were not read" in " ".join(w.reading_lines(many)) and "those pages" in w.unread_caveat(many)
    assert w.scanned_laws_note([]) == "" and "this law" in w.scanned_laws_note(["Act A"]) and "these laws" in w.scanned_laws_note(["A", "B"])
    assert "Tesseract 5" in w.ocr_status("Tesseract 5.5.2") and "Not installed" in w.ocr_status("")


def _model_reader(monkeypatch, tag="m1", name="see-model"):
    from greta import pdf_text
    who = {"kind": "model", "tag": tag, "name": name, "settings": {"llm": {}}}
    monkeypatch.setattr(pdf_text, "scan_reader", lambda: who)
    monkeypatch.setattr(pdf_text, "test_picture", lambda: (b"png", "424242"))
    return who


def test_a_model_reads_a_scanned_page_twice_and_is_used_only_when_it_agrees_with_itself(tmp_path, monkeypatch):
    from greta import llm, pdf_text, wording
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    _scanned_pdf(tmp_path / "esia.pdf")
    _model_reader(monkeypatch)
    typed = "Certificate of lease. " + "The plot is held by the proponent under a lease of ninety-nine years. " * 6
    stamp = iter([" Telephone 773 628.", " Telephone 774 828."])            # the one thing it reads two ways on that page
    guesses = iter(["Name Village Signature " + "Banda Chirwa Phiri Mwale Tembo Zulu Moyo Jere " * 6,
                    "Name Village Signature " + "Bauda Chilwa Piri Mvale Tambo Zalu Mayo Gere " * 6])
    asked = []

    def model(png, *, settings=None, max_tokens=4000, info=None):
        asked.append(max_tokens)
        if max_tokens == 300:                                      # the test picture comes first
            return "GRETA reading test\nPermit number 424242 was issued in Lilongwe."
        return typed + next(stamp) if len(asked) <= 3 else next(guesses)
    monkeypatch.setattr(llm, "read_picture", model)

    ticks = []
    assert pdf_text.ensure_ocr("esia.pdf", "s1", tick=lambda done, total: ticks.append((done, total))) == {"pages": [2, 3], "failed": 0}
    assert asked == [300, 4000, 4000, 4000, 4000] and ticks == [(0, 2), (1, 2), (2, 2)]     # one test picture, then every page twice
    assert pdf_text.ensure_ocr("esia.pdf", "s1") is None                             # once per file and reader
    pages, states = pdf_text.read("esia.pdf", "s1")
    assert states == ["text", "ocr", "unsure"]                     # the page it read differently the second time is not used
    assert pages[1].startswith("Certificate of lease") and "Banda" not in pages[2]
    assert pages[1].endswith("ninety-nine years. Telephone [?].")  # … and a word it read two ways is not passed off as read
    r = pdf_text.reading(states, pdf_text.read_by())
    text = " ".join(wording.reading_lines(r))
    assert "read by the model see-model: page 2." in text and "did not read the same way twice" in text
    assert "Page 2 of the report is a scan read by the model see-model" in wording.model_read_note(r)

    # Readings are kept per reader: the program has read nothing yet, and the mark tells the two apart.
    by_model = pdf_text.ocr_mark("s1")
    assert (tmp_path / "cache/text/s1.ocr1.m1.json").exists() and not (tmp_path / "cache/text/s1.ocr1.json").exists()
    monkeypatch.setattr(pdf_text, "scan_reader", lambda: {"kind": "tesseract", "tag": "", "name": ""})
    assert pdf_text.page_states("esia.pdf", "s1") == ["text", "not_read", "not_read"] and pdf_text.ocr_mark("s1") == ""
    (tmp_path / "cache/text/s1.ocr1.json").write_text(json.dumps({"pages": {"2": {"text": typed, "conf": 95.0, "words": 80}}}))
    assert pdf_text.page_states("esia.pdf", "s1")[1] == "ocr" and pdf_text.ocr_mark("s1") not in ("", by_model)


def test_a_model_that_cannot_read_pictures_reads_nothing(tmp_path, monkeypatch):
    from greta import llm, pdf_text
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    _scanned_pdf(tmp_path / "esia.pdf")
    _model_reader(monkeypatch, tag="blind")
    asked = []
    monkeypatch.setattr(llm, "read_picture", lambda png, **k: asked.append(1) or "Certificate of title, plot 5/54. " * 20)
    assert pdf_text.ensure_ocr("esia.pdf", "s1") == {"cannot_see": 2, "model": "see-model"}      # invented text, wrong number
    assert pdf_text.ensure_ocr("esia.pdf", "s1") == {"cannot_see": 2, "model": "see-model"} and len(asked) == 1
    assert pdf_text.reader_blind() and pdf_text.page_states("esia.pdf", "s1") == ["text", "not_read", "not_read"]


def test_a_model_that_stops_answering_keeps_what_it_read(tmp_path, monkeypatch):
    import pytest
    from greta import llm, pdf_text
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    _scanned_pdf(tmp_path / "esia.pdf")
    _model_reader(monkeypatch, tag="m2")
    n = []

    def model(png, *, settings=None, max_tokens=4000, info=None):
        n.append(1)
        if len(n) > 3:
            raise llm.LLMError("Cannot reach the model server")
        return "Permit number 424242" if max_tokens == 300 else "The lease runs for ninety-nine years from 2017. " * 10
    monkeypatch.setattr(llm, "read_picture", model)
    with pytest.raises(llm.LLMError):
        pdf_text.ensure_ocr("esia.pdf", "s1")
    assert pdf_text.page_states("esia.pdf", "s1") == ["text", "ocr", "not_read"]      # page 2 is kept, page 3 is asked for again


def test_a_reading_that_ran_on_or_went_in_circles_is_never_used(tmp_path, monkeypatch):
    from greta import llm, pdf_text
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    _scanned_pdf(tmp_path / "esia.pdf")
    _model_reader(monkeypatch, tag="loop")
    asked = []

    def model(png, *, settings=None, max_tokens=4000, info=None):
        asked.append(max_tokens)
        if max_tokens == 300:
            return "Permit number 424242"
        if len(asked) == 2:                                        # page 2: stopped at the limit, the same way every time
            info["cut"] = True
            return "FLOOR AREA BY TYPE OF USE. " * 30
        return "Building area\n" + "<th>AREA</th>\n" * 40         # page 3: the same line over and over, and it stops by itself
    monkeypatch.setattr(llm, "read_picture", model)
    assert pdf_text.ensure_ocr("esia.pdf", "s1") == {"pages": [2, 3], "failed": 0}
    assert asked == [300, 4000, 4000]                              # no second reading of a page whose first is no reading
    pages, states = pdf_text.read("esia.pdf", "s1")
    assert states == ["text", "unsure", "unsure"] and pages[1] == pages[2] == ""
    assert pdf_text.runaway("the " * 400) and not pdf_text.runaway("Yes\nNo\n" * 10 + "A clause about waste. " * 30)


def test_agreement_between_two_readings():
    from greta.pdf_text import both
    agreement = lambda x, y: both(x, y)[1]
    a = "The plot is held under a lease of 99 years from the Malawi Housing Corporation."
    assert agreement(a, a.upper().replace(".", "")) == 1.0                # case and punctuation do not count
    assert 0.8 < agreement(a, a.replace("99 years", "89 year")) < 1.0
    assert agreement(a, "Name Village Signature Phone") < 0.2 and agreement(a, "") == 0.0 and agreement("", "") == 0.0
    assert both("Fax : +265 1 555 010\nThe Urban Area Assembly decides.", "Fax : +265 1 558 866\nThe Council Assembly decides.")[0] == \
        "Fax : +265 1 [?]\nThe [?] Assembly decides."
    assert both(a, a) == (a, 1.0) and both("", a) == ("", 0.0)


def test_a_picture_goes_to_each_kind_of_model_server(monkeypatch):
    from greta import llm
    sent = []

    def post(client, url, headers, body):
        sent.append((url, body))
        return {"message": {"content": "<think>hm</think>```\nLease of 99 years\n```"}, "content": [{"text": "NO TEXT"}],
                "choices": [{"message": {"content": "Lease of 99 years"}}]}
    monkeypatch.setattr(llm, "_post", post)
    monkeypatch.setattr(llm, "_record", lambda *a, **k: None)
    base = {"base_url": "http://x", "api_key": "k", "timeout_s": 5, "models": {"extract": "reader", "reason": "judge", "ocr": ""}}
    s = lambda provider, **m: {"llm": {**base, "provider": provider, "models": {**base["models"], **m}}}

    info = {}
    assert llm.read_picture(b"PNG", settings=s("ollama"), info=info) == "Lease of 99 years"          # thinking and fences are dropped
    assert info["raw"] == "<think>hm</think>```\nLease of 99 years\n```"                  # … and kept in the answer as given
    url, body = sent[-1]
    assert url.endswith("/api/chat") and body["model"] == "reader" and "format" not in body     # the reading model, plain text
    assert body["messages"][1]["images"] == ["UE5H"]

    assert llm.read_picture(b"PNG", settings=s("anthropic", ocr="eyes")) == ""             # NO TEXT = nothing on the page
    url, body = sent[-1]
    img = body["messages"][0]["content"][0]
    assert body["model"] == "eyes" and img["type"] == "image" and img["source"] == {"type": "base64", "media_type": "image/png", "data": "UE5H"}

    assert llm.read_picture(b"PNG", settings=s("openai", ocr="eyes")) == "Lease of 99 years"
    url, body = sent[-1]
    assert "response_format" not in body and body["messages"][1]["content"][1]["image_url"]["url"] == "data:image/png;base64,UE5H"
    assert llm.reader_tag(s("openai", ocr="eyes")) != llm.reader_tag(s("openai")) != llm.reader_tag(s("ollama"))

    llm.call_json("extract", "sys", "user", settings=s("ollama"), reuse=False)             # ordinary questions are as they were
    assert sent[-1][1]["format"] == "json" and "images" not in sent[-1][1]["messages"][1]


def test_settings_for_scanned_pages(tmp_path, monkeypatch):
    from greta import config
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    s = config.load_settings()
    assert s["llm"]["scan_reader"] == "tesseract" and s["llm"]["models"]["ocr"] == ""       # nothing chosen: the program
    (tmp_path / "settings.json").write_text(json.dumps({"llm": {"scan_reader": "a camera", "models": {"extract": "reader"}}}))
    s = config.load_settings()
    assert s["llm"]["scan_reader"] == "tesseract" and config.model_for(s, "ocr") == "reader"
    (tmp_path / "settings.json").write_text(json.dumps({"llm": {"scan_reader": "model", "models": {"extract": "reader", "ocr": "eyes"}}}))
    s = config.load_settings()
    assert s["llm"]["scan_reader"] == "model" and config.model_for(s, "ocr") == "eyes" and config.model_for(s, "extract") == "reader"


def test_wording_when_a_model_reads_the_scanned_pages():
    from greta import wording as w
    r = {"pages": 10, "typed": 6, "scan": 0, "ocr": [4, 5], "unsure": [9], "not_read": [10], "no_text": 1, "by": "eyes:7b"}
    text = " ".join(w.reading_lines(r))
    assert "2 scanned pages were read by the model eyes:7b: pages 4–5." in text and "check a finding" in text
    assert "the model eyes:7b has not read it" in text and "Pages 4–5 of the report are scans" in w.model_read_note(r)
    assert w.model_read_note(dict(r, by="")) == "" and w.model_read_note(dict(r, ocr=[])) == ""
    assert "2 read by the model eyes:7b; 1 were not read the same way twice (page 9)" in w.ocr_log("E", r, 4)
    assert ("by the model eyes:7b when the run starts, which takes about 2 minutes. The reading is in the estimate; what they add"
            in w.ocr_waiting("E", 8, False, "eyes:7b", 130))
    assert "by text recognition (OCR) when the run starts." in w.ocr_waiting("E", 8, False)
    assert "did not read the test picture" in w.model_blind("E", 3, "eyes:7b") and "the model did not read" in w.ocr_unsure("E", [9], "x")
    assert "can read pictures. About 16 seconds per page" in w.reader_model_status("eyes:7b", True, False, 8.0, True)
    assert "cannot read pictures" in w.reader_model_status("words:7b", False, True) and "Test reading" in w.reader_model_status("m", None, True)
    assert "Name the model" in w.reader_model_status("", None, False) and "No model is chosen" in w.reader_model_status("", None, True)
    assert "read the test picture correctly, in 4 seconds" in w.reader_test(True, "m", 4.2)
    assert "it answered: “I cannot see images”" in w.reader_test(False, "m", 1, "I cannot  see\nimages")
    for text in [x for pts in w.READER_HINT.values() for x in pts] + [w.READER_CHANGE] + list(w.READER_LABELS.values()):
        assert not any(bad in text.lower() for bad in ("llm", "cache", "token", "pipeline", "chunk"))


def test_the_standard_wording_is_in_force_until_the_user_writes_another():
    from greta import instructions as ins, pipeline, wording as w
    assert [i.key for i in ins.every()] == list(ins.ORDER) and set(w.INSTRUCTION) == set(ins.ORDER)
    assert all(ins.current(i.key) == i.standard and i.keep in i.standard for i in ins.every())
    assert ins.changed() == {} and ins.mark("requirements", "summary") == ""
    doc = {"sha": "abc", "relpath": "x.pdf"}
    before = pipeline.text_sig(doc), pipeline.text_sig(doc, "commitments"), pipeline.facts_sig(doc)

    own = extract.COMMIT_SYSTEM.replace("ESIA/EIA", "impact assessment")
    assert ins.save("commitments", own + "\n\n") and ins.current("commitments") == own and ins.is_own("commitments")
    assert list(ins.changed()) == ["commitments"]
    after = pipeline.text_sig(doc), pipeline.text_sig(doc, "commitments"), pipeline.facts_sig(doc)
    assert after[0] == before[0] and after[2] == before[2] and after[1] != before[1]      # only its own step is due
    assert not ins.save("commitments", own)                                              # the same again changes nothing

    assert ins.save("requirements", extract.REQ_SYSTEM + "\nBe strict.") and ins.mark("requirements").startswith("own:")
    assert pipeline.text_sig(doc) != before[0] and ins.mark("summary") == ""
    assert ins.save("requirements", extract.REQ_SYSTEM) and not ins.is_own("requirements")  # the standard, typed in again
    assert pipeline.text_sig(doc) == before[0]

    assert ins.reset("commitments") and not ins.reset("commitments") and ins.changed() == {}
    assert pipeline.text_sig(doc, "commitments") == before[1]            # work done with the standard is valid again
    ins.save("gap", gap.GAP_SYSTEM + "\nx")
    ins.save("laws", gap.LAW_SYSTEM + "\ny")
    assert ins.reset() and ins.changed() == {}


def test_a_wording_that_lost_the_sentence_about_the_answer_is_refused_and_never_used():
    import pytest
    from greta import instructions as ins
    broken = gap.GAP_SYSTEM.replace('Return JSON: {"results"', 'Give me JSON: {"results"')
    assert ins.problems("gap", broken) == ["format"] and ins.problems("gap", "  \n ") == ["empty"]
    assert ins.problems("gap", "Judge kindly.\n" + ins.get("gap").keep) == []          # all else is the user's to write
    for text in (broken, ""):
        with pytest.raises(ValueError):
            ins.save("gap", text)
    assert ins.current("gap") == gap.GAP_SYSTEM
    # A file changed by hand: a wording that cannot be used is passed over, an unknown name ignored.
    ins.STORE.write_text(json.dumps({"gap": broken, "summary": "short\n" + ins.get("summary").keep, "nonsense": "x"}))
    ins._read["stamp"] = None
    assert ins.current("gap") == gap.GAP_SYSTEM and list(ins.changed()) == ["summary"]
    ins.STORE.write_text("{ not json")
    ins._read["stamp"] = None
    assert ins.changed() == {}


# ---------------------------------------------------------------- the language of the documents
LOV = ("Kapittel 2. Plikter for tiltakshaver\n§ 5. Støy\nTiltakshaver skal sørge for at støy fra anleggsarbeidet ikke "
       "overstiger grenseverdiene. Støyen skal måles og resultatene sendes kommunen hvert år.\n§ 6. Utslipp\nDet er forbudt "
       "å slippe ut forurenset vann uten tillatelse. Den som driver virksomheten må ha utslippstillatelse fra "
       "Statsforvalteren.\n§ 7. Naturmangfold\nSkade på våtmark og elveløp skal unngås.\n")
KU = ("4.2 Avbøtende tiltak\nTiltakshaver vil overvåke støy ukentlig og sette opp støyskjermer mot bebyggelsen. Det vil bli "
      "søkt om tillatelse til utslipp hos Statsforvalteren før anleggsstart. Våtmarken langs elva holdes utenfor "
      "anleggsområdet, og berørte arealer tilbakeføres. Vannforsyningen dekkes av kommunalt nett, og avløpsvann føres til "
      "offentlig renseanlegg. Naboer varsles før sprengning.\n")


def test_every_language_in_the_library_is_whole():
    from greta import lang, pdf_text
    assert list(lang.ALL) == ["en", "nb"] and lang.DEFAULT == "en" and lang.current().code == "en" and lang.mark() == ""
    assert pdf_text.OCR_LANGS == ("eng", "nor")
    for x in lang.ALL.values():
        assert set(x.profile) == set(lang.PROFILE_KEYS) and x.name and x.reads and x.writes and x.signal and x.stop
        assert x.re_heading.match("4.2 Waste management") and not x.re_heading.match("the developer shall")
    en = lang.get("en")
    assert en.instruct("Write plain English.") == "Write plain English." and en.note() == "" and not en.caution
    assert lang.get("unknown") is en


def test_norwegian_is_read_with_its_own_words(monkeypatch):
    import re
    from greta import instructions as ins, lang, pdf_text, pipeline
    en, nb = lang.get("en"), lang.get("nb")
    # Which passages the model is shown: none of this in English, all of it in Norwegian.
    assert not en.re_req.search(LOV) and len(en.re_commit.findall(KU)) < extract.COMMIT_MIN_HITS
    assert nb.re_req.search(LOV) and len(nb.re_commit.findall(KU)) >= extract.COMMIT_MIN_HITS
    assert len(nb.re_commit.findall("Tiltaket ligger i et område med skog og myr, og tiltaket berører et vassdrag.")) == 0
    # Where a section begins, and where a report speaks of what.
    assert all(nb.re_heading.match(h) for h in ("§ 5. Støy", "Kapittel 2. Plikter", "4.2 Avbøtende tiltak", "3 Økonomi"))
    assert not nb.re_heading.match("Del av området er myr.") and not en.re_heading.match("§ 5. Støy")
    assert len(pdf_text._units([LOV], nb.re_heading)) == 4 and len(pdf_text._units([LOV], en.re_heading)) == 1
    assert "§ 6. Utslipp" in pdf_text.chunk_pages([LOV * 3], 500, 100, language=nb)[0].text
    found = [k for k in extract.PROFILE_KEYS if re.search(nb.profile[k], KU, re.I)]
    assert {"water_supply", "wastewater", "water_bodies", "hazardous", "emissions", "approvals"} <= set(found)
    assert "## wastewater\n[p.1] " in extract.profile_prompt([KU], language=nb)
    # Words: æ, ø and å are letters; endings go; what is written together is opened.
    assert nb.tokens("Støyen skal måles ved våtmarkene") == ["støy", "måle", "våtmark"]
    law = nb.match_tokens("Virksomheten må ha utslippstillatelse etter forurensningsloven")
    report = nb.match_tokens("Det søkes om løyve til utslepp")
    assert {"tillatelse", "utslipp"} <= set(law) & set(report) and "lov" not in law
    assert "esia" in nb.match_tokens("KU-en følger forskrift om konsekvensutredninger") and "esia" not in nb.match_tokens("en ku på beite")
    # Coordinates with Ø for east, and the words that announce them.
    assert [c["value"] for c in extract.find_coordinates(["Posisjon 59°54'N 10°45'Ø, UTM 598000 Ø 6642000 N"], language=nb)] == \
        ["59°54'N 10°45'Ø", "598000 Ø 6642000 N"]
    assert lang.guess(LOV * 4) == "nb" and lang.guess("The developer shall ensure that the permit is held by the operator. " * 12) == "en"
    assert lang.guess("Kort tekst.") is None

    # Chosen under Settings: the model is told what to write in, and every step is due again.
    doc = {"sha": "abc", "relpath": "x.pdf"}
    english = pipeline.text_sig(doc), pipeline.text_sig(doc, "commitments"), pipeline.facts_sig(doc)
    monkeypatch.setattr(lang, "_forced", "nb")
    told = ins.current("requirements")
    assert "plain Norwegian (bokmål)" in told and "plain English" not in told and told.endswith(nb.note())
    assert "the text you are given is in Norwegian" in told and ins.get("requirements").keep in told
    assert ins.wording("requirements") == extract.REQ_SYSTEM and not ins.is_own("requirements") and ins.changed() == {}
    assert ins.state() == {"language": "nb"} and lang.mark() == "lang:nb"
    norwegian = pipeline.text_sig(doc), pipeline.text_sig(doc, "commitments"), pipeline.facts_sig(doc)
    assert all(a != b for a, b in zip(english, norwegian))
    monkeypatch.setattr(lang, "_forced", "en")
    assert (pipeline.text_sig(doc), pipeline.text_sig(doc, "commitments"), pipeline.facts_sig(doc)) == english and ins.state() == {}


def test_what_is_said_about_the_language():
    from greta import lang, wording as w
    assert "looks like Norwegian" in w.language_mismatch("Lov", "Norwegian", "English") and "set to English" in w.language_mismatch("Lov", "Norwegian", "English")
    assert "shown nothing of it" in w.nothing_to_ask("Lov", "English")
    assert "has no language data for Norwegian" in w.ocr_missing("KU", 3, "Norwegian") and "is not installed" in w.ocr_missing("KU", 3)
    assert w.ocr_status("Tesseract 5", False) == w.ocr_status("Tesseract 5", False, "Tesseract 5", "English", "eng")
    assert "and reads Norwegian" in w.ocr_status("Tesseract 5", True, "Tesseract 5", "Norwegian (bokmål and nynorsk)", "nor")
    lacks = w.ocr_status("", False, "Tesseract 5", "Norwegian", "nor")
    assert "has no language data for Norwegian" in lacks and "nor.traineddata" in lacks and "let a model read" in lacks
    assert "does not carry it" in w.ocr_status("", True, "Tesseract 5", "Norwegian", "nor")
    assert "Not installed" in w.ocr_status("", False, "", "Norwegian", "nor")
    assert "stay in English" in w.LANGUAGE_ABOUT and "read again" in w.LANGUAGE_CHANGE
    assert "tried on little material" in lang.get("nb").caution and w.language_note("X").endswith("X")


def test_the_language_is_kept_in_the_settings(tmp_path, monkeypatch):
    from greta import config, lang
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config, "ensure_dirs", lambda: None)
    monkeypatch.setattr(lang, "_forced", None)
    monkeypatch.setitem(lang._read, "stamp", None)
    assert config.load_settings()["documents"] == {"language": "en"} and lang.current().code == "en"
    s = config.load_settings()
    s["documents"]["language"] = "nb"
    config.save_settings(s)
    assert lang.current().code == "nb" and lang.mark() == "lang:nb"
    (tmp_path / "settings.json").write_text('{"documents": {"language": "tlh"}}', encoding="utf-8")
    monkeypatch.setitem(lang._read, "stamp", None)
    assert config.load_settings()["documents"]["language"] == "en" and lang.current().code == "en"   # an unknown one: English


def test_a_run_keeps_the_language_it_started_with(tmp_path, monkeypatch):
    from greta import config, lang, pipeline, wording as w
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config, "ensure_dirs", lambda: None)
    monkeypatch.setattr(lang, "_forced", None)
    monkeypatch.setitem(lang._read, "stamp", None)

    def choose(code):
        (tmp_path / "settings.json").write_text(json.dumps({"documents": {"language": code}}), encoding="utf-8")
        lang._read["stamp"] = None

    choose("nb")
    with lang.held():
        choose("en")                                    # saved under Settings while the run goes on
        assert lang.current().code == "nb"
    assert lang.current().code == "en" and lang._forced is None

    seen = []

    def stop(self, ids, step):                          # the first thing a run does
        choose("nb")
        seen.append(lang.current().code)
        raise pipeline.Cancelled

    monkeypatch.setattr(pipeline.Pipeline, "read_scans", stop)
    monkeypatch.setattr(pipeline, "RunLock", lambda **k: type("L", (), {"acquire": lambda s: None, "release": lambda s: None})())
    con = type("C", (), {"rollback": lambda s: None})()
    assert pipeline.Pipeline(con, {"llm": {"parallel_calls": 1}}).run([], []) is False
    assert seen == ["en"] and lang.current().code == "nb" and "cannot be changed" in w.LANGUAGE_BUSY


def test_a_set_of_instructions_is_saved_and_taken_into_use_again(tmp_path):
    from greta import instructions as ins
    own_gap, own_summary = gap.GAP_SYSTEM + "\nWeigh biodiversity.", "Be brief.\n" + ins.get("summary").keep
    ins.save("gap", own_gap)
    ins.save("summary", own_summary)
    path = tmp_path / ("mining" + ins.SET_SUFFIX)
    assert ins.save_set(path) == 2
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["format"] == "greta-prompts" and sorted(stored["instructions"]) == ["gap", "summary"]   # only one's own

    found = ins.read_set(path)
    assert found.wordings == {"gap": ins.tidy(own_gap), "summary": own_summary} and not found.unusable and not found.unknown
    assert not ins.would_change(found.wordings) and ins.would_lose(found.wordings) == []

    ins.reset()
    own_laws = gap.LAW_SYSTEM + "\nMine."
    ins.save("laws", own_laws)                              # wording the set does not name: replaced, and said so
    ins.save("gap", gap.GAP_SYSTEM + "\nOther.")
    assert ins.would_change(found.wordings) and ins.would_lose(found.wordings) == ["laws", "gap"]
    assert ins.use_set(found.wordings)
    assert sorted(ins.changed()) == ["gap", "summary"] and ins.current("laws") == gap.LAW_SYSTEM
    assert ins.current("gap") == ins.tidy(own_gap) and not ins.use_set(found.wordings)
    # A wording in a set that is the standard of this version is not one of the user's own.
    assert ins.use_set({"gap": gap.GAP_SYSTEM}) and ins.changed() == {}


def test_a_set_file_is_looked_through_before_any_of_it_is_used(tmp_path):
    import pytest
    from greta import instructions as ins
    path = tmp_path / "x.json"

    def read(content):
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        return ins.read_set(path)

    good = "Short.\n" + ins.get("summary").keep
    broken = gap.GAP_SYSTEM.replace('Return JSON: {"results"', 'Give me JSON: {"results"')
    found = read({"format": "greta-prompts", "instructions": {"summary": good, "gap": broken, "laws": 7, "facts": " ",
                                                              "scope": "\ud800", "nonsense": "x", "more": "y"}})
    assert list(found.wordings) == ["summary"] and found.unusable == ["scope", "facts", "laws", "gap"] and found.unknown == 2
    assert read("﻿" + json.dumps({"format": "greta-prompts", "instructions": {"summary": good}})).wordings   # a BOM
    for content, why in (("{ not json", "not_a_set"), ([1], "not_a_set"), ({"summary": good}, "not_a_set"),
                         ({"format": "greta-prompts", "instructions": []}, "not_a_set"), ("[" * 100_000, "not_a_set"),
                         ({"format": "greta-prompts", "instructions": {}}, "empty"),
                         ({"format": "greta-prompts", "instructions": {"gap": broken}}, "empty"),
                         (" " * (ins.SET_LIMIT + 1), "large")):
        with pytest.raises(ins.SetError, match=why):
            read(content)
    with pytest.raises(ins.SetError, match="unreadable"):
        ins.read_set(tmp_path / "no such file")
    with pytest.raises(ValueError):
        ins.use_set({"gap": broken})
    assert ins.changed() == {}


def test_what_is_said_about_a_set():
    from greta import wording as w
    q = w.set_question("mining.json", ["gap", "summary"], ["gap"], ["laws"], 1)
    for must in ("Use the set “mining.json”?", "2 instructions get", "Comparison (gap analysis); Project summary",
                 "Every other instruction is GRETA's standard wording", "A copy of your wordings is saved", "Laws that apply",
                 "1 entry for instructions", "someone you trust", "done again on the next run"):
        assert must in q, must
    plain = w.set_question("a", ["gap"], [], [], 0)
    assert "1 instruction gets" in plain and "replaced" not in plain and "Left out" not in plain
    assert "3 instructions" in w.set_saved("a", 3) and "1 instruction as" in w.set_saved("a", 1)
    assert "before-import" in w.set_imported("a", "before-import-1") and w.set_imported("a") == "“a” is in use."
    for code in ("unreadable", "large", "not_a_set", "empty"):
        assert w.set_problem(code, "a").startswith("“a” was not imported. ")
    texts = [q, w.SET_ABOUT, w.SET_SAVE_TIP, w.SET_IMPORT_TIP, w.SET_FILTER.split(" (")[0], w.set_same("a")]
    assert not any(bad in t.lower() for t in texts for bad in ("cache", "pipeline", "chunk", "llm", "token", "prompt"))
    assert "exchanged with others" in " ".join(w.instructions_about(10))


def test_the_instructions_tab_says_whose_words_are_in_force():
    from greta import wording as w
    assert w.instruction_where("scope") == "Preparing the laws · step 3"
    assert w.instruction_where("gap") == "Analysing an ESIA · step 9"
    # the steps are numbered 1 to 9 in the order they are done, and one place holds the numbers
    from greta import pipeline
    assert [w.STEP_NUMBER[s] for s in pipeline.TABLE_STEPS] == list(range(1, 11)) and set(w.STEP_NAME) == set(pipeline.TABLE_STEPS)
    assert pipeline.STEP_LABELS["scope"] == "3. Which requirements an ESIA must answer" == w.step_label("scope")
    assert pipeline.STEP_LABELS["gap"] == "9. Gap analysis" and pipeline.STEP_LABELS["esia_scans"] == "4. Reading scanned pages"
    assert pipeline.STEP_LABELS["law_scans"] == "1. Reading scanned pages"
    assert w.step_done("law_scans", 2, 2, {})[0] == "2 of 2 laws · no scanned pages"
    assert w.step_done("esia_scans", 0, 1, {"scanned": 15, "read": 0})[0] == "0 of 1 report · 0 of 15 scanned pages read"
    assert w.step_left(30)[0] == "30 model calls" and w.step_left(15, unit="page")[0] == "15 pages"
    assert w.total_state(0, pages=15) == "15 pages to read" and w.total_state(3, pages=1) == "3 model calls · 1 page to read"
    assert all(w.INSTRUCTION[k][1] in w.STEP_NUMBER for k in w.INSTRUCTION)
    assert w.instruction_item("gap", False) == "Comparison (gap analysis)"
    assert w.instruction_item("gap", True).endswith("· your wording")
    assert w.instructions_count(0).startswith("Every instruction") and w.instructions_count(1).startswith("1 instruction is")
    assert w.instructions_count(3).startswith("3 instructions are")
    assert w.instruction_state(False, False) == "GRETA's standard wording"
    assert w.instruction_state(True, True) == "Your own wording · changes not saved"
    assert "laws are read again" in w.instruction_effect("requirements") and "ESIA reports are analysed again" in w.instruction_effect("gap")
    assert all("are sorted again" in w.instruction_effect(k) for k in ("scope", "general", "method", "terms"))
    assert "already had this wording" in w.instruction_saved("gap", False, True)
    assert "standard wording again" in w.instruction_saved("gap", True, False)
    assert "in your own words" in w.instruction_saved("gap", True, True)
    assert "the 1 instruction" in w.instruction_reset_question(None, 1) and "all 4 instructions" in w.instruction_reset_question(None, 4)
    assert "“Project summary”" in w.instruction_reset_question("summary")
    assert w.own_instructions_note([]) == ""
    assert "one instruction to the model was not" in w.own_instructions_note(["gap"])
    assert "2 instructions to the model were not" in w.own_instructions_note(["laws", "gap"])
    texts = [w.INSTRUCTIONS_INTRO, w.INSTRUCTION_KEEP, w.INSTRUCTION_BACK, w.INSTRUCTIONS_BUSY, w.INSTRUCTIONS_CHANGED_SINCE,
             w.instruction_effect("scope"), w.instruction_effect("gap"), w.instruction_problem("empty"),
             w.instruction_problem("format"), w.own_instructions_note(["gap"])] + [t for v in w.INSTRUCTION.values() for t in v]
    assert not any(bad in t.lower() for t in texts for bad in ("cache", "pipeline", "chunk", "llm", "token", "prompt"))
    # One place uses the word a user who knows language models looks for, and says what it means:
    # the box on the Settings tab that opens the instructions.
    box = " ".join(w.instructions_about(10))
    assert w.INSTRUCTIONS_TITLE.startswith("Prompts (") and box.startswith("A prompt is the instruction a language model is given")
    assert "GRETA has 10 of them" in box and "adapt GRETA to a particular subject or field" in box
    assert "standard wording can always be brought back" in box
    assert "subject or field" in w.INSTRUCTIONS_INTRO and "Instructions tab" not in w.INSTRUCTIONS_CHANGED_SINCE


def test_evidence_is_quoted_in_the_documents_own_words():
    from greta import report
    one = lambda **e: report._ev_text({"evidence": [dict({"page": 4}, **e)]})
    # what the model made of the sentence changed the unit; only the document's words are a quote
    got = one(text="42 cubic metres per second are released.", quote="A flow of 42 litres per\nsecond  is released.")
    assert got == "“A flow of 42 litres per second is released.” (p.4)"
    long = one(text="t", quote="word " * 100)
    assert long.endswith("word …” (p.4)") and len(long) < report.EVIDENCE_CHARS + 15
    assert one(text="Only the model's words.", quote="") == "Only the model's words. (p.4)"      # no quotation marks
    assert report._ev_text({"evidence": []}) == "—"



def test_a_list_of_words_cut_off_by_the_length_limit_keeps_its_finished_words():
    from greta import llm, search
    cut = '{\n"terms": [\n"noise",\n"dust*",\n"frilufts-",\n"a \\"quoted\\" word",\n"noi'
    assert llm.parse_json(cut) == {"terms": ["noise", "dust*", "frilufts-", 'a "quoted" word']}
    assert search.parse_terms(llm.parse_json(cut)) == ["noise", "dust", "frilufts", 'a "quoted" word']
    assert llm.parse_json('{"results": [ {"id": "r1"}, {"id": "r') == {"results": [{"id": "r1"}]}
    assert search.parse_terms({"terms": []}) is None and search.parse_terms(None) is None


def test_search_words_as_the_user_writes_them():
    from greta import search
    assert search.own_words(" Støy, støynivå;\n dB, desibel,, STØY, “anleggs støy”*") == \
        (["støy", "støynivå", "desibel", "anleggs støy"], ["db"])
    assert search.own_words("  ") == ([], [])
    many = search.own_words(", ".join(f"word{i}" for i in range(45)))
    assert len(many[0]) == search.OWN_TERMS_MAX and len(many[1]) == 5


def test_the_wording_of_a_law_is_recognised_and_a_promise_is_not():
    from greta import lawtext
    law = ("A person shall not undertake any project for which an assessment is required without the written approval "
           "of the Authority, and except in accordance with any conditions imposed in that approval.")
    words = lawtext.LawWords([frozenset(lawtext._runs(law))])
    assert words.holds("A person shall not undertake any project for which an assessment is required")
    assert words.holds("“a person shall NOT undertake any project … except in accordance with any conditions imposed”")
    assert not words.holds("The developer will not undertake the project without the written approval of the Authority.")
    assert not words.holds("without the written approval")                 # too short to say where it comes from
    assert not words.holds("") and not words.holds(None)
    assert not lawtext.LawWords([]).holds(law)


def test_what_a_law_is_read_with_is_in_its_mark_and_no_law_read_before_is_due(monkeypatch):
    """The words that open a piece of a law to the model, GRETA's standard instruction and the
    size of a piece were in no mark: a law that was read stayed "ready" whatever became of them.
    They are in the mark now, each only when it is not what it was, so nothing read before is due.

    If the first assertions fail, the filter or the standard instruction for laws has been
    changed, and every law that has been read is read again by every user. If that is meant,
    say so here; never change `pipeline.LAW_READ_WITH`."""
    import dataclasses
    from greta import config, instructions as ins, lang, pdf_text, pipeline
    doc = {"sha": "abc", "relpath": "x.pdf"}
    plain = f"abc:{pipeline.CHUNKING}:q{pdf_text.QUOTE_RULES}"
    for code in lang.ALL:
        with monkeypatch.context() as m:
            m.setattr(lang, "_forced", code)
            assert pipeline.law_read_with() == "", code
    assert pipeline.text_sig(doc) == plain
    report_mark = pipeline.text_sig(doc, "commitments")

    with monkeypatch.context() as m:                         # another filter: the laws are due, the reports are not
        m.setattr(lang.get("en"), "req_gate", lang.get("en").req_gate + "|should")
        assert pipeline.text_sig(doc).startswith(plain + ":r") and pipeline.text_sig(doc, "commitments") == report_mark
    with monkeypatch.context() as m:                         # another standard wording
        m.setitem(ins._ALL, "requirements", dataclasses.replace(ins.get("requirements"), standard=extract.REQ_SYSTEM + " More."))
        assert pipeline.text_sig(doc).startswith(plain + ":r")
    assert pipeline.text_sig(doc) == plain

    # the size of a piece: as the run that asks has it, else as the settings file has it
    assert pipeline.text_sig(doc, size=6000) == plain and pipeline.text_sig(doc, size=3000) == plain + ":c3000"
    assert pipeline.text_sig(doc, "commitments", size=3000) == report_mark + ":c3000"
    with monkeypatch.context() as m:
        m.setattr(config, "chunk_chars", lambda: 3000)
        assert pipeline.text_sig(doc) == plain + ":c3000"
        m.setattr(pdf_text, "ocr_mark", lambda sha: "ocr:abc")          # what a report's own check reads stays last
        assert pipeline.text_sig(doc, "commitments").endswith(":c3000:ocr:abc")


def test_a_guideline_has_a_mark_of_its_own(monkeypatch):
    from greta import config, instructions as ins, lang, pipeline
    law = {"sha": "abc", "relpath": "x.pdf", "standing": None}
    guide = dict(law, standing=config.GUIDANCE)
    assert config.is_guidance(guide) and not config.is_guidance(law) and not config.is_guidance({"sha": "abc"})
    as_law, as_guide = pipeline.text_sig(law), pipeline.text_sig(guide)
    assert as_law != as_guide and as_law == pipeline.text_sig({"sha": "abc"}) == pipeline.text_sig(dict(law, standing="law"))
    assert pipeline.text_sig(guide, "commitments") == pipeline.text_sig(law, "commitments")
    assert ins.save("guidance", extract.GUIDE_SYSTEM + "\nBe brief.")                # its instruction is in its mark,
    assert pipeline.text_sig(guide) != as_guide and pipeline.text_sig(law) == as_law      # and in no law's
    assert ins.reset("guidance") and pipeline.text_sig(guide) == as_guide
    assert ins.save("requirements", extract.REQ_SYSTEM + "\nBe strict.")             # and the other way round
    assert pipeline.text_sig(guide) == as_guide and pipeline.text_sig(law) != as_law
    assert ins.reset("requirements")
    with monkeypatch.context() as m:                         # it is read without the filter
        m.setattr(lang.get("en"), "req_gate", lang.get("en").req_gate + "|should")
        assert pipeline.text_sig(guide) == as_guide
    assert "provisions" in ins.get("guidance").keep and ins.get("guidance").keep != ins.get("requirements").keep


def test_a_guideline_is_shown_to_the_model_whole_and_a_law_where_it_has_the_words_of_a_duty(monkeypatch):
    from greta import config, instructions as ins
    duty = "PART I\n1. Permits\nA developer shall obtain a permit before work starts. " + "Background text. " * 300
    advice = "PART II\n2. Scoping\nThe assessment should describe the baseline. " + "Background text. " * 300
    monkeypatch.setattr(extract, "load_pages", lambda relpath, sha: [duty, advice])
    settings = {"llm": {"chunk_chars": 6000}}
    law = extract.plan_requirements(settings, {"relpath": "x.pdf", "sha": "abc"})
    guide = extract.plan_requirements(settings, {"relpath": "x.pdf", "sha": "abc", "standing": config.GUIDANCE})
    assert len(law) == 1 and "shall obtain" in law[0][2] and law[0][1] == ins.current("requirements")
    assert len(guide) == 2 and {system for _c, system, _u in guide} == {ins.current("guidance")}
    # the answers are read by the name of the list each instruction asks for
    chunk = guide[1][0]
    answer = {"provisions": [{"quote": "The assessment should describe the baseline.", "provision": "Describe the baseline.",
                              "addressee": "developer", "topic": "biodiversity"}]}
    assert extract.parse_requirements(answer, chunk) == []
    got = extract.parse_requirements(answer, chunk, "provisions")
    assert [(r["text"], r["page"], r["addressee"], r["topic"]) for r in got] == [("Describe the baseline.", 2, "developer", "biodiversity")]


def test_a_text_that_says_should_where_a_law_says_shall_reads_like_a_guideline():
    law = ["A person shall not discharge effluent. The holder must keep records. An inspector should be given access. "] * 6
    guide = ["Scoping should identify the issues. The study should consider alternatives. It is recommended that the "
             "public should be heard. The report shall be signed. "] * 3
    assert extract.reads_as_guidance(law) is None and extract.reads_as_guidance(["One should do this."]) is None
    assert extract.reads_as_guidance(guide) == (12, 3)


def test_the_sentences_about_guidelines_and_standards():
    from greta import wording as w
    assert w.compared_against(6, 0) == "6 laws and regulations (listed in section 7)"
    assert w.compared_against(7, 2) == "5 of 7 selected laws and regulations (see section 7)"
    assert w.compared_against(6, 0, 2, 0) == "6 laws and regulations and 2 guidelines and standards (listed in section 7)"
    assert w.compared_against(6, 1, 2, 1) == ("5 of 6 selected laws and regulations and 1 of 2 selected guidelines and "
                                              "standards (see section 7)")
    assert w.compared_against(0, 0, 1, 0) == "1 guideline or standard (listed in section 7)"
    q = w.standing_question("Guide G", "law", True, 2)
    assert "is read as a law or regulation" in q and "as a guideline or standard instead?" in q and "2 ESIA reports" in q
    q = w.standing_question("Guide G", "guidance", False, 0)
    assert "is read as a guideline or standard" in q and "as a law or regulation instead?" in q and "ESIA report" not in q
    assert set(w.STANDING) == set(w.STANDING_SHORT) == set(w.STANDING_TO) == {"law", "guidance"}
    said = w.reads_as_guidance("Guide G", 47, 14)
    assert "47 times" in said and "14 words of duty" in said and w.STANDING_BUTTON in said
    assert w.instruction_where("guidance").startswith(w.PHASE_LAWS) and "guidelines and standards" in w.instruction_effect("guidance")
    assert w.tried("en", "English", 0, 5) == w.tried("en", "English", 0, 5, False)
    assert len(w.tried("en", "English", 0, 5, True)) == len(w.tried("en", "English", 0, 5)) + 1


def test_the_box_under_the_tabs_names_what_the_page_has():
    """Every tab opens with a heading and a few lines; the buttons a box names are the page's own."""
    import inspect
    from greta import gui, wording as w
    for page in (w.PAGE_ANALYSIS, w.PAGE_REPORTING, w.PAGE_RESULTS, w.PAGE_CONVERSATION, w.PAGE_SETTINGS, w.PAGE_HELP):
        assert len(page) >= 2 and all(page) and not page[0].endswith(".")
        assert all(line.endswith(".") for line in page[1:])
    assert w.PAGE_DOCUMENTS and w.SETTINGS_SAVE in " ".join(w.PAGE_SETTINGS)
    code = inspect.getsource(gui)
    for named in ("Export PDF", "Export Word", "About"):
        assert f"“{named}”" in " ".join(w.PAGE_RESULTS + w.PAGE_HELP) and f'"{named}"' in code
    assert code.count("PageBox(wording.PAGE_") == 7    # one for each of the seven tabs
    assert w.settings_saved("14:02") == "Saved at 14:02."
    assert w.window_title("0.5.0").startswith("GRETA 0.5.0 — Gap and Risk") and "window_title(__version__)" in code


def test_the_documents_tab_has_one_row_of_buttons_under_each_list():
    """Ticking all is a box in the head of the list, the folders are watched, and doing it again is a right-click."""
    import inspect
    from greta import gui, wording as w
    code = inspect.getsource(gui.DocumentsTab)
    for gone in ('"Select all"', '"None"', '"Open folder"', '"Upload PDFs…"'):
        assert gone not in code
    assert w.ADD_PDFS == "Add PDFs…" and "Upload" not in inspect.getsource(w)
    assert "copy" in w.ADD_PDFS_TIP and "right-click" in w.DOCUMENTS_HOW and w.DOCUMENT_COLUMN.strip() == "Document"
    assert set(w.VIEW) == {"regulation", "eia"} and w.READ_AGAIN.endswith("…") and w.RESCAN in w.FOLDERS_GONE
    assert "TickAll(" in code and "customContextMenuRequested" in code and "self.b_rescan.hide()" in code
    # a button that cannot be used is off and says what to do: nothing read yet, no document highlighted
    assert set(w.NOT_READ) == {"regulation", "eia"} and "_why_not" in code
    assert "Run analysis" in w.NOT_READ["regulation"][1] and "Run analysis" in w.NOT_READ["eia"][1]
    assert "Prepare laws only" not in code     # the laws alone: “Analyse the ESIA reports” unticked in “What to run”
    assert w.NO_DOCUMENT_TIP.startswith("Click a document")


def test_the_connection_test_asks_both_models_and_says_ok_in_plain_words(monkeypatch):
    from greta import llm, wording as w
    asked = []
    monkeypatch.setattr(llm, "_complete", lambda settings, role, *a, **k: asked.append(role) or '{"ok": true}')
    same = {"llm": {"models": {"extract": "a", "reason": "a"}}}
    two = {"llm": {"models": {"extract": "a", "reason": "b"}}}
    assert len(llm.test_connection(same)) == 1 and asked == ["extract"]         # the same model is asked once
    assert len(llm.test_connection(two)) == 2 and asked == ["extract", "extract", "reason"]
    assert w.connection_ok([6.44]) == "OK. The model answered in 6.4 s."
    both = w.connection_ok([6.44, 2.0])
    assert both.startswith("OK. Both models answered") and "6.4 s" in both and "2.0 s" in both
    assert "{" not in both and "true" not in both                                 # no answer of the model's is shown

    def fails(settings, role, *a, **k):
        raise llm.LLMError("no answer")
    monkeypatch.setattr(llm, "_complete", fails)
    try:
        llm.test_connection(two)
    except llm.LLMError as e:
        assert str(e) == "a: no answer"                                            # which model it was
    else:
        raise AssertionError("a model that does not answer must be reported")

    for answer, cut, says in (("", False, "answered with nothing"), ("", True, "was cut off"),
                              ("Hello there", False, "in the form GRETA asked for")):
        monkeypatch.setattr(llm, "_complete", lambda *a, info, _a=answer, _c=cut, **k: info.update(cut=_c) or _a)
        try:
            llm.test_connection(same)
        except llm.LLMError as e:
            assert str(e).startswith("a: The model") and says in str(e)
        else:
            raise AssertionError("an answer that cannot be used is no OK")


def test_a_model_that_takes_no_temperature_is_asked_without_it_and_given_room(monkeypatch):
    import httpx
    from greta import llm
    refusal = ('{"type":"error","error":{"type":"invalid_request_error",'
               '"message":"`temperature` is deprecated for this model."},"request_id":"req_x"}')
    sent, stop = [], ["end_turn"]

    def answer(request):
        body = json.loads(request.content)
        sent.append(body)
        if body["model"] == "newer" and "temperature" in body:
            return httpx.Response(400, text=refusal)
        if body["model"] == "other":
            return httpx.Response(400, text='{"type":"error","error":{"message":"max_tokens: too large"}}')
        return httpx.Response(200, json={"stop_reason": stop[0], "content": [
            {"type": "thinking", "thinking": "hm"}, {"type": "text", "text": '{"ok": true}'}]})
    real = httpx.Client
    monkeypatch.setattr(llm.httpx, "Client", lambda **k: real(transport=httpx.MockTransport(answer), **k))
    monkeypatch.setattr(llm, "_NO_TEMPERATURE", set())
    monkeypatch.setattr(llm, "_record", lambda *a, **k: None)
    s = lambda model: {"llm": {"provider": "anthropic", "base_url": "http://x", "api_key": "k", "timeout_s": 5,
                               "models": {"extract": model, "reason": model, "ocr": ""}}}
    ask = lambda model: llm.ask_json("reason", "sys", "user", settings=s(model), max_tokens=900)
    seen = lambda: [(b.get("temperature"), b["max_tokens"]) for b in sent]

    assert ask("newer") == {"ok": True}                                          # the thinking is not part of the answer
    assert seen() == [(0, 900), (None, 900 + llm.THINKING_ROOM)]
    sent.clear()
    assert ask("newer") == {"ok": True} and seen() == [(None, 900 + llm.THINKING_ROOM)]     # refused once is enough
    sent.clear()
    assert ask("older") == {"ok": True} and seen() == [(0, 900)]                 # as before, where it is taken
    sent.clear()
    try:
        ask("other")
    except llm.LLMError as e:
        assert "too large" in str(e)
    else:
        raise AssertionError("another fault is reported as it was")
    assert len(sent) == 1
    stop[0], info = "refusal", {}
    llm.read_picture(b"PNG", settings=s("older"), info=info)
    assert info["cut"]                                                           # a model that declines has not read the page


def test_a_model_the_server_cannot_run_is_said_in_plain_words_and_not_asked_again(monkeypatch):
    import httpx
    from greta import llm
    crash = ('{"error":"llama-server process has terminated: exit status 1: error: parser: Parser Error: Expected }} '
             '(Got eq)\\nerror: std::exception"}')
    e = llm.explain(500, crash, "some-model:Q8_0")
    assert e.kind == "incompatible" and str(e).startswith("The model server could not start “some-model:Q8_0”")
    assert "chat template" in str(e) and "Settings tab" in str(e) and str(e).endswith(e.raw) and "Parser Error" in e.raw
    assert llm.explain(500, '{"error":"model requires more system memory (12 GiB) than is available"}', "m").kind == "memory"
    assert llm.explain(404, '{"error":"model \\"x\\" not found, try pulling it first"}', "x").kind == "unknown"
    assert llm.explain(401, "unauthorised", "m").kind == "refused"
    busy = llm.explain(503, "server busy", "m")
    assert busy.kind == "" and str(busy) == "HTTP 503: server busy"              # asked again, as before

    asked = []

    def answer(request):
        asked.append(1)
        return httpx.Response(500, text=crash)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        try:
            llm._post(client, "http://server/api/chat", {}, {"model": "some-model:Q8_0"})
        except llm.LLMError as err:
            assert err.kind == "incompatible"
        else:
            raise AssertionError("a model that cannot start must be reported")
    assert len(asked) == 1                                                       # not three more tries and 23 s of waiting

    def fails(settings, role, *a, **k):
        raise llm.explain(500, crash, "a")
    monkeypatch.setattr(llm, "_complete", fails)
    try:
        llm.test_connection({"llm": {"models": {"extract": "a", "reason": "a"}}})
    except llm.LLMError as err:
        assert str(err).startswith("The model server could not start “a”")      # the model is not named twice


def test_removing_all_documents_says_what_goes_and_what_stays():
    from pathlib import Path
    from greta import gui, wording as w
    q = w.remove_all_question(6, 3, True, "Recycle Bin")
    assert q.startswith("Remove all documents: 6 laws and 3 ESIA reports?") and "Recycle Bin" in q
    assert "every finding, is discarded" in q and "Reports already written stay" in q and "Settings" in q
    unread = w.remove_all_question(1, 0, False, "Trash")
    assert unread.startswith("Remove all documents: 1 law?") and "finding" not in unread
    assert w.removed_all_note(9, 0, "Trash") == "All documents were removed (9 documents). The files are in the Trash."
    assert w.removed_all_note(9, 2, "Trash").startswith("7 of 9 documents were removed. 2 could not be moved")
    stuck = w.removed_all_note(9, 0, "Trash", 1)
    assert stuck.startswith("8 of 9 documents were removed. 1 could not be taken off") and w.RESCAN in stuck
    assert w.log_removed_all(6, 3) == "All documents removed: 6 laws and 3 ESIA reports"
    code = Path(gui.__file__).read_text(encoding="utf-8")
    assert "def remove_all(self)" in code and "self.b_clear.setVisible(listed)" in code


def test_rows_of_the_findings_are_copied_as_a_table_and_as_plain_text():
    from greta import gui, wording as w
    plain, table = gui.rows_for_clipboard(
        ["Status", "Requirement"],
        [["missing", "A developer must\nobtain a licence <before> work\tbegins."], ["covered", "Noise & dust are monitored."]])
    lines = plain.split("\n")
    assert lines[0] == "Status\tRequirement" and len(lines) == 3              # the headings, then one line to a row
    assert lines[1] == "missing\tA developer must obtain a licence <before> work begins."      # no break or tab inside a cell
    assert table.startswith("<table") and "<th>Status</th><th>Requirement</th>" in table
    assert "must<br>obtain a licence &lt;before&gt;" in table and "Noise &amp; dust" in table and table.count("<tr>") == 3
    assert w.rows_copied(1) == "1 row copied, with the headings." and w.rows_copied(3).startswith("3 rows copied")
    assert "Ctrl+C" in w.copy_hint("Ctrl+C") and "table" in w.copy_hint("Ctrl+C") and w.copy_hint("x").endswith(".")


def test_the_logo_in_the_window_is_the_icon_of_the_app():
    """One drawing: the builds make the app's icon from it, and the window its logo."""
    import importlib.util
    import inspect
    import os
    from pathlib import Path
    from greta import gui, icon_art
    spec = importlib.util.spec_from_file_location("tools_icon_art", Path(__file__).parent.parent / "tools" / "icon_art.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)                      # what `import icon_art` gives the two builds
    assert tool.at is icon_art.at and tool.draw is icon_art.draw
    assert tool.MAC_TILE == icon_art.MAC_TILE and tool.WINDOWS_TILE == icon_art.WINDOWS_TILE
    code = inspect.getsource(gui)
    assert "logo(56)" in code and "logo(26)" in code   # the About window and the header
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(["test"])
    small, large = icon_art.shown(26, 2.0), icon_art.shown(56)
    assert (small.width(), small.devicePixelRatio()) == (52, 2.0) and (large.width(), large.height()) == (56, 56)
    assert small.pixelColor(26, 26).alpha() == 255 and small.pixelColor(0, 0).alpha() == 0     # a tile with round corners
    del app


def test_the_log_has_one_line_with_the_time_for_what_the_user_and_greta_do(tmp_path, monkeypatch):
    import time
    from greta import activity, config, wording as w
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")              # the folder is made when the first line is written
    at = time.mktime((2026, 11, 20, 15, 11, 0, 0, 0, -1))
    assert activity.line("Application opened", at=at) == "2026.11.20 15:11  -  Application opened"
    assert activity.line("Analysis", activity.COMPLETED, at) == "2026.11.20 15:11  -  COMPLETED: Analysis"
    assert activity.line("  70 requirements\n", at=at).endswith("  -    70 requirements")       # it belongs to the line before
    assert activity.line("two\nlines  here", at=at).endswith("  -  two lines here")
    heard = []
    monkeypatch.setattr(activity, "_listeners", [heard.append, lambda line: 1 / 0])      # a listener that fails costs nothing
    first = activity.note(w.LOG_OPENED)
    second = activity.note(w.log_started(False, 5, 2), activity.STARTED)
    assert heard == [first, second] and second.endswith("  -  STARTED: Analysis of 2 ESIA reports against 5 laws")
    assert activity.path().read_text(encoding="utf-8") == first + "\n" + second + "\n" and activity.tail(1) == [second]
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "a file" / "below")
    (tmp_path / "a file").write_text("x")
    assert activity.note("nowhere to write").endswith("nowhere to write") and activity.tail() == []     # never stops the work
    assert w.log_started(True, 1, 0, reread=True) == "Preparing 1 law, read again from the start"
    assert w.log_started(False, 5, 2, again=True).endswith("against 5 laws, every step done again")
    assert w.log_added(1, True) == "1 PDF file added to the laws" and w.log_added(3, False) == "3 PDF files added to the ESIA reports"
    assert w.log_folders(0, 0, 0, 0) == "Folders scanned: no change" and w.log_folders(2, 1, 0, 0) == "Folders scanned: 2 added, 1 replaced"
    assert w.log_folders(1, 0, 0, 0, by_itself=True) == "Files changed in the folders: 1 added"
    assert set(activity.KINDS) == {"STARTED", "COMPLETED", "CANCELLED", "ERROR", "WARNING"}


def _hidden(page):
    from greta import pdf_text
    return " | ".join(pdf_text._unseen_on(page))


def test_text_that_cannot_be_seen_on_a_page_is_found():
    import pymupdf
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.draw_rect(pymupdf.Rect(60, 395, 400, 420), color=None, fill=(0.1, 0.25, 0.2))      # a dark band under a heading
    page.insert_text((72, 90), "Ordinary text that every reader of the page can see.", fontsize=11)
    page.insert_text((72, 130), "White words on the white paper of the page.", fontsize=11, color=(1, 1, 1))
    page.insert_text((72, 160), "Words that are switched off on blank paper.", fontsize=11, render_mode=3)
    page.insert_text((72, 190), "Words that are wholly transparent to the eye.", fontsize=11, fill_opacity=0)
    page.insert_text((72, 220), "Words in type far too small for anybody to read at all.", fontsize=0.5)
    page.insert_text((72, 250), "Words that a box of paper white was laid over.", fontsize=11)
    page.draw_rect(pymupdf.Rect(60, 236, 400, 256), color=None, fill=(1, 1, 1))
    page.insert_text((72, 300), "Pale grey words that can still be made out.", fontsize=11, color=(0.75, 0.75, 0.75))
    page.insert_text((72, 412), "A white heading on a dark band is seen.", fontsize=11, color=(1, 1, 1))
    page.insert_text((72, 460), "The proponent will build the road.", fontsize=11)
    page.insert_text((72, 460), "Compensation is paid in full first.", fontsize=11, render_mode=3)     # other words, on top
    page.insert_text((72, 490), "A line that is drawn twice over.", fontsize=11)
    page.insert_text((72, 490), "A line that is drawn twice over.", fontsize=11, render_mode=3)         # the same words
    scaled = pymupdf.Point(72, 540)
    page.insert_text(scaled, "Small type made large by the page.", fontsize=1, morph=(scaled, pymupdf.Matrix(11, 11)))
    said = _hidden(page)
    for words in ("White words", "switched off", "wholly transparent", "far too small", "box of paper white", "Compensation is paid"):
        assert words in said
    for words in ("Ordinary text", "Pale grey", "dark band", "will build the road", "drawn twice", "made large"):
        assert words not in said


def test_the_text_layer_under_a_scanned_page_is_not_called_hidden():
    import pymupdf
    paper = pymupdf.open().new_page()
    paper.insert_text((72, 100), "This agreement was signed by the village head.", fontsize=12)
    picture = paper.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY)
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_image(page.rect, pixmap=picture)
    page.insert_text((72, 100), "This agreement was signed by the village head.", fontsize=12, render_mode=3)
    assert _hidden(page) == ""
    page.insert_text((72, 600), "The village has waived every claim there is.", fontsize=12, render_mode=3)   # nothing under it
    assert "waived every claim" in _hidden(page) and "agreement" not in _hidden(page)


def test_a_turned_or_trimmed_page_is_looked_at_where_its_text_is():
    import pymupdf
    for change in (lambda p: p.set_rotation(90), lambda p: p.set_rotation(270),
                   lambda p: p.set_cropbox(pymupdf.Rect(50, 60, 500, 700))):
        pdf = pymupdf.open()
        page = pdf.new_page()
        page.insert_text((100, 200), "Ordinary text on a page that was changed.", fontsize=12)
        page.insert_text((100, 400), "White words on the changed page, unseen.", fontsize=12, color=(1, 1, 1))
        change(page)
        said = _hidden(pymupdf.open("pdf", pdf.tobytes())[0])
        assert "White words" in said and "Ordinary" not in said


def test_unseen_text_is_looked_for_once_per_file_and_a_quote_of_it_is_known(tmp_path, monkeypatch):
    import pymupdf
    from greta import pdf_text
    monkeypatch.setattr(pdf_text, "ROOT", tmp_path)
    monkeypatch.setattr(pdf_text, "CACHE_DIR", tmp_path / "cache")
    pdf = pymupdf.open()
    pdf.new_page().insert_text((72, 90), "A page with nothing to remark on at all.", fontsize=11)
    page = pdf.new_page()
    page.insert_text((72, 90), "Dust is suppressed with water.", fontsize=11)
    page.insert_text((72, 130), "The developer commits to monthly monitoring", fontsize=11, color=(1, 1, 1))
    page.insert_text((72, 145), "of groundwater quality at every borehole.", fontsize=11, color=(1, 1, 1))
    pdf.new_page().insert_text((72, 90), "a . b", fontsize=11, color=(1, 1, 1))        # a stray mark is not worth a word
    pdf.save(tmp_path / "e.pdf")
    assert pdf_text.unseen("e.pdf", "s1", cancelled=lambda: True) == {}
    assert not list((tmp_path / "cache").rglob("*.json"))                              # nothing kept of unfinished work
    hidden = pdf_text.unseen("e.pdf", "s1")
    assert list(hidden) == [2] and hidden[2].startswith("The developer commits") and "Dust" not in hidden[2]
    monkeypatch.setattr(pdf_text.fitz, "open", lambda *a: 1 / 0)
    assert pdf_text.unseen("e.pdf", "s1") == hidden                                    # kept: the file is not opened again
    assert pdf_text.unseen("missing.pdf", "s2") == {}
    on = pdf_text.quotes_unseen
    assert on("The developer commits to monthly monitoring of groundwater quality at every borehole.", 2, hidden)
    assert on("The developer commits … at every borehole.", 2, hidden)
    assert on("Dust is suppressed with water. The developer commits to monthly monitoring", 2, hidden)   # in part
    assert on("The developer commits to monthly monitoring", 1, hidden)                # a quote that runs on to page 2
    assert not on("Dust is suppressed with water.", 2, hidden)
    assert not on("The developer commits to monthly monitoring", 5, hidden)
    assert not on("The developer commits to monthly monitoring", None, hidden) and not on("anything at all", 2, {})


def test_the_windows_build_takes_nothing_from_elsewhere_and_no_old_text_recognition(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import build_windows as b
    here, away = tmp_path / "venv", tmp_path / "Git" / "mingw64" / "bin"
    listed = ([("a.pyd", str(here / "a.pyd"), "EXTENSION"), ("guide.html", str(away / "guide.html"), "DATA"),
               ("libssl-3-x64.dll", str(away / "libssl-3-x64.dll"), "BINARY")],)
    found = b.foreign(listed, [here])
    assert len(found) == 1 and found[0].startswith("libssl-3-x64.dll") and "mingw64" in found[0]
    assert not b.foreign(listed, [here, away])
    assert b.foreign([("x.dll", str(tmp_path / "venv-old" / "x.dll"), "BINARY")], [here])    # a name that only begins alike
    assert "mingw64" not in b.search_path().lower() and "system32" in b.search_path().lower()
    assert b.version_of("Tesseract v5.4.0.20240606") < b.TESSERACT_AT_LEAST <= b.version_of("Tesseract v5.5.3.20260724")
    assert b.version_of("no number here") == ()
    fixed = "PySide6==6.12.1\nshiboken6==6.12.1   # with it\n"
    assert b.off_the_list(fixed, {"PySide6": "6.12.1", "shiboken6": "6.12.1", "pip": "26.1"}) == []
    assert b.off_the_list(fixed, {"pyside6": "6.12.0", "extra": "1.0"}) == [
        "extra 1.0 (listed: not at all)", "pyside6 6.12.0 (listed: 6.12.1)"]
    for part, (_, _, files) in b.OCR_PARTS.items():                       # a licence text for every part carried
        assert part == "tesseract" or any((b.OCR_LICENCES / part).iterdir()), part


def test_every_package_greta_asks_for_has_a_fixed_version():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    key = lambda name: name.lower().replace("_", "-")
    lines = lambda name: [x.split("#")[0].strip() for x in (root / name).read_text(encoding="utf-8").splitlines()]
    pins = {key(x.split("==")[0]): x.split("==")[1] for x in lines("constraints.txt") if "==" in x}
    assert "-c constraints.txt" in lines("requirements.txt")
    for name in ("requirements.txt", "requirements_build.txt", "requirements_build_win.txt"):
        for line in lines(name):
            if line and not line.startswith("-"):
                wanted, _, version = line.partition("==")
                assert key(wanted) in pins, f"{wanted} ({name}) has no version in constraints.txt"
                assert not version or version == pins[key(wanted)], f"{wanted}: {name} and constraints.txt differ"
    assert all(re.fullmatch(r"[\d.]+", v) for v in pins.values())


def test_a_page_of_writing_that_gave_hardly_a_word_is_not_taken_for_a_picture():
    from greta import pdf_text as pt
    program = lambda ink, words=3, conf=40: {"text": "x", "conf": conf, "words": words, **({} if ink is None else {"ink": ink})}
    assert pt._judge(program(0.03)) == pt.UNSURE and pt._judge(program(0.03, conf=96)) == pt.UNSURE   # a handwritten list, its heading read
    assert pt._judge(program(0.25)) == pt.PICTURE and pt._judge(program(0.001)) == pt.PICTURE         # a map; a blank page
    assert pt._judge(program(None)) == pt.PICTURE                                                     # not measured: as before
    model = {"text": "A short heading", "first": "A short heading", "again": "A short heading", "conf": 100.0, "words": 2, "ink": 0.03}
    assert pt._judge(model) == pt.PICTURE                                        # read twice alike: it has read the page
    assert pt._judge(dict(model, conf=40.0)) == pt.UNSURE
    assert pt._judge(dict(model, lost=True, ink=0.5)) == pt.UNSURE
    assert pt._judge(dict(model, again="word " * 60, ink=0.5)) == pt.UNSURE


def test_ink_is_measured_and_added_to_readings_made_before(tmp_path, monkeypatch):
    import fitz
    from greta import pdf_text as pt
    with fitz.open() as doc:
        doc.new_page()
        page = doc.new_page()
        for i in range(25):
            page.insert_text((60, 80 + 24 * i), "name ........ telephone ........ signature", fontsize=11)
        doc.new_page().draw_rect(fitz.Rect(40, 40, 560, 600), fill=(0.4, 0.4, 0.4))
        blank, writing, photo = (pt.ink_share(p) for p in doc)
        doc.save(tmp_path / "a.pdf")
    assert blank < pt.INK_MIN <= writing <= pt.INK_MAX < photo
    monkeypatch.setattr(pt, "ROOT", tmp_path)
    store = {"2": {"text": "", "conf": 10, "words": 1}, "3": {"text": "", "conf": 90, "words": 80}}
    assert pt._measure("a.pdf", store) and store["2"]["ink"] == writing and "ink" not in store["3"]
    assert not pt._measure("a.pdf", store)                                   # once


def test_a_model_that_repeats_its_instruction_has_not_read_the_page():
    """LightOnOCR did so on 3 of 40 scanned pages of a real report, both times: the two answers
    agreed, and the instruction became the text of the page."""
    from greta import pdf_text as pt
    said = llm.READ_USER + " " + llm.READ_SYSTEM.split(". ", 1)[1]
    entry = {"text": said.replace("this", "[?]", 1), "first": said, "again": llm.READ_SYSTEM, "conf": 96.7, "words": 59}
    assert pt._judge(entry) == pt.UNSURE and pt._judge(dict(entry, ink=0.2)) == pt.UNSURE
    assert pt._judge(dict(entry, ink=0.001)) == pt.PICTURE                       # a blank page
    assert pt._judge(dict(entry, first="A page of its own. " + said)) == pt.UNSURE
    page = "Where a word cannot be read on the certificate, the officer writes it again and signs the page. " * 4
    assert pt._judge({"text": page, "first": page, "again": page, "conf": 100.0, "words": 70}) == pt.OCR
    assert pt._judge({"text": said, "conf": 96, "words": 59}) == pt.OCR          # the program is given no instruction


def test_a_poor_reading_is_flagged():
    from greta import wording as w
    r = {"pages": 20, "typed": 8, "scan": 0, "ocr": list(range(1, 9)), "unsure": [9, 10, 11], "not_read": [], "no_text": 1, "by": ""}
    assert w.poor(r) == (3, 11) and "3 of 11 scanned pages" in w.poor_reading("E", r)
    assert "a model that reads pictures" in w.poor_reading("E", r) and w.unread_caveat(r).startswith("Poor reading:")
    assert "another model, or Tesseract," in w.poor_reading("E", dict(r, by="eyes"))
    assert w.poor(dict(r, unsure=[9, 10])) is None                          # too few pages
    assert w.poor(dict(r, ocr=list(range(100, 120)))) is None               # too small a share
    assert w.poor_reading("E", dict(r, unsure=[])) == ""
    assert w.doc_notes(poor_read=(3, 11))[0].startswith("Poor reading: 3 of 11")


def test_only_ollama_tells_which_models_read_pictures(monkeypatch):
    monkeypatch.setattr(llm, "sees_pictures", lambda s, m: {"eyes": True, "words": False}.get(m))
    assert llm.vision_models({"provider": "ollama"}, ["eyes", "words"]) == ["eyes"]
    assert llm.vision_models({"provider": "ollama"}, ["old"]) is None
    assert llm.vision_models({"provider": "openai"}, ["eyes"]) is None


def test_what_is_undetermined_is_said_in_grammar_and_not_at_all_when_there_is_none():
    from greta import wording as w
    none = {"covered": 0, "partial": 0, "missing": 0}
    assert w.undetermined_further(0, none) == "No requirement was left undetermined."
    assert "whether it applies" in w.undetermined_further(1, none) and "whether they apply" in w.undetermined_further(2, none)


def test_the_parts_of_a_report_are_all_there_whatever_the_settings_file_says():
    s = copy.deepcopy(config.DEFAULTS)
    s["report"].update(parts=["findings", "nonsense", "findings", 7, ["x"], "result"],
                       left_out=["aside", "method", "front"], compare_undetermined="yes")
    r = config._sanitise(s)["report"]
    assert r["parts"] == ["about", "overview", "findings", "result", "general", "aside", "undetermined"]
    assert r["left_out"] == ["aside"] and r["compare_undetermined"] is True
    assert config.report_parts({"report": {}}) == list(config.REPORT_PARTS)          # settings from before
    assert config.report_parts({"report": {"parts": ["result"], "left_out": ["overview", "general"]}}) \
        == ["about", "result", "findings", "aside", "undetermined"]


def test_a_section_is_numbered_as_the_report_has_it():
    from greta import wording as w
    assert w.STANDARD_NUMBERS == {"overview": 1, "result": 2, "findings": 3, "general": 4, "aside": 5,
                                  "undetermined": 6, "method": 7}
    assert w.RIGHT_OF_LINE.endswith("(sections 4 to 6); those undetermined are compared apart, in section 6.")
    mine = w.section_numbers(["result", "general", "about", "findings", "aside", "undetermined"])
    assert mine == {"result": 1, "general": 2, "findings": 3, "aside": 4, "undetermined": 5, "method": 6}
    assert "(sections 2, 4 and 5)" in w.right_of_line(mine, True)
    short = w.section_numbers(["findings"])
    assert w.see_section(short, "aside") == "" and w.section(short, "findings", 4) == "section 1.4"
    assert "(sections" not in w.right_of_line(short, True) and "not listed in this report" in w.right_of_line(short, True)
    assert "(section" not in w.idle_law("Law X", {"na": 2, "general": 1}, short)
    assert w.compared_against(3, 0, numbers=short) == "3 laws and regulations (listed in section 2)"
    assert "figures for the laws" in w.guide_intro(short) and "figures of section 2" in w.GUIDE_INTRO


def test_a_choice_about_the_report_is_stored_by_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config, "ensure_dirs", lambda: None)
    monkeypatch.setenv("GRETA_API_KEY", "a-key-from-the-environment")
    config.SETTINGS_PATH.write_text('{"llm": {"parallel_calls": 4}, "report": {"count_contents": true}}', encoding="utf-8")
    config.save_report(left_out=["aside"], compare_undetermined=False)
    written = json.loads(config.SETTINGS_PATH.read_text(encoding="utf-8"))
    assert written == {"llm": {"parallel_calls": 4},
                       "report": {"count_contents": True, "left_out": ["aside"], "compare_undetermined": False}}


def test_a_file_that_is_being_read_is_replaced_a_moment_later(tmp_path, monkeypatch):
    import os
    real, refused = os.replace, []

    def busy(src, dst):
        if len(refused) < 2:
            refused.append(dst)
            raise PermissionError(5, "Access is denied")
        real(src, dst)
    monkeypatch.setattr(os, "replace", busy)
    config.write_text_atomic(tmp_path / "settings.json", "{}")
    assert len(refused) == 2 and (tmp_path / "settings.json").read_text() == "{}" and len(list(tmp_path.iterdir())) == 1
