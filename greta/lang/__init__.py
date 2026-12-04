"""Language libraries: what GRETA must know about the language the documents are written in.

The window, the Help and the fixed text of a report are in English and stay so. What depends on
the language of the laws and the ESIA reports is gathered here, one module per language:

- which passages are shown to the model at all (`req_gate`, `commit_gate`): words that mark a
  duty in a law, and a promise or a thing in place in a report;
- where a report speaks of water, land, waste and so on (`profile`), where its summary is
  (`summary_page`), and how coordinates are written (`coord_word`, `grid_page`, the compass letters);
- where a section begins (`headings`, `upper`), so that a text is cut where its author cut it;
- how a requirement finds the commitments that may answer it: which words say nothing (`stop`,
  `boilerplate`), how a word is brought to its stem (`suffixes`), which words mean the same
  (`synonyms`, `long_names`), and whether words are written together (`compounds`);
- which language data the text recognition program reads scanned pages with (`tesseract`);
- which language the model writes in (`writes`): what it finds is written in the language of the
  documents, the quotes stand as they are.

English is `en.py`; its values are those that stood in the code before there was a library
(`advice` came later): work done in English stays valid. A new language is a new module beside it, added to `ALL` below.
The user chooses under Settings; the choice is one for the whole working folder, and every
document is read as that language.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass, field

# What a report says of the project, by subject. The keys are fixed: every library gives the
# words by which each subject is found in its language (`Language.profile`).
PROFILE_KEYS = ("water_supply", "wastewater", "water_bodies", "land", "protected_areas", "vegetation", "hazardous",
                "emissions", "solid_waste", "workforce", "approvals", "consultation")

# What every instruction to the model ends with when the documents are not in English. The
# instructions themselves stay in English, as do the names in the answer GRETA reads it by.
NOTE = ("LANGUAGE: the text you are given is in {reads}. Copy every quote exactly as it stands in the text, in its own "
        "language. Write everything else that you write yourself in {writes}. Keep the JSON keys, and the fixed "
        "values this instruction lists for a key, in English exactly as given.")


def stem(word: str, suffixes: tuple[str, ...]) -> str:
    """A word without its ending: the first ending that fits and leaves four letters is taken off."""
    for suf in suffixes:
        if word.endswith(suf) and len(word) - len(suf) >= 4:
            return word[: -len(suf)]
    return word


@dataclass
class Language:
    code: str                         # "en", "nb": what the settings file holds
    name: str                         # as the window names it
    reads: str                        # as the model is told what it reads
    writes: str                       # as the model is told what to write in
    tesseract: str                    # the language data of the text recognition program
    req_gate: str                     # a piece of a law is shown to the model when this is found in it
    commit_gate: str                  # a piece of a report, when this is found COMMIT_MIN_HITS times
    profile: dict[str, str]           # PROFILE_KEYS → where a report speaks of it
    summary_page: str                 # a page that is the report's own summary
    coord_word: str                   # just before a pair of numbers: they are coordinates
    grid_page: str                    # a page with a table of grid coordinates
    headings: str                     # the words a section opens with
    stop: frozenset[str]              # words that say nothing
    boilerplate: frozenset[str]       # stems every clause and every commitment share
    suffixes: tuple[str, ...]         # endings taken off a word, the first that fits
    synonyms: dict[str, str]          # stem → the one word that stands for all that mean the same
    long_names: str                   # the long names of an impact assessment
    upper: str = "A-Z"                # capital letters, as they stand in a character class
    lower: str = "a-z"
    north_south: str = "NS"           # the letters after a coordinate
    east_west: str = "EW"
    east: str = "E"                   # after an easting in a grid
    not_stated: str = ""              # how the model may say "not stated" in this language
    signal: frozenset[str] = frozenset()   # the commonest words: by them a text is recognised as this language
    compounds: bool = False           # words are written together ("utslippstillatelse")
    caution: str = ""                 # said under Settings when the language is chosen
    search_hint: str = ""             # added when the model is asked for search words (`search.terms_prompt`)
    advice: str = ""                  # the words of a guideline where a law has those of `req_gate` ("should")
    parts: list = field(default_factory=list, repr=False)

    def __post_init__(self):
        if set(self.profile) != set(PROFILE_KEYS):
            raise ValueError(f"language {self.code!r}: the profile must have exactly the keys {PROFILE_KEYS}")
        ns, ew, I = self.north_south, self.east_west, re.I
        self.re_req = re.compile(self.req_gate, I)
        self.re_commit = re.compile(self.commit_gate, I)
        self.re_advice = re.compile(self.advice or r"(?!)", I)
        self.re_summary = re.compile(self.summary_page, I)
        self.re_coord_word = re.compile(self.coord_word, I)
        self.re_grid_page = re.compile(self.grid_page, I)
        self.re_long_names = re.compile(self.long_names, I)
        self.re_word = re.compile(f"[{self.lower}]{{3,}}")
        self.re_not_stated = re.compile(rf"(not stated|none|n/?a|null|unknown{'|' + self.not_stated if self.not_stated else ''})\W*$", I)
        # A line that opens a new section: "PART IV", "Section 12", "4.2 Waste management",
        # "4.2.1 Noise", or a statute section such as "12.—(1) A person shall".
        self.re_heading = re.compile(rf"^\s*(?:(?:{self.headings})|\d{{1,3}}(?:\.\d{{1,3}}){{0,4}}\.?\s+[{self.upper}(]|"
                                     rf"\d{{1,3}}\.\s?[—–-]|\d{{1,3}}[{self.upper}]?\.\s*$)")     # last: a section number alone
        self.re_headline = re.compile(rf"^\s*(?:\d+(?:\.\d+)*\.?\s+)?[{self.upper}][^.\n]{{0,70}}$")   # "2.4.2 Wastewater Management"
        sec = r"\s*(?:\d{1,2}(?:[.,]\d+)?\s*[\"″”]?)?\s*"
        self.coord_patterns = [
            re.compile(rf"-?\d{{1,2}}\.\d{{3,}}\s*°?\s*[{ns}{ns.lower()}]?\s*[,;/ ]\s*-?\d{{1,3}}\.\d{{3,}}\s*°?\s*[{ew}{ew.lower()}]?"),
            re.compile(rf"\d{{1,2}}\s*°\s*\d{{1,2}}\s*['′’]{sec}[{ns}{ew}]"
                       rf"[\s,;]+\d{{1,3}}\s*°\s*\d{{1,2}}\s*['′’]{sec}[{ns}{ew}]"),
            re.compile(rf"\b\d{{6,7}}\s?m?\s?[{self.east}N]\b[\s,;/]+\b\d{{6,8}}\s?m?\s?[{self.east}N]\b"),
        ]
        self.re_coord_mark = re.compile(f"[°{ns}{ew}{ns.lower()}{ew.lower()}]")
        # The parts a written-together word may hold: the stems that have a word standing for them.
        self.parts = sorted(((s, c) for s, c in self.synonyms.items() if len(s) >= 4), key=lambda sc: -len(sc[0])) \
            if self.compounds else []

    # ---- how a requirement finds the commitments that may answer it
    def tokens(self, text: str) -> list[str]:
        return [stem(w, self.suffixes) for w in self.re_word.findall(text.lower()) if w not in self.stop]

    def match_tokens(self, text: str) -> list[str]:
        out = []
        for w in self.tokens(self.re_long_names.sub(" esia ", text)):
            if w in self.boilerplate:
                continue
            same = self.synonyms.get(w)
            out.append(same or w)
            if same is None and len(w) >= 8:          # written together: the parts count as well as the whole
                out += list(dict.fromkeys(c for s, c in self.parts if s in w))
        return out

    # ---- what the model is told
    def instruct(self, text: str) -> str:
        """An instruction as the model gets it. In English it is the instruction itself."""
        if self.code == "en":
            return text
        return text.replace("plain English", f"plain {self.writes}") + "\n" + self.note()

    def note(self) -> str:
        """What is added to every instruction; '' in English."""
        return "" if self.code == "en" else NOTE.format(reads=self.reads, writes=self.writes)


from . import en, nb                                  # noqa: E402  (they use `Language` and `stem` above)

ALL: dict[str, Language] = {x.code: x for x in (en.LANGUAGE, nb.LANGUAGE)}      # the order the window lists them in
DEFAULT = "en"

_forced: str | None = None                            # a language named here is the one in force (the tests do)
_read = {"stamp": None, "code": DEFAULT}              # the settings as last read, and when


def get(code: str) -> Language:
    return ALL.get(code, ALL[DEFAULT])


def current() -> Language:
    """The language of the documents, as chosen under Settings. The settings file is read
    again only when it has changed: this is asked for every piece of text."""
    if _forced:
        return get(_forced)
    from .. import config
    try:
        stamp = (str(config.SETTINGS_PATH), config.SETTINGS_PATH.stat().st_mtime_ns)
    except OSError:
        stamp = (str(config.SETTINGS_PATH), 0)
    if _read["stamp"] != stamp:
        _read.update(stamp=stamp, code=config.load_settings()["documents"]["language"])
    return get(_read["code"])


@contextmanager
def held():
    """A run is made with one language from its first question to its last (`Pipeline.run`):
    while this holds, another choice saved under Settings waits."""
    global _forced
    before = _forced
    _forced = current().code
    try:
        yield
    finally:
        _forced = before


def mark() -> str:
    """'' in English; otherwise a mark for the signature of a step that depends on the language:
    work done in English stays valid, and another language makes the step due."""
    code = current().code
    return "" if code == DEFAULT else f"lang:{code}"


def guess(text: str, least: int = 40) -> str | None:
    """The library language a text most looks like, by its commonest words; None when there is
    too little to go by or no language is clearly ahead."""
    words = re.findall(r"[^\W\d_]+", text.lower())[:4000]
    hits = sorted(((sum(w in x.signal for w in words), x.code) for x in ALL.values()), reverse=True)
    if not hits or hits[0][0] < least or (len(hits) > 1 and hits[0][0] < 2 * hits[1][0]):
        return None
    return hits[0][1]
