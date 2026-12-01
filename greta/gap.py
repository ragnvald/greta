"""Steps 6 and 7: applicability filter, candidate retrieval, requirement↔commitment judgement."""
from __future__ import annotations

import json
import math
import re
from collections import Counter

from . import instructions, lang
from .llm import norm_id, rows

# How a requirement finds the commitments that may answer it depends on the language of the
# documents: which words say nothing, how a word is brought to its stem, which words mean the
# same ("licence" / "certificate" / "approval"), and whether words are written together. All of
# it is in the language library (`lang.Language.tokens`, `match_tokens`).
RETRIEVER_VERSION = 2      # part of the gap signature: a better ranking means the comparison is done again


def tokens(text: str, language: lang.Language | None = None) -> list[str]:
    return (language or lang.current()).tokens(text)


def match_tokens(text: str, language: lang.Language | None = None) -> list[str]:
    return (language or lang.current()).match_tokens(text)


class Retriever:
    """BM25 over one report's commitments and statements (stdlib only).

    BM25 rather than cosine: with cosine, a three-word commitment sharing one rare word
    with the requirement outranked the sentence that actually answers it."""
    K1, B = 1.4, 0.6

    def __init__(self, commitments: list[dict], language: lang.Language | None = None):
        self.items = commitments
        self.language = language or lang.current()
        match_tokens = self.language.match_tokens
        self.docs = [Counter(match_tokens(c["text"] + " " + (c["quote"] or ""))) for c in commitments]
        self.len = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.len) / max(len(self.len), 1) or 1.0
        n = len(self.docs)
        df = Counter(t for d in self.docs for t in d)
        self.idf = {t: math.log(1 + (n - v + 0.5) / (v + 0.5)) for t, v in df.items()}

    def top(self, req: dict, k: int = 8) -> list[dict]:
        q = set(self.language.match_tokens(req["text"] + " " + (req["quote"] or "")))
        scored = []
        for c, d, n in zip(self.items, self.docs, self.len):
            norm = self.K1 * (1 - self.B + self.B * n / self.avg)
            s = sum(self.idf[t] * d[t] * (self.K1 + 1) / (d[t] + norm) for t in q if t in d)
            if c["topic"] == req["topic"] and req["topic"] != "other":
                s *= 1.3
            if c.get("ctype") == "in_place":       # a fact about the project is strong evidence when it matches
                s *= 1.15
            if s > 0:
                scored.append((s, c))
        scored.sort(key=lambda x: -x[0])
        floor = 0.3 * scored[0][0] if scored else 0     # far weaker than the best match = not related
        return [c for s, c in scored[:k] if s >= floor]


# ------------------------------------------------------------ applicability
APPLIC_SYSTEM = """You screen legal requirements for relevance to one specific project, for an \
ESIA/EIA gap analysis. Decide for each requirement whether THIS project triggers it, using the \
project characteristics given.
Return JSON: {"results": [ {"id": str, "applies": "yes"|"no"|"unclear", "reason": str} ]}
- "yes": the description shows the activity, facility, resource or situation that the requirement regulates.
- "no": the description shows a different arrangement, or gives no sign of what the requirement \
regulates. Examples: rules on abstracting water, boreholes or water licences when the project takes \
its water from the public utility; rules on effluent discharge permits when wastewater goes to the \
public sewer; duties of a licence or permit holder when the project needs no such licence; \
protected-area rules for a site not in or next to one; mining duties for a building project; \
resettlement rules where nobody is displaced; rules for vessels, forestry concessions, dams or \
irrigation the project does not have.
- A requirement does NOT apply merely because it is worded generally ("any person", "a developer"). \
Ask what it regulates, and whether this project does that.
- "unclear": ONLY when the answer depends on a specific fact the description does not state and \
which is plausible for this type of project. Do not use it as a default — make a decision.
- "reason": max 20 words, naming the project fact you relied on. Return one result for every id given."""

APPLIC_BATCH = 25


def project_brief(facts: dict, summary: str) -> str:
    """What the applicability filter knows about the project. Keys starting with
    "profile." are the project characteristics (water supply, wastewater, land …)."""
    basic = "\n".join(f"- {k}: {v}" for k, v in facts.items() if not k.startswith("profile."))
    prof = "\n".join(f"- {k[8:].replace('_', ' ')}: {v}" for k, v in facts.items() if k.startswith("profile."))
    out = f"PROJECT FACTS:\n{basic}\n\n"
    if prof:
        out += f"PROJECT CHARACTERISTICS (what the report says):\n{prof}\n\n"
    return out + f"SUMMARY:\n{summary}"


# Requirements that ask what the report must contain are screened apart, with this note: the
# filter otherwise sets them aside because the description is silent on the matter, which is
# what the comparison is to find out.
APPLIC_REPORT_NOTE = ("NOTE: each requirement below asks what the report must CONTAIN. Whether the report deals with "
                      "the matter is checked later. Answer \"no\" only when the description shows that the matter "
                      "cannot arise for this project. That the description does not mention the matter is never a "
                      "reason for \"no\" or \"unclear\": answer \"yes\".")


def applic_prompt(brief: str, reqs: list[dict], note: str = "") -> str:
    lines = "\n".join(f"{r['key']} | {r['topic']} | {r['text'][:240]}" for r in reqs)
    return f"{brief}\n\n{note + chr(10) + chr(10) if note else ''}REQUIREMENTS (id | topic | text):\n{lines}"


def parse_applic(data) -> dict[str, tuple[str, str]]:
    out = {}
    for it in rows(data, "results"):
        if it.get("id") is not None:
            a = str(it.get("applies", "unclear")).lower()
            out[norm_id(it["id"], "r")] = (a if a in ("yes", "no", "unclear") else "unclear",
                                           str(it.get("reason") or "")[:200])
    return out


# ------------------------------------------------------------- law screen
LAW_SYSTEM = """You decide which laws are relevant to one specific project, as the first step of \
an ESIA/EIA gap analysis.
Return JSON: {"results": [ {"id": str, "relevant": "yes"|"no", "reason": str} ]}
- "no" ONLY when the law clearly governs a sector or activity the project does not involve \
(e.g. a pesticides law for a quarry, a fisheries law for a project with no water body).
- General environmental, impact-assessment, land, water, waste, public-health, planning and \
labour laws are relevant to almost every project: answer "yes".
- When in doubt answer "yes". "reason": max 15 words. One result per id."""

LAW_REASON_PREFIX = "[law] "


def law_prompt(brief: str, laws: list[dict]) -> str:
    lines = []
    for l in laws:
        ex = "; ".join(t[:110] for t in l["samples"])
        lines.append(f"{l['key']} | {l['title']} | {l['n']} requirements, e.g.: {ex}")
    return f"{brief}\n\nLAWS (id | title | examples):\n" + "\n".join(lines)


def parse_laws(data) -> dict[str, tuple[bool, str]]:
    out = {}                   # keys are lower-case: "l12"
    for it in rows(data, "results"):
        if it.get("id") is not None:
            out[norm_id(it["id"], "l")] = (str(it.get("relevant", "yes")).lower() != "no",
                                           str(it.get("reason") or "")[:160])
    return out


# --------------------------------------------------------------------- gap
GAP_SYSTEM = """You are a regulator's reviewer comparing legal requirements with what an ESIA/EIA \
report says. The candidates are commitments (what the proponent promises) and statements marked \
[already in place] (what the report says exists or has been done). For each requirement, judge \
whether the candidates satisfy it. Judge the substance, as an experienced reviewer would: the \
report need not repeat the wording of the law, name the Act, or cite the section.
Return JSON: {"results": [ {"id": str, "status": "covered"|"partial"|"missing", \
"commitments": [str], "rationale": str, "severity": "high"|"medium"|"low"} ]}
Definitions:
- covered: the candidates show that what the requirement demands is done or will be done. A \
statement that the thing is already in place covers a requirement to have it (a permit held covers \
"must obtain a permit"; connection to the public sewer covers "drains must connect to a sewer"; a \
consultation that was held covers "must consult").
- partial: a MATERIAL part of what the requirement demands is not addressed (wastewater is treated, \
but nothing says it will meet the discharge standard). Not partial merely because a detail such as \
a frequency, a responsible person or a form is not spelled out.
- missing: none of the candidates address it. Candidates that are only loosely or tangentially \
related (same topic but a different duty) do NOT make it partial — answer missing.
"commitments": ids of the candidates relied on (empty for missing). "rationale": max 35 words, \
specific, written for a reviewer; do NOT write candidate ids in it.
"severity" = importance of the gap when partial/missing:
- high: ONLY (a) a legally required permit, licence or approval is not committed to, or (b) the \
gap risks serious or irreversible harm to people or the environment (toxic releases, loss of \
life, displacement without compensation, damage to protected areas).
- medium: a substantive mitigation, management or monitoring duty is not or only partly addressed. \
This is the normal level.
- low: procedural, reporting, notification or record-keeping duties. Always "low" for covered.
Return one result per id."""

GAP_BATCH = 4


def gap_prompt(items: list[tuple[dict, list[dict]]]) -> str:
    parts = []
    for req, cands in items:
        c = "\n".join(f"  {x['key']} (p.{x['page']}){' [already in place]' if x.get('ctype') == 'in_place' else ''}: "
                      f"{x['text'][:260]}" for x in cands) or "  (none)"
        parts.append(f"REQUIREMENT {req['key']} [{req['topic']}] {req['section']}: "
                     f"{req['text'][:400]}\nCANDIDATE COMMITMENTS:\n{c}")
    return "\n\n".join(parts)


def parse_gap(data) -> dict[str, dict]:
    out = {}
    for it in rows(data, "results"):
        if it.get("id") is None:
            continue
        st = str(it.get("status", "")).lower()
        sev = str(it.get("severity", "medium")).lower()
        cm = it.get("commitments") or []
        out[norm_id(it["id"], "r")] = {
            "status": st if st in ("covered", "partial", "missing") else "partial",
            "severity": sev if sev in ("high", "medium", "low") else "medium",
            "commitments": [norm_id(x, "c") for x in cm] if isinstance(cm, list) else [],
            "rationale": str(it.get("rationale") or "")[:400]}
    return out


def tidy_rationale(text: str, pages: dict[str, int]) -> str:
    """Replace leaked candidate ids (c123) with page references a reader can use."""
    text = re.sub(r"\bc\d+\b", lambda m: f"p.{pages[m.group(0)]}" if m.group(0) in pages else "another commitment", text)
    text = re.sub(r"\(\s*[,;and ]*\s*\)", "", text)             # emptied brackets
    text = re.sub(r"(\s*[,/;]\s*){2,}", ", ", text)                # ", ," runs
    text = re.sub(r"\s+([,.;])", r"\1", text)
    return re.sub(r"\s{2,}", " ", text).strip(" ,;")


# ------------------------------------------------------------ instructions
# See the end of extract.py: the wording in force comes from `instructions.current(key)`.
_LIST = r'Return JSON: \{"results": \[.*?\]\}'
instructions.define("laws", "applicability", LAW_SYSTEM, _LIST)
instructions.define("applicability", "applicability", APPLIC_SYSTEM, _LIST)
instructions.define("gap", "gap", GAP_SYSTEM, _LIST)
