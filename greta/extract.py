"""Steps 2 and 5–7: requirements, commitments, project facts, project summary."""
from __future__ import annotations

import json
import re
from typing import Callable

from . import instructions, lang, llm
from .config import TOPICS, is_guidance
from .pdf_text import OCR, _PAGE_RE, Chunk, chunk_pages, load_pages, locate_quote, page_states

TOPIC_LIST = ", ".join(TOPICS)

# ----------------------------------------------------------------- gates
# A piece of text is shown to the model only when it has the words that mark a duty (a law) or a
# promise or a thing in place (a report). The words are those of the language of the documents:
# `req_gate` and `commit_gate` of the language library (`lang`).
COMMIT_MIN_HITS = 3   # a chunk with fewer commitment words is baseline/description

# ------------------------------------------------------------- requirements
REQ_SYSTEM = f"""You extract LEGAL REQUIREMENTS from legislation for a compliance review of an \
environmental and social impact assessment (ESIA/EIA).
Return JSON: {{"requirements": [ {{"quote": str, "section": str, "requirement": str, \
"topic": str, "addressee": str, "type": str}} ]}}
Rules:
- Include only binding obligations, prohibitions, standards, limits or conditions that a project \
developer / proponent / operator / licence holder, or the impact-assessment process itself, must meet.
- "quote": copy VERBATIM from the text (max 350 characters). Never paraphrase inside the quote.
- "section": the clause reference if visible (e.g. "Section 24(1)"), else "".
- "requirement": one clear sentence in plain English restating the duty.
- "topic": one of: {TOPIC_LIST}.
- "addressee": "developer" if the duty falls on the project proponent/operator/employer/licensee; \
"authority" if it only binds a minister, agency, board or court; "other" otherwise.
- "type": one of: authorisation, standard, monitoring, reporting, assessment, consultation, \
compensation, prohibition, procedural, other.
- Skip definitions, tables of contents, commencement/repeal clauses, and purely administrative \
powers of authorities. If the text contains no such requirement return {{"requirements": []}}."""


# A guideline or a standard is read in another way than a law. It marks what it asks for with no
# fixed words ("should", "will", "is expected to", "needs to"), so every piece of it is shown to the
# model, and the instruction asks for what it recommends as well as for what it requires. Which
# documents are such, the user says (`config.GUIDANCE`).
GUIDE_VERSION = 1       # part of the mark of such a document's reading: bump when it is read in another way
GUIDE_SYSTEM = f"""You extract what a GUIDELINE or a STANDARD asks of a project and of its environmental \
and social impact assessment (ESIA/EIA), for a review of an ESIA/EIA report against it. Such a document is not \
a law: a voluntary guideline, a guidance note, a code of practice, a standard of a lender or of an industry.
Return JSON: {{"provisions": [ {{"quote": str, "section": str, "provision": str, "topic": str, \
"addressee": str, "type": str}} ]}}
Rules:
- Include a statement only when it says what is to be done, or what the assessment or its report is to cover \
or contain. Where a law says "shall", such a document often says "should", "will", "is expected to", "needs to", \
"has to" or "it is recommended that": these count as much as "must". So does each item of a list that such \
words introduce ("the assessment should: (a) ...; (b) ...").
- Leave out what only describes or explains: what a stage of the process is or is for ("scoping is used to", \
"the purpose of ... is"), what experience shows ("... will reduce the risk of delays"), why something matters \
("... is important", "... is a precondition for"), definitions, examples, lists that only illustrate, and the \
history, status and scope of application of the document itself.
- "quote": copy VERBATIM from the text (max 350 characters). Never paraphrase inside the quote.
- "section": the paragraph or clause reference if visible (e.g. "paragraph 31(b)"), else "".
- "provision": one clear sentence in plain English restating what is asked, as strongly as the text says it \
and no more: write "should" where the text says "should" or recommends, and "must" only where the text says \
"must", "shall", "will" or "is required to".
- "topic": one of: {TOPIC_LIST}.
- "addressee": "developer" if it is asked of the project proponent/client/operator, or of the impact \
assessment, its study or its report whoever prepares it; "authority" if it is asked of a government, a party \
to a convention, a lender about its own policies, or the authority that sets screening criteria, screens, \
issues terms of reference, reviews the report or decides, also where the sentence does not name it; "other" \
otherwise.
- "type": one of: authorisation, standard, monitoring, reporting, assessment, consultation, \
compensation, prohibition, procedural, other.
- If the text asks nothing of that kind return {{"provisions": []}}."""


_items = llm.rows       # the list the model was asked for, tolerant of any JSON


def _topic(v) -> str:
    v = str(v or "other").strip().lower().replace(" ", "_")
    return v if v in TOPICS else "other"


def _chunks(settings, relpath, sha) -> list[Chunk]:
    return chunk_pages(load_pages(relpath, sha), settings["llm"]["chunk_chars"])


def plan_requirements(settings, doc) -> list[tuple[Chunk, str, str]]:
    chunks = _chunks(settings, doc["relpath"], doc["sha"])
    if is_guidance(doc):                    # every piece of it, with the instruction for such documents
        system = instructions.current("guidance")
        return [(c, system, c.text) for c in chunks]
    system = instructions.current("requirements")
    gate = lang.current().re_req
    return [(c, system, c.text) for c in chunks if gate.search(c.text)]


def requirements_key(doc) -> str:
    """The name of the list in the model's answer: it differs with the instruction."""
    return "provisions" if is_guidance(doc) else "requirements"


def parse_requirements(data, chunk: Chunk, key: str = "requirements") -> list[dict]:
    """What the model took from a piece of a law, or (`key` "provisions") of a guideline or a standard."""
    out = []
    for it in _items(data, key):
        quote = str(it.get("quote") or "").strip()
        page = locate_quote(quote, chunk)
        if page is None:      # unverifiable → reject
            continue
        if str(it.get("addressee", "")).lower() not in ("developer", "authority", "other"):
            it["addressee"] = "other"
        out.append({"page": page, "section": str(it.get("section") or "")[:80],
                    "quote": quote, "text": str(it.get("requirement") or it.get("provision") or quote)[:500],
                    "topic": _topic(it.get("topic")), "addressee": str(it["addressee"]).lower(),
                    "rtype": str(it.get("type") or "other")[:30]})
    return out


def reads_as_guidance(pages: list[str], language: lang.Language | None = None) -> tuple[int, int] | None:
    """(words of advice, words of duty) when a text says "should" at least as often as it says
    "shall" and the like: it reads like a guideline, whatever it was added as. None when it does
    not, or when the language library has no words of advice.

    In the documents this was tried on, twenty laws had at most one word of advice for every
    sixteen of duty, and one guideline had three for every one. A standard that says "will"
    throughout is not recognised by this. `language`: the one the documents are read as (a report
    asks with the language its analysis was made in); the one in force when not given."""
    language = language or lang.current()
    if not language.advice:
        return None
    text = " ".join(pages)
    advice, duty = len(language.re_advice.findall(text)), len(language.re_req.findall(text))
    return (advice, duty) if advice >= max(ADVICE_LEAST, duty) else None


ADVICE_LEAST = 5        # fewer words of advice than this say nothing about what a document is


# -------------------------------------------------------------------- scope
SCOPE_SYSTEM = """You classify legal requirements for an ESIA/EIA gap analysis. An ESIA report and \
its management plan contain the proponent's commitments on how a project will be designed, built, \
operated and closed. For each requirement decide whether a reviewer would expect the ESIA to \
contain a commitment that addresses it.
Return JSON: {"results": [ {"id": str, "scope": "esia"|"outside", "reason": str} ]}
"esia" — substantive environmental, social or health-and-safety duties of a project: preventing or \
limiting pollution, emissions, effluent, noise and waste; protecting water, soil, forests, wildlife, \
protected areas and heritage; land acquisition, resettlement and compensation of affected people; \
worker and community health and safety; public consultation and disclosure; environmental \
monitoring, audits and reporting to the authority; obtaining the environmental and sector permits \
or licences the project needs; rehabilitation, closure and decommissioning; emergency preparedness.
"outside" — everything else, for example: fees, royalties, taxes and rents; application forms, \
formalities and time limits for claims or appeals; commercial or tax record-keeping; corporate, \
ownership, title-registration and transfer matters; rules for a narrow trade or event unrelated \
to how a project is designed (vessels, trophies, burials, disease notification, plant breeding, \
sale of goods); statements of offences or penalties as such; rights rather than duties; general \
duties of landowners or tenants unrelated to a development project.
"reason": max 12 words. Return one result per id. When genuinely unsure choose "esia"."""

SCOPE_BATCH = 25


def scope_prompt(reqs: list[dict]) -> str:
    return "REQUIREMENTS (id | law | topic | text):\n" + "\n".join(
        f"{r['key']} | {r['law'][:50]} | {r['topic']} | {r['text'][:300]}" for r in reqs)


def parse_scope(data) -> dict[str, tuple[str, str]]:
    out = {}
    for it in _items(data, "results"):
        if it.get("id") is not None:
            sc = str(it.get("scope", "esia")).lower()
            out[llm.norm_id(it["id"], "r")] = ("outside" if sc == "outside" else "esia", str(it.get("reason") or "")[:160])
    return out


# A second, narrow question for the "esia" ones only. Asking for three classes in
# one prompt made the model use "general" as a dustbin for everything administrative.
# The list is closed on purpose: every bullet is a kind of duty that no ESIA answers,
# because it binds whatever the report says or only arises if something happens later.
GENERAL_SYSTEM = """You sort legal requirements for an ESIA/EIA gap analysis. Some duties cannot be \
answered by a commitment in an ESIA report, because they bind every regulated person whatever the \
report says, or arise only if something happens later. Mark a requirement generic ONLY if it is one of these:
- allow inspectors, officers or the authority to enter, inspect, search or take samples;
- produce or hand over documents, records, licences or information when an officer or the authority asks;
- answer questions, assist, or not obstruct, hinder or give false information to officers;
- comply with orders, directions, notices or requirements IF the authority issues them to the person \
("comply with an order", "do X when served with a notice", "as specified in a protection order", \
"when directed by an inspector"), or obey measures in a declared emergency;
- a liability rule that applies only IF damage, pollution or an offence occurs (who must pay for \
clean-up, remediation or compensation "caused by" the person);
- a rule about what an application, licence, permit or public notice must CONTAIN, or about what the \
authority or its officer ("designated person", "licensing officer") must do, decide or publish;
- a duty of a licence or permit holder to notify the authority of later changes, or about renewal, \
transfer or surrender of the licence.
Everything else is NOT generic, in particular: duties to obtain a permit, licence or approval; to \
prepare, submit or follow a plan (environmental management, rehabilitation, closure, emergency, \
resettlement), even when the plan is part of an application; to \
consult; to monitor, audit, keep environmental records or report periodically on the project; to \
report spills, accidents or incidents; to prevent, limit, treat or clean up pollution; to meet a \
standard or limit; to compensate or resettle people affected by the project; to rehabilitate.
Return JSON: {"results": [ {"id": str, "generic": true|false} ]}  One result per id. When unsure: false."""


def parse_general(data) -> dict[str, bool]:
    return {llm.norm_id(it["id"], "r"): it.get("generic") is True for it in _items(data, "results")
            if it.get("id") is not None and isinstance(it.get("generic"), bool)}


# -------------------------------------------------------------- commitments
COMMIT_SYSTEM = f"""You extract from an environmental and social impact assessment (ESIA/EIA) report \
what a reviewer can hold the project proponent to. Two kinds of statement count:
(a) COMMITMENTS: concrete promises about what the proponent will do to avoid, mitigate, monitor, \
compensate or comply with obligations ("will", "shall", "is committed to", "will be provided").
(b) STATEMENTS THAT SOMETHING IS ALREADY IN PLACE for this project and that a law could require: a \
permit, licence, certificate or approval obtained or applied for; connection to a public water supply, \
sewer or waste collection service; consultations held with named authorities or communities; land \
acquired, leased or compensated; facilities built or installed (toilets, septic tank, drainage, bunds, \
fire equipment, fencing).
Return JSON: {{"commitments": [ {{"quote": str, "commitment": str, "topic": str, "type": str}} ]}}
Rules:
- Exclude descriptions of the natural or social baseline (climate, geology, demography), impact \
predictions, summaries of what a law says, and generic statements of intent without an action.
- "quote": copy VERBATIM from the text (max 350 characters).
- "commitment": one clear sentence in plain English.
- "topic": one of: {TOPIC_LIST}.
- "type": one of: mitigation, monitoring, compliance, compensation, consultation, training, \
management_plan, reporting, in_place, other. Use "in_place" for every statement of kind (b).
If there are none return {{"commitments": []}}."""


# A scanned annex is usually somebody else's text: the authority's terms of reference, a letter, a form,
# a title deed. Read with OCR it becomes part of the report's text, and its instructions must not be taken
# for the proponent's promises. The note travels with the text of the pieces concerned only, so every
# other piece is asked about exactly as before.
ANNEX_NOTE = ("NOTE: page(s) {pages} of this text are scanned annexes, read by text recognition. An annex is often "
              "written by someone other than the proponent: terms of reference or a letter from the authority, a "
              "form, a title deed, an agreement. From those pages take only two things. (1) What shows that something "
              "IS IN PLACE for the project (an approval granted, land held or leased, an agreement signed, "
              "compensation valued or paid): type in_place. (2) A condition that such an approval or agreement "
              "imposes on the project (\"must be provided before occupation\"): type compliance, and say in the "
              "\"commitment\" sentence that it is a condition of that approval. A condition is an obligation, not "
              "something in place. Instructions about what the study or its report must contain (terms of "
              "reference) are not commitments.\n\n")


def annex_pages(relpath: str, sha: str) -> set[int]:
    """Numbers of the pages that are scanned annexes read by OCR — none when most of the
    document is scanned, for then the scan IS the report."""
    states = page_states(relpath, sha)
    got = {i for i, s in enumerate(states, 1) if s == OCR}
    return got if len(got) < 0.5 * len(states) else set()


def plan_commitments(settings, doc):
    annex = annex_pages(doc["relpath"], doc["sha"])
    system, out, gate = instructions.current("commitments"), [], lang.current().re_commit
    for c in _chunks(settings, doc["relpath"], doc["sha"]):
        if len(gate.findall(c.text)) < COMMIT_MIN_HITS:
            continue
        mine = sorted(annex & {int(n) for n in _PAGE_RE.findall(c.text)})
        note = ANNEX_NOTE.format(pages=", ".join(map(str, mine))) if mine else ""
        out.append((c, system, note + c.text))
    return out


def parse_commitments(data, chunk: Chunk) -> list[dict]:
    out = []
    for it in _items(data, "commitments"):
        quote = str(it.get("quote") or "").strip()
        page = locate_quote(quote, chunk)
        if page is None:
            continue
        out.append({"page": page, "quote": quote,
                    "text": str(it.get("commitment") or quote)[:500],
                    "topic": _topic(it.get("topic")), "ctype": str(it.get("type") or "other")[:30]})
    return out


# -------------------------------------------------------------------- facts
FACT_KEYS = ["document_title", "project_name", "proponent", "consultant", "sector", "purpose",
             "location", "district_or_region", "country", "area_size", "scale_or_capacity",
             "report_date", "approving_authority"]

FACT_SYSTEM = f"""You read the opening pages of an environmental and social impact assessment \
(ESIA/EIA) report and extract basic project facts.
Return JSON with exactly these keys (string value, or null if not stated): {FACT_KEYS}.
- proponent = the project owner/developer responsible for the project.
- consultant = the firm that prepared the report.
- approving_authority = the government body that reviews/approves the assessment, if named.
- An organisation named only as owner/developer ("owned by", "submitted by" with no separate \
author) is the proponent, not the consultant. If only one organisation is named, consultant is null.
- Copy names exactly as written. Do not guess; use null when unsure."""

# How coordinates are written (degrees with the letters of the compass, or a grid) and the words
# that announce them are those of the language of the documents: `coord_patterns`, `coord_word`
# and `grid_page` of the language library.
_GRID_PAIR = re.compile(r"\b(\d{6})(?:\.\d+)?\s+(\d{7})(?:\.\d+)?\b")   # table cells: E then N


def find_coordinates(pages: list[str], limit: int = 12, language: lang.Language | None = None) -> list[dict]:
    language = language or lang.current()
    patterns = language.coord_patterns
    seen, out = set(), []
    for i, text in enumerate(pages, 1):
        if language.re_grid_page.search(text):       # coordinate tables without E/N suffixes
            for m in _GRID_PAIR.finditer(text):
                val = f"{m.group(1)} E, {m.group(2)} N (grid)"
                if val not in seen and len(out) < limit:
                    seen.add(val)
                    out.append({"value": val, "page": i})
        for pat in patterns:
            for m in pat.finditer(text):
                # Bare decimal pairs are everywhere (areas, amounts): demand a marker in
                # the match or a coordinate word just before it.
                if pat is patterns[0] and not (language.re_coord_mark.search(m.group(0)) or
                                               language.re_coord_word.search(text[max(0, m.start() - 250):m.start()])):
                    continue
                val = re.sub(r"\s+", " ", m.group(0)).strip()
                if val not in seen:
                    seen.add(val)
                    out.append({"value": val, "page": i})
                if len(out) >= limit:
                    return out
    return out


def _is_toc(page: str) -> bool:
    """Contents / list-of-tables pages: dot leaders, no facts — skip them."""
    return len(re.findall(r"\.{6,}", page)) >= 6


def facts_prompt(pages: list[str], max_chars: int = 12000) -> str:
    buf = []
    n = 0
    for i, p in enumerate(pages[:40], 1):
        if _is_toc(p):
            continue
        if n + len(p) > max_chars:
            p = p[: max(0, max_chars - n)]
        buf.append(f"[[PAGE {i}]]\n{p}")
        n += len(p)
        if n >= max_chars:
            break
    return "\n".join(buf)


def parse_facts(data) -> dict:
    if not isinstance(data, dict):
        return {}
    out = {}
    for k in FACT_KEYS:
        v = data.get(k)
        if isinstance(v, (str, int, float)) and str(v).strip() and str(v).strip().lower() not in ("null", "none", "n/a"):
            out[k] = str(v).strip()[:300]
    if out.get("consultant") and out.get("consultant") == out.get("proponent"):
        del out["consultant"]     # one organisation named → it is the proponent
    return out


# ------------------------------------------------------------------ profile
# What the project physically does and uses, in the report's own words. The applicability
# filter needs these to decide (a hotel on public water does not trigger water-licence
# rules); a 150-word summary does not carry them. key → the label in the report. Where to look
# for each is a matter of the language of the documents: `profile` of the language library.
PROFILE_LABELS = {
    "water_supply": "Water supply", "wastewater": "Wastewater and sewage",
    "water_bodies": "Rivers, wetlands and water bodies", "land": "Land, resettlement and compensation",
    "protected_areas": "Protected or sensitive areas", "vegetation": "Vegetation clearing",
    "hazardous": "Fuel, explosives and hazardous substances", "emissions": "Dust, emissions and noise sources",
    "solid_waste": "Solid waste", "workforce": "Workforce", "approvals": "Approvals held or applied for",
    "consultation": "Consultations held"}
PROFILE_KEYS = list(lang.PROFILE_KEYS)
assert list(PROFILE_LABELS) == PROFILE_KEYS


def profile_words(language: lang.Language | None = None) -> list[str]:
    """Where a report speaks of each subject, in the order of PROFILE_KEYS. Part of the facts signature."""
    language = language or lang.current()
    return [language.profile[k] for k in PROFILE_KEYS]

PROFILE_SYSTEM = f"""You read excerpts of an environmental and social impact assessment (ESIA/EIA) report and \
describe the project, so that a reviewer can decide which legal requirements this project triggers.
Return JSON with exactly these keys: {PROFILE_KEYS}. The value of each key is an object \
{{"statement": str, "quote": str}}:
- "statement": one or two short sentences (max 35 words) saying what the report states about THIS project.
- "quote": the one sentence or phrase from the excerpts that best supports the statement, copied \
VERBATIM (max 200 characters). Never paraphrase inside the quote.
What each key is about:
- water_supply: where the project gets its water (public water utility, own borehole, river abstraction, tanker).
- wastewater: where sewage and wastewater go (public sewer, septic tank, treatment plant, discharge to a river).
- water_bodies: rivers, streams, wetlands, lakes or dams on or near the site, with distance if given; any works in them or discharge to them.
- land: how the land is held or acquired; whether anyone is displaced, relocated or compensated.
- protected_areas: any forest reserve, park, wildlife area, heritage site or graves on or near the site.
- vegetation: whether trees or vegetation are cleared, and roughly how much.
- hazardous: fuel, explosives, chemicals or other hazardous substances stored or used.
- emissions: the main sources of dust, air emissions and noise.
- solid_waste: the kinds of solid waste and how they are disposed of.
- workforce: number of workers; any workers' camp.
- approvals: permits, licences, certificates or approvals the report says are already held or applied for.
- consultation: which authorities and communities the report says were consulted.
Use only what the excerpts say about the project itself, not what laws require in general. An \
excerpt that discusses alternatives describes options that were weighed, often rejected: prefer the \
sentence that states what the project does or is connected to. If the excerpts say nothing on a key, \
use {{"statement": "not stated", "quote": ""}}. Do not guess."""


PROFILE_VERSION = 3      # bump when the choice of excerpts changes; part of the facts signature


PROFILE_ANNEX = ("Excerpts marked “scanned annex” come from attachments to the report: terms of reference from the "
                 "authority, letters, forms, title deeds, approvals. Terms of reference say what the study must "
                 "cover, not what the project does: take no project fact from an instruction. A deed, a permit or "
                 "an approval letter does show what is held or approved.\n\n")


def profile_prompt(pages: list[str], per_topic: int = 1800, window: int = 240, top_pages: int = 8,
                   annex: set[int] | None = None, language: lang.Language | None = None) -> str:
    """For each topic, the passages of the report that say most about it.

    A page counts for more when the topic stands in a heading on it (the section written
    about that topic), and the excerpts are spread over several pages — one from each of
    the best pages before a second from any — so that one long discussion (of rejected
    alternatives, say) cannot crowd out the sentence that states what the project does.

    `annex`: numbers of the pages that are scanned annexes (read by OCR). Their excerpts
    are marked as such, and the prompt then says what an annex is; without any, the
    prompt is word for word what it was."""
    annex = annex or set()
    language = language or lang.current()
    marked = False
    parts = []
    for key, pat in zip(PROFILE_KEYS, profile_words(language)):
        rx = re.compile(pat, re.I)
        scored = []
        for i, page in enumerate(pages):
            if _is_toc(page):
                continue
            hits = list(rx.finditer(page))
            if not hits:
                continue
            lines = [(m, page[page.rfind("\n", 0, m.start()) + 1: (page.find("\n", m.end()) + 1 or len(page) + 1) - 1]) for m in hits]
            heads = [m for m, line in lines if language.re_headline.match(line)]
            scored.append((len(hits) + (6 if heads else 0), -i, i, heads + [m for m in hits if m not in heads]))
        scored.sort(reverse=True)
        queues = [(i, ms) for _score, _neg, i, ms in scored[:top_pages]]
        got, size, seen, depth = [], 0, set(), 0
        while size < per_topic and any(depth < len(ms) for _i, ms in queues):
            for i, ms in queues:
                if depth >= len(ms) or size >= per_topic:
                    continue
                m = ms[depth]
                slot = (i, m.start() // window)
                if slot in seen:
                    continue
                seen.update({slot, (i, m.start() // window + 1), (i, m.start() // window - 1)})
                text = re.sub(r"\s+", " ", pages[i][max(0, m.start() - window // 2): m.end() + window * 3 // 2]).strip()
                marked = marked or i + 1 in annex
                got.append(f"[p.{i + 1}{', scanned annex' if i + 1 in annex else ''}] …{text}…")
                size += len(text)
            depth += 1
        parts.append(f"## {key}\n" + ("\n".join(got) or "(nothing found in the report)"))
    return (PROFILE_ANNEX if marked else "") + "EXCERPTS BY TOPIC:\n\n" + "\n\n".join(parts)


# which finding topic a characteristic speaks to, when it is offered as evidence
PROFILE_TOPIC = {"water_supply": "water", "wastewater": "water", "water_bodies": "water", "land": "land_and_resettlement",
                 "protected_areas": "biodiversity", "vegetation": "biodiversity", "hazardous": "hazardous_materials",
                 "emissions": "air_quality", "solid_waste": "waste", "workforce": "labour_and_safety",
                 "approvals": "permits_licensing", "consultation": "consultation"}


def parse_profile(data, pages: list[str] | None = None) -> dict:
    """{key: {"text": statement, "quote": verbatim support or "", "page": page of the quote or None}}
    for the keys the report says something about. A quote is kept only if it really stands
    in the report; then the statement can serve as evidence with a page number."""
    from .pdf_text import _norm
    if not isinstance(data, dict):
        return {}
    normed = None
    out = {}
    not_stated = lang.current().re_not_stated         # "not stated", also as the language of the documents says it
    for k in PROFILE_KEYS:
        v = data.get(k)
        if isinstance(v, str):                       # tolerated: the statement alone
            v = {"statement": v}
        if not isinstance(v, dict) or not isinstance(v.get("statement"), str):
            continue
        text = re.sub(r"\s+", " ", v["statement"]).strip()[:300]
        if not text or not_stated.match(text):
            continue
        quote, page = str(v.get("quote") or "").strip()[:350], None
        q = _norm(quote)
        if pages and len(q) >= 12:
            normed = normed or [_norm(p) for p in pages]
            page = next((i for i, p in enumerate(normed, 1) if q in p), None)
        out[k] = {"text": text, "quote": quote if page else "", "page": page}
    return out


# ------------------------------------------------------------------ summary
SUMMARY_SYSTEM = """You write a neutral project summary for a regulator reviewing an ESIA/EIA report.
Return JSON: {"summary": str}. 120–200 words, plain English, factual only: what the project is, \
where, who is responsible, scale, main activities and main environmental/social sensitivities. \
Use only the facts and text provided; do not add information."""


def summary_prompt(facts: dict, coords: list[dict], pages: list[str]) -> str:
    # Prefer an executive-summary page if one can be found, else the opening pages.
    text, own = "", lang.current().re_summary
    for i, p in enumerate(pages[:40]):
        if own.search(p) and len(p) > 800:
            text = "\n".join(pages[i:i + 3])
            break
    text = (text or "\n".join(pages[:6]))[:9000]
    fl = "\n".join(f"- {k}: {v}" for k, v in facts.items())
    cl = "\n".join(f"- {c['value']} (p.{c['page']})" for c in coords[:4])
    return f"KNOWN FACTS:\n{fl}\nCOORDINATES FOUND:\n{cl or '- none'}\n\nREPORT TEXT:\n{text}"


# ------------------------------------------------------------ instructions
# The wordings above are GRETA's standard. The user may change them (Settings, the instructions), so
# whoever asks the model takes the wording in force from `instructions.current(key)`, never the
# constant. The pattern finds the sentence that fixes the form of the answer: it must stay.
_LIST = r'Return JSON: \{"%s": \[.*?\]\}'
instructions.define("requirements", "requirements", REQ_SYSTEM, _LIST % "requirements")
instructions.define("guidance", "requirements", GUIDE_SYSTEM, _LIST % "provisions")
instructions.define("scope", "scope", SCOPE_SYSTEM, _LIST % "results")
instructions.define("general", "scope", GENERAL_SYSTEM, _LIST % "results")
instructions.define("commitments", "commitments", COMMIT_SYSTEM, _LIST % "commitments")
instructions.define("facts", "facts", FACT_SYSTEM,
                    r"Return JSON with exactly these keys \(string value, or null if not stated\): \[.*?\]")
instructions.define("profile", "facts", PROFILE_SYSTEM,
                    r'Return JSON with exactly these keys: \[.*?\]\. The value of each key is an object '
                    r'\{"statement": str, "quote": str\}')
instructions.define("summary", "summary", SUMMARY_SYSTEM, r'Return JSON: \{"summary": str\}')
