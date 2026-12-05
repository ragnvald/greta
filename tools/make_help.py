"""Build the screenshots for the Help tab from FICTITIOUS data.

    .venv/bin/python tools/make_help.py

Creates a throw-away working folder (GRETA_HOME) with invented laws, an invented
ESIA and invented findings, opens the real GUI off-screen, and saves screenshots
and sample report pages to greta/help/img/. Nothing in the user's own data is
touched or shown. Re-run after changing the GUI or the report layout.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HOME = Path(tempfile.mkdtemp(prefix="greta-help-"))
os.environ["GRETA_HOME"] = str(HOME)
if sys.platform == "win32":
    # Qt's platform without a screen knows none of the fonts of a Windows computer, so the
    # pictures would be drawn in whatever font it finds. The real platform is used instead: the
    # windows are laid out and drawn but never put on the screen (`unseen`), and one point is
    # one pixel whatever the screen of the computer is set to, so the pictures have the size
    # they are given below.
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")
else:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from greta import config, db, gui, pdf_text, pipeline, report, theme, wording  # noqa: E402

IMG = config.HELP_DIR / "img"
# The working folder the pictures show: an invented one, as a reviewer's computer would have it.
DEMO_FOLDER = r"C:\Users\reviewer\Documents\GRETA" if sys.platform == "win32" else "/Users/reviewer/Documents/GRETA"

LAWS = [("Environmental Protection Act 2020 (demo)", 64, 118),
        ("Water and Rivers Act 2018 (demo)", 41, 73),
        ("Wildlife Conservation Act 2015 (demo)", 37, 52),
        ("Mining and Quarrying Act 2019 (demo)", 96, 0),
        ("Waste Management Regulations 2021 (demo)", 22, 39)]
ESIAS = [("Riverbend Solar Farm ESIA (demo)", 148, 212), ("Northgate Quarry Extension ESIA (demo)", 176, 0)]

# law index, section, page, requirement, topic, scope
REQS = [
    (0, "Section 24(1)", 18, "A developer must obtain an environmental licence before starting construction.", "permits_licensing", "esia"),
    (0, "Section 31(2)", 23, "The developer must submit an annual environmental audit report to the Agency.", "monitoring_reporting", "esia"),
    (0, "Section 38(1)", 27, "Affected communities must be consulted before the project design is finalised.", "consultation", "esia"),
    (0, "Section 45(3)", 33, "A decommissioning and site restoration plan must be approved before operations end.", "decommissioning", "esia"),
    (0, "Section 52(1)", 38, "Noise at the site boundary must not exceed the limits set in the Second Schedule.", "noise", "esia"),
    (1, "Section 12(1)", 9, "No person may abstract water from a river without an abstraction permit.", "water", "esia"),
    (1, "Section 19(4)", 14, "Effluent must be treated to the prescribed standard before discharge to any watercourse.", "water", "esia"),
    (1, "Section 27(2)", 20, "A buffer of at least 30 metres must be kept between works and the bank of a river.", "water", "esia"),
    (2, "Section 8(1)", 6, "Works in the habitat of a listed species require a permit from the Wildlife Authority.", "biodiversity", "esia"),
    (2, "Section 15(2)", 11, "Vegetation clearance must avoid the breeding season of protected birds.", "biodiversity", "esia"),
    (4, "Regulation 6", 4, "Hazardous waste must be stored in labelled, bunded containers and handed to a licensed carrier.", "waste", "esia"),
    (4, "Regulation 11(2)", 8, "The operator must keep a waste register and report quantities to the Agency every quarter.", "waste", "esia"),
    (0, "Section 61(1)", 44, "The developer must allow inspectors to enter the site and inspect records at any reasonable time.", "other", "general"),
    (1, "Section 40(2)", 31, "A permit holder must produce the permit when an authorised officer asks for it.", "other", "general"),
    (1, "Section 33(1)", 25, "The owner of a dam higher than 5 metres must commission a dam safety inspection every two years.", "water", "esia"),
    (2, "Section 22(1)", 16, "No person may hunt a game animal without a hunting licence.", "biodiversity", "esia"),
    (0, "Section 47(1)", 35, "Land acquired for a project must be compensated at replacement cost before possession is taken.", "land_and_resettlement", "esia"),
]
# page, commitment, topic
COMMITS = [
    (31, "The proponent will apply for the environmental licence before any site works begin.", "permits_licensing"),
    (88, "An independent environmental audit will be carried out every year and shared with the Agency.", "monitoring_reporting"),
    (57, "Three community meetings were held in Riverbend and Oldmill villages during scoping.", "consultation"),
    (102, "Construction noise will be limited to daytime hours (07:00-18:00).", "noise"),
    (95, "Panel-washing water will be taken from the Tamber River using a mobile pump.", "water"),
    (97, "Wash water will be collected in a lined settling pond before release.", "water"),
    (99, "No construction will take place within 30 metres of the Tamber River bank.", "water"),
    (110, "Vegetation clearance will take place outside the bird breeding season (September-December).", "biodiversity"),
    (121, "Used oils and damaged panels will be stored in a bunded area and collected by a licensed contractor.", "waste"),
    (133, "At the end of the project life the panels will be removed and the land returned to grazing.", "decommissioning"),
]
# requirement index -> (status, severity, evidence commitment indexes, assessment)
GAPS = {
    0: ("covered", "low", [0], "The report commits to obtaining the environmental licence before construction."),
    1: ("covered", "low", [1], "An annual independent audit shared with the Agency answers the requirement."),
    2: ("partial", "medium", [2], "Meetings were held during scoping, but there is no commitment to consult on the final design."),
    3: ("partial", "medium", [9], "Removal of panels is promised, but no plan submitted for approval before operations end."),
    4: ("partial", "medium", [3], "Working hours are limited, but no commitment to the boundary noise limits or to measure them."),
    5: ("missing", "high", [], "The report plans to pump water from the Tamber River (p.95) but does not commit to an abstraction permit."),
    6: ("partial", "high", [5], "A settling pond is planned, but no commitment to meet the prescribed discharge standard or to test the water."),
    7: ("covered", "low", [6], "The 30-metre buffer from the river bank is committed to explicitly."),
    8: ("missing", "high", [], "The site borders habitat of the listed Tamber crane; no commitment to obtain a wildlife permit was found."),
    9: ("covered", "low", [7], "Clearance outside the breeding season is committed to."),
    10: ("partial", "medium", [8], "Bunded storage and a licensed contractor are promised; labelling of containers is not mentioned."),
    11: ("missing", "medium", [], "No commitment to keep a waste register or to report waste quantities was found."),
    16: ("missing", "high", [], "The report mentions leasing 12 ha from three households but makes no commitment on compensation."),
}
NOT_APPLICABLE = {14: "The project does not include a dam.", 15: "The project does not involve hunting."}
FACTS = {
    "project_name": "Riverbend Solar Farm", "document_title": "Environmental and Social Impact Assessment for the Riverbend 40 MW Solar Farm",
    "proponent": "Sunfield Energy Ltd (fictitious)", "consultant": "Greenline Environmental Consultants (fictitious)",
    "sector": "Energy / solar power", "purpose": "To build and operate a 40 MW solar photovoltaic plant feeding the national grid",
    "location": "Riverbend, 6 km north of Oldmill town", "district_or_region": "Tamber District", "country": "Republic of Exampleland",
    "area_size": "85 hectares", "scale_or_capacity": "40 MW, about 74,000 panels", "report_date": "March 2026",
    "approving_authority": "National Environment Agency",
    # project characteristics: what decides which requirements apply
    "profile.water_supply": "Water for washing the panels is pumped from the Tamber River; drinking water is brought in by tanker.",
    "profile.wastewater": "Wash water goes to a lined settling pond. Toilets drain to a septic tank.",
    "profile.water_bodies": "The Tamber River runs along the eastern boundary; a wetland lies to the west.",
    "profile.land": "85 hectares of grazing land; 12 hectares are leased from three households. Nobody is relocated.",
    "profile.protected_areas": "No protected area. The wetland is habitat of the protected Tamber crane.",
    "profile.hazardous": "Transformer oil and a small diesel store for the standby generator.",
    "profile.approvals": "The grid connection agreement is signed. No environmental licence yet.",
    "profile.consultation": "Three meetings in Riverbend and Oldmill villages; the district council was consulted.",
}
SUMMARY = ("Sunfield Energy Ltd proposes a 40 MW solar photovoltaic plant on 85 hectares of grazing land at Riverbend in "
           "Tamber District, next to the Tamber River. Construction is expected to take 14 months and employ about 220 "
           "workers. The main environmental sensitivities are the river, which will supply water for panel washing, and "
           "wetland habitat used by the protected Tamber crane along the western boundary. About 12 hectares will be "
           "leased from three households. The plant will operate for 25 years and then be dismantled.")


def _demo_states(relpath, sha, _real=pdf_text.page_states):
    """The first demo ESIA gets a few scanned annex pages, so that the guide can show how
    such pages are reported (the demo PDFs themselves are four typed pages each)."""
    if Path(relpath).stem != ESIAS[0][0]:
        return _real(relpath, sha)
    n = ESIAS[0][1]
    states = ["text"] * n
    for page in range(n - 11, n - 5):            # terms of reference and an approval letter, typed and scanned
        states[page - 1] = "ocr"
    for page in (n - 3, n - 2):                  # handwritten attendance lists
        states[page - 1] = "unsure"
    for page in (12, 13, n):                     # maps and a site plan
        states[page - 1] = "picture"
    return states


pdf_text.page_states = _demo_states
UNSURE_PAGES = [ESIAS[0][1] - 3, ESIAS[0][1] - 2]
# the scanned pages as the table counts them (`_demo_states`): in the one ESIA that has any
SCANS = {"scanned": 8, "read": 6, "left": 2, "pictures": 3}

PAD = [("The Agency shall keep a public register of all licences issued under this Act.", "authority"),
       ("An application for a permit must be made in the prescribed form and accompanied by the prescribed fee.", "developer"),
       ("The Minister may make regulations prescribing standards for discharges.", "authority"),
       ("The Agency shall decide an application within ninety days of receiving it.", "authority"),
       ("A permit holder must pay the annual fee before the last day of January.", "developer")]


def make_pdf(path: Path, title: str, pages: int = 4):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=A4)
    for n in range(1, pages + 1):
        c.setFont("Helvetica-Bold", 14)
        c.drawString(60, 780, title)
        c.setFont("Helvetica", 10)
        for i in range(30):
            c.drawString(60, 750 - i * 20, f"This is a fictitious document made only to illustrate the GRETA user guide. Page {n}, line {i + 1}.")
        c.showPage()
    c.save()


def build_demo():
    config.ensure_dirs()
    for t, _p, _n in LAWS:
        make_pdf(config.REGS_DIR / f"{t}.pdf", t)
    for t, _p, _n in ESIAS:
        make_pdf(config.EIA_DIR / f"{t}.pdf", t)
    config.SETTINGS_PATH.write_text(json.dumps({
        "llm": {"provider": "ollama", "base_url": "http://localhost:11434", "api_key": "",
                "models": {"extract": "local-model:12b", "reason": "local-model:30b"}},
        "org": {"name": "National Environment Agency (fictitious)", "department": "Impact Assessment Unit",
                "country": "Republic of Exampleland", "prepared_by": "A. Reviewer, Senior Environmental Officer",
                "report_footer": "National Environment Agency · GAP analysis report", "logo_path": ""}}))
    con = db.connect()
    db.scan_folders(con)
    ids = {r["title"]: r["id"] for r in con.execute("SELECT id, title FROM documents")}
    for t, pages, _n in LAWS + ESIAS:
        con.execute("UPDATE documents SET pages=?, chars=?, scanned=0 WHERE id=?", (pages, pages * 2500, ids[t]))
    eia = ids[ESIAS[0][0]]
    rid = []
    for li, sec, page, text, topic, scope in REQS:
        cur = con.execute("INSERT INTO requirements(doc_id,page,section,quote,text,topic,addressee,rtype,scope) VALUES(?,?,?,?,?,?,?,?,?)",
                          (ids[LAWS[li][0]], page, sec, text, text, topic, "developer", "obligation", scope))
        rid.append(cur.lastrowid)
    for li, (t, _p, n) in enumerate(LAWS):            # padding so the Documents tab shows realistic counts
        have = sum(1 for r in REQS if r[0] == li)
        for k in range(max(0, n - have)):
            con.execute("INSERT INTO requirements(doc_id,page,section,quote,text,topic,addressee,rtype,scope) VALUES(?,?,?,?,?,?,?,?,?)",
                        (ids[t], 40 + k, f"Section {60 + k}", PAD[k % len(PAD)][0], PAD[k % len(PAD)][0], "other", PAD[k % len(PAD)][1], "procedural", "outside"))
    cid = []
    for page, text, topic in COMMITS:
        cur = con.execute("INSERT INTO commitments(doc_id,page,quote,text,topic,ctype) VALUES(?,?,?,?,?,?)",
                          (eia, page, text, text, topic, "in_place" if " were held " in text else "mitigation"))
        cid.append(cur.lastrowid)
    for k in range(ESIAS[0][2] - len(COMMITS)):
        con.execute("INSERT INTO commitments(doc_id,page,quote,text,topic,ctype) VALUES(?,?,?,?,?,?)", (eia, 1, f"demo {k}", f"demo {k}", "other", "mitigation"))
    for k, v in FACTS.items():
        con.execute("INSERT INTO facts(doc_id,key,value) VALUES(?,?,?)", (eia, k, v))
    con.execute("INSERT INTO facts(doc_id,key,value,page) VALUES(?,?,?,?)", (eia, "coordinates", "12.3456° S, 34.5678° E", 24))
    con.execute("INSERT INTO summaries VALUES(?,?)", (eia, SUMMARY))
    for i, r in enumerate(rid):
        if i in NOT_APPLICABLE:
            con.execute("INSERT INTO applicability VALUES(?,?,?,?)", (eia, r, "no", NOT_APPLICABLE[i]))
        else:
            con.execute("INSERT INTO applicability VALUES(?,?,?,?)", (eia, r, "yes", ""))
        if i in GAPS:
            st, sev, ev, why = GAPS[i]
            con.execute("INSERT INTO gaps(eia_id, req_id, status, severity, commitment_ids, rationale) VALUES(?,?,?,?,?,?)", (eia, r, st, sev, json.dumps([cid[e] for e in ev]), why))
    # Marks that say what is finished: four laws are ready, the mining act has not been read;
    # the first ESIA is analysed, the second has not been touched.
    p = pipeline.Pipeline(con, config.load_settings())
    for i, (t, _p, n) in enumerate(LAWS):
        if n:
            doc = con.execute("SELECT * FROM documents WHERE id=?", (ids[t],)).fetchone()
            p._set_state(doc["id"], "requirements", pipeline.text_sig(doc))
            p._set_state(doc["id"], "scope", p.scope_inputs(doc)[1])
            con.execute("UPDATE requirements SET method='promise' WHERE doc_id=? AND scope!='outside'", (doc["id"],))
            p._set_state(doc["id"], "method", p.method_inputs(doc)[1])
    for step in pipeline.ESIA_STEPS:
        p._set_state(eia, step, "demo")
    con.commit()
    return con, eia


# Every picture exists twice: full size in img/ (shown when the reader clicks it) and a small
# one in img/thumb/ (shown in the text). The small ones are scaled here, smoothly — the guide
# viewer scales badly. The widths below are the ones written in guide.html.
THUMB_GUI, THUMB_PORTRAIT, THUMB_LANDSCAPE = 520, 300, 460
FULL_PORTRAIT, FULL_LANDSCAPE = 1100, 1500


def unseen(window):
    """A window that is to be drawn for a picture and not shown to whoever sits at the computer."""
    from PySide6.QtCore import Qt
    window.setAttribute(Qt.WA_DontShowOnScreen, True)
    return window


def snap(widget, name):
    from PySide6.QtCore import Qt
    full = widget.grab()
    full.save(str(IMG / f"{name}.png"))
    full.scaledToWidth(THUMB_GUI, Qt.SmoothTransformation).save(str(IMG / "thumb" / f"{name}.png"))


def finish_the_rest(con):
    """The law that is not read and the ESIA that is not analysed become both, for the picture of a run
    that has ended. → what takes it back."""
    p = pipeline.Pipeline(con, config.load_settings())
    law, esia = (con.execute("SELECT * FROM documents WHERE title=?", (t,)).fetchone()
                 for t in (LAWS[3][0], ESIAS[1][0]))
    for k in range(70):
        con.execute("INSERT INTO requirements(doc_id,page,section,quote,text,topic,addressee,rtype,scope,method) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)", (law["id"], 5 + k, f"Section {k + 1}", f"demo {k}", f"demo {k}", "other",
                                                  "developer", "procedural", "outside", "promise"))
    p._set_state(law["id"], "requirements", pipeline.text_sig(law))
    p._set_state(law["id"], "scope", p.scope_inputs(law)[1])
    p._set_state(law["id"], "method", p.method_inputs(law)[1])
    for k in range(32):                          # 244 commitments in all, as the table says
        con.execute("INSERT INTO commitments(doc_id,page,quote,text,topic,ctype) VALUES(?,?,?,?,?,?)",
                    (esia["id"], 1, f"demo {k}", f"demo {k}", "other", "mitigation"))
    for step in pipeline.ESIA_STEPS:
        p._set_state(esia["id"], step, "demo")
    con.commit()

    def undo():
        for table, doc in (("requirements", law), ("commitments", esia), ("step_state", law), ("step_state", esia)):
            con.execute(f"DELETE FROM {table} WHERE doc_id=?", (doc["id"],))
        con.commit()
    return undo


def shots(con):
    from PySide6.QtWidgets import QApplication, QTabWidget
    app = QApplication.instance() or QApplication([])
    theme.apply(app)
    gui.SettingsTab.AUTO_LIST = False        # the pictures show nothing of this computer's models
    gui.ReportingTab.AUTO_COSTS = False      # …and what the choices take is set below, as for a larger report
    w = unseen(gui.MainWindow())
    w.resize(1250, 860)
    w.show()

    def settle(seconds=0.2):
        t_end = time.time() + seconds
        while time.time() < t_end:
            app.processEvents()
            time.sleep(0.02)

    settle(3)                                    # let the real (tiny) estimate finish, then show a realistic one
    tabs, a = w.findChild(QTabWidget), w.analysis
    w.docs.kept.setText(wording.working_folder_line(DEMO_FOLDER))    # not the folder on the computer that made the pictures
    a._est_timer.stop()
    a._look_again.stop()                         # nor the look every half minute, which would take its place
    laws = w.docs.trees["regulation"]
    laws.setCurrentItem(laws.topLevelItem(0))        # a law that is read is highlighted: the buttons for one document are on
    settle()
    snap(w, "gui_documents")

    # Analysis tab as it looks while the one law that is not ready is being read.
    S = pipeline.StepEstimate
    # Four laws are ready and one ESIA has been read; the fifth law is new, so both reports
    # are compared (again) once it is read.
    a._show_estimate(pipeline.Estimate(
        measured=True, laws_total=5, laws_ready=4, esias_total=2, esias_todo=2,
        warnings=[wording.ocr_unsure(ESIAS[0][0], UNSURE_PAGES)], steps=[
            S("law_scans", done=5, of=5, found={"scanned": 0}),
            S("requirements", 46, 23, 0, 23 * 14, done=4, of=5, found={"n": 212}),      # 23 of its 46 are answered
            S("scope", 4, 0, 0, 4 * 13, True, done=4, of=5,
              found={"n": 212, "esia": 74, "general": 21, "outside": 63, "authority": 54}),
            S("esia_scans", done=2, of=2, found=SCANS),
            S("commitments", 58, 0, 0, 58 * 9, done=1, of=2, found={"n": 131, "in_place": 14}),
            S("facts", 1, 0, 0, 14, done=1, of=2), S("summary", 1, 0, 0, 20, done=1, of=2),
            S("applicability", 14, 0, 0, 14 * 13, True, done=0, of=2,
              found={"compare": 38, "general": 9, "set_aside": 44, "unclear": 4}),
            S("gap", 32, 0, 0, 32 * 11, True, done=0, of=2, found={"covered": 17, "partial": 12, "missing": 9})]))
    a._running = True
    a._open = {"law", "esia"}                    # both parts opened, so that the picture shows the steps the guide explains
    a._run, a._run_t0 = {"step": "requirements", "done": 23, "total": 46, "at": 23}, time.time() - 5 * 60
    a._render_estimate()                         # the step that is running, and how far the whole run has come
    a._update_buttons()
    a._update_next()
    a.step_label.setText("Preparing the laws · 1. Requirements from regulations · Mining and Quarrying Act 2019 (demo) (1/1): "
                         "23/46 — about 5 min left for this document")
    # The log as greta.activity writes it: the user's doings and GRETA's, each with its time.
    log = lambda clock, *lines: "\n".join(f"2026.03.14 {clock}  -  {x}" for x in lines)
    a.log.setPlainText("\n".join((
        log("13:24", "Application opened (GRETA demo)", "Folders scanned: no change"),
        log("13:26", "1 PDF file added to the laws", "Folders scanned: 1 added"),
        log("13:31", "STARTED: Analysis of 2 ESIA reports against 5 laws",
            "Preparing the laws — 1 of 5 laws to read; the other 4 are ready and are not read again.",
            "Requirements ← Mining and Quarrying Act 2019 (demo) (46 pieces of text)"))))
    a._log_line(a.log.toPlainText().splitlines()[-1])    # the log is hidden: its line says what happened last
    tabs.setCurrentWidget(a)
    settle()
    w.stop_head.show()                           # Stop in the band at the top, as while a real run goes on
    settle()
    snap(w, "gui_analysis")
    w.stop_head.hide()

    # … and as it looks when that run has ended.
    a._running, a._run = False, None
    a._open = set()                              # … with the table as it opens: three lines
    undo = finish_the_rest(con)                  # the lists under the table are to agree with it
    a._fill_lists()
    w.docs.refresh_status()
    a._show_estimate(pipeline.Estimate(measured=True, laws_total=5, laws_ready=5, esias_total=2, esias_todo=0, steps=[
        S("law_scans", done=5, of=5, found={"scanned": 0}),
        S("requirements", done=5, of=5, found={"n": 282}),
        S("scope", done=5, of=5, found={"n": 282, "esia": 101, "general": 27, "outside": 82, "authority": 72}),
        S("esia_scans", done=2, of=2, found=SCANS),
        S("commitments", done=2, of=2, found={"n": 244, "in_place": 26}), S("facts", done=2, of=2), S("summary", done=2, of=2),
        S("applicability", done=2, of=2, found={"compare": 93, "general": 21, "set_aside": 101, "unclear": 8}),
        S("gap", done=2, of=2, found={"covered": 41, "partial": 29, "missing": 23})]))
    a.outcome.show_outcome("done", *wording.run_outcome("done", "14:02", "31 min", 5, 2, 2))
    a.state.emit(f"{gui.Outcome.SIGN['done']}  Analysis finished at 14:02")
    for x in (a.step_label, a.bar):
        x.hide()
    a.log.appendPlainText("\n".join((
        log("13:36", "  70 requirements"),
        log("13:37", "Scope ← Mining and Quarrying Act 2019 (demo): 27 of 55 are ESIA matters, 6 general or conditional duties",
            "Analysing the ESIAs — 2 ESIA reports against 5 laws."),
        log("14:02", "COMPLETED: Analysis", "Report written: GAP report - Riverbend Solar Farm.pdf",
            "Report written: GAP report - Northgate Quarry Extension.pdf",
            "It took 31 min. 2 ESIA reports were analysed against 5 laws. A PDF report was written for each. "
            "The findings are on the Results tab."))))
    a._update_buttons()
    top = a.sel_label.text()
    a.sel_label.setText(wording.selection_line(5, 5, 2))
    a.next.show_step(wording.next_analysis(5, 5, 2, 0))
    a._show_log(True)                            # … and opened in this picture, which the guide's section on the log shows
    settle()
    snap(w, "gui_analysis_done")
    undo()                                       # the other pictures show one law and one ESIA still to do
    a._fill_lists()
    w.docs.refresh_status()
    a._show_log(False)
    a.outcome.hide()
    a.state.emit("")
    a.sel_label.setText(top)
    a._update_buttons()
    for x in (a.step_label, a.bar):
        x.show()

    setup = w.reporting
    tabs.setCurrentWidget(setup)
    settle()
    setup.list.setCurrentRow(2)                  # a part highlighted: the buttons that move it are on
    setup.cost_compare.setText(wording.cost_undetermined(2, 0, 4 * 60, "4 min"))
    setup.cost_pages.setText(wording.cost_count(2, 214, "11 min"))
    settle()
    snap(w, "gui_reporting")
    for page, name in ((w.results, "results"), (w.settings, "settings")):
        tabs.setCurrentWidget(page)
        settle()
        snap(w, f"gui_{name}")
    from PySide6.QtCore import Qt
    talk = w.conversation                            # a made-up answer, as the engine hands one over
    tabs.setCurrentWidget(talk)
    settle()
    talk.reports.blockSignals(True)
    for i in range(talk.reports.count()):
        item = talk.reports.item(i)
        item.setCheckState(Qt.Checked if "Riverbend" in item.text() else Qt.Unchecked)
    talk.reports.blockSignals(False)
    name = ESIAS[0][0]
    talk.replies = [{
        "question": "What happens to the wash water, and is that enough under the law?", "found": "partly", "dropped": 0,
        "answer": "The Riverbend report says that wash water will be collected in a lined settling pond before release. "
                  "The Water and Rivers Act asks that effluent is treated to the prescribed standard before it is "
                  "discharged; the passages looked at name no standard and no testing.",
        "not_found": ["the discharge standard to be met", "testing of the water"], "listing": [], "unanalysed": [],
        "words_only": False,
        "evidence": [{"kind": "report", "title": name, "doc_id": 0, "page": 97,
                      "quote": "Wash water will be collected in a lined settling pond before release."},
                     {"kind": "law", "title": "Water and Rivers Act 2018 (demo)", "doc_id": 0, "page": 14,
                      "quote": "Effluent shall be treated to the prescribed standard before discharge to any watercourse."}],
        "looked": [{"report": name, "pages": [12, 13, 95, 96, 97, 108]}], "seconds": 11.0}]
    talk._draw()
    talk._buttons()
    settle()
    snap(w, "gui_conversation")
    talk.start_over()
    unseen(w.prompts)
    w.prompts.resize(1150, 780)                      # the window Settings opens: the instruction for the
    w.prompts.open_()                                # comparison, in the standard wording
    w.instructions.select("gap")
    settle()
    snap(w.prompts, "gui_instructions")
    w.prompts.close()
    doc = con.execute("SELECT * FROM documents WHERE title=?", (LAWS[1][0],)).fetchone()
    # one requirement about what a report must contain, for this picture only: the figures of the others stay
    extra = "The assessment report must describe the rivers and wetlands within one kilometre of the site."
    added = con.execute("INSERT INTO requirements(doc_id,page,section,quote,text,topic,addressee,rtype,scope,method,terms) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (doc["id"], 10, "Section 14(2)", extra, extra, "water", "developer",
                                                         "assessment", "esia", "report", json.dumps(
                                                             ["river", "wetland", "stream", "water bod", "catchment",
                                                              "hydrolog", "baseline"]))).lastrowid
    con.commit()
    dlg = unseen(gui.ItemsDialog(con, doc, w))
    dlg.resize(1280, 720)
    dlg.show()
    dlg.table.selectRow(next(i for i, r in enumerate(dlg.shown) if r["id"] == added))
    settle()
    snap(dlg, "gui_items")
    dlg.close()
    con.execute("DELETE FROM requirements WHERE id=?", (added,))
    con.commit()
    for t in (a._ethread, a._thread):
        t and t.wait(3000)


def report_pages(con, eia):
    import pymupdf
    out = report.build_pdf(con, eia, HOME / "demo.pdf")
    d = pymupdf.open(out)
    find = lambda s: next(i for i, p in enumerate(d) if i > 1 and s in p.get_text())    # past the page on reading it
    for name, i in (("report_cover", 0), ("report_about", 1), ("report_overview", find("1. Project overview")),
                    ("report_result", find("2. Result at a glance")), ("report_findings", find("3. Findings")),
                    ("report_general", find("4. General and conditional"))):
        wide = d[i].rect.width > 600
        for folder, width in ((IMG, FULL_LANDSCAPE if wide else FULL_PORTRAIT),
                              (IMG / "thumb", THUMB_LANDSCAPE if wide else THUMB_PORTRAIT)):
            z = width / d[i].rect.width
            d[i].get_pixmap(matrix=pymupdf.Matrix(z, z)).save(str(folder / f"{name}.png"))


if __name__ == "__main__":
    (IMG / "thumb").mkdir(parents=True, exist_ok=True)
    con, eia = build_demo()
    shots(con)
    report_pages(con, eia)
    con.close()
    shutil.rmtree(HOME, ignore_errors=True)
    print("wrote", sorted(p.name for p in IMG.glob("*.png")))
