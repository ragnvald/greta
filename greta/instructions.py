"""The instructions GRETA gives the language model, and the user's own wording of them.

Each step of the analysis asks the model with an instruction: what to look for and how to judge.
The standard wording stands in the code (`extract.py`, `gap.py`, `search.py`), which registers it here with
`define`. In the window Settings opens the user may change a wording; the changed one is kept in
`data/instructions.json` and is the one in force from then on (`current`).

The rest of GRETA needs nothing more than `current`, because of how it already works:

- A step's mark of "done" is made from the wording in force (`pipeline.text_sig`, `facts_sig`,
  …). A step whose instruction was changed is therefore due again, and a wording that is set
  back to the standard finds the work done with the standard still valid.
- Answers are stored per wording (`llm`), so going back to an earlier wording costs nothing.

One sentence of every instruction says in which form the model must answer. GRETA reads the
answer by it, so it must stay word for word (`Instruction.keep`, `problems`). A wording that has
lost it is never used: `current` falls back on the standard.

A **set** is the user's wordings in a file of its own, to keep or to hand to others (`save_set`,
`read_set`, `use_set`). It holds only what differs from the standard: a set made with one version
of GRETA does not carry that version's standard wordings into a later one. Using a set puts it in
the place of what the user had; an instruction the set does not name is the standard afterwards.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import __version__, config, lang

STORE = config.DATA_DIR / "instructions.json"       # {key: the user's wording}; a key that is absent is standard
SET_FORMAT = "greta-prompts"                        # what a set file says it is
SET_SUFFIX = ".greta-prompts.json"
SET_LIMIT = 1_000_000                               # bytes: far more than every instruction rewritten at length

# The order the window shows them in: the order the analysis uses them.
ORDER = ("requirements", "guidance", "scope", "general", "method", "terms", "commitments", "facts", "profile", "summary",
         "laws", "applicability", "aside", "gap", "find", "check")


@dataclass(frozen=True)
class Instruction:
    key: str
    step: str          # the step of the analysis that uses it (a name in pipeline.STEPS)
    standard: str      # GRETA's own wording
    keep: str          # the sentence that fixes the form of the answer: must stay as it is


_ALL: dict[str, Instruction] = {}
_read = {"stamp": None, "own": {}}                   # the store as last read, and when


def define(key: str, step: str, standard: str, keep: str) -> str:
    """Register a standard wording. `keep` is a pattern that finds the sentence fixing the answer's form."""
    found = re.search(keep, standard, re.S)
    if key not in ORDER or not found:
        raise ValueError(f"instruction {key!r}: not in ORDER, or the sentence to keep was not found")
    _ALL[key] = Instruction(key, step, standard, found.group(0))
    return standard


def every() -> list[Instruction]:
    return [_ALL[k] for k in ORDER if k in _ALL]


def get(key: str) -> Instruction:
    return _ALL[key]


def _own() -> dict[str, str]:
    """The user's wordings. The file is read again only when it has changed: `current` is asked
    once for every question to the model."""
    try:
        stamp = (str(STORE), STORE.stat().st_mtime_ns)
    except OSError:
        stamp = (str(STORE), 0)
    if _read["stamp"] != stamp:
        own: dict[str, str] = {}
        if stamp[1]:
            try:
                data = json.loads(STORE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}                            # a file that cannot be read changes nothing
            if isinstance(data, dict):
                own = {k: v for k, v in data.items() if k in ORDER and isinstance(v, str)}
        _read.update(stamp=stamp, own=own)
    return _read["own"]


def tidy(text: str) -> str:
    return "\n".join(line.rstrip() for line in str(text).replace("\r\n", "\n").split("\n")).strip()


def problems(key: str, text: str) -> list[str]:
    """Why a wording cannot be used: "empty", or "format" when the sentence that fixes the form
    of the answer is no longer in it. An empty list: it can be used."""
    if not tidy(text):
        return ["empty"]
    return [] if _ALL[key].keep in text else ["format"]


def wording(key: str) -> str:
    """The wording in force: the user's own if there is one that can be used, else the standard.
    It is what the window shows and the user changes."""
    inst = _ALL[key]
    own = _own().get(key)
    return own if own is not None and not problems(key, own) else inst.standard


def current(key: str) -> str:
    """The instruction as the model gets it: the wording in force, and, when the documents are
    not in English, what the language library adds to it (in which language to write). In English
    it is the wording itself. The marks of "done" are made from this, so another language makes
    the steps due."""
    return lang.current().instruct(wording(key))


def is_own(key: str) -> bool:
    return wording(key) != _ALL[key].standard


def changed() -> dict[str, str]:
    """The instructions in force that are not the standard: key → a short mark of the wording."""
    return {i.key: hashlib.sha256(wording(i.key).encode()).hexdigest()[:10] for i in every() if is_own(i.key)}


def state() -> dict[str, str]:
    """What an analysis notes of how the model was instructed (`Pipeline._note_wording`): the
    user's own wordings, and the language of the documents when it is not English. A report
    made under another state than the one in force says that it is out of date."""
    code = lang.current().code
    return {**changed(), **({} if code == lang.DEFAULT else {"language": code})}


def mark(*keys: str) -> str:
    """'' while every one of these instructions is the standard; else a mark of the wordings in
    force. For the signature of a step that did not carry its instruction before there was a
    choice: standard work stays valid, changed wording makes the step due."""
    own = {k: v for k, v in changed().items() if k in keys}
    return "own:" + hashlib.sha256(json.dumps(own, sort_keys=True).encode()).hexdigest()[:10] if own else ""


def _write(own: dict[str, str]) -> None:
    config.ensure_dirs()
    config.write_text_atomic(STORE, json.dumps(own, indent=2, ensure_ascii=False))
    _read["stamp"] = None


def save(key: str, text: str) -> bool:
    """Keep the user's wording. The standard wording is kept as "no wording of one's own".
    Returns whether the wording in force changed. Raises ValueError for a wording that cannot be used."""
    text = tidy(text)
    bad = problems(key, text)
    if bad:
        raise ValueError(bad[0])
    before = wording(key)
    own = dict(_own())
    if text == tidy(_ALL[key].standard):
        own.pop(key, None)
    else:
        own[key] = text
    _write(own)
    return wording(key) != before


def reset(key: str | None = None) -> bool:
    """Back to the standard wording: of one instruction, or of all. Returns whether anything changed."""
    own = dict(_own())
    if not (own if key is None else key in own):
        return False
    if key is None:
        own = {}
    else:
        del own[key]
    _write(own)
    return True


# ------------------------------------------------------------------ sets
class SetError(ValueError):
    """Why a file cannot be used as a set: "unreadable", "large", "not_a_set" or "empty"."""


@dataclass(frozen=True)
class SetFile:
    wordings: dict[str, str]      # key → wording, every one of them usable
    unusable: list[str]           # keys whose wording cannot be used: empty, or without the sentence to keep
    unknown: int                  # entries for instructions this version of GRETA does not have


def save_set(path: Path) -> int:
    """Write the user's own wordings to a set file. Returns how many it holds."""
    own = {i.key: wording(i.key) for i in every() if is_own(i.key)}
    data = {"format": SET_FORMAT, "version": 1, "made_with": f"GRETA {__version__}", "instructions": own}
    config.write_text_atomic(Path(path), json.dumps(data, indent=2, ensure_ascii=False))
    return len(own)


def read_set(path: Path) -> SetFile:
    """A set file, looked through before any of it is used. Raises SetError."""
    try:
        if Path(path).stat().st_size > SET_LIMIT:
            raise SetError("large")
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise SetError("unreadable") from e
    except SetError:
        raise
    except (ValueError, RecursionError) as e:       # not JSON, or not text
        raise SetError("not_a_set") from e
    if not isinstance(data, dict) or data.get("format") != SET_FORMAT or not isinstance(data.get("instructions"), dict):
        raise SetError("not_a_set")
    wordings, unusable, unknown = {}, [], 0
    for key, text in data["instructions"].items():
        if key not in _ALL:
            unknown += 1
            continue
        try:
            text.encode("utf-8")                    # a number has no encode; half a character cannot be written
            text = tidy(text)
        except (AttributeError, UnicodeError):
            unusable.append(key)
            continue
        if problems(key, text):
            unusable.append(key)
        else:
            wordings[key] = text
    if not wordings:
        raise SetError("empty")
    return SetFile(wordings, [k for k in ORDER if k in unusable], unknown)


def _differing(wordings: dict[str, str]) -> dict[str, str]:
    """Of a set's wordings, those that are not simply the standard."""
    return {k: tidy(v) for k, v in wordings.items() if tidy(v) != tidy(_ALL[k].standard)}


def would_change(wordings: dict[str, str]) -> bool:
    return _differing(wordings) != {k: tidy(wording(k)) for k in changed()}


def would_lose(wordings: dict[str, str]) -> list[str]:
    """The instructions whose wording of the user's own is gone if this set takes its place."""
    new = _differing(wordings)
    return [k for k in ORDER if k in changed() and new.get(k) != tidy(wording(k))]


def use_set(wordings: dict[str, str]) -> bool:
    """Put a set in the place of the user's wordings: an instruction it does not name is the
    standard afterwards. Returns whether anything in force changed."""
    bad = [k for k, v in wordings.items() if problems(k, tidy(v))]
    if bad:
        raise ValueError(bad[0])
    before = changed()
    _write(_differing(wordings))
    return changed() != before
