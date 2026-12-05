"""Requirements about what the report must CONTAIN: looked up in the report's own text.

Most duties are answered by what the proponent promises, or says is in place: those are compared
with the commitments taken out of the report (`gap.py`). Some ask what the report itself must
hold: that something is described, mapped, assessed, listed or enclosed. The answer to such a
requirement is seldom a promise, so the extracted commitments do not hold it. For these, step 9
searches the whole text of the report for each requirement, and the model judges the passages
found.

Which of the two a requirement is, the model says when the law is prepared (step 3), with the
words to search for; the user can change it for any requirement.

1. The report is cut into short passages along its own headings.
2. The passages are ranked by the search words (BM25 on parts of words, so that a stem is found
   inside a compound; a word standing in a heading counts extra).
3. The best are judged. Not found, or only in part: the next ones are judged too.
4. A quote that does not stand in the passages is asked for once more, and never used.
5. A quote behind "covered" is asked about once more by itself: does this sentence show the
   matter? If not, the next passages are judged for a better one, and failing that the finding
   stands, marked for the reviewer to check the quote. The status is never lowered by this: in
   trials the second question turned down good quotes as often as weak ones.

A requirement the screening judged not to apply is searched for like the others, and listed all
the same only when found whole, with a quote that was not doubted; otherwise it stays set aside
(a part find is noted beside the reason): the screening goes by a description of the project,
which is silent on much that the report holds. (A whole law set aside stays aside.)
"""
from __future__ import annotations

import math
import re

from . import instructions, lang
from .llm import norm_id, rows
from .pdf_text import Chunk, chunk_pages, locate_quote

SEARCH_VERSION = 1          # part of the signatures: bump when the passages or their ranking change
CHUNK, MIN_CHUNK = 1500, 300
TOP, SECOND = 8, 8          # passages in the first look, and in the second
HEAD_WEIGHT = 1.5
TERMS_MAX = 15              # words taken from the model's answer
OWN_TERMS_MAX = 40          # words a user may give
METHOD_BATCH = 25
RANK = {"missing": 0, "partial": 1, "covered": 2}
REPORT, PROMISE = "report", "promise"      # requirements.method

# ----------------------------------------------------- how a requirement is compared
METHOD_SYSTEM = """You sort legal requirements for a gap analysis of an ESIA/EIA report (or of an \
application that carries such an assessment). Two kinds are checked in different ways.
- "content": the requirement is met by what the report itself holds. It asks that the report, the \
assessment or the study describes, states, maps, lists, identifies, analyses, assesses, evaluates, \
justifies or encloses something about the project, its surroundings, its effects, the people affected, \
the alternatives or the measures — or that an investigation behind the report is carried out and shown.
- "action": the requirement is met by what the proponent does or will do: to obtain a permit, build, \
install, prevent, limit, treat, monitor, record, report during operation, consult, compensate, \
rehabilitate or pay. In a report it is answered by a promise or by a statement that it is in place.
The verb decides: a duty to describe, state, map, assess or enclose something is "content" also when \
that something is a measure, a plan or a study ("describe the mitigation measures", "enclose a \
specialist report").
"content" concerns only the assessment under review. A duty about another document is "action": a \
periodic, annual or closure report made during operation, information given when the authority asks, \
what a licence or permit must specify, a report by an authority or a mediator.
Formalities of an application (names, addresses, fees, forms, signatures, financial standing, company \
papers) are "action".
Return JSON: {"results": [ {"id": str, "kind": "content"|"action"} ]} One result per id. When unsure: \
"action"."""

TERMS_SYSTEM = """A report on a project (an ESIA/EIA report, or an application with environmental \
reports) is to be searched for the places where it deals with one requirement. List up to 15 search \
words such a report would use there, in the language of the report. Give SHORT WORD STEMS, not long \
compounds or whole phrases: a stem is found inside compounds and inflections. Include words of likely \
section headings and the names of methods, sources or units. Leave out words that are found all over \
such a report, like the words for project, report and assessment.
Return JSON: {"terms": [str]}"""

# ------------------------------------------------------------------ judging the passages
FIND_SYSTEM = """You check whether a report on a project (an ESIA/EIA report, or an application with \
environmental reports) contains what a requirement asks it to contain. You get the requirement and \
passages from the report, each starting with its page marker. Judge only whether the matter is there, \
not whether it is good enough or acceptable.
Return JSON: {"status": "covered"|"partial"|"missing", "quote": str, "severity": "high"|"medium"|"low", \
"rationale": str}
- covered: the passages contain what is asked. A statement that something is absent or unaffected \
counts when it answers the requirement.
- partial: only part of what is asked is there.
- missing: the passages do not contain it. A heading or a table of contents alone is not enough, and \
neither is a passage that only repeats a law or says what a study shall cover (terms of reference).
"quote": for covered and partial, copy VERBATIM the one sentence or table line from the passages that \
best shows it (max 300 characters), from one place only. Empty for missing.
"severity": how much it matters when partial or missing: "high" only when the gap concerns a risk of \
serious or irreversible harm to people or the environment; "medium" is the normal level; "low" for \
formal or minor matters.
"rationale": max 35 words."""

RETRY = ("\n\nYour earlier answer quoted: «{quote}»\nThat text does not stand word for word in the passages. Answer "
         "again. Copy one sentence or table line exactly as it stands, from one place only. If no sentence shows it, "
         "answer missing.")
RETRY_LAW = ("\n\nYour earlier answer quoted: «{quote}»\nThat is the wording of a law, repeated in the report. It does not "
             "show that the report deals with the matter. Answer again with a sentence in the report's own words, copied "
             "exactly as it stands. If no such sentence shows it, answer missing.")


# ------------------------------------------------------- the quote behind "covered"
CHECK_SYSTEM = """You check one piece of evidence in a review of a report on a project. You get a \
requirement about what the report must contain, one quotation taken from the report as showing it, \
and the passage the quotation stands in.
Return JSON: {"shows": "yes"|"no", "reason": str}
- "yes": the quotation, read where it stands, shows that the report deals with what the requirement \
asks for. A statement that something is absent or unaffected counts when it answers the requirement. \
When the requirement asks for several things, the quotation need only show one of them.
- "no": the quotation is about another matter; or is only a heading, a list of contents or a \
reference to where the matter is dealt with; or is a general statement that does not touch what is \
asked; or only says what is to be studied.
Judge what the quotation shows, not whether the matter is treated well enough. When unsure: "yes".
"reason": max 25 words."""


def check_prompt(req: dict, verdict: dict) -> str:
    return (f"REQUIREMENT: {req['text'][:600]}\n\nQUOTATION (page {verdict['page']}): «{verdict['quote']}»\n\n"
            f"PASSAGE:\n{verdict['where'].text}")


def parse_check(data) -> tuple[bool, str] | None:
    """(does the quote show the matter, why), or None when the answer is neither yes nor no."""
    if not isinstance(data, dict):
        return None
    shows = str(data.get("shows", "")).strip().lower()
    if shows not in ("yes", "no"):
        return None
    return shows == "yes", str(data.get("reason") or "")[:300]


def method_prompt(reqs: list[dict]) -> str:
    return "REQUIREMENTS (id | law | text):\n" + "\n".join(
        f"{r['key']} | {r['law'][:50]} | {r['text'][:300]}" for r in reqs)


def parse_method(data) -> dict[str, str]:
    """{key: "report" | "promise"}; an answer that is neither word is no answer."""
    out = {}
    for it in rows(data, "results"):
        kind = str(it.get("kind", "")).strip().lower()
        if it.get("id") is not None and kind in ("content", "action"):
            out[norm_id(it["id"], "r")] = REPORT if kind == "content" else PROMISE
    return out


def terms_prompt(req: dict, language: lang.Language | None = None) -> str:
    hint = (language or lang.current()).search_hint
    return f"REQUIREMENT: {req['text'][:600]}" + (f"\n{hint}" if hint else "")


def parse_terms(data) -> list[str] | None:
    """The search words, or None when the answer holds none."""
    got = data.get("terms") if isinstance(data, dict) else None
    if not isinstance(got, list):
        return None
    words = (t.strip(" *-…").lower() for t in got if isinstance(t, str))       # "kartlegg*", "frilufts-"
    out = list(dict.fromkeys(t for t in words if len(t) >= 3))
    return out[:TERMS_MAX] or None


def own_words(text: str) -> tuple[list[str], list[str]]:
    """Search words as the user writes them, separated by commas, semicolons or lines →
    (the words that are used, those left out: shorter than three characters, or too many)."""
    used, left = [], []
    for raw in re.split(r"[,;\n]+", text):
        word = " ".join(raw.split()).strip(" *-…\"'“”").lower()
        if not word or word in used:
            continue
        (used if len(word) >= 3 and len(used) < OWN_TERMS_MAX else left).append(word)
    return used, left


def passages(pages: list[str], language: lang.Language | None = None) -> list[Chunk]:
    """The whole report in short passages; tables of contents are left out."""
    return [c for c in chunk_pages(pages, CHUNK, MIN_CHUNK, language or lang.current()) if c.text.count(".....") < 5]


class Index:
    """One report's passages, ready to be searched."""
    K1, B = 1.2, 0.75

    def __init__(self, chunks: list[Chunk], language: lang.Language | None = None):
        self.chunks = chunks
        self.language = language or lang.current()
        heading = self.language.re_heading
        self.texts = [" ".join(c.text.lower().split()) for c in chunks]
        self.heads = [" ".join(" ".join(line.split()).lower() for line in c.text.split("\n")
                               if len(line) < 120 and heading.match(line)) for c in chunks]
        self.mean = sum(map(len, self.texts)) / max(len(self.texts), 1) or 1.0

    def ranked(self, req: dict, terms: list[str]) -> list[Chunk]:
        """The passages that hold any of the search words or the requirement's own, best first."""
        own = [t for t in self.language.tokens(req["text"]) if t not in self.language.boilerplate]
        words = sorted({t.lower().strip() for t in [*terms, *own] if len(t.strip()) >= 3})
        n = len(self.texts)
        scores = [0.0] * n
        for word in words:
            tf = [text.count(word) for text in self.texts]
            df = sum(1 for v in tf if v)
            if not df:
                continue
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            for i, v in enumerate(tf):
                norm = self.K1 * (1 - self.B + self.B * len(self.texts[i]) / self.mean)
                scores[i] += idf * v * (self.K1 + 1) / (v + norm)
                if word in self.heads[i]:
                    scores[i] += HEAD_WEIGHT * idf
        return [self.chunks[i] for i in sorted(range(n), key=lambda i: -scores[i]) if scores[i] > 0]


def find_prompt(req: dict, hits: list[Chunk], annex: set[int] | None = None, note: str = "") -> str:
    """`hits` are given in page order. `annex`: pages that are scanned annexes; when any of the
    passages stands on one, the prompt says which."""
    mine = sorted(p for p in (annex or set()) if any(c.p_from <= p <= c.p_to for c in hits))
    head = note.format(pages=", ".join(map(str, mine))) if mine and note else ""
    return f"REQUIREMENT: {req['text'][:600]}\n\n{head}PASSAGES:\n" + "\n\n---\n\n".join(c.text for c in hits)


ANNEX_NOTE = ("NOTE: page(s) {pages} are scanned annexes, often written by someone other than the proponent (terms of "
              "reference, letters, forms). What an annex asks to be studied is not the report dealing with it.\n\n")


def parse_find(data, hits: list[Chunk], law=None) -> dict | None:
    """The model's judgement, with the quote looked for in the passages: `page` and `where` are
    set when `locate_quote` finds it there and it is not a law repeated (`law`: a `lawtext.LawWords`;
    such a quote shows nothing, and `law` is set in the judgement). None when the answer cannot be used."""
    if not isinstance(data, dict):
        return None
    said = str(data.get("status", "")).strip().lower()
    if said not in RANK:
        return None
    severity = str(data.get("severity", "medium")).lower()
    quote = str(data.get("quote") or "").strip()
    page, where = None, None
    repeats = said != "missing" and law is not None and law.holds(quote)
    if said != "missing" and not repeats:
        for c in hits:
            page = locate_quote(quote, c)
            if page is not None:
                where = c
                break
    return {"said": said, "status": said if page is not None else "missing", "quote": quote if page is not None else "",
            "page": page, "where": where, "severity": severity if severity in ("high", "medium", "low") else "medium",
            "rationale": str(data.get("rationale") or "")[:400], "asked": quote, "law": repeats}


# ---------------------------------------------- what the screen sets aside, looked at again
# The screen of what applies goes by a short description of the project, and takes a breach for a reason
# not to apply ("the site exceeds the 20-hectare open area limit"). What it sets aside is therefore asked
# about once more, one requirement to a question, on passages of the report itself. A "yes" with a quote
# of the report makes it undetermined: compared, and counted in no figure. Tried on Atlantia (2026-12-05).
ASIDE_SYSTEM = """You check whether a requirement of a law concerns a project. You get one requirement and passages \
from the project's own report (an ESIA/EIA report), each starting with its page marker. Say whether the passages \
show that the project has, does or plans what the requirement regulates: the activity, structure, substance, \
discharge, people, place or event it is about.
Whether the project meets the requirement does not matter. A project that goes beyond a limit, does less than is \
asked, or arranges the matter another way than the law demands is one the requirement concerns.
Return JSON: {"concerns": "yes"|"no", "quote": str, "reason": str}
- "yes": a sentence of the passages shows that the project has what the requirement regulates.
- "no": the passages show nothing of it, or show that the project has nothing of the kind (no dam, no health care, \
no household that moves).
"quote": for "yes", copy VERBATIM the one sentence or table line from the passages that shows it (max 300 \
characters), from one place only. Empty for "no".
"reason": max 25 words."""
ASIDE = 6                   # passages shown
ASIDE_VERSION = 1           # part of the screening's signature: another rule here, and it is due again


def parse_aside(data, hits: list[Chunk], law=None) -> dict | None:
    """Does the requirement concern the project after all? → {"concerns", "quote", "page"}, or None when
    the answer cannot be used. A yes counts only with a quote that is found in the passages and does not
    repeat a law (`law`: a `lawtext.LawWords`)."""
    if not isinstance(data, dict):
        return None
    said = str(data.get("concerns", "")).strip().lower()
    if said not in ("yes", "no"):
        return None
    quote, page = str(data.get("quote") or "").strip(), None
    if said == "yes" and not (law is not None and law.holds(quote)):
        page = next((n for n in (locate_quote(quote, c) for c in hits) if n is not None), None)
    return {"concerns": page is not None, "quote": quote if page is not None else "", "page": page}


# ------------------------------------------------------------ instructions
# See the end of extract.py: the wording in force comes from `instructions.current(key)`.
_LIST = r'Return JSON: \{"results": \[.*?\]\}'
instructions.define("method", "scope", METHOD_SYSTEM, _LIST)
instructions.define("terms", "scope", TERMS_SYSTEM, r'Return JSON: \{"terms": \[str\]\}')
instructions.define("find", "gap", FIND_SYSTEM, r'Return JSON: \{"status": .*?"rationale": str\}')
instructions.define("aside", "applicability", ASIDE_SYSTEM,
                    r'Return JSON: \{"concerns": "yes"\|"no", "quote": str, "reason": str\}')
instructions.define("check", "gap", CHECK_SYSTEM, r'Return JSON: \{"shows": "yes"\|"no", "reason": str\}')
