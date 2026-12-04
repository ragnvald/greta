"""A conversation with the assessments: questions about what the reports say, what the laws ask and
what GRETA found.

One question is two calls to the model, or one when it asks for a list of findings. The first
makes a question that stands alone, picks the reports and gives search words. The program then fetches passages of the reports and requirements of
the laws, searched both by words and by meaning (`Searched`), with everything GRETA holds on each
requirement. The second call answers from that material alone, with quotations.

What the program does itself, because the model was not to be relied on for it (2026-12-03): lists
and counts of findings; saying that nothing was found, with the pages looked at; and showing only
quotations that are found in what the model was given (in a report by `pdf_text.locate_quote`,
which allows small differences; in a law word for word). Nothing here writes to the
database, and no finding or report is changed by a conversation.

The two instructions are fixed: they are not among those the user can word anew."""
import array
import hashlib
import math
import re
import time

from . import config, llm, pdf_text, search, wording
from .config import load_settings
from .pdf_text import load_pages

PLAN_SYSTEM = """You prepare one turn of a conversation in which a reviewer asks about environmental impact \
assessments and the laws they answer to. You get the assessments, the conversation so far and the new question.
Return JSON: {"question": str, "documents": [int], "status": [str], "terms": [str]}
- "question": the new question rewritten so that it can be understood without the conversation.
- "documents": the numbers of the assessments it is about; all of them when it is about all or unclear.
- "status": only when it asks to list or sum up findings or problems: any of "missing", "partial", "undetermined", \
"covered". For problems in general: ["missing", "partial", "undetermined"]. Else [].
- "terms": 8 to 15 words or short phrases likely to stand in the passages that answer it."""

ANSWER_SYSTEM = """You answer a reviewer's question about environmental impact assessments. Use ONLY the material \
given: passages of the reports (P), requirements of the laws (L) with what an automated review (GRETA) holds on \
them, and counts made by the program. No other knowledge.
Return JSON: {"found": "yes"|"partly"|"no", "answer": str, "not_found": [str], "evidence": [{"id": str, "quote": str}]}
- "answer": only what the material SHOWS, at most 120 words. Name the report you speak of. Never write that a report \
lacks, omits or does not mention something: put that matter in "not_found" instead, as a few words.
- Never write an id such as P1 or L2 in "answer": ids go in "evidence" only.
- "found": "no" when the material does not answer the question at all.
- "not_found": only matters you looked for in the reports. Never GRETA's notes.
- When it is asked whether something is enough or allowed, put the figure in the report beside the requirement (L) \
and say whether they agree. Read this from the report and the law yourself, and work out the figures.
- GRETA's note on a requirement is made by a program and can be wrong. "undetermined" means it could not decide \
whether the requirement applies: it never means that there is no problem. When the passages contradict GRETA, say so.
- When the question assumes something the material contradicts, say so.
- Do not decide whether a project should be approved.
- "evidence": for every statement, the id and a quotation copied word for word from that item, at most 40 words, \
without "..."."""

MAX_REPORTS = 6
PASSAGES = {1: 12, 2: 8}            # per report; more reports share `SHARED` between them
SHARED = 15
LAW_HITS = 12
LIST_CAP = 12                       # rows of one kind and report in a list
BODY_CAP = 32000                    # characters of material; the model's window holds about this and the rest
HISTORY = 4
RRF = 60                            # how the two rankings are put together (reciprocal rank fusion)
KINDS = ("missing", "partial", "undetermined", "covered")


# The names the material is given under are the program's own: the reviewer is never shown them.
_IDS_ASIDE = re.compile(r"\s*[(\[]\s*(?:[PL]\d+\s*(?:[,;&]|and)?\s*)+[)\]]")
_ID_NAMED = re.compile(r"\b(?:[Ll]aw |LAW )L\d+\b|\bL\d+\b")
_ID_BARE = re.compile(r"\s*\bP\d+\b")


def without_ids(text: str) -> str:
    text = _IDS_ASIDE.sub("", text)
    text = _ID_BARE.sub("", _ID_NAMED.sub("the law", text))
    text = re.sub(r"\s+([.,;:])", r"\1", " ".join(text.split()))
    return text[:1].upper() + text[1:]


# ------------------------------------------------------------------ search
def embed_model(settings: dict) -> str:
    """The model that searches by meaning: the one chosen, or on Ollama one that is installed and is
    made for it. '' when there is none: the search is then by words alone."""
    s = settings["llm"]
    chosen = s["models"].get("embed", "")
    if chosen or s["provider"] != "ollama":
        return chosen if s["provider"] != "anthropic" else ""
    try:
        have = llm.list_models(s)
    except Exception:
        return ""
    fit = [m for m in have if "embed" in m.lower()]
    return next((m for m in fit if m.startswith(llm.SEARCH_MODEL)), fit[0] if fit else "")


def _unit(v) -> list[float]:
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _vectors(settings: dict, model: str, texts: list[str]) -> list[list[float]]:
    """The meaning of each text as numbers, kept on disk: a long report is worked through once."""
    nomic = "nomic" in model.lower()             # that family wants to be told which side a text is
    texts = [("search_document: " if nomic else "") + t[:6000] for t in texts]
    key = hashlib.sha256("\0".join([settings["llm"]["base_url"], model, *texts]).encode()).hexdigest()
    path = config.CACHE_DIR / "search" / f"{key}.bin"
    try:
        raw = array.array("f", path.read_bytes())
        if texts and len(raw) % len(texts) == 0 and raw:
            n = len(raw) // len(texts)
            return [list(raw[i * n:(i + 1) * n]) for i in range(len(texts))]
    except (OSError, ValueError):
        pass
    got = [_unit(v) for v in llm.embed(settings, model, texts)]
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(array.array("f", [x for v in got for x in v]).tobytes())
    except OSError:
        pass                                     # a full disk costs the keeping, not the search
    return got


class Searched:
    """Texts that can be searched by their words and, where there is a model for it, by their meaning."""

    def __init__(self, items: list, text, by_words):
        self.items, self.text, self.by_words = items, text, by_words
        self.vectors = None

    def learn(self, settings: dict, model: str) -> None:
        if model and self.vectors is None and self.items:
            self.vectors = _vectors(settings, model, [self.text(i) for i in self.items])

    def top(self, question: str, terms: list[str], n: int, settings: dict, model: str) -> list:
        rankings = [self.by_words(question, terms)]
        if model and self.vectors:
            asked = ("search_query: " if "nomic" in model.lower() else "") + question
            q = _unit(llm.embed(settings, model, [asked])[0])
            near = [sum(a * b for a, b in zip(q, v)) for v in self.vectors]
            rankings.append(sorted(range(len(near)), key=lambda i: -near[i]))
        score: dict[int, float] = {}
        for ranking in rankings:
            for rank, i in enumerate(ranking):
                score[i] = score.get(i, 0.0) + 1 / (RRF + rank)
        return [self.items[i] for i in sorted(score, key=lambda i: -score[i])[:n]]


def _rows_by_words(rows: list[dict], terms: list[str], key) -> list[int]:
    """Rows ranked by the search words they hold, rarer words counting more."""
    texts = [key(r).lower() for r in rows]
    words = {w.lower() for t in terms for w in str(t).split() if len(w) > 2}
    idf = {w: math.log(1 + len(texts) / (1 + sum(w in t for t in texts))) for w in words}
    score = [sum(idf[w] for w in words if w in t) for t in texts]
    return [i for i in sorted(range(len(rows)), key=lambda i: -score[i]) if score[i] > 0]


def _passage_search(pages: list[str]) -> Searched:
    chunks = search.passages(pages)
    index = search.Index(chunks)
    place = {id(c): i for i, c in enumerate(chunks)}
    return Searched(chunks, lambda c: c.text,
                    lambda question, terms: [place[id(c)] for c in index.ranked({"text": question}, terms)])


# ------------------------------------------------------------------ what GRETA holds
def readable(con) -> list[dict]:
    """The assessments a conversation can be had with: those with text, and whether each is analysed."""
    out = []
    for d in con.execute("SELECT * FROM documents WHERE kind='eia' ORDER BY title").fetchall():
        if not d["scanned"]:
            out.append(dict(d, analysed=bool(con.execute("SELECT 1 FROM gaps WHERE eia_id=? LIMIT 1", (d["id"],)).fetchone())))
    return out


def held(con, eia_id: int, reqs: list[dict], analysed: bool) -> dict[int, dict]:
    """For every requirement, what GRETA holds on it for this assessment: {kind, status, why}."""
    gaps = {r["req_id"]: r for r in con.execute("SELECT * FROM gaps WHERE eia_id=?", (eia_id,))}
    screen = {r["req_id"]: r for r in con.execute("SELECT * FROM applicability WHERE eia_id=?", (eia_id,))}
    out = {}
    for r in reqs:
        i = r["id"]
        g, a = gaps.get(i), screen.get(i)
        if not analysed:
            out[i] = {"kind": "not analysed", "status": "", "why": ""}
        elif a is not None and a["applies"] == "unclear":
            why = "could not be decided whether it applies: " + (a["reason"] or "")
            if g is not None:
                why = f"compared all the same and judged {g['status']}; {why}"
            out[i] = {"kind": "undetermined", "status": g["status"] if g is not None else "", "why": why}
        elif g is not None:
            out[i] = {"kind": g["status"], "status": g["status"], "why": g["rationale"] or ""}
        elif a is not None and a["applies"] == "no":
            out[i] = {"kind": "set aside", "status": "", "why": "judged not to apply: " + (a["reason"] or "")}
        else:
            out[i] = {"kind": "not compared", "status": "", "why": r["scope_reason"] or
                      "not a duty the report is expected to answer, or a general duty"}
    return out


def _whole_pieces(material: list[tuple[str, str]], items: dict) -> str:
    """The material as the model gets it, at most `BODY_CAP` characters and cut between its pieces. A
    piece there is no room for is left out whole, and taken from `items`: nothing can be quoted, or said
    to have been looked at, that the model was not shown."""
    shown, room = [], BODY_CAP
    for name, text in material:
        if len(text) <= room:
            shown.append(text)
            room -= len(text) + 2                     # the blank line between pieces
        else:
            items.pop(name, None)
    return "\n\n".join(shown)


class Conversation:
    """One conversation about the assessments chosen. Everything it needs from the database is read
    when it is made; nothing is written, and the database is not held while the model is asked."""

    def __init__(self, con, eia_ids: list[int], settings: dict | None = None, on_stage=lambda text: None):
        self.s = settings or load_settings()
        self.history: list[tuple[str, str]] = []
        chosen = [d for d in readable(con) if d["id"] in set(eia_ids)][:MAX_REPORTS]
        if not chosen:
            raise ValueError(wording.CHAT_NO_REPORT)
        on_stage(wording.CHAT_PREPARING)
        marks = ",".join("?" * len(chosen))
        ids = [d["id"] for d in chosen]
        base = ("SELECT r.id, r.text, r.quote, r.page, r.section, r.scope, r.scope_reason, d.title AS law, "
                "d.id AS law_id, d.relpath, d.sha FROM requirements r JOIN documents d ON d.id=r.doc_id "
                "WHERE r.addressee!='authority'")
        used = (f" AND r.doc_id IN (SELECT r2.doc_id FROM applicability a JOIN requirements r2 ON r2.id=a.req_id "
                f"WHERE a.eia_id IN ({marks}))")
        reqs = [dict(r) for r in con.execute(base + used + " ORDER BY r.id", ids)] \
            or [dict(r) for r in con.execute(base + " ORDER BY r.id")]
        self.reports = [dict(d, held=held(con, d["id"], reqs, d["analysed"])) for d in chosen]
        self.reqs = reqs
        self.model = embed_model(self.s)
        for d in self.reports:
            d["search"] = _passage_search(load_pages(d["relpath"], d["sha"]))
        self.laws = Searched(reqs, lambda r: f"{r['text']} {r['quote']}",
                             lambda question, terms: _rows_by_words(reqs, [*terms, *question.split()],
                                                                    lambda r: f"{r['text']} {r['quote']}"))
        if self.model:
            try:
                for n, d in enumerate(self.reports, 1):
                    on_stage(wording.chat_learning(d["title"], n, len(self.reports)))
                    d["search"].learn(self.s, self.model)
                self.laws.learn(self.s, self.model)
            except llm.LLMError as e:
                self.model, self.failed_search = "", str(e)

    def _ask(self, system: str, user: str, tokens: int) -> dict:
        data = llm.ask_json("reason", system, user, settings=self.s, max_tokens=tokens)
        return data if isinstance(data, dict) else {}

    def _listing(self, picked: list[dict], wanted: list[str]) -> list[dict]:
        """The list the program shows: GRETA's findings of the kinds asked for, missing first."""
        out = []
        for d in picked:
            for kind in (k for k in KINDS if k in wanted):
                rows = [r for r in self.reqs if d["held"][r["id"]]["kind"] == kind]
                if rows:
                    out.append({"report": d["title"], "kind": kind, "n": len(rows), "rows": [
                        {"text": r["text"], "law": r["law"], "section": r["section"] or "", "page": r["page"],
                         "law_id": r["law_id"], "quote": r["quote"] or "", "status": d["held"][r["id"]]["status"]} for r in rows[:LIST_CAP]]})
        return out

    def ask(self, question: str, on_stage=lambda text: None) -> dict:
        """One turn. Raises `llm.LLMError` when the model cannot be reached."""
        t0 = time.time()
        on_stage(wording.CHAT_LOOKING)
        listed = "\n".join(f"{i}. {d['title']}" for i, d in enumerate(self.reports, 1))
        past = "\n".join(f"Q: {q}\nA: {a[:400]}" for q, a in self.history[-HISTORY:]) or "(nothing yet)"
        plan = self._ask(PLAN_SYSTEM, f"ASSESSMENTS:\n{listed}\n\nCONVERSATION:\n{past}\n\nNEW QUESTION: {question}", 600)
        full = str(plan.get("question") or question)
        numbers = plan.get("documents") if isinstance(plan.get("documents"), list) else []
        picked = [self.reports[i - 1] for i in dict.fromkeys(n for n in numbers if isinstance(n, int))
                  if 0 < i <= len(self.reports)] or self.reports
        terms = [str(t) for t in plan.get("terms") or [] if isinstance(t, str)]
        wanted = [x for x in plan.get("status") or [] if x in KINDS]
        listing = self._listing(picked, wanted) if wanted else []
        if listing:         # a list is the program's own, and so are the words over it: asked to sum it up,
            reply = {"question": question, "standalone": full, "found": "yes",      # the model miscounted it
                     "answer": wording.chat_listed(listing), "not_found": [], "evidence": [], "dropped": 0,
                     "listing": listing, "unanalysed": [d["title"] for d in picked if not d["analysed"]],
                     "looked": [], "words_only": not self.model, "seconds": round(time.time() - t0, 1)}
            self.history.append((question, reply["answer"]))
            return reply

        material, items = [], {}                  # (name of a piece, its text); "" for what cannot be quoted
        analysed = [d for d in picked if d["analysed"]]
        if analysed:
            material.append(("", "COUNTS OF WHAT GRETA HOLDS (made by the program):\n" + "\n".join(
                f"{d['title']}: " + ", ".join(f"{k} {sum(v['kind'] == k for v in d['held'].values())}"
                                               for k in (*KINDS, "set aside", "not compared")) for d in analysed)))
        per = PASSAGES.get(len(picked), max(2, SHARED // len(picked)))
        n = 0
        for d in picked:
            hits = d["search"].top(full, terms, per, self.s, self.model)
            for c in sorted(hits, key=lambda c: c.p_from):
                n += 1
                items[f"P{n}"] = ("report", c, d)
                material.append((f"P{n}", f"[P{n}] REPORT: {d['title']}\n{c.text}"))
        why = max(60, 200 // len(picked))
        for k, r in enumerate(self.laws.top(full, terms, LAW_HITS, self.s, self.model), 1):
            items[f"L{k}"] = ("law", r, None)
            notes = "".join(f"\n    GRETA on {d['title']}: {d['held'][r['id']]['kind']} -- {d['held'][r['id']]['why'][:why]}"
                            for d in analysed)
            material.append((f"L{k}", f"[L{k}] LAW: {r['law']}, {r['section'] or ''} p.{r['page']}: {r['quote']}{notes}"))
        body = _whole_pieces(material, items)
        looked = [{"report": d["title"], "doc_id": d["id"],
                   "pages": sorted({p for kind, c, of in items.values() if kind == "report" and of is d
                                    for p in range(c.p_from, c.p_to + 1)})} for d in picked]

        on_stage(wording.CHAT_ANSWERING)
        got = self._ask(ANSWER_SYSTEM, f"CONVERSATION:\n{past}\n\nQUESTION: {full}\n\nMATERIAL:\n{body}", 900)
        answer = without_ids(str(got.get("answer") or "").strip())
        found = str(got.get("found") or "")
        if found not in ("yes", "partly", "no"):
            found = "partly" if answer else "no"
        evidence, dropped = [], 0
        for e in got.get("evidence") if isinstance(got.get("evidence"), list) else []:
            if not isinstance(e, dict):
                continue
            one = self._check(str(e.get("id", "")).strip("[] "), str(e.get("quote") or ""), items)
            if one:
                if one not in evidence:
                    evidence.append(one)
            else:
                dropped += 1
        # what was looked for in the reports and not found; remarks on the program's own material are not that
        absent = [str(x).strip() for x in got.get("not_found") or []
                  if str(x).strip() and "greta" not in str(x).lower() and not re.search(r"\b[PL]\d+\b", str(x))]
        reply = {"question": question, "standalone": full, "found": found, "answer": "" if found == "no" else answer,
                 "not_found": absent, "evidence": evidence, "dropped": dropped, "listing": [],
                 "unanalysed": [d["title"] for d in picked if not d["analysed"]] if wanted else [],
                 "looked": looked, "words_only": not self.model, "seconds": round(time.time() - t0, 1)}
        self.history.append((question, reply["answer"] or wording.CHAT_NOTHING))
        return reply

    def _check(self, key: str, quote: str, items: dict) -> dict | None:
        """The quotation as the reviewer may see it, or None when it does not stand in what was given."""
        if not quote.strip():
            return None
        kind, it, d = items.get(key, ("", None, None))
        order = ([(kind, it, d)] if it is not None else []) + list(items.values())   # the right words, wrong id
        for kind, it, d in order:
            if kind == "report":
                page = pdf_text.locate_quote(quote, it)
                if page is not None:
                    return {"kind": "report", "title": d["title"], "doc_id": d["id"], "page": page, "quote": quote}
            elif pdf_text.same_words(quote, it["quote"] or ""):
                return {"kind": "law", "title": it["law"], "doc_id": it["law_id"], "page": it["page"], "quote": quote}
        return None
