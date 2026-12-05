"""Every sentence the interface builds from numbers, as pure functions (no Qt), so that
singular/plural and the edge cases can be tested without a display.

Vocabulary: a law is *read* once and is then *ready*; an ESIA report is *analysed*
against the ticked laws. The words cache, pipeline and chunk never reach the user."""
from __future__ import annotations

import re


def n_laws(n: int, lead: str = "") -> str:
    """'1 law' / '5 laws'; with lead='all' a subject with its verb: 'the 1 ticked law is' / 'all 5 ticked laws are'."""
    if lead == "all":
        return "the 1 ticked law is" if n == 1 else f"all {n} ticked laws are"
    return f"{n} law" if n == 1 else f"{n} laws"


def n_esias(n: int) -> str:
    return f"{n} ESIA report" if n == 1 else f"{n} ESIA reports"


def _count(n: int, word: str, none: str = "") -> str:
    if n == 0 and none:
        return none
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def law_status_text(status: str, n: int, unreadable: bool = False) -> str:
    """Status column of the law list. status: 'new' | 'read' | 'ready'."""
    if unreadable:
        return UNREADABLE
    if status == "ready":
        return "Ready · " + _count(n, "requirement", "no requirements found")
    if status == "read" and n:            # also a law prepared by an earlier GRETA, before a part of the sorting existed
        return f"Read, not sorted yet · {_count(n, 'requirement')}"
    if n:
        return f"Reading not finished · {_count(n, 'requirement')} so far"
    return "Not read yet"


def esia_status_text(status: str, n: int, unreadable: bool = False) -> str:
    """Status column of the ESIA list. status: 'new' | 'started' | 'analysed'."""
    if unreadable:
        return UNREADABLE
    if status == "analysed":
        return "Analysed · " + _count(n, "commitment", "no commitments found")
    if status == "started":
        return f"Analysis not finished · {_count(n, 'commitment')} so far"
    return "Not analysed yet"


UNREADABLE = "⚠ no readable text (scanned or protected PDF)"
LAW_TIP = {"ready": "Read and kept. This law is not read again unless its file changes.",
           "other": "Will be read the next time you press “Run analysis” on the Analysis tab."}


def laws_caption(listed: int, ticked: int, not_ready: int) -> str:
    """Line under the law list on the Documents tab."""
    if listed == 0:
        return "No laws yet. Add the PDFs of the laws you review against; each one is read once and then kept."
    if ticked == 0:
        return "No law is ticked. An ESIA is always analysed against the ticked laws."
    if not_ready == 0:
        return ("The ticked law is ready." if ticked == 1 else f"All {ticked} ticked laws are ready.") + \
               " A law is read again only if its file changes."
    which = "it" if not_ready == 1 else "them"
    verb = "is" if not_ready == 1 else "are"
    return (f"{not_ready} of {ticked} ticked {'law' if ticked == 1 else 'laws'} {verb} not ready. Prepare {which} on the "
            f"Analysis tab — this is done once, and no ESIA is needed for it.")




def selection_line(laws: int, ready: int, esias: int, unreadable: int = 0) -> str:
    """Top line of the Analysis tab (rich text)."""
    if laws == 0:
        left = "No law ticked."
    else:
        state = "ready" if laws == ready == 1 else "all ready" if laws == ready else \
                "not ready yet" if laws == 1 else "none ready yet" if ready == 0 else \
                f"{ready} ready, {laws - ready} not ready yet"
        left = f"<b>{laws}</b> {'law' if laws == 1 else 'laws'} ticked — {state}."
    if esias == 0:
        right = "No ESIA report ticked."
    else:
        right = (f"<b>{esias}</b> ESIA {'report' if esias == 1 else 'reports'} ticked → "
                 f"{esias} {'report' if esias == 1 else 'reports'} will be produced.")
    skipped = f" &nbsp; ({_count(unreadable, 'document')} without readable text {'is' if unreadable == 1 else 'are'} skipped)" if unreadable else ""
    return f"{left} &nbsp;&nbsp; {right}{skipped}"


# The steps of a run, numbered in the order they are done: three for a law, then six for an ESIA.
# The first of each part reads the pages that are only a picture of text.
# This is the one place that holds the numbers; the table, the log and the instructions take them
# from here. (They were 1, 1b, 2, 3, 4, 5a and 5b, in the order the steps were thought of.)
STEP_NUMBER = {"law_scans": 1, "requirements": 2, "scope": 3, "esia_scans": 4, "commitments": 5, "facts": 6, "summary": 7,
               "applicability": 8, "gap": 9, "contents": 10}
STEP_NAME = {"law_scans": "Reading scanned pages", "esia_scans": "Reading scanned pages",
             "requirements": "Requirements from regulations", "scope": "Which requirements an ESIA must answer",
             "commitments": "Commitments from ESIA", "facts": "Project facts", "summary": "Project summary",
             "applicability": "Applicability filter", "gap": "Gap analysis",
             "contents": "Tables, maps and pictures"}


def step_label(step: str) -> str:
    """'3. Which requirements an ESIA must answer': the name of a step in the table and in the log."""
    return f"{STEP_NUMBER[step]}. {STEP_NAME[step]}"


# The parts of a report. The front page is always first and "Method and limitations" always last;
# those between are chosen and ordered on the "Reporting setup" tab (`config.REPORT_PARTS`). Every
# part but "about" is a numbered section, numbered in the order the report has it, so no text
# says a section's number by itself: it asks here.
PART_NAMES = {"about": "About GRETA, how to read the report", "overview": "Project overview",
              "result": "Result at a glance", "findings": "Findings", "general": "General and conditional duties",
              "aside": "Set aside as not applicable", "undetermined": "Applicability undetermined",
              "method": "Method and limitations"}
SECTION_TITLES = {**PART_NAMES, "aside": "Requirements set aside as not applicable",
                  "undetermined": "Applicability undetermined — for the reviewer to decide"}


def section_numbers(parts) -> dict[str, int]:
    """{part: its number} for a report with these parts, in this order, and the method after them."""
    return {k: n for n, k in enumerate([p for p in parts if p not in ("about", "method")] + ["method"], 1)}


STANDARD_NUMBERS = section_numbers(("overview", "result", "findings", "general", "aside", "undetermined"))


def section(numbers: dict | None, key: str, sub: int = 0) -> str:
    """'section 4', 'section 3.4', or '' where the report is written without that part. `numbers`:
    those of the report (`section_numbers`); None for the standard setup."""
    n = (STANDARD_NUMBERS if numbers is None else numbers).get(key)
    return "" if n is None else f"section {n}.{sub}" if sub else f"section {n}"


def see_section(numbers: dict | None, key: str, sub: int = 0) -> str:
    """' (section 4)' after a mention of something, or nothing where the report is without the part."""
    said = section(numbers, key, sub)
    return f" ({said})" if said else ""


def section_heading(numbers: dict | None, key: str) -> str:
    return f"{(STANDARD_NUMBERS if numbers is None else numbers)[key]}. {SECTION_TITLES[key]}"


def left_out_note(names: list[str]) -> str:
    """Method section: the parts the reviewer chose to write the report without."""
    if not names:
        return ""
    return f"This report was set up without {'this part' if len(names) == 1 else 'these parts'}: {'; '.join(names)}."


LAW_BAND = "Preparing the laws · once per law — read now, reused for every ESIA"
ESIA_BAND = "Analysing the ESIAs · once per ESIA — compared with the ticked laws"


def law_band_state(total: int, ready: int) -> str:
    if total == 0:
        return "no law ticked"
    if ready == total:
        return "the law is ready" if total == 1 else f"all {total} laws ready"
    todo = total - ready
    return "1 law to read" if total == 1 else f"{todo} of {total} laws to read"


def esia_band_state(total: int, todo: int) -> str:
    if total == 0:
        return "no ESIA report ticked"
    if todo == 0:
        return "the ESIA report is up to date" if total == 1 else f"all {total} ESIA reports up to date"
    if todo == total:
        return f"{n_esias(total)} to analyse"
    return f"{todo} of {n_esias(total)} to analyse"


# ------------------------------------------------- the table on the Analysis tab
# One line per step: what is done and what it gave, what is left, how long that takes.
# After a run nothing is left; the "done" column is then all the table has to say.
STATUS_TITLE = "Status and time estimate"
STATUS_UPDATING = "updating…"                # after the title while the table is being worked out
# The table opens as three lines: the two parts and what they come to. The steps of a part are
# shown when its line is clicked, and hidden when it is clicked again.
BAND_SHOW = "Click to show the steps."
BAND_HIDE = "Click to hide the steps."


def band_now(state: str, step: str) -> str:
    """The line of a part whose steps are hidden, while one of them is running."""
    return f"{state} · now: {step}"
STATUS_COLUMNS = ["Step", "Done so far", "Still to do", "Estimated time"]
_LAW_STEPS = ("law_scans", "requirements", "scope")
_SCAN_STEPS = ("law_scans", "esia_scans")


def num(n: int) -> str:
    """1068 → '1 068' (a non-breaking space: a count must not break over two lines)."""
    return f"{n:,}".replace(",", "\u00a0")


def _counted(n: int, word: str) -> str:
    return f"{num(n)} {word}" if n == 1 else f"{num(n)} {word}s"


def step_done(step: str, done: int, of: int, found: dict | None = None) -> tuple[str, str]:
    """The "Done so far" cell of one step, and the longer explanation shown when the mouse
    rests on it. `done` of `of` ticked documents have this step finished and still valid;
    `found` holds the numbers (`pipeline.found`). → (cell, explanation)."""
    f = found or {}
    if of == 0:
        return "—", ""
    laws = step in _LAW_STEPS
    head = f"{done} of {of} {('law' if laws else 'report') + ('' if of == 1 else 's')}"
    if step in _SCAN_STEPS:
        return _scans_done(head, done, of, f)
    parts, tip = [], []
    if step == "contents":
        if f.get("counted"):
            parts = [counts_of(f)]
        tip = ["What a model that reads pictures counted on the pages of the ESIA reports. It takes no part in the "
               "analysis."]
    elif step == "requirements" and f.get("n"):
        parts = [_counted(f["n"], "requirement")]
        tip = ["Everything the ticked laws require of somebody, each with its place in the law."]
    elif step == "scope" and f.get("n"):
        g = f.get("general", 0)
        parts = [f"{num(f.get('esia', 0))} an ESIA must answer", "1 general duty" if g == 1 else f"{num(g)} general duties"]
        tip = [f"Of the {_counted(f['n'], 'requirement')} found, {num(f.get('esia', 0))} are duties an ESIA is expected to "
               f"answer; only these are compared with an ESIA. {num(f.get('general', 0))} are general duties of compliance, "
               f"listed once in the report. Left out: {num(f.get('outside', 0))} that no ESIA answers (fees, formalities, "
               f"trade rules) and {num(f.get('authority', 0))} addressed to the authorities."]
        if f.get("report"):
            tip.append(f"{num(f['report'])} of those compared ask what the report must contain and are looked up in its "
                       f"own text.")
        if f.get("unsorted"):
            tip.append(f"{num(f['unsorted'])} are not sorted yet.")
    elif step == "commitments" and f.get("n"):
        parts = [_counted(f["n"], "commitment")]
        tip = [f"What the ESIA reports promise, and what they say is already in place "
               f"({num(f.get('in_place', 0))} of the {num(f['n'])})."]
    elif step == "facts":
        tip = ["Name, proponent, place, area and dates, and the project characteristics that decide which requirements apply."]
    elif step == "summary":
        tip = ["A short description of each project, written from its facts."]
    elif step == "applicability" and sum(f.values()):
        parts = [f"{num(f.get('compare', 0))} to compare", f"{num(f.get('set_aside', 0))} set aside",
                 f"{num(f.get('unclear', 0))} undetermined"]
        tip = ["Requirements that apply to the project and are compared with the ESIA, requirements set aside because "
               "they do not apply, and requirements that could not be decided from the project facts (compared with the "
               f"ESIA all the same, and kept apart in the report). Besides these, {num(f.get('general', 0))} general duties of compliance apply; "
               "a report lists its own as one block."]
    elif step == "gap" and sum(f.values()):
        parts = [f"{num(f.get(k, 0))} {k}" for k in ("covered", "partial", "missing")]
        tip = ["The outcome for the requirements that apply and were compared with the ESIA. Those of the undetermined "
               "are not in these figures."]
    if not laws and of > 1 and parts:
        tip.append(f"The figures are sums over the {of} ticked ESIA reports; the Results tab shows each report by itself.")
    if done < of:
        tip.append(f"Not finished, or no longer up to date, for {of - done} of the {of}: "
                   f"the next run does {'it' if of - done == 1 else 'them'}.")
    cell = head + (" · " + ", ".join(parts) + (" so far" if done < of else "") if parts else "")
    return cell, " ".join(tip)


def _scans_done(head: str, done: int, of: int, f: dict) -> tuple[str, str]:
    """"Done so far" for the reading of scanned pages. `f`: pages that are only a picture
    ("scanned"), of which read and used ("read"), left out as not reliably read ("left"),
    pictures or maps ("pictures"), and pages the reader chosen cannot read ("stuck")."""
    n = f.get("scanned", 0)
    if not n:
        return f"{head} · no scanned pages", "No page is only a picture of text, so there is nothing to read here."
    parts = [f"{num(f.get('read', 0))} of {_counted(n, 'scanned page')} read"]
    if f.get("left"):
        parts.append(f"{num(f['left'])} left out")
    tip = ["Pages that are only a picture of text, read by the reader chosen under Settings, “Scanned pages”."]
    if f.get("left"):
        tip.append(f"{num(f['left'])} could not be read reliably and {'is' if f['left'] == 1 else 'are'} left out.")
    if f.get("pictures"):
        tip.append(f"{num(f['pictures'])} {'is a picture or map' if f['pictures'] == 1 else 'are pictures or maps'}.")
    if f.get("stuck"):
        tip.append(f"{num(f['stuck'])} cannot be read with the reader chosen; the warnings below the table say why.")
    elif done < of:
        tip.append("The next run reads the pages that are waiting.")
    return f"{head} · " + ", ".join(parts), " ".join(tip)


KEPT, MOMENT = "reuse kept answers", "a moment"
TOTAL_BAND = "In all · both parts"


def step_running(done: int, of: int, laws: bool, call: int, calls: int, rounds: bool = False,
                 unit: str = "model call") -> str:
    """The "Done so far" cell of the step that is running: the documents finished, and how
    far the one in progress has come. `rounds`: the step asks in several rounds, so how many
    calls the document takes is not known; then only what is answered is said, and it only grows."""
    docs = ("law" if laws else "report") + ("" if of == 1 else "s")
    if rounds:
        return f"{done} of {of} {docs} · in progress: {_counted(call, 'model call')} answered"
    return f"{done} of {of} {docs} · in progress: {call} of {_counted(calls, unit)}"


def total_state(calls: int, approx: bool = False, kept_only: bool = False, percent: int | None = None,
                pages: int = 0) -> str:
    """The last line of the table: what is left in all. `percent` (of the time, gone) is
    given while a run goes on."""
    left = ("~" if approx else "") + _counted(calls, "model call")
    if pages > 0:                             # scanned pages for the text recognition program: no model is asked
        left = (f"{left} · " if calls > 0 else "") + f"{_counted(pages, 'page')} to read"
    if percent is not None:
        return f"{percent} % done" + (f" · {left} left" if calls + pages > 0 else "")
    if calls + pages > 0:
        return left
    return KEPT if kept_only else "nothing left to do"


def window_title(version: str) -> str:
    """The frame of the window: the name, the version, and what the name stands for."""
    return f"GRETA {version} — Gap and Risk Evaluation Tool for environmental Assessments"


# ------------------------------------------------- the log (greta.activity): what the user did
# Short, and said the same way every time, so that the log can be read down its left edge.
LOG_OPENED, LOG_CLOSED = "Application opened", "Application closed"
LOG_SETTINGS, LOG_INSTRUCTIONS, LOG_DEMO = "Settings saved", "Instructions changed", "Demonstration documents added"
LOG_CANCEL = "Stop pressed: the run is stopping"
# The button that stops a run: beside "Run analysis", and in the header of the window while a
# run goes on, so that it can be reached from every tab. Red while there is something to stop.
STOP = "■  Stop"
STOP_TIP = ("Stops the analysis at once: what the model is working on is broken off. Everything finished so far is "
            "kept; press “Run analysis” later to go on from there.")
STOPPING = "Stopping…"
STOPPING_LINE = "Stopping… Everything finished so far is kept."
# A requirement the model would not sort, after it was asked alone: it is compared with the
# report, to be safe, and the law is ready all the same: a law must become ready in one run,
# and asking again in a later run is not likely to mend it.
UNSORTED_REASON = "Not sorted by the model; compared, to be safe."


def not_sorted(n: int) -> str:
    return (f"{n} could not be sorted by the model and {'is' if n == 1 else 'are'} compared with the report, to be "
            f"safe")


def method_not_sorted(n: int) -> str:
    return (f"for {n} the model gave no way of checking, so {'it is' if n == 1 else 'they are'} compared with the "
            f"commitments")


LOG_TIP = ("The log: what you have done and what GRETA has done, with the time. It is kept in the file log.txt in the "
           "data folder of the working folder.")
LOG_HEAD = "Log"                         # the line over the log on the Analysis tab, a switch that shows and hides it
LOG_SHOW, LOG_HIDE = "Click to show the whole log.", "Click to hide the log and give the room to what is above."


def log_started(laws_only: bool, laws: int, esias: int, reread: bool = False, again: bool = False) -> str:
    """The line that opens a run (written after `STARTED:`)."""
    if laws_only:
        return f"Preparing {n_laws(laws)}" + (", read again from the start" if reread else "")
    return f"Analysis of {n_esias(esias)} against {n_laws(laws)}" + (", every step done again" if again else "")


def log_added(n: int, law_list: bool) -> str:
    return f"{_counted(n, 'PDF file')} added to the {'laws' if law_list else 'ESIA reports'}"


def log_folders(added: int, changed: int, renamed: int, removed: int, by_itself: bool = False) -> str:
    """After the two folders were looked through: by the user's doing, or because files changed in them."""
    parts = [f"{n} {what}" for n, what in ((added, "added"), (changed, "replaced"), (renamed, "renamed"),
                                           (removed, "removed")) if n]
    return ("Files changed in the folders: " if by_itself else "Folders scanned: ") + (", ".join(parts) or "no change")


def log_removed(title: str) -> str:
    return f"Document removed: {title}"


def log_standing(title: str, guideline: bool) -> str:
    return f"{title} is now read as a {'guideline or standard' if guideline else 'law'}"


def log_connection(answer: str) -> str:
    return f"Connection test: {answer}"


def log_export(name: str) -> str:
    return f"Report written: {name}"


def run_outcome(outcome: str, at: str, took: str, laws: int, esias: int, reports: int | None = None,
                laws_only: bool = False, error: str = "") -> tuple[str, str]:
    """What is said, in large, when a run has ended. outcome: 'done' | 'cancelled' | 'error';
    `at` the time of day, `took` the duration (both formatted); `reports` the PDF reports
    written, None when none were asked for. → (headline, the rest)."""
    if outcome == "done" and laws_only:
        return (f"Laws prepared at {at}",
                f"It took {took}. {'The law is' if laws == 1 else f'All {laws} laws are'} ready, for this and for every later ESIA.")
    if outcome == "done":
        rest = f"It took {took}. {n_esias(esias)} {'was' if esias == 1 else 'were'} analysed against {n_laws(laws)}."
        if reports is not None:
            rest += (f" {'The PDF report was written' if esias == 1 else 'A PDF report was written for each'}." if reports == esias
                     else f" {reports} of {esias} PDF reports were written; the lines below say why not all.")
        return f"Analysis finished at {at}", rest + " The findings are on the Results tab."
    if outcome == "cancelled":
        return f"Stopped by you at {at}", f"It ran for {took}. Everything finished so far is kept; press “Run analysis” again to go on from there."
    return (f"Stopped at {at}",
            f"It ran for {took} and then stopped. {error.rstrip('.')}. Everything finished so far is kept; "
            f"press the button again when the cause is dealt with.")


def step_time(time: str, calls: int, approx: bool = False) -> str:
    """The "Estimated time" cell of one step. `time` is the formatted duration, '' when it
    is nothing: either nothing is left ("—") or only kept answers are gone through."""
    if time:
        return ("~" if approx else "") + time
    return MOMENT if calls > 0 else "—"


def step_left(calls: int, kept: int = 0, approx: bool = False, unit: str = "model call") -> tuple[str, str]:
    """The "Still to do" cell of one step: questions to the model that are left. `calls`
    are the questions of the documents still to do, `kept` those of them answered in an
    earlier run whose answers will be used (none when the step is done from the start:
    the model is then asked anew). → (cell, explanation)."""
    if calls <= 0:
        return "—", "Nothing is left to do in this step for the ticked documents."
    left = calls - kept
    if unit == "page":
        return _counted(left, "page"), (f"{_counted(left, 'scanned page')} to be read by the text recognition program. "
                                         "No model is asked.")
    if left <= 0:
        return KEPT, ("The step has to be gone through for these documents, but the model answered every question of it in "
                      "an earlier run and the answers are kept. Nothing is asked again, so it takes only a moment.")
    tip = [f"{'About ' if approx else ''}{_counted(left, 'question')} to the model."]
    if kept:
        tip.append(f"{_counted(kept, 'more answer')} are kept from an earlier run and are not asked for again.")
    if approx:
        tip.append("Approximate: the number depends on how many requirements are found.")
    return ("~" if approx else "") + _counted(left, "model call"), " ".join(tip)


def first_sentence(laws: int, ready: int, esias: int, todo: int, law_time: str, esia_time: str, total_time: str) -> str:
    """What a run will cost, in words: both parts, and the laws alone. Times are already formatted ("15 min")."""
    to_read = laws - ready
    if laws == 0:
        return "Tick at least one law on the Documents tab."
    all_ready = "The ticked law is ready" if laws == 1 else f"All {laws} ticked laws are ready"
    if esias == 0:
        if to_read == 0:
            return f"{all_ready}. Tick an ESIA report on the Documents tab to analyse it."
        return (f"<b>Preparing the laws: ≈ {law_time}</b> for {n_laws(to_read)}. This is done once; the laws are then ready "
                f"for every ESIA you analyse, now or later. No ESIA report is ticked, so there is nothing to analyse yet.")
    if to_read == 0 and todo == 0:
        return (f"<b>Nothing left to do.</b> {all_ready} and the ticked ESIA "
                f"{'report is' if esias == 1 else 'reports are'} analysed against {'it' if laws == 1 else 'them'}.")
    if to_read == 0:
        return f"<b>Run analysis: ≈ {esia_time}</b> for {n_esias(todo)}. {all_ready}, so no law has to be read."
    return (f"<b>Run analysis: ≈ {total_time}</b> — ≈ {law_time} to prepare {n_laws(to_read)} (done once), then ≈ {esia_time} "
            f"for {n_esias(todo or esias)}. &nbsp; <b>The laws alone: ≈ {law_time}.</b>")


def rest_of_estimate(measured: bool) -> str:
    speed = ("Based on measured speed of the configured model. " if measured else
             "Speed of your model is not measured yet — this is a rough default; the estimate improves after the first run. ")
    return speed + ("Steps marked ~ depend on how many requirements are found, and are approximate. "
                    "Work done earlier is reused and takes no time.")


# ------------------------------------------------- next step (foot of the Documents and Analysis tabs)
# The tabs follow the work from left to right but carry no numbers; the foot of each of the
# first two says what to do next, and its button leads there. → (sentence, where the
# button leads: "documents" | "analysis" | "results" | "" for no button).
GO = {"documents": "←  Documents", "analysis": "Analysis  →", "results": "Results  →"}


def next_documents(laws: int, laws_ticked: int, not_ready: int, esias: int, esias_ticked: int) -> tuple[str, str]:
    """`laws`/`esias` = how many are in the lists; `not_ready` = ticked laws that are still to be read."""
    if laws == 0:
        return ("Add the laws the ESIA is to be checked against, as PDFs: “Add PDFs…”, or drag the files into "
                "the list on the left."), ""
    if laws_ticked == 0:
        return "Tick the laws the ESIA is to be checked against.", ""
    meanwhile = (" The ticked laws can be prepared on the Analysis tab in the meantime." if not_ready else "")
    if esias == 0:
        return ("Add the ESIA report as a PDF: “Add PDFs…”, or drag the file into the list on the right."
                + meanwhile), "analysis" if not_ready else ""
    if esias_ticked == 0:
        return "Tick the ESIA report to analyse." + meanwhile, "analysis" if not_ready else ""
    return ("Go on to the Analysis tab. It shows what is left to do and how long it will take, and that is where "
            "you start."), "analysis"


def next_analysis(laws: int, ready: int, esias: int, todo: int | None, running: bool = False,
                  laws_only: bool = False) -> tuple[str, str]:
    """`todo` = ticked ESIA reports with something left to do; None while that is being worked out."""
    if running:
        if laws_only:
            return "The laws are being read. You can leave it running; they are kept and reused for every ESIA.", ""
        return ("The analysis is running. You can leave it; when it has finished, the findings are on the "
                "Results tab."), ""
    if laws == 0:
        return ("Nothing to analyse yet. Tick at least one law under “Prepare the laws” above, or add laws on the "
                "Documents tab."), "documents"
    if esias == 0:
        if ready == laws:
            return ("The laws are ready. Tick an ESIA report under “Analyse the ESIA reports” above to analyse "
                    "it."), ""
        return ("Press “Run analysis” to read the ticked laws now. To analyse an ESIA report in the same run, tick it "
                "under “Analyse the ESIA reports” first."), ""
    if todo is None:
        return "Working out what is left to do…", ""
    if ready == laws and todo == 0:
        return "Everything ticked is analysed. Go on to the Results tab to read the findings and export the report.", "results"
    return ("Press “Run analysis”. You can leave it running; when it has finished, the findings are on the "
            "Results tab."), ""


# ---------------------------------------------------------------- Analysis tab: doing it again
# A run does what is not done. What is done is gone through again only when one of the two ticks
# beside "Run analysis" is set; the table then shows what that takes, the run asks before it starts,
# and the tick is taken away again.
# The frame on the Analysis tab that holds what a run is to do: a box for each part with its
# documents under it. The ticks of the documents are those of the
# Documents tab; the box of a part says whether that part is done.
RUN_TITLE = "What to run"
PART = {"regulation": "Prepare the laws", "eia": "Analyse the ESIA reports"}
PART_TIP = {"regulation": ("Reads the ticked laws that are not ready yet. Each law is read once and kept for every "
                           "ESIA report."),
            "eia": ("Compares each ticked ESIA report with the ticked laws. Untick it to prepare the laws only: no "
                    "ESIA report is needed for that.")}
PART_LAWS_HELD = ("An ESIA report is compared with prepared laws, so the ticked laws are always prepared first. Untick "
                  "“Analyse the ESIA reports” to prepare the laws only.")
RUN_COLUMNS = {"regulation": ("Law", "Status"), "eia": ("ESIA report", "Status")}
NOTHING_TO_RUN = "Tick at least one of the two parts under “What to run”."
RUN_TIP = ("Runs what is ticked under “What to run”: prepares the ticked laws that are not ready yet and, when “Analyse the ESIA "
           "reports” is ticked, analyses each ticked ESIA report against them.")
LAWS_AGAIN = "Read the laws again"               # the two ticks beside "Run analysis", and the titles of the questions
ESIAS_AGAIN = "Analyse the ESIA reports again"
REDO = {"regulation": LAWS_AGAIN, "eia": ESIAS_AGAIN}
_RARELY = ("Rarely needed: a law or an ESIA report you add or replace is noticed by itself and shows as work to do in "
           "the table. ")
LAWS_AGAIN_TIP = _RARELY + "With the tick, the next run reads the ticked laws from the start. You are asked to confirm first."
ESIAS_AGAIN_TIP = (_RARELY + "With the tick, the next run does every step for the ticked ESIA reports again. You are asked to "
                   "confirm first.")
REDO_TIP = {"regulation": LAWS_AGAIN_TIP, "eia": ESIAS_AGAIN_TIP}


def redo_part_off(kind: str) -> str:
    return f"Tick “{PART[kind]}” under “{RUN_TITLE}” first."


REPORT_BOX = "Your organisation (on the report)"       # the box on Settings
REPORT_BOX_NOTE = "Which parts a report has, and in which order, is chosen on the Reporting setup tab."

# ------------------------------------------------------------------ the tab “Reporting setup”
REPORT_TAB = "Reporting setup"
PAGE_REPORTING = ("Set up the report",
                  "Which parts a report has and in which order they come: drag a part to move it, and untick it to "
                  "leave it out.",
                  "Every choice is stored at once. It holds for the reports written from then on.")
PARTS_BOX = "The report, part by part"
PART_FRONT = "Front page  ·  always first"
PART_LAST = "always last"
PART_UP, PART_DOWN, PART_STANDARD = "Move up", "Move down", "Standard setup"
PART_STANDARD_TIP = "Every part, in the standard order. The other choices stay as they are."
PARTS_HINT = ("A part with nothing to say, such as general duties where there are none, is not written. The method and "
              "limitations are in every report, and so is the note on an analysis that is not complete.")
CHOICES_BOX = "Choices, and what they take"
WHEN_ANALYSED = "When an ESIA has been analysed"
LOG_REPORTING = "Reporting setup changed"
COMPARE_UNDETERMINED = "Compare these requirements with the report too"
COMPARE_UNDETERMINED_ABOUT = ("Where it could not be decided whether a requirement applies, it is compared all the same and "
                              "listed apart. Without the tick it is only listed, and the analysis takes less time. "
                              "Comparisons already made are kept. This holds for the analysis, also when the part is "
                              "left out of the report.")
CHOICES_BUSY = "The two choices that change the analysis can be changed when the run has ended."
COST_WORKING = "Working out what this takes for what is ticked…"
COST_UNKNOWN = "What this takes could not be worked out."


PART_SHORT = {          # a line on each part in the list; the whole account is shown when the mouse rests on it
    "about": "What GRETA is, and how the report is read.",
    "overview": "The project as the ESIA report describes it.",
    "result": "The figures, and in words where they come from.",
    "findings": "What was compared: missing, partly addressed, covered.",
    "general": "Duties that apply whatever the report says. Listed only.",
    "aside": "What was judged not to concern the project, and why.",
    "undetermined": "For you to decide whether these requirements apply.",
    "method": "How the report was made, and what to be careful about.",
}


def part_row(number: int | None, key: str) -> str:
    """A line of the list of parts. `number`: its section number, None where it has none."""
    return f"{f'{number}   ' if number else ''}{PART_NAMES[key]}\n{PART_SHORT[key]}"


def part_fixed_last(number: int) -> str:
    return f"{number}   {PART_NAMES['method']}  ·  {PART_LAST}\n{PART_SHORT['method']}"


def cost_undetermined(esias: int, unscreened: int, seconds: float, spent: str) -> str:
    """Under the choice to compare the undetermined. `spent`: `seconds` in words."""
    if not esias:
        return "Tick an ESIA report on the Documents tab to see what this takes."
    if seconds >= 1:
        more = " More comes with the reports that are not screened yet." if unscreened else ""
        return f"For what is ticked now: about {spent} of the model's time is left for it.{more}"
    if unscreened:
        return f"What it takes is known once the screening (step {STEP_NUMBER['applicability']}) has been done."
    return "For what is ticked now: nothing is left to compare."


def cost_count(esias: int, pages: int, spent: str) -> str:
    """Under the choice to count what is on the pages."""
    if not esias:
        return "Tick an ESIA report on the Documents tab to see what this takes."
    if not pages:
        return "For what is ticked now: every page has been counted."
    return f"For what is ticked now: {_counted(pages, 'page')} to count, about {spent}."
COUNT_CONTENTS = "Count tables, maps and pictures in the ESIA reports"
COUNT_CONTENTS_TIP = ("The model that reads the documents is shown a picture of every page, one question a page, after the "
                      "analysis. It must be a model that can read pictures. The pictures go where the text goes: to the "
                      "address under Settings. The counts are printed in the report and change no finding.")


def counts_of(t: dict) -> str:
    """'492 tables, 40 maps, 39 photographs, 25 figures'"""
    return ", ".join(_counted(t.get(k, 0), word) for k, word in
                     (("tables", "table"), ("maps", "map"), ("photos", "photograph"), ("figures", "figure")))


def count_blind(model: str) -> str:
    return (f"Tables, maps and pictures were not counted: the model {model} did not read the test picture. Choose a "
            f"model that can read pictures for reading the documents, or turn the count off on the {REPORT_TAB} tab.")


def count_failed(model: str, error: str) -> str:
    return f"Tables, maps and pictures were not counted: the model {model} could not be asked about a picture. {error}"


def count_stopped(title: str, model: str, error: str) -> str:
    return (f"The count of tables, maps and pictures stopped at {title}: the model {model} could not be asked about a "
            f"page. {error} The analysis is complete. The pages counted so far are kept; run again for the rest.")


def count_log(title: str, t: dict, failed: int) -> str:
    text = f"Page contents ← {title}: {counts_of(t)}, on {_counted(t.get('counted', 0), 'page')}"
    return text + (f"; {_counted(failed, 'page')} could not be counted — run again to retry" if failed else "")


CONTENTS_HEADING = "What is on the pages of the ESIA report"
CONTENTS_COLUMNS = ("", "Number", "On pages")
CONTENTS_ROWS = (("tables", "Tables"), ("maps", "Maps"), ("photos", "Photographs"),
                 ("figures", "Figures: charts, diagrams and drawings"))


def contents_intro(model: str, counted: int, pages: int) -> str:
    whole = f"all {num(pages)} pages" if counted == pages else f"{num(counted)} of its {num(pages)} pages"
    return (f"The model {model} was shown a picture of {whole} and asked what is on each. The counts describe the form "
            f"of the report. They take no part in the findings and say nothing of its quality.")


CONTENTS_LIMITS = ("A table that runs over several pages counts on each of them, and forms and lists in annexes count as "
                   "tables. How far this has been tried: on 64 pages of three scanned impact assessments for hydropower "
                   "projects, labelled beforehand by one reader (an AI assistant), one model's counts of tables, maps, "
                   "photographs and figures agreed on 63. On 22 pages of three made-up reports that are not scanned, the "
                   "tables on each page were those the files' own layout shows; they hold no maps or pictures. It has "
                   "not been measured with other models or on other kinds of report.")


def page_share(on: int, counted: int) -> str:
    return f"{num(on)} ({round(100 * on / counted)} %)" if counted else "—"


PDF_EACH = "Write a PDF report for each ESIA when it has been analysed"
PDF_EACH_TIP = ("When an ESIA has been analysed, its report is written as a PDF in the reports folder. Without the tick "
                "you can still write the report from the Results tab.")


def reread_question(laws: int, esias_affected: int, now: bool = False) -> str:
    """Asked before laws are read again. `now`: the ticked ESIA reports are analysed in the same run."""
    them = "it" if laws == 1 else "them"
    text = (f"Read {n_laws(laws)} again from the start?\n\n"
            f"• What was found in {them} earlier is replaced by what is found this time.\n")
    if esias_affected:
        text += (f"• {n_esias(esias_affected)} analysed against {them} must be analysed again afterwards"
                 f"{'; those ticked are analysed in this run' if now else ''}.\n")
    return text + ("• It takes about as long as the first reading.\n\n"
                   "This is rarely needed: a law is read again by itself when its file changes.")


def reanalyse_ticked_question(esias: int, laws: int, laws_again: bool = False, others: int = 0) -> str:
    """Asked before the ticked ESIA reports are analysed again, from the Analysis tab. `laws_again`:
    the ticked laws are read again in the same run; `others`: reports not ticked that rest on them."""
    one = esias == 1
    about = (f"The laws are read again first, and what was found in them earlier is replaced too." if laws_again else
             "The laws are not read again; a ticked law that has not been read yet is read first.")
    rest = (f"• {n_esias(others)} that {'is' if others == 1 else 'are'} not ticked must be analysed again afterwards, "
            f"because the laws are read again.\n" if others else "")
    return (f"Analyse {n_esias(esias)} again from the start?\n\n"
            f"• Every step is done again and the model is asked anew: what was found in the {'report' if one else 'reports'} "
            f"earlier is replaced by what is found this time.\n"
            f"• {'It is' if one else 'They are'} compared with the {n_laws(laws)} ticked on the Documents tab. {about}\n"
            f"{rest}"
            f"• It takes about as long as the first {'reading and analysis' if laws_again else 'analysis'}.\n\n"
            f"This is rarely needed: an ESIA is analysed again by itself when its file changes.")


ANALYSE_AGAIN = "Analyse again…"         # for one ESIA report, in the list a right-click on it opens


def reanalyse_question(laws: int) -> str:
    """Asked before one ESIA report is analysed again."""
    return ("Analyse this ESIA report again from the start?\n\n"
            "• Every step is done again and the model is asked anew: what was found in the report earlier is replaced "
            "by what is found this time.\n"
            f"• It is compared with the {n_laws(laws)} ticked on this tab. The laws are not read again; a ticked law "
            "that has not been read yet is read first.\n"
            "• It takes about as long as the first analysis.\n\n"
            "This is rarely needed: an ESIA is analysed again by itself when its file changes.")


# ---------------------------------------------------------------- Documents tab: the buttons
# One row under each list: adding documents to the left, and to the right what can be done with
# the document that is highlighted. A right-click on a document offers the same and, in addition,
# doing it again, which is rarely needed and has its place on the Analysis tab.
DOCUMENTS_HOW = ("Tick the documents to include. Add PDFs with the button under a list, or drag them into it. "
                 "Double-click a document to see what was read from it; right-click it for everything that can be "
                 "done with it.")
DOCUMENT_COLUMN = "       Document"       # room before it for the box that ticks every document
TICK_ALL_TIP = "Tick every document in the list, or none."
ADD_PDFS = "Add PDFs…"
ADD_PDFS_TIP = ("Choose PDF files. GRETA takes a copy into its working folder; the files you choose stay where they "
                "are. You can also drag PDF files into the list.")
VIEW = {"regulation": "View requirements…", "eia": "View commitments…"}
VIEW_TIP = "See what was read from the highlighted document. A double-click on the document does the same."
READ_AGAIN = "Read again…"               # for one law, in the list a right-click on it opens
RESCAN = "Rescan folders"                # in sight only when the lists wait for the user's yes
RESCAN_TIP = ("Looks through the two folders again and updates the lists. You are asked before anything GRETA has "
              "results for is taken off.")
NO_DOCUMENT_TIP = "Click a document in the list first."
# Nothing has been read from the highlighted document yet: the button that shows it is off, and
# says what to do. (title of the message a double-click gives, what to do)
NOT_READ = {"regulation": ("Not read yet", "This law has not been read yet. Tick it and press “Run analysis” on the "
                           "Analysis tab."),
            "eia": ("Not analysed yet", "Nothing has been read from this report yet. Tick it and press “Run analysis” "
                    "on the Analysis tab.")}

REMOVE = "Remove…"                      # the button under each list on the Documents tab
REMOVE_TITLE = "Remove the document"
REMOVE_RUNNING = "A document cannot be removed while an analysis is running. Wait until it has finished."


def trash_name(windows: bool) -> str:
    return "Recycle Bin" if windows else "Trash"


def remove_question(title: str, kind: str, there: bool, read: bool, used: int, trash: str) -> str:
    """Asked before a document is removed. `there` = its file is still in the folder; `read` =
    something has been read from it; `used` = ESIA reports with results that rest on this law."""
    law = kind == "regulation"
    what, folder = ("law", "regulations") if law else ("ESIA report", "eia")
    points = [f"The file is moved from GRETA's {folder} folder to the {trash}. If you added it with “Add PDFs…” "
              "or by dragging it in, it is a copy: the file you took it from stays where it is." if there else
              f"The file is no longer in GRETA's {folder} folder; the document is taken off the list."]
    if used:
        points.append(f"Its findings are taken out of the results of {used} ESIA report{'s' if used != 1 else ''}. "
                      f"{'They' if used != 1 else 'It'} must be analysed again, and the report"
                      f"{'s say' if used != 1 else ' says'} so until that is done.")
    elif read:
        points.append("What was read from it is discarded." if law else
                      "What was read from it, and its findings, are discarded.")
    if read:
        points.append("Reports already written stay in the reports folder.")
    return (f"“{title}”\n\nRemove this {what}?\n\n" + "\n".join("• " + p for p in points)
            + "\n\nTo leave it out of a run but keep it, untick it instead.")


REMOVE_ALL = "Remove all documents…"    # at the foot of the Documents tab while there are documents: to start afresh
REMOVE_ALL_TITLE = "Remove all documents"
REMOVE_ALL_TIP = ("Start afresh: every law and every ESIA report is taken out of GRETA, with everything read from them. "
                  "Settings, instructions, the log and reports already written stay.")
REMOVE_ALL_RUNNING = "The documents cannot be removed while an analysis is running. Wait until it has finished."


def remove_all_question(laws: int, esias: int, read: bool, trash: str) -> str:
    """Asked before every document is removed. `read` = something has been read from one of them."""
    what = " and ".join(x for x in ((n_laws(laws) if laws else ""), (n_esias(esias) if esias else "")) if x)
    points = [f"The files are moved from GRETA's regulations and eia folders to the {trash}. Files you added with "
              "“Add PDFs…” or by dragging them in are copies: the files you took them from stay where they are."]
    if read:
        points.append("Everything read from them, and every finding, is discarded. The Results tab is empty "
                      "afterwards.")
        points.append("Reports already written stay in the reports folder.")
    points.append("Settings, your own wording of the instructions and the log stay.")
    return (f"Remove all documents: {what}?\n\n" + "\n".join("• " + p for p in points)
            + "\n\nThis cannot be undone from GRETA; the files can be taken back from the " + trash + ".")


def removed_all_note(n: int, left: int, trash: str, stuck: int = 0) -> str:
    """The line under the lists after all documents were removed. `left` = files that could not be moved;
    `stuck` = files that were moved, whose entry could not be taken off the list."""
    if not (left or stuck):
        return f"All documents were removed ({_count(n, 'document')}). The files are in the {trash}."
    out = [f"{n - left - stuck} of {_count(n, 'document')} were removed."]
    if left:
        out.append(f"{left} could not be moved to the {trash} and are still listed.")
    if stuck:
        out.append(f"{stuck} could not be taken off the list, though the file is in the {trash}: press “{RESCAN}”.")
    return " ".join(out)


def log_removed_all(laws: int, esias: int) -> str:
    return f"All documents removed: {_count(laws, 'law')} and {_count(esias, 'ESIA report')}"


def removed_note(title: str, there: bool, trashed: bool, trash: str) -> str:
    """The line under the lists after a document was removed."""
    if not there:
        return f"“{title}” was removed from the list."
    return f"“{title}” was removed. " + (f"The file is in the {trash}." if trashed else "The file was deleted.")


def trash_failed(trash: str) -> str:
    return (f"The file could not be moved to the {trash}. This happens on some network and external disks, and "
            "when the file is open in another program.\n\nDelete the file for good instead? It cannot be undone.")


def delete_failed(why: str) -> str:
    return f"The file could not be deleted, so the document stays on the list. Close it if it is open.\n\n{why}"


def folders_note(added: int, changed: int, renamed: int, removed: int) -> str:
    """One line after the lists were updated because files changed in the folders."""
    parts = [f"{n} {word}" for n, word in ((added, "added"), (changed, "replaced"), (renamed, "renamed"), (removed, "removed")) if n]
    return ("The lists were updated: " + ", ".join(parts) + ".") if parts else ""


DEMO_ADD = "Add demonstration documents…"        # on the Documents tab while both lists are empty
DEMO_TITLE = "Demonstration documents"
DEMO_TIP = "Six laws and three ESIA reports about Atlantia, a country that does not exist, to try GRETA with."
DEMO_NOT_EMPTY = ("The folders regulations and eia hold documents already. The demonstration documents are only added "
                  "to an empty working folder, so that made-up laws are never compared with real reports.")


def demo_question(other_language: str | None = None) -> str:
    """Asked before the demonstration documents are added. `other_language`: the language chosen
    under Settings, when it is not English."""
    text = ("GRETA can add nine documents about Atlantia, an island state that does not exist: six laws and the impact "
            "assessments of a hospital, a hydropower dam and a gravel pit. They were written to try GRETA with, and "
            "nothing in them is real.\n\nThey are put in your working folder. Take them away with Remove… before you add "
            "documents of your own: every ticked ESIA is compared with every ticked law.")
    if other_language:
        text += (f"\n\nThe documents are in English, and Settings says {other_language}. Choose English there before "
                 "you run an analysis of them.")
    return text + "\n\nAdd them?"


FOLDERS_BUSY = "Files have changed in the folders. The lists are updated when the analysis has finished."
FOLDERS_GONE = ("Files that GRETA has results for were removed or replaced in the folders. "
                "Press Rescan folders to update the lists.")


def losses_question(gone: list[str], replaced: list[str]) -> str:
    """Asked before a scan discards what was read from documents whose file changed."""
    def names(titles):
        return "\n".join("• " + t for t in titles[:10]) + ("\n• …" if len(titles) > 10 else "")
    text = ""
    if gone:
        text += f"No longer in the folders:\n{names(gone)}\n\n"
    if replaced:
        text += f"Replaced by a different file:\n{names(replaced)}\n\n"
    return (text + "Update the lists? What was read from these documents is discarded; a replaced file is read "
            "again the next time you run.\n\nChoose No if the files are only away for a moment (an unplugged "
            "disk, a folder being moved).")


# ------------------------------------------------------------ scanned pages
# `r` below is pdf_text.reading(): {"pages", "typed", "scan", "ocr": [page numbers],
# "unsure": [...], "not_read": [...], "no_text", "by": the model that reads the scanned pages,
# '' when the program Tesseract does}. "Text recognition (OCR)" is the term used for the program.
def page_list(nums, limit: int = 14) -> str:
    """[20, 126, 127, 128, 130] → '20, 126–128, 130'; a very long list ends in 'and n more'."""
    runs: list[list[int]] = []
    for n in sorted(set(nums)):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    parts = [str(a) if a == b else f"{a}–{b}" for a, b in runs]
    if len(parts) > limit:
        parts = parts[:limit] + [f"and {sum(b - a + 1 for a, b in runs[limit:])} more"]
    return ", ".join(parts)


def _pages(nums) -> str:
    return ("page " if len(set(nums)) == 1 else "pages ") + page_list(nums)


UNSURE_WHY = "handwriting, a poor scan or a labelled drawing"

# A document is flagged when much of what is scanned in it could not be read. Of the pages that
# hold writing and are only a picture: at least this many, and this share, left out. Starting
# values, not measured.
POOR_PAGES = 3
POOR_SHARE = 0.2
POOR_FLAG = "⚠ poor reading"          # beside the status of a document in the lists


def poor(r: dict) -> tuple[int, int] | None:
    """(pages left out, scanned pages with writing) when a document's reading is poor, else None."""
    left, tried = len(r.get("unsure") or []), len(r.get("unsure") or []) + len(r.get("ocr") or [])
    return (left, tried) if left >= POOR_PAGES and left >= POOR_SHARE * tried else None


def poor_advice(by: str = "") -> str:
    other = "another model, or Tesseract," if by else "a model that reads pictures"
    return (f"Try {other} under Settings, “Scanned pages”, or check the pages by hand. "
            f"Handwriting is seldom read by any of them.")


def poor_reading(title: str, r: dict) -> str:
    """The flag raised before and during a run ('' = the reading is not poor)."""
    got = poor(r)
    if not got:
        return ""
    return (f"Poor reading of “{title}”: {got[0]} of {got[1]} scanned pages with writing could not be read "
            f"reliably and are left out ({_pages(r['unsure'])}). Much may be missing from the analysis. "
            f"{poor_advice(r.get('by') or '')}")


def _dur(sec: float) -> str:
    """'8 seconds', '1 minute', '12 minutes' — a rough duration in words."""
    if sec < 90:
        n = max(1, round(sec))
        return f"{n} second{'' if n == 1 else 's'}"
    n = round(sec / 60)
    return f"{n} minute{'' if n == 1 else 's'}"


def reading_lines(r: dict, what: str = "report") -> list[str]:
    """What was read of a document, as sentences. Empty when every page is typed text."""
    out, by = [], r.get("by") or ""
    n = len(r["ocr"])
    if n and by:
        out.append(f"{_count(n, 'scanned page')} {'was' if n == 1 else 'were'} read by the model {by}: {_pages(r['ocr'])}. "
                   f"Each was read twice and is used because the two readings agreed; a word they did not agree on "
                   f"is shown as [?]. A model can still write a word that is not on the page, so check a finding "
                   f"that rests on {'this page' if n == 1 else 'one of these pages'} against the page itself.")
    elif n:
        out.append(f"{_count(n, 'scanned page')} {'was' if n == 1 else 'were'} read by text recognition (OCR): "
                   f"{_pages(r['ocr'])}.")
    n = len(r["unsure"])
    if n:
        how = (f"text that the model did not read the same way twice ({UNSURE_WHY})" if by else
               f"text that could not be read reliably ({UNSURE_WHY})")
        out.append(f"{_count(n, 'page')} {'holds' if n == 1 else 'hold'} {how} and {'was' if n == 1 else 'were'} "
                   f"left out: {_pages(r['unsure'])}. Check {'it' if n == 1 else 'them'} by hand.")
    n = len(r["not_read"])
    if n:
        why = (f"the model {by} has not read {'it' if n == 1 else 'them'}" if by else
               "no text recognition program is installed")
        out.append(f"{_count(n, 'scanned page')} {'was' if n == 1 else 'were'} not read, because {why}: "
                   f"{_pages(r['not_read'])}.")
    if out and r["no_text"]:
        n = r["no_text"]
        out.append(f"{_count(n, 'page')} {'has' if n == 1 else 'have'} no running text (pictures, maps, drawings "
                   f"or blank pages).")
    if out:
        out.insert(0, f"The {what} has {_count(r['pages'], 'page')}; {r['typed'] + r['scan']} of them have their text "
                      f"in the file itself.")
    return out


def unread_caveat(r: dict) -> str:
    """For the front of a report when part of the ESIA could not be read: what that means."""
    miss = sorted(set(r["unsure"]) | set(r["not_read"]))
    if not miss:
        return ""
    one = len(miss) == 1
    got = poor(r)
    flag = (f"Poor reading: {got[0]} of {got[1]} scanned pages with writing could not be read reliably. Much may "
            f"be missing from this analysis. ") if got else ""
    return (flag + f"{_count(len(miss), 'page')} of the report could not be read ({_pages(miss)}): scanned text that is "
            f"handwritten, poorly scanned or was not put through text recognition. A commitment, permit or approval "
            f"that appears only there is not in this analysis. Check {'that page' if one else 'those pages'} by hand "
            f"before concluding that something is missing.")


def model_read_note(r: dict) -> str:
    """For the front of a report when a model read scanned pages: what that means."""
    if not (r.get("by") and r["ocr"]):
        return ""
    one = len(r["ocr"]) == 1
    return (f"{_pages(r['ocr']).capitalize()} of the report {'is a scan' if one else 'are scans'} read by the model "
            f"{r['by']}. A model can write a word that is not on the page: where a finding rests on "
            f"{'that page' if one else 'one of those pages'}, check it against the page itself.")


# ------------------------------------------------- text that cannot be seen on the page (pdf_text.unseen)
UNSEEN_MARK = "quote not visible"                     # the mark on a finding that quotes such text
UNSEEN_PLACE = "not visible on the page"              # beside the page of the quotation
UNSEEN_WAYS = "it is white, switched off, covered, cut off, or too small to read"


def unseen_warning(title: str, pages: list) -> str:
    """For the warnings before a run and for its log."""
    one = len(pages) == 1
    return (f"“{title}” holds text that cannot be seen on {_pages(pages)}: {UNSEEN_WAYS}. GRETA reads it like the rest "
            f"of the text. Look at {'that page' if one else 'those pages'} before relying on anything from "
            f"{'it' if one else 'them'}.")


def unseen_caveat(pages: list, marked: int) -> str:
    """For the front of a report and the Results tab; '' when the ESIA holds no such text.
    `marked`: how many findings quote it."""
    if not pages:
        return ""
    one = len(pages) == 1
    out = (f"{_pages(pages).capitalize()} of the report {'holds' if one else 'hold'} text that cannot be seen on the "
           f"page: {UNSEEN_WAYS}. GRETA read it like the rest of the text, so a finding can rest on words a reader of "
           f"the report never meets. Look at {'that page' if one else 'those pages'}.")
    if marked:
        out += (f" {_count(marked, 'finding')} {'quotes' if marked == 1 else 'quote'} such text and "
                f"{'is' if marked == 1 else 'are'} marked “{UNSEEN_MARK}”.")
    return out


# ------------------------------------------------- requirements looked up in the report's text
WORDS_LABEL = "Search words"
WORDS_SAVE, WORDS_RESET = "Save words", "GRETA's own words"
WORDS_NOT_YET = "Made when the law is next prepared"
WORDS_ABOUT = ("The places of a report that deal with this requirement are found by these words and by the "
               "requirement's own. Separate them with commas. A word is found inside longer words, so short stems "
               "work best.")


def words_state(own: bool) -> str:
    return "These words are your own." if own else "These words were made by GRETA."


def words_saved(used: int, left: list[str]) -> str:
    out = (f"Saved: {_count(used, 'search word')}." if used else
           "Saved without search words: the requirement is looked up by its own words only.")
    if left:
        out += f" Left out (shorter than three characters, or too many): {', '.join(left[:6])}{' …' if len(left) > 6 else ''}."
    return out + " It takes effect at the next run. Reading the law again undoes it."


WORDS_BACK = ("GRETA makes the search words again when the law is next prepared; answers kept from before are reused.")


def checked_by(method: str | None) -> str:
    """How one finding was arrived at, in the findings table of the report."""
    return "looked up in the report's text" if method == "report" else "compared with commitments"


def own_choices(methods: int, words: int) -> str:
    """Method section: how many findings rest on a choice of the reviewer's own."""
    parts = []
    if methods:
        parts.append(f"how {_count(methods, 'requirement')} {'is' if methods == 1 else 'are'} checked")
    if words:
        parts.append(f"the search words of {_count(words, 'requirement')}")
    return f"The reviewer chose {' and '.join(parts)}." if parts else ""


# How far GRETA's two ways of checking have been tried. To be rewritten when something new is measured.
def tried(language: str, name: str, looked: int, compared: int, guidance: bool = False) -> list[str]:
    """Method section: what is and is not known about how right the findings are. `language` is
    the code of the language the documents were read as, `name` its name; `guidance`: a guideline
    or a standard was among the documents of the review."""
    out = []
    if looked:
        text = ("Looking requirements up in a report's own text has been tried only on eight Norwegian licence "
                "applications for small hydropower plants (public documents, used only to build and try the method), "
                "against one list of twenty requirements, in November 2026. "
                "The right answers were noted by an AI assistant and not checked by a reviewer. In those trials some "
                "matters that were there were reported missing, and some that were not there were reported covered. ")
        text += ("It has not been measured for other subjects, or for requirements taken from the text of a law."
                 if language == "nb" else
                 f"It has not been measured for documents in {name}, for other subjects, or for requirements taken from "
                 f"the text of a law.")
        out.append(text)
    if compared > looked:
        out.append("The comparison of requirements with commitments has not been measured against a reviewer's "
                   "judgement.")
    if guidance:
        out.append("The reading of guidelines and standards has not been measured: neither what is taken from such "
                   "a document, nor how it is sorted and compared, which is done as for a law.")
    return out


def looked_caveat(numbers: dict | None = None) -> str:
    """For the report: what "covered" and "missing" mean of a requirement about what it must contain."""
    return ("Where a requirement asks what the report must contain, “covered” means that a passage of the report "
            "deals with the matter, not that it is dealt with well enough. Read the quoted passage: it can fail to "
            "show the matter, also where the finding is not marked “check quote”. “Missing” means that the passages "
            "found did not hold it; the pages looked at are given, and the matter can stand elsewhere in the report "
            f"or in an annex that was not read. {section(numbers, 'method').capitalize()} says how little this has "
            "been tried.")


LOOKED_CAVEAT = looked_caveat()


CHECK_QUOTE = "check quote"              # the mark on a finding whose quote was doubted


def quote_doubted(rationale: str, why: str) -> str:
    why = f" ({why.rstrip('.')})" if why else ""
    return f"{rationale} Check the quote: asked about by itself, it was judged not to show the matter{why}.".strip()


def doubt_note(n: int) -> str:
    if n == 1:
        return (f"1 finding is marked “{CHECK_QUOTE}”: asked about by itself, the quoted passage was judged not to show "
                f"the matter. Read it first.")
    return (f"{n} findings are marked “{CHECK_QUOTE}”: asked about by itself, the quoted passage was judged not to show "
            f"the matter. Read these first.")


ONLY_LAW_WORDS = "The only sentence offered as showing this repeats the wording of a law."
LAW_WORDS_SINCE = ("This analysis is out of date. At least one finding rests on a sentence that only repeats the wording "
                   "of a law, which is no longer used as evidence. Run the analysis again before relying on this report.")


def law_words_left_out(n: int) -> str:
    """For the log of a run."""
    if n == 1:
        return "1 statement only repeats the wording of a law and is not used as evidence"
    return f"{n} statements only repeat the wording of a law and are not used as evidence"


def law_words_note(pages: list) -> str:
    """Method section: statements of the report that are a law's own words. `pages`: one per statement."""
    if not pages:
        return ""
    one = len(pages) == 1
    return (f"{_count(len(pages), 'statement')} taken from the report {'repeats' if one else 'repeat'} the wording of a "
            f"law ({_pages(pages)}). A report that quotes a law has promised nothing by it, so "
            f"{'it is' if one else 'they are'} not used as evidence. Only the laws added to GRETA are recognised, and "
            "only when they are quoted nearly word for word.")


def quote_not_checked(rationale: str) -> str:
    return f"{rationale} (The quoted passage could not be checked a second time.)".strip()


PART_FOUND = " — Yet part of the matter may be in the report"      # added to the reason of a requirement set aside


def part_found(page: int) -> str:
    return f"{PART_FOUND}: see page {page}."


def back_after_all(reason: str, quote: str, page: int) -> str:
    """The reason of a requirement the screening set aside and the report's own words brought back."""
    why = f" ({reason.rstrip('.')})" if reason else ""
    short = quote if len(quote) <= 160 else quote[:158].rsplit(" ", 1)[0] + "…"
    return (f"Set aside at first by the description of the project{why}, but the report says “{short}” (p.{page}), "
            "so it is not set aside.")


def looked_again(n: int, back: int) -> str:
    """A line of a run."""
    return (f"{n} set aside {'was' if n == 1 else 'were'} looked at again in the report's text: {back} "
            f"{'concerns' if back == 1 else 'concern'} the project after all")


def found_though_screened(rationale: str, reason: str) -> str:
    reason = f" ({reason.rstrip('.')})" if reason else ""
    return (f"{rationale} Listed although the screening judged that it does not apply{reason}: the report deals "
            f"with it.").strip()


def looked_statuses(c: dict) -> str:
    """What the three statuses mean when every requirement was looked up in the report's text."""
    return (f"Covered ({c['covered']}): a passage of the report holds what the requirement asks for. "
            f"Partial ({c['partial']}): only part of it was found. Missing ({c['missing']}): the passages looked at did "
            f"not hold it; each one is a question to the proponent rather than proof of non-compliance.")


def compared_how(compared: int, looked: int, commitments: int) -> str:
    """The last sentence on where the total comes from."""
    if not looked:
        return f"Each of the {compared} was compared with the {commitments} commitments extracted from the report."
    if looked == compared:
        return (f"Each of the {compared} asks what the report must contain, and was looked up in the report's own text.")
    return (f"Of the {compared}, {compared - looked} were compared with the {commitments} commitments extracted from "
            f"the report, and {looked}, which ask what the report must contain, were looked up in its own text.")


def looked_method(n: int) -> str:
    what = "the 1 requirement" if n == 1 else f"each of the {n} requirements"
    return (f"For {what} about what the report must contain, step {STEP_NUMBER['gap']} searched the report's own text instead: short "
            f"passages were ranked by search words made from the requirement, and the best, followed by the next best "
            f"when the matter was not found whole, were judged by the model. A quote that was to show a matter covered "
            f"was then asked about by itself; where the answer was that it does not show it, and no better passage was "
            f"found, the finding is marked “check quote”. A requirement about content that the screening judged not to apply was "
            f"searched for too, unless its whole law was set aside; it is listed among the findings only when the report "
            f"was found to hold it whole, and where only part was found the page is given with the reason for setting it "
            f"aside.")


def looked_on(pages: list[int]) -> str:
    """The "ESIA says" cell of a requirement looked up in the report and not found."""
    return f"— (looked at {_pages(pages)})" if pages else "—"


METHOD_LABELS = {"promise": "Commitments", "report": "The report's text"}
METHOD_COLUMN = "Compared with"
METHOD_CHANGE = {"promise": "Look it up in the report's text instead", "report": "Compare with commitments instead"}
METHOD_ABOUT = ("“Compared with” says how a requirement is checked. A duty to do something is compared with the "
                "commitments of a report. A requirement about what the report must contain is looked up in the "
                "report's own text. GRETA decides when it prepares the law; select a row to change it.")
METHOD_BUSY = "How a requirement is compared cannot be changed while an analysis is running."


def method_changed(method: str) -> str:
    what = "looked up in the report's text" if method == "report" else "compared with the commitments"
    return (f"The requirement is now {what}. It takes effect at the next run, which prepares the law and compares "
            f"the reports again; answers kept from before are reused. Reading the law again undoes the choice.")


def scanned_laws_note(titles: list[str]) -> str:
    if not titles:
        return ""
    one = len(titles) == 1
    return (f"The text of {'this law' if one else 'these laws'} was produced by text recognition when the paper was "
            f"scanned: {'; '.join(titles)}. Such text has occasional misread letters, so a quote from "
            f"{'it' if one else 'them'} may differ slightly from the printed law.")


def ocr_log(title: str, r: dict, just_read: int) -> str:
    """One line in the run log after the scanned pages of a document were read."""
    by = r.get("by") or ""
    parts = [f"{len(r['ocr'])} read by {'the model ' + by if by else 'text recognition'}"]
    if r["unsure"]:
        how = "were not read the same way twice" if by else "could not be read reliably"
        parts.append(f"{len(r['unsure'])} {how} ({_pages(r['unsure'])})")
    rest = just_read - len(r["ocr"]) - len(r["unsure"])
    if rest > 0:
        parts.append(f"{rest} {'is a picture or map' if rest == 1 else 'are pictures or maps'}")
    return f"Scanned pages ← {title}: " + "; ".join(parts)


def ocr_missing(title: str, n: int, lacks: str = "") -> str:
    """`lacks`: the language the program is there but has no data for ('' = the program is not there)."""
    why = (f"has no language data for {lacks}" if lacks else "is not installed")
    return (f"“{title}”: {_count(n, 'scanned page')} cannot be read, because the text recognition program Tesseract "
            f"{why}. What is on {'it' if n == 1 else 'them'} is not analysed (see Help, “Scanned pages”).")


def model_blind(title: str, n: int, model: str) -> str:
    return (f"“{title}”: {_count(n, 'scanned page')} cannot be read, because the model {model} did not read the test "
            f"picture it was shown. Choose a model that can read pictures, or Tesseract, under Settings, "
            f"“Scanned pages”. What is on {'the page' if n == 1 else 'the pages'} is not analysed.")


def ocr_waiting(title: str, n: int, whole: bool, by: str = "", seconds: float = 0.0) -> str:
    """Before the first run: pages that will be read when the run starts — by text
    recognition, or by the model `by`, which takes `seconds`."""
    who = f"the model {by}" if by else "text recognition (OCR)"
    took = f", which takes about {_dur(seconds)}" if by and seconds else ""
    if whole:
        return (f"“{title}” is a scanned document. It is read by {who} when the run starts{took}; "
                f"its share of the rest of the time is known after that.")
    left_out = f"The reading is in the estimate; what {'it adds' if n == 1 else 'they add'} to the later steps is not."
    return f"“{title}”: {_count(n, 'scanned page')} will be read by {who} when the run starts{took}. {left_out}"


def ocr_unsure(title: str, pages: list[int], by: str = "") -> str:
    how = "the model did not read the same way twice" if by else "could not be read reliably"
    return (f"“{title}”: {_pages(pages)} {how} ({UNSURE_WHY}) and "
            f"{'is' if len(pages) == 1 else 'are'} left out. Check {'it' if len(pages) == 1 else 'them'} by hand.")


NO_TEXT = ("“{title}” has no readable text (a damaged or password-protected PDF, or a scan that could not be "
           "read) and will be skipped.")
NO_TEXT_NO_OCR = ("“{title}” has no readable text. If it is a scanned document, it can be read once the text "
                  "recognition program Tesseract is installed (see Help, “Scanned pages”). It is skipped for now.")
SCAN_TIP = ("The text of this document was produced by text recognition when the paper was scanned. "
            "Expect occasional misread letters in quotes.")


def reading_tip(r: dict) -> str:
    """Tooltip for a document in the lists: how its pages were read ('' = all typed text)."""
    return " ".join(reading_lines(r, "document")[1:])


def ocr_status(engine: str, carried: bool = False, program: str = "", language: str = "", data: str = "") -> str:
    """Settings page: is the text recognition program there, and can it read the language of the
    documents? `carried`: it is part of this app. `program`: its name when it is there but lacks
    the data (`data`, as in "nor", for the file nor.traineddata) for `language`."""
    if engine:
        return (f"{engine} {'comes with GRETA' if carried else 'is installed'}"
                f"{' and reads ' + language if language and language != 'English' else ''}. "
                "Scanned pages are read automatically at the start of a run.")
    if program:
        how = ("This copy of GRETA does not carry it" if carried else
               f"Put the file {data}.traineddata (from github.com/tesseract-ocr/tessdata_fast) into the tessdata folder "
               f"of Tesseract and start GRETA again")
        return (f"{program} {'comes with GRETA' if carried else 'is installed'}, but has no language data for {language}, "
                f"so scanned pages are skipped. {how}, or let a model read the scanned pages.")
    return ("Not installed, so scanned pages are skipped. Install Tesseract (macOS: “brew install tesseract”; "
            "Windows and Linux: see Help, “Scanned pages”) and start GRETA again.")


# The choice on the Settings page: who reads the scanned pages. Shown under the choice.
READER_LABELS = {"tesseract": "Tesseract – text recognition on this computer",
                 "model": "A model that can read pictures"}
OCR_SAME = "The model that reads the documents"      # first in the list of models for scanned pages
OCR_RECOMMENDED = "  – made for reading pages"
OCR_MODEL_PLACEHOLDER = "choose a model, or write its name"


def reader_to_get(model: str) -> str:
    """Said when Ollama lacks the small model made for reading pages."""
    return (f"A small model made for reading pages can be fetched with the command “ollama pull {model}”. "
            f"Then press “Fetch model list”.")
READER_HINT = {        # a few points each, shown as a short list
    "tesseract": ("A free program on this computer: a second or two per page, and nothing is sent anywhere.",
                  "It says how sure it is of every word, so a page is used only when the reading is reliable.",
                  "It reads clearly scanned, typed text well. It does not read handwriting, and it usually leaves "
                  "out filled-in forms and poor scans; the report lists those pages. A good first choice."),
    "model": ("Reads clearly scanned, typed pages about as well as Tesseract, and also some pages Tesseract leaves "
              "out: text in two languages, weaker scans, printed forms.",
              "Reads handwriting fluently but not reliably: names and numbers come out differently each time.",
              "A model does not say how sure it is. Every page is therefore read twice and used only when the two "
              "readings agree; a word they disagree on is shown as [?]. The report names the pages a model read.",
              "Some seconds per page. A picture of each scanned page goes to the address under “Language model "
              "connection”: use a model on your own computer for confidential documents."),
}
READER_CHANGE = ("Changing this does not discard anything. Reports with scanned pages are analysed again the next "
                 "time they are run, because their text will have changed; the time estimate shows it.")


def reader_model_status(model: str, sees: bool | None, same: bool, secs: float = 0.0, measured: bool = False) -> str:
    """Settings page: can the model chosen for scanned pages read pictures? `sees` is what
    the model server says about it (None = it does not say)."""
    if not model:
        return ("No model is chosen yet. Choose the model that reads the documents above, or name another one here."
                if same else "Name the model that is to read the scanned pages.")
    speed = f" About {_dur(2 * secs)} per page here (each page is read twice)." if measured and secs else ""
    if sees is True:
        return f"{model} can read pictures.{speed} “Test reading” shows it a test picture."
    if sees is False:
        return (f"{model} cannot read pictures, so it cannot read scanned pages. Choose another model"
                f"{'' if same else ' here'}, or Tesseract.")
    return f"Whether {model} can read pictures is not known in advance. Press “Test reading” to find out.{speed}"


def reader_test(ok: bool, model: str, secs: float, said: str = "") -> str:
    if ok:
        return f"{model} read the test picture correctly, in {_dur(secs)}."
    said = " ".join((said or "").split())[:80]
    return (f"{model} did not read the test picture" + (f" (it answered: “{said}”)" if said else " (it gave no answer)") +
            ". It cannot be used for scanned pages. Choose another model, or Tesseract.")


NO_FOLDER_TITLE = "GRETA cannot use its working folder"


def no_working_folder(folder: str, error: str, in_documents: bool) -> str:
    """Said at the start when the folder for laws, reports and results cannot be made or written
    to. On a Mac the usual reason is the answer "Don't Allow" to the system's question about the
    Documents folder, and the way back is not obvious."""
    text = (f"GRETA keeps the laws, the ESIA reports and its results in\n{folder}\n\n"
            f"and cannot make or use that folder ({error}).")
    if in_documents:
        text += ("\n\nOn a Mac: open System Settings, Privacy & Security, Files and Folders, find GRETA "
                 "and switch on Documents Folder. Then start GRETA again.")
    return text


OPEN_WORKING_FOLDER = "Open working folder"

LOGO_NOT_A_PICTURE = "GRETA could not read this file as a picture. Choose a PNG or JPG file."


def logo_note(name: str, found: bool) -> str:
    """Beside the logo on the Settings tab: where it is kept. `name` is what the settings say
    (empty: no logo), `found` whether the file is there."""
    if not name:
        return "No logo. The reports are made without one."
    if not found:
        return f"The logo is no longer where it was ({name}). Choose it again."
    return ("GRETA keeps its own copy of the logo in the working folder, so the file you chose it from can be moved "
            "or deleted. It is in use at once: “Save settings” is not needed for it.")


def kept_with(folder: str) -> str:
    """The service that keeps a copy of this folder elsewhere, as far as the path shows it; else ''.
    Windows often keeps a user's Documents folder in OneDrive."""
    found = re.search(r"(?:^|[\\/])(OneDrive(?: - [^\\/]+)?)(?=[\\/]|$)", folder)   # "OneDrive", "OneDrive - Agency"
    return found.group(1) if found else ""


def working_folder_line(folder: str) -> str:
    """Foot of the Documents tab: where the user's work is. Always in sight."""
    text = f"Your documents, the results, the reports and your settings are kept in the working folder:  {folder}"
    if kept_with(folder):
        text += f"  ({kept_with(folder)} keeps a copy of this folder.)"
    return text


ABOUT_TITLE = "About GRETA"
ABOUT_NAME = "Gap and Risk Evaluation Tool for environmental Assessments"
ABOUT_FOLDER = "Licences and source code"
ABOUT_LICENCE, ABOUT_WORK = "Licence", "Where your work is kept"     # the pages that have a button of their own
ABOUT_HELP = "How to use GRETA is explained on the Help tab."
OPEN_HELP = "Open Help"

# About is a few pages the user clicks through. A page is (title, lead, sections): the lead is the
# one thing to take away from the page, and a section is (heading, paragraph).
Page = tuple[str, str, list[tuple[str, str]]]


def about_disclaimer() -> Page:
    """First, because it decides how everything GRETA shows is to be read."""
    return ("Disclaimer",
            "GRETA supports a review. It does not replace the reviewer's judgement, and it is not legal advice.",
            [("The findings can be wrong",
              "The findings are produced by an AI language model and can be wrong in both directions: a requirement "
              "may be reported as missing although the ESIA answers it, and as covered although it does not. Every "
              "finding cites the law and the page in the ESIA so that it can be checked. Check a finding before you "
              "rely on it."),
             ("No warranty",
              "GRETA comes with no warranty, to the extent the law permits."),
             ("An independent project",
              "GRETA is written by Ragnvald Larsen and published through Mindland Consulting. Responsibility for "
              "the tool and its errors rests with the author.")])


def about_licence(copyright: str, source: str, built: bool) -> Page:
    """Whose GRETA is, under what licence, and where the licences and the source code are. A built
    app carries PyMuPDF and Qt inside it; their licences (AGPL, LGPL) require that the person
    using the app can see this."""
    if built:
        sections = [
            ("What this app contains",
             "This app also contains free software written by others: PyMuPDF with MuPDF (Copyright Artifex Software, "
             "Inc.; GNU Affero General Public License, version 3), Qt and PySide6 (Copyright The Qt Company Ltd. and "
             "other contributors; GNU Lesser General Public License, version 3), Tesseract (Apache License 2.0), "
             "Python and a number of smaller libraries."),
            ("The app as a whole",
             "Because PyMuPDF is part of it, the app as a whole is passed on under the GNU Affero General Public "
             "License, version 3. You may use it, copy it and pass it on under that licence, and you have a right to "
             "the source code of all of it."),
            ("The source code and the licence texts",
             f"The source code of GRETA, exactly as this app was built from it, is inside the app, together with the "
             f"text of every licence and a list of where the source code of the other parts is found: press "
             f"“{ABOUT_FOLDER}” below and read NOTICE.txt. The source code is also kept at {source}.")]
    else:
        sections = [
            ("Started from its code",
             "Started from its code, GRETA uses PyMuPDF (GNU Affero General Public License, version 3) and Qt with "
             "PySide6 (GNU Lesser General Public License, version 3) as they are installed on this computer. "
             "GRETA's licence is the file LICENSE beside the code."),
            ("The source code", f"The source code is kept at {source}.")]
    sections.append(("The guide and the demonstration documents",
                     "The guide under Help, the demonstration documents about Atlantia and GRETA's icon are under the "
                     "Creative Commons Attribution 4.0 International licence (CC BY 4.0, "
                     "creativecommons.org/licenses/by/4.0). You may copy them, pass them on and build on them for any "
                     "purpose, as long as you give credit, link to the licence and say whether you changed anything."
                     + (" Its text is in the same folder, CC-BY-4.0.txt." if built else "")))
    return (ABOUT_LICENCE, f"{copyright}. GRETA's own source code is free software under the MIT licence.", sections)


def about_work(folder: str, built: bool) -> Page:
    """Where the user's work is, what of it goes elsewhere, and that a built app holds none of it.
    The paragraph that is the folder and nothing else is shown as a path."""
    sections = [
        ("The working folder", folder),
        ("What it holds",
         "The laws and the ESIA reports you added, what GRETA has read and worked out, the finished reports and "
         "your settings (with the API key, if you entered one).")]
    if kept_with(folder):
        sections.append((f"A copy in {kept_with(folder)}",
                         f"The folder lies in {kept_with(folder)}, which keeps a copy of it outside this computer: "
                         "bear that in mind for confidential documents."))
    sections.append(("What is sent to the language model",
                     "The text of your documents is sent to the service you set up on the Settings tab. Use a model "
                     "on your own computer for material that must not leave it."))
    if built:
        sections.append(("Not inside the app",
                         "Nothing of your work is inside the app: installing a new version or removing the app "
                         "leaves the folder as it is. To remove your work, delete the folder."))
    return (ABOUT_WORK,
            "Your documents, the results, the reports and your settings are kept in one working folder on this "
            "computer.", sections)


def about_behind(contact: str) -> Page:
    """Last, and in a lighter voice: why GRETA has its name, and that nothing is promised about
    what comes next. Then that GRETA is never sold, and where the author can be asked a question.
    Nothing is offered for payment here, neither advice nor courses: do not add it without
    asking the author."""
    return ("Behind GRETA",
            "GRETA was made as a test of an idea, and is shared as it is.",
            [("Why the name",
              f"GRETA stands for {ABOUT_NAME}. An acronym is seldom a coincidence: let us say that this one is a "
              "tribute to those who say outright what they mean, without compromise."),
             ("Further development",
              "Nothing is promised about further development. GRETA may grow, and it may stay as it is."),
             ("Free, and not for sale",
              "GRETA is free software. It is not sold: nobody pays for it, or for the right to use it."),
             ("Questions",
              f"Questions about GRETA are welcome. The author, Ragnvald Larsen, can be reached on LinkedIn "
              f"({contact}).")])


def about_pages(copyright: str, source: str, contact: str, built: bool, folder: str) -> list[Page]:
    """The pages of About, in the order they are shown."""
    return [about_disclaimer(), about_licence(copyright, source, built), about_work(folder, built),
            about_behind(contact)]


def page_text(page: Page) -> str:
    """Everything a page says, as one text."""
    title, lead, sections = page
    return " ".join([title, lead] + [part for section in sections for part in section])


# ------------------------------------------------------------------ instructions
# What the model is told at each step, in GRETA's words or the user's own. The way in is a box on
# the Settings tab, which says what a prompt is: the one place GRETA uses that word, because it is
# the word a user who knows language models looks for. The window it opens says "instruction".
INSTRUCTIONS_TITLE = "Prompts (language model instructions)"
INSTRUCTIONS_OPEN = "View and change the instructions…"
INSTRUCTIONS_INTRO = ("Every time GRETA asks the language model something, it gives it an instruction: what to look "
                      "for and how to judge. Here you can read each instruction and put it in your own words, for "
                      "instance to adapt GRETA to a particular subject or field. GRETA's standard wording can always "
                      "be brought back.")


def instructions_about(n: int) -> list[str]:
    """The box on the Settings tab: what a prompt is, in a few words, and what changing one is for."""
    return [f"A prompt is the instruction a language model is given together with the text it is to read: what to "
            f"look for, and how to judge. GRETA has {n} of them, one for each kind of question it asks the model.",
            "This is where you adapt GRETA to a particular subject or field, such as mining, hydropower or "
            "biodiversity: read the instructions, and put any of them in your own words. Your wordings can be saved "
            "as a set and exchanged with others. GRETA's standard wording can always be brought back."]
PHASE_LAWS, PHASE_ESIA = "Preparing the laws", "Analysing an ESIA"
INSTRUCTION = {     # key → (name, the step it is used in, what it decides)
    "requirements": ("Requirements from the laws", "requirements",
                     "What counts as a legal requirement when a law is read, and how it is noted."),
    "guidance": ("Provisions of guidelines and standards", "requirements",
                 "What a guideline or a standard asks of a project and of its assessment. It is used for the "
                 "documents you have marked as a guideline or standard on the Documents tab; they are read in full."),
    "scope": ("Duties an ESIA should answer", "scope",
              "Which requirements an ESIA report can be expected to answer, and which lie outside it, such as fees "
              "and formalities."),
    "general": ("General duties", "scope",
                "Which duties no ESIA report answers, such as obeying an order if one is issued. The report lists "
                "them together."),
    "method": ("How a requirement is compared", "scope",
               "Whether a requirement is met by what the proponent does, and so compared with the commitments, or "
               "by what the report itself holds, and so looked up in its text."),
    "terms": ("Search words", "scope",
              "The words by which the places of a report that deal with a requirement are found."),
    "commitments": ("Commitments from the ESIA", "commitments",
                    "What counts as a promise, or as a statement that something is already in place, when an ESIA "
                    "report is read."),
    "facts": ("Project facts", "facts",
              "The basic facts taken from the opening pages: name, proponent, place, area and dates."),
    "profile": ("Project characteristics", "facts",
                "The description of the project that decides which requirements apply: water, wastewater, land, "
                "protected areas and more."),
    "summary": ("Project summary", "summary", "How the short summary of the project is written."),
    "laws": ("Laws that apply", "applicability",
             "Which whole laws are set aside because they govern something the project does not involve."),
    "applicability": ("Requirements that apply", "applicability",
                      "Whether a requirement applies to this project, judged on the project's characteristics."),
    "aside": ("What is set aside, looked at again", "applicability",
              "Whether a requirement the screening set aside concerns the project after all, judged on passages "
              "of the report itself."),
    "gap": ("Comparison (gap analysis)", "gap",
            "How the model judges whether what the report says answers a requirement: covered, partial or "
            "missing. It judges the substance, not the wording."),
    "find": ("What the report contains", "gap",
             "How the model judges whether passages of the report hold what a requirement asks the report to "
             "contain."),
    "check": ("Does the quote show it", "gap",
              "A second question about each passage quoted as showing that the report contains a matter: whether "
              "it does show it."),
}
LAW_INSTRUCTIONS = ("requirements", "guidance", "scope", "general", "method", "terms")
INSTRUCTION_KEEP = ("This sentence tells the model in which form to answer. GRETA reads the answer by it, so it must "
                    "stay exactly as it is:")
INSTRUCTION_BACK = "Going back to a wording used before costs little: the answers it gave are kept."
INSTRUCTIONS_BUSY = "An analysis is running. The instructions can be read now, and changed when it has finished."
INSTRUCTIONS_CHANGED_SINCE = (
    "This analysis is out of date. The instructions to the model have been changed since it was made (under "
    "Settings), so the findings were not made with the wording now in force. Run the analysis again before relying on "
    "this report.")


def instruction_name(key: str) -> str:
    return INSTRUCTION[key][0]


def instruction_where(key: str) -> str:
    """'Preparing the laws · step 3'."""
    return f"{PHASE_LAWS if key in LAW_INSTRUCTIONS else PHASE_ESIA} · step {STEP_NUMBER[INSTRUCTION[key][1]]}"


def instruction_item(key: str, own: bool) -> str:
    """The line in the list of instructions."""
    return instruction_name(key) + (" · your wording" if own else "")


def instructions_count(n: int) -> str:
    if n == 0:
        return "Every instruction is GRETA's standard wording."
    return "1 instruction is in your own words." if n == 1 else f"{n} instructions are in your own words."


def instruction_state(own: bool, unsaved: bool) -> str:
    state = "Your own wording" if own else "GRETA's standard wording"
    return state + (" · changes not saved" if unsaved else "")


def instruction_effect(key: str) -> str:
    """What saving another wording leads to. Nothing is discarded when it is saved."""
    if key in ("scope", "general", "method", "terms"):
        return ("With another wording the requirements of the laws are sorted again the next time you prepare the laws "
                "or run the analysis. The laws are not read again. What was found with the earlier wording stays until "
                "then.")
    if key == "guidance":
        return ("With another wording the guidelines and standards are read again the next time you prepare the laws "
                "or run the analysis. The laws are not read again. What was found with the earlier wording stays "
                "until then.")
    if key in LAW_INSTRUCTIONS:
        return ("With another wording the laws are read again the next time you prepare the laws or run the "
                "analysis, which takes about as long as the first time. What was found with the earlier wording "
                "stays until then.")
    return ("With another wording the ESIA reports are analysed again from this step on, the next time you run the "
            "analysis. What was found with the earlier wording stays until then.")


def instruction_problem(code: str) -> str:
    if code == "empty":
        return "The instruction is empty. Write an instruction, or bring the standard wording back."
    return ("The sentence that tells the model in which form to answer is missing or has been changed. Put it back "
            "exactly as it stands under the text, and save again.")


def instruction_saved(key: str, changed: bool, own: bool) -> str:
    name = instruction_name(key)
    if not changed:
        return f"Nothing to save: “{name}” already had this wording."
    if not own:
        return f"Saved. “{name}” is GRETA's standard wording again."
    return f"Saved. “{name}” is now in your own words."


def instruction_reset_question(key: str | None, n: int = 0) -> str:
    if key is None:
        what = "the 1 instruction" if n == 1 else f"all {n} instructions"
        return f"Bring GRETA's standard wording back for {what} you have put in your own words? Your wordings are deleted."
    return f"Bring GRETA's standard wording back for “{instruction_name(key)}”? Your own wording is deleted."


def instruction_reset_done(key: str | None) -> str:
    if key is None:
        return "Every instruction is GRETA's standard wording again."
    return f"“{instruction_name(key)}” is GRETA's standard wording again."


def instruction_unsaved_question(key: str) -> str:
    return f"You have changed “{instruction_name(key)}” without saving. Save the changes?"


# ------------------------------------------------------------------ the box under the tabs
# Every tab opens with the same box on the line under the tabs (`gui.PageBox`): a heading and
# a few lines on what the page is for and what can be done on it. On Settings it also holds the
# button that stores the page, and stays in place while the page below is scrolled.
PAGE_DOCUMENTS = "What GRETA does"       # its lines are `greta.ABOUT` and the two parts, as before
# On Analysis the box is kept to one line and the line of what is ticked: the tab is the tallest, and
# every line here adds to the smallest height the window can have.
PAGE_ANALYSIS = ("Run the analysis",
                 "GRETA first prepares the ticked laws, then analyses each ticked ESIA against them. The table shows "
                 "what is done, what is left and how long it is expected to take.")
PAGE_RESULTS = ("Read the findings",
                "The findings for one ESIA at a time: each requirement, where it comes from, what the report says, "
                "and whether it is covered, partial or missing.",
                "Choose the report and a status to look at. “Export PDF” and “Export Word” write the full report.")
# Rows of the table of findings can be taken along: chosen, copied, and put down elsewhere as a
# table (a word processor, a spreadsheet, a mail) or as plain text.
COPY_ROWS, COPY_ALL_ROWS, SELECT_ALL_ROWS = "Copy", "Copy all rows", "Select all rows"


def copy_hint(key: str) -> str:
    """Said in the box under the tabs. `key` is what copies on this computer ("Ctrl+C")."""
    return (f"Select one or more rows and copy them with {key} or a right-click; they can be pasted elsewhere as a "
            f"table or as text.")


def rows_copied(n: int) -> str:
    return f"{_counted(n, 'row')} copied, with the headings."


PAGE_SETTINGS = ("Set GRETA up",
                 "Here you choose the language of the documents, the language model and what it is told, how scanned "
                 "pages are read, and what the report says about your organisation.",
                 "Your changes are stored when you press “Save settings”. Only the logo and the instructions are "
                 "stored at once.")
PAGE_HELP = ("The user guide",
             "How GRETA works, tab by tab, with what to do before the first run and how to read a report.",
             "Click a picture to enlarge it. The licences and the source code are under “About”, at the top right of "
             "the window.")
SETTINGS_SAVE = "Save settings"


TEST_CONNECTION = "Test connection"
TEST_CONNECTION_TIP = "Asks the two models for a short answer, and says whether they gave one that can be used."
TEST_CONNECTION_NO_MODEL = ("Choose a model for reading and a model for judging first. “Fetch model list” shows the "
                            "models the service has.")


def connection_ok(seconds: list[float]) -> str:
    """What is said when the models answered the test: one figure when the two are the same model."""
    if len(seconds) == 1:
        return f"OK. The model answered in {seconds[0]:.1f} s."
    return (f"OK. Both models answered: the one that reads in {seconds[0]:.1f} s, the one that judges in "
            f"{seconds[1]:.1f} s.")


def connection_unusable(answer: str, cut: bool) -> str:
    """What is said when a model answered the test, but with nothing that can be used."""
    if cut:
        what = "The model’s answer was cut off, or the model declined to give it."
    elif not answer.strip():
        what = "The model answered with nothing."
    else:
        what = "The model did not answer in the form GRETA asked for."
    return f"{what} Choose another model on the Settings tab."


def settings_saved(clock: str) -> str:
    """What the strip says after a save. The time shows which save it was, also after later changes."""
    return f"Saved at {clock}."


# ------------------------------------------------------------------ the language of the documents
# The first box under Settings. The window stays in English; this is about the laws and the reports.
LANGUAGE_TITLE = "Language of the documents"
LANGUAGE_LABEL = "The laws and the ESIA reports are in"
LANGUAGE_BUSY = "The language cannot be changed while an analysis is running."
LANGUAGE_ABOUT = ("GRETA reads the documents with word lists and rules made for one language: which passages the model "
                  "is shown, how headings and words are recognised, and what the scanned pages are read as. What GRETA "
                  "finds is written in that language too. The window, the Help and the headings of the report stay in "
                  "English. All ticked documents are read as the language chosen here.")
LANGUAGE_CHANGE = ("Choose the language before the first run. If you change it later, the laws are read again and the "
                   "ESIA reports analysed again on the next run, which takes about as long as the first time. What was "
                   "found before stays until then.")


def language_note(note: str) -> str:
    """Under an instruction, when the documents are not in English: what GRETA adds for the model."""
    return ("Because the documents are not in English, GRETA adds this to every instruction, and reads “plain English” "
            "in it as that language:\n" + note)


def language_mismatch(title: str, looks: str, chosen: str) -> str:
    return (f"“{title}” looks like {looks}, but the language of the documents is set to {chosen}. It is read with the "
            f"word lists for {chosen}, so little or nothing of it may be found. Choose the language under Settings and "
            f"run again.")


def nothing_to_ask(title: str, chosen: str) -> str:
    return (f"no part of “{title}” has the words by which GRETA recognises a duty or a commitment in {chosen}, so the "
            f"model was shown nothing of it. If the document is in another language, choose it under Settings.")


# A set: the user's own wordings in a file, to keep or to hand to others.
SET_SAVE, SET_IMPORT = "Save set…", "Import set…"
SET_ABOUT = "A set is your own wording of the instructions in one file: to keep, or to exchange with others."
SET_SAVE_TIP = "Write your own wording of the instructions to a file. It is available when there is such a wording."
SET_IMPORT_TIP = "Use the wordings in a set file. You are shown what changes, and asked, before anything does."
SET_FILTER = "GRETA instruction sets (*.greta-prompts.json)"


def _named(keys: list[str]) -> str:
    return "; ".join(instruction_name(k) for k in keys)


def set_saved(name: str, n: int) -> str:
    what = "1 instruction" if n == 1 else f"{n} instructions"
    return f"Saved your wording of {what} as “{name}”."


def set_problem(code: str, name: str) -> str:
    """Why a file cannot be used as a set (`instructions.SetError`)."""
    why = {"unreadable": "The file could not be read.",
           "large": "The file is far too large to be a set of instructions.",
           "not_a_set": "It is not a set of instructions saved by GRETA.",
           "empty": "It holds no instruction that this version of GRETA can use."}[code]
    return f"“{name}” was not imported. {why}"


def set_same(name: str) -> str:
    return f"Nothing to import: the instructions already have the wording in “{name}”."


def set_question(name: str, keys: list[str], lost: list[str], unusable: list[str], unknown: int) -> str:
    """Asked before a set takes the place of the user's wordings."""
    what = "1 instruction gets" if len(keys) == 1 else f"{len(keys)} instructions get"
    lines = [f"Use the set “{name}”?", "",
             f"• {what} the wording in the file: {_named(keys)}.",
             "• Every other instruction is GRETA's standard wording afterwards."]
    if lost:
        lines.append(f"• Your own wording of these is replaced: {_named(lost)}. A copy of your wordings is saved in "
                     f"the working folder first.")
    if unusable:
        lines.append(f"• Left out, because the wording in the file is empty or lacks the sentence that fixes the form "
                     f"of the answer: {_named(unusable)}.")
    if unknown:
        what = "1 entry" if unknown == 1 else f"{unknown} entries"
        lines.append(f"• Left out: {what} for instructions this version of GRETA does not have.")
    return "\n".join(lines + [
        "", "The instructions decide what is found and how it is judged. Use a set only from someone you trust, and "
        "read it. What the change concerns is done again on the next run."])


def set_imported(name: str, copy: str = "") -> str:
    done = f"“{name}” is in use."
    return done + (f" Your earlier wordings are saved as “{copy}” in the working folder." if copy else "")


def set_not_written(name: str, why: str) -> str:
    return f"“{name}” could not be written, and nothing was changed.\n\n{why}"


# Where the requirements of a law went when none of them was compared with a report: what is said
# of one of them, and of several.
def idle_kinds(numbers: dict | None = None) -> dict[str, tuple[str, str]]:
    aside, general, unclear = (see_section(numbers, k) for k in ("aside", "general", "undetermined"))
    return {
        "authority": ("binds only authorities", "bind only authorities"),
        "outside": ("is an administrative duty an ESIA is not expected to answer",
                    "are administrative duties an ESIA is not expected to answer"),
        "law": (f"was set aside with the whole law as not applicable{aside}",
                f"were set aside with the whole law as not applicable{aside}"),
        "na": (f"was judged not to apply{aside}", f"were judged not to apply{aside}"),
        "general": (f"is a general or conditional duty{general}", f"are general or conditional duties{general}"),
        "unclear": (f"is undetermined{unclear}", f"are undetermined{unclear}"),
        "pending": ("has not been compared yet", "have not been compared yet"),
    }


IDLE_KINDS = idle_kinds()

IDLE_HEADING = "Selected, but nothing was compared with this report:"


def compared_against(selected: int, idle: int, guides: int = 0, guides_idle: int = 0,
                     numbers: dict | None = None) -> str:
    """The front page of the report: the laws of the review, and the guidelines and standards."""
    def some(n, left, one, many):
        what = one if n == 1 else many
        return f"{n} {what}" if not left else f"{n - left} of {n} selected {what}"
    parts = ([some(selected, idle, "law or regulation", "laws and regulations")] if selected or not guides else []) \
        + ([some(guides, guides_idle, "guideline or standard", "guidelines and standards")] if guides else [])
    where = f"{'see' if idle or guides_idle else 'listed in'} {section(numbers, 'method')}"
    return f"{' and '.join(parts)} ({where})"


def nothing_compared_note(names: list[str], selected: int, guides: bool = False, numbers: dict | None = None) -> str:
    """For the report's result at a glance: selected laws that left no trace in the findings. `guides`:
    guidelines or standards were selected too, so "laws" would not name them all."""
    one = len(names) == 1
    what = "selected documents" if guides else "selected laws"
    return (f"Nothing from {len(names)} of the {selected} {what} was compared with this report: "
            f"{'; '.join(names)}. {'It adds' if one else 'They add'} nothing to the figures here, which is no sign "
            f"that the report meets {'it' if one else 'them'}. {section(numbers, 'method').capitalize()} says why.")


def idle_law(name: str, went: dict, numbers: dict | None = None) -> str:
    """One law from which nothing was compared, and where its requirements went."""
    n = sum(went.values())
    if not n:
        return f"{name}: no requirement was read from it."
    parts = [f"{went[k]} {said[went[k] != 1]}" for k, said in idle_kinds(numbers).items() if went.get(k)]
    return f"{name}: of {n} requirement{'' if n == 1 else 's'} read, {', '.join(parts)}."


# ---- guidelines and standards: read in another way than a law, and kept apart in the report
STANDING = {"law": "Law or regulation", "guidance": "Guideline or standard"}
STANDING_SHORT = {"law": "Law", "guidance": "Guideline"}
STANDING_COLUMN = "Read as"
STANDING_BUTTON = "Law or guideline…"
STANDING_TITLE = "Law or guideline"
STANDING_TIP = ("Say whether the highlighted document is a law or regulation, or a guideline or standard. The two are "
                "read in different ways, and their findings are kept apart in the report.")
STANDING_BUSY = "What a document is read as cannot be changed while an analysis is running. Wait until it has finished."
STANDING_TO = {"law": "Read as law or regulation", "guidance": "Read as guideline or standard"}
GUIDE_MARK = "guideline or standard"         # beside the source of a row that comes from one
def guide_heading(numbers: dict | None = None) -> str:
    """The heading of what came of the guidelines and standards, the fourth of the findings."""
    return f"{(STANDARD_NUMBERS if numbers is None else numbers)['findings']}.4 Guidelines and standards"


GUIDE_HEADING = guide_heading()
GUIDES_USED = "Guidelines and standards used: "


def standing_question(title: str, now: str, read: bool, used: int) -> str:
    """Asked when the user wants a document read as the other of the two. `now` = what it is read
    as; `read` = it has been read; `used` = ESIA reports with results that rest on it."""
    other = "guidance" if now == "law" else "law"
    points = ["A law or a regulation says what must be done. GRETA shows the model the passages that hold the words "
              "of a duty (“shall”, “must”), and what the report does not answer is listed as a finding against the law.",
              "A guideline or a standard says what should be done, or binds only those who have taken it on. GRETA "
              "shows the model all of it, with an instruction of its own, and lists what comes of it apart from the "
              "laws: a recommendation that is not followed is never counted as a requirement of the law."]
    then = [f"It is read again from the start at the next run{', which takes about as long as the first time' if read else ''}."]
    if used:
        then.append(f"The {'1 ESIA report' if used == 1 else f'{used} ESIA reports'} compared with it must be analysed "
                    f"again, and {'its report says' if used == 1 else 'their reports say'} so until that is done.")
    return (f"“{title}” is read as a {STANDING[now].lower()}.\n\n" + "\n".join("• " + x for x in points)
            + f"\n\nRead it as a {STANDING[other].lower()} instead?\n\n" + "\n".join("• " + x for x in then))


# The report's account of the language models (section 7, after the documents): a paragraph
# each, of what it did, where it ran, what the service says of it and how far its answers were
# checked. The models are those noted as the work was done (`report._model_roles`).
MODELS_HEADING = "The language models"
MODELS_INTRO = ("The language models that did the work this report rests on, and what each was used for. A finding "
                "is only as good as the model that made it.")
MODELS_ASSUMED = ("For some of that work GRETA had not noted which model did it, because it was done with an earlier "
                  "version; for that part the model chosen under Settings when this report was written is named.")
MODEL_ROLE = {
    "extract": ("read the documents: it drew the requirements from the laws, the commitments from the ESIA "
                "report and the project facts"),
    "reason": ("made the judgements: which requirements an ESIA must answer, which of them apply to this "
               "project and whether the report answers each, and it wrote the project summary"),
    "ocr": "read the pages that are only a picture of text",
}
MODEL_CHECKED = {
    "extract": ("What it drew from the documents was kept only when its quote stands word for word in the "
                "text, so it cannot have added a requirement or a commitment that is not there; it can have "
                "missed some."),
    "reason": ("Its judgements were not checked by GRETA beyond the evidence it cited, which must stand in the "
               "documents; they are what a reviewer should check first."),
    "ocr": ("A page it read was used only when two readings of it, from two pictures, agreed, and a word the "
            "readings had differently is shown as [?]."),
}
PROVIDER_NAME = {"ollama": "Ollama", "openai": "an OpenAI-compatible interface", "anthropic": "Anthropic's interface"}


def models_intro(assumed: bool) -> str:
    return f"{MODELS_INTRO} {MODELS_ASSUMED}" if assumed else MODELS_INTRO


def model_paragraph(name: str, roles: list[str], provider: str, local: bool, details: dict | None,
                    asked: bool = True) -> str:
    """A few sentences on one model: what it did, where it ran, what the service says
    of it, and how far its answers were checked."""
    did = "; it also ".join(MODEL_ROLE[r] for r in roles if r in MODEL_ROLE)
    out = [f"{name} {did}."]
    via = PROVIDER_NAME.get(provider, provider)
    if provider == "anthropic":
        out.append("It is Anthropic's model, reached over the internet: the text of the documents was sent to Anthropic.")
    elif local:
        out.append(f"It ran through {via} on the computer that made the analysis, so the text of the documents "
                   "did not leave that computer.")
    else:
        out.append(f"It was reached through {via} on another computer: the text of the documents was sent there.")
    d = details or {}
    said = [x for x in (f"of the {d['family']} family" if d.get("family") else "",
                        f"with {d['parameter_size']} parameters" if d.get("parameter_size") else "",
                        f"stored at {d['quantization_level']} precision" if d.get("quantization_level") else "") if x]
    if said:
        out.append("The service describes it as a model " + ", ".join(said) + ".")
    else:
        out.append("The service did not tell GRETA its size or family when the report was written." if asked else
                   "GRETA did not ask for its size or family: its service is not the one now chosen under Settings.")
    out += [MODEL_CHECKED[r] for r in roles if r in MODEL_CHECKED]
    return " ".join(out)


def produced_with(version: str) -> str:
    return f"Produced with GRETA desktop {version} (Gap and Risk Evaluation Tool for environmental Assessments)."


# The report's account of each document of the analysis (section 7): one row each, the ESIA
# report first. What GRETA knows of a document and says elsewhere only while it runs.
DOCS_HEADING = "The documents read"
DOCS_INTRO = ("Each document this analysis was made from: what it was read as, how many of its pages could be read, "
              "what was found in it, and what a reviewer should know about it. The notes are worked out when the report "
              "is written.")
DOCS_COLUMNS = ("Document", "Read as", "Pages", "Found", "Notes")
READ_AS = {"eia": "ESIA report", "law": "Law", "guidance": "Guideline or standard"}


def doc_pages(r: dict) -> str:
    """The Pages cell: pages with text that were read, of all; pages left out."""
    read = r["typed"] + r["scan"] + len(r["ocr"])
    left = len(r["unsure"]) + len(r["not_read"])
    return f"{read} of {r['pages']} read" + (f"; {left} left out" if left else "") if r["pages"] else "—"


def doc_found(kind: str, n: int, compared: int | None = None) -> str:
    """The Found cell: requirements of a law and how many were compared with this report, or commitments."""
    if kind == "eia":
        return _count(n, "commitment", "no commitments")
    return _count(n, "requirement", "no requirements") + (f"; {compared} compared" if compared else "")


def doc_notes(*, unreadable: bool = False, left_out: list[int] | None = None, scanned: bool = False,
              advice: tuple[int, int] | None = None, looks: str = "", chosen: str = "", nothing: bool = False,
              idle: bool = False, kind: str = "law", unseen: list[int] | None = None,
              poor_read: tuple[int, int] | None = None) -> list[str]:
    """What a reviewer should know about one document, as short sentences."""
    out = []
    if unreadable:
        out.append("No readable text (a scanned or protected PDF): nothing was read from it.")
    if unseen:
        out.append(f"Text that cannot be seen on the page was read, on {_pages(unseen)}: {UNSEEN_WAYS}.")
    if poor_read:
        out.append(f"Poor reading: {poor_read[0]} of {poor_read[1]} scanned pages with writing could not be read "
                   f"reliably; much may be missing.")
    if left_out:
        out.append(f"{'Page' if len(left_out) == 1 else 'Pages'} {page_list(left_out)} could not be read reliably and "
                   f"{'is' if len(left_out) == 1 else 'are'} left out.")
    if scanned:
        out.append("Most pages are scans: their text was made by text recognition, and may hold its errors.")
    if looks:
        out.append(f"Looks like {looks}, but was read as {chosen}: little of it may have been found.")
    if advice:
        out.append(f"Read as a law, but reads like a guideline or a standard: “should” and the like {advice[0]} times, "
                   f"against {advice[1]} {'word' if advice[1] == 1 else 'words'} of duty such as “shall”. Passages "
                   f"without those words were not shown to the model.")
    if nothing:
        out.append("Nothing was found in it." if kind == "eia" else
                   "No requirements were found in it.")
    elif idle:
        out.append("Nothing from it was compared with this report; where its requirements went is said above the table.")
    return out


def reads_as_guidance(title: str, advice: int, duty: int) -> str:
    """Said of a document that is read as a law and does not read like one. GRETA changes nothing by itself."""
    return (f"“{title}” is read as a law, but it reads like a guideline or a standard: it says “should” and the like "
            f"{advice} times, against {duty} {'word' if duty == 1 else 'words'} of duty such as “shall”. Passages without "
            f"those words are not shown to the model. If it is a guideline or a standard, highlight it on the "
            f"Documents tab and press “{STANDING_BUTTON}”.")


def guide_glance(g: dict, numbers: dict | None = None) -> str:
    """A report's result at a glance: what came of the guidelines and standards. `g` is the account
    `report.collect` gives of them."""
    c, n = g["counts"], g["selected"]
    compared = c["covered"] + c["partial"] + c["missing"]
    docs = "1 selected guideline or standard" if n == 1 else f"{n} selected guidelines and standards"
    return (f"Guidelines and standards are kept apart from the laws, and are not counted in the figures above. From the "
            f"{docs}, {_count(g['extracted'], 'provision')} {'was' if g['extracted'] == 1 else 'were'} taken. After the "
            f"same filters ({g['authority']} asked of authorities only, {g['outside']} outside what an ESIA answers, "
            f"{g['na']} not applicable to this project, {g['general']} general or conditional, {g['unclear']} "
            f"undetermined), {compared} {'was' if compared == 1 else 'were'} compared with the report: "
            f"{c['covered']} covered, {c['partial']} partial, {c['missing']} missing{see_section(numbers, 'findings', 4)}"
            + (f"; those of the undetermined are not among them{see_section(numbers, 'undetermined')}"
               if sum(g['uncertain'].values()) else "") + ". "
            +
            f"A guideline or a standard recommends, or binds only those who have taken it on: a provision that is "
            f"missing is a recommendation the report does not follow, not a breach of the law. Whether it matters for "
            f"this project is for the reviewer to decide.")


NO_LAWS = ("No law or regulation was selected for this review: the report was compared with guidelines and standards "
           "only, so there are no figures for what the law requires.")
def guide_intro(numbers: dict | None = None) -> str:
    """Over what came of the guidelines and standards, among the findings."""
    figures = f"of {section(numbers, 'result')}" if section(numbers, "result") else "for the laws"
    return ("These provisions come from documents the reviewer has marked as guidelines or standards. Such a "
            "document recommends, or binds only those who have taken it on, so nothing here is a requirement of "
            f"the law, and nothing here is counted in the figures {figures}. The statuses mean what they mean for "
            "the laws: covered, partial, or missing from the report. The severity is the model's reading of how "
            "much the matter weighs, not of how binding the document is.")


GUIDE_INTRO = guide_intro()


def guide_method(g: dict, numbers: dict | None = None) -> str:
    """Method section: how the guidelines and standards were read and narrowed down."""
    c = g["counts"]
    return (f"Documents marked as guidelines or standards were read in full, with an instruction of their own that "
            f"takes recommendations (“should”) as well as requirements; a law is read only where it has the words of a "
            f"duty. From them {_count(g['extracted'], 'provision')} {'was' if g['extracted'] == 1 else 'were'} taken. "
            f"{g['authority']} {'is' if g['authority'] == 1 else 'are'} asked of authorities only and {g['outside']} "
            f"lie outside what an ESIA answers; these were left out. Of the rest, {g['na']} "
            f"{'was' if g['na'] == 1 else 'were'} set aside as not applicable, {g['unclear']} "
            f"{'is' if g['unclear'] == 1 else 'are'} undetermined{uncertain_note(g['uncertain'])}, {g['general']} "
            f"{'is a general or conditional duty' if g['general'] == 1 else 'are general or conditional duties'}, and "
            f"{c['covered'] + c['partial'] + c['missing']} were compared{see_section(numbers, 'findings', 4)}. They were "
            f"sorted and compared in the same way as the requirements of the laws.")


def own_instructions_note(keys: list[str]) -> str:
    """For the report: the instructions that were not GRETA's standard wording when it was analysed."""
    if not keys:
        return ""
    names = "; ".join(instruction_name(k) for k in keys)
    one = len(keys) == 1
    return (f"For this analysis {'one instruction' if one else f'{len(keys)} instructions'} to the model "
            f"{'was' if one else 'were'} not GRETA's standard wording but the reviewer's own: {names}. "
            f"The findings depend on how the model is instructed.")


# ------------------------------------------------- what is undetermined, compared all the same
UNCERTAIN_MARK = "uncertain whether it applies"
UNCERTAIN_FILTER = "Uncertain whether it applies"
UNCERTAIN_HEADING = section_heading(None, "undetermined")


def uncertain_intro(numbers: dict | None = None) -> str:
    """Over the findings on the undetermined requirements."""
    figures = f"is counted in {section(numbers, 'result')}" if section(numbers, "result") else "is counted in the figures"
    return ("For these requirements it is not settled whether they apply: the project description did not allow "
            "a decision, or the screening set them aside and the report’s own words speak against that, as the "
            "reason given with each says. Each was "
            "compared with the report all the same, apart from the others, so that the answer is at hand once "
            f"the reviewer has decided. None of these findings {figures}. One that is missing or "
            "partial is a gap only if the requirement applies to this project.")


UNCERTAIN_INTRO = uncertain_intro()
NOT_COMPARED_HEADING = "Not compared"
NOT_COMPARED_INTRO = ("It is not settled whether these requirements apply. "
                      "They were not compared with the report.")


def right_of_line(numbers: dict | None, apart: bool) -> str:
    """Under the counts of the result at a glance. `apart`: the undetermined requirements were compared."""
    numbers = STANDARD_NUMBERS if numbers is None else numbers
    n = sorted(numbers[k] for k in ("general", "aside", "undetermined") if k in numbers)
    if not n:
        where = ""
    elif len(n) == 1:
        where = f" (section {n[0]})"
    elif len(n) > 2 and n[-1] - n[0] == len(n) - 1:
        where = f" (sections {n[0]} to {n[-1]})"
    else:
        where = f" (sections {', '.join(map(str, n[:-1]))} and {n[-1]})"
    if not apart:
        return (f"Left of the line: requirements compared with the report. Right of it: requirements that "
                f"were not compared{where}.")
    there = section(numbers, "undetermined")
    return (f"Left of the line: requirements compared with the report and counted. Right of it: requirements that "
            f"are not counted{where}; those undetermined are compared apart, "
            f"{'in ' + there if there else 'and are not listed in this report'}.")


RIGHT_OF_LINE = right_of_line(None, True)
RIGHT_OF_LINE_PLAIN = right_of_line(None, False)


def uncertain_tally(c: dict) -> str:
    return f"{c['covered']} covered, {c['partial']} partial, {c['missing']} missing"


def undetermined_further(unclear: int, c: dict, numbers: dict | None = None) -> str:
    """The result at a glance: the requirements it could not be decided about, and what came of
    comparing them all the same. `c`: the findings on them, none for an analysis made before."""
    if not unclear:
        return "No requirement was left undetermined."
    text = (f"For a further {unclear} it could not be decided whether {'it applies' if unclear == 1 else 'they apply'}"
            f"{see_section(numbers, 'undetermined')}.")
    compared = sum(c.values())
    if not compared:
        return text
    which = "all of them" if compared == unclear else f"{compared} of them"
    return (f"{text} {which[0].upper()}{which[1:]} {'was' if compared == 1 else 'were'} compared with the report "
            f"apart from the rest, and {'is' if compared == 1 else 'are'} in none of the figures above: "
            f"{uncertain_tally(c)}.")


def uncertain_note(c: dict) -> str:
    """' (compared apart: …)', or '' when nothing undetermined was compared."""
    return f" (compared apart: {uncertain_tally(c)})" if sum(c.values()) else ""


def why_uncertain(reason: str) -> str:
    return f"Uncertain whether it applies: {reason}" if reason else "Uncertain whether it applies."


# --------------------------------------------- the order of the findings, chosen on the Reporting setup tab
ORDER_LABEL = "Order of findings"
ORDER_LABELS = {"severity": "By severity", "law": "Grouped by law", "page": "By page in the ESIA report",
                "topic": "Grouped by topic"}
ORDER_TEXT = {           # said under the choice, and in the report itself
    "severity": ("Within each status, findings marked “check quote” or “quote not visible” come first, then those of "
                 "high, medium and low severity. Those of one severity follow law by law, the laws by their titles, "
                 "and the pages of each law."),
    "law": "Within each status, the findings are grouped by law, the laws by their titles, and follow the pages of each law.",
    "page": ("Within each status, the findings follow the first page of the ESIA report that they quote. Those without "
             "a quotation come after them, law by law."),
    "topic": ("Within each status, the findings are grouped by topic, and those of one topic follow law by law and the "
              "pages of each law."),
}
ORDER_ALSO = "It holds for the report and for the Results tab. Nothing is analysed again."

# ------------------------------------------------------------------ how a report is read, said in it
HOW_TO_READ = "How to read this report"
HOW_SECTIONS = ("Section", "What is there")
HOW_FINDING = ("In a finding", "What it tells")
HOW_PAGES = "Page numbers count the pages of the PDF file. The numbers printed on the pages can differ."


PART_TEXT = {          # what a part holds: said in the report, and on the Reporting setup tab
    "about": "What GRETA is, the parts of the report and how a finding reads.",
    "overview": "The project as the ESIA report describes it. What applies was judged from the report’s account of the "
                "project, so see that it is right.",
    "result": "The figures, and in words where they come from.",
    "findings": "The requirements compared with the report: missing, then partly addressed, then covered.",
    "general": "Duties that apply whatever the report says, or only if something happens. Listed, not compared.",
    "aside": "What was judged not to concern the project, with the reason. Look through it: a wrong exclusion is "
             "itself a gap.",
    "undetermined": "For you to decide whether these requirements apply.",
    "method": "How the report was made, the documents read, the language models, and what to be careful about.",
}


def how_sections(keys: list[str], numbers: dict, guides: bool, apart: bool) -> list[tuple[str, str]]:
    """The numbered parts the report has (`keys`, in its order). `guides`: guidelines or standards
    were selected; `apart`: the undetermined requirements were compared all the same."""
    more = {"findings": " Guidelines and standards follow, apart from the laws." if guides else "",
            "undetermined": " Those that were compared are in none of the figures." if apart else ""}
    return [(f"{numbers[k]} {PART_NAMES[k]}", PART_TEXT[k] + more.get(k, "")) for k in keys if k in numbers]


def how_finding(looked: bool) -> list[tuple[str, str]]:
    """The columns of the findings tables. `looked`: some requirements were looked up in the report's text."""
    covered = (" Where a requirement asks what the report must contain, “covered” means that a passage deals with the "
               "matter, not that it is dealt with well enough." if looked else "")
    return [("Requirement", "What is asked, with the document, the section and the page where it is asked; under it "
                            "the topic."),
            ("Status", "Covered: the ESIA report commits to it, or states that it is already in place. Partial: it takes "
                       "up the matter but leaves out part of it. Missing: nothing was found that answers it, which is a "
                       "question to the proponent rather than proof of a breach." + covered),
            ("Severity, under the status", "High: a permit that is needed, or a risk of serious or irreversible harm; "
                                           "read these early. Medium: a normal duty of substance. Low: a matter of "
                                           "procedure."),
            ("ESIA says", "The report’s own words, with the page."),
            ("Assessment", "Why the status was given."),
            ("Marks", "“check quote” or “quote not visible”: look at the page before you rely on the finding.")]


def order_about(order: str) -> str:
    """Under the choice on the Reporting setup tab."""
    return f"{ORDER_TEXT[order]} {ORDER_ALSO}"


def uncertain_skipped(n: int) -> str:
    """A line of a run."""
    return (f"{n} undetermined {'requirement is' if n == 1 else 'requirements are'} listed and not compared, as chosen "
            f"on the {REPORT_TAB} tab")


def uncertain_compared(n: int) -> str:
    """A line of a run."""
    return (f"{n} of them {'is' if n == 1 else 'are'} undetermined: compared apart, and counted in none of the "
            f"figures")


# ------------------------------------------------------------------ the conversation
PAGE_CONVERSATION = ("Talk with the assessments",
                     "Ask about what the ESIA reports say, what the laws ask and what GRETA found. Tick the reports to "
                     "talk about; follow-up questions are understood.",
                     "A quotation is a link to its page. See Help for what a conversation can be trusted with.")
CHAT_ASK = "Ask"
CHAT_NEW = "New conversation"
CHAT_COPY = "Copy conversation"
CHAT_PLACEHOLDER = "Your question — for example: How much water is released below the dam, and is that enough?"
CHAT_REPORTS = "Talk about"
CHAT_NOT_ANALYSED = "not analysed: no findings"
CHAT_EMPTY = ("Tick one or more ESIA reports and ask a question. An answer is made from the passages and the "
              "requirements GRETA finds for it, not from the whole documents.")
CHAT_NO_DOCUMENTS = "There is no ESIA report with text to talk about. Add one on the Documents tab."
CHAT_NO_REPORT = "Tick at least one ESIA report."
CHAT_BUSY = "An analysis is running. The conversation can go on when it has ended."
CHAT_PREPARING = "Reading the reports…"
CHAT_LOOKING = "Looking for the right places…"
CHAT_ANSWERING = "Reading and answering…"
CHAT_NOTHING = "I did not find an answer in what was looked at."
CHAT_TOO_MANY = "Choose at most {n} reports for one conversation."
CHAT_LAW = "the law"
CHAT_OPEN_PDF = "Open the PDF elsewhere"
CHAT_CLOSE = "Close"
CHAT_YOU = "You"
CHAT_GRETA = "GRETA"


def chat_learning(title: str, n: int, of: int) -> str:
    return f"Preparing the search of “{title}” ({n} of {of}); a long report takes a moment the first time…"


def chat_words_only(why: str = "") -> str:
    return ("Searched by words only, which misses more. With Ollama, fetch a small model that searches by meaning: "
            "ollama pull nomic-embed-text." + (f" ({why})" if why else ""))


def chat_not_found(matters: list[str]) -> str:
    return f"Not found in what was looked at: {'; '.join(matters)}."


def chat_looked(looked: list[dict]) -> str:
    return "Looked at: " + "; ".join(f"{x['report']}, pages {page_list(x['pages'])}" for x in looked) \
        + ". What stands elsewhere was not seen."


def chat_dropped(n: int) -> str:
    return (f"{n} quotation could not be found word for word and is not shown." if n == 1 else
            f"{n} quotations could not be found word for word and are not shown.")


def chat_unanalysed(titles: list[str]) -> str:
    return f"No findings to list for {', '.join(titles)}: not analysed yet."


def chat_list_head(report: str, kind: str, n: int) -> str:
    what = {"missing": "missing", "partial": "partial", "covered": "covered",
            "undetermined": "undetermined (whether they apply)"}[kind]
    return f"{report} — {what}: {n}"


def chat_list_more(n: int) -> str:
    return f"and {n} more: see the Results tab"


def chat_seconds(seconds: float) -> str:
    return f"{seconds:.0f} s"


def log_question(n: int) -> str:
    return f"A question asked about {n} ESIA report{'' if n == 1 else 's'}"
EMBED_LABEL = "Model – search in Conversation"
EMBED_PLACEHOLDER = "automatic (with Ollama: nomic-embed-text, when installed)"


def chat_listed(listing: list[dict]) -> str:
    """The words over a list of findings."""
    by: dict[str, list[str]] = {}
    for g in listing:
        by.setdefault(g["report"], []).append(f"{g['n']} {g['kind']}")
    text = "; ".join(f"{report}: {', '.join(parts)}" for report, parts in by.items())
    unsure = any(g["kind"] == "undetermined" for g in listing)
    return (f"What GRETA's analysis holds — {text}. The findings are made by a program and are to be checked."
            + (" “Undetermined” means it could not be decided whether the requirement applies; in brackets, what the "
               "comparison found all the same." if unsure else ""))
CHAT_OPEN_PDF_TIP = "Opens the file in your PDF program. Most of them open at the first page: the page is shown here."
PAGE_AS_TEXT = "As the text GRETA read"
PAGE_NOT_MARKED = ("The words could not be marked on the picture of this page (a scanned page, or a layout that "
                   "breaks them up). Tick “As the text GRETA read” to find them.")
PAGE_NOT_DRAWN = "The page of the PDF could not be drawn; this is the text GRETA read from it."


def page_title(title: str, page: int) -> str:
    return f"{title} — page {page}"


def page_of(page: int, total: int) -> str:
    return f"Page {page} of {total}"

