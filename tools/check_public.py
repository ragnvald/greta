#!/usr/bin/env python3
"""Before a commit, and before the repository is opened: does what git would publish hold
something it must not?

    .venv/bin/python tools/check_public.py           what a commit made now would hold
    .venv/bin/python tools/check_public.py HEAD      what a commit that exists holds

Four rules:

1. The working notes are not in git (NOTES below; .gitignore lists them).
2. Nothing names a folder on the computer GRETA is written on.
3. An ESIA report may be named; what it says may not be shown. No run of six words in a
   public file may stand in one of the reports in eia/ (the typed text, and what was read of
   the scanned pages), unless it also stands in a law or is a phrase every such report has.
   Texts in tests and in the guide are made up; a sentence taken from a real report as a test
   case is replaced by an invented one of the same shape.
4. No word of the author's own list stands in a public file. The list is a file on the author's
   computer, one word or phrase on a line, and is not in git: a list of what must not be said
   would say it. It is the file that `git config greta.words` names in this repository's own
   configuration (a path from the repository's folder, or a full one), or data/private_words.txt.

The reports, the laws, the list and the stored readings on this computer are read, and what is
found is printed. Nothing from them is written anywhere. Exit code 1 when something was found.
"""
from __future__ import annotations

import glob
import json
import re
import subprocess
import sys
from pathlib import Path

import pymupdf

REPO = Path(__file__).resolve().parent.parent
NOTES = {"agents.md", "learning.md", "history.md", "claude.md"}
N = 6                                              # words in a row that count as a quotation
# Phrases every report of this kind has; a run of words that contains one says nothing about a report.
GENERIC = ("social impact assessment", "end of the project", "environmental and social management plan",
           "environmental and social framework", "health and safety of workers", "who will be responsible for",
           "of the volume of the largest")
NOT_TEXT = (".png", ".gif", ".icns", ".ico", ".jpg")
OTHERS_TEXT = "tools/licenses/"                    # licence texts, word for word, by their authors
WORDS = REPO / "data" / "private_words.txt"        # rule 4: the author's own list, where no other place is named


def word_list() -> Path:
    """Where the author's own list is: named in this repository's own configuration, which is
    never published, or the usual place in data/, which is not in git."""
    named = subprocess.run(["git", "-C", str(REPO), "config", "--get", "greta.words"],
                           capture_output=True, text=True).stdout.strip()
    return (REPO / named).resolve() if named else WORDS


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def runs(text: str) -> set[str]:
    w = words(text)
    return {" ".join(w[i:i + N]) for i in range(len(w) - N + 1)}


def strings(x):
    """Every piece of text in a stored reading, whatever its layout."""
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings(v)


def text_of(folder: str) -> set[str]:
    out: set[str] = set()
    for pdf in sorted(p for p in (REPO / folder).rglob("*") if p.suffix.lower() == ".pdf" and p.is_file()):  # as GRETA
        try:
            with pymupdf.open(pdf) as doc:
                out |= runs(" ".join(page.get_text() for page in doc))
        except Exception:                          # a PDF that cannot be opened has no text to give away
            continue
    return out


def public_files(rev: str | None) -> dict[str, str]:
    """Path → text of every file git would publish: of a commit, or of one made now."""
    git = lambda *a: subprocess.run(["git", "-C", str(REPO), *a], capture_output=True, text=True, errors="replace").stdout
    if rev:
        names = [n for n in git("ls-tree", "-r", "--name-only", rev).split("\n") if n]
        return {n: git("show", f"{rev}:{n}") for n in names if not n.endswith(NOT_TEXT)}
    names = [n for n in git("ls-files", "-co", "--exclude-standard").split("\n") if n]
    return {n: (REPO / n).read_text(errors="replace") for n in names if not n.endswith(NOT_TEXT) and (REPO / n).is_file()}


def main() -> int:
    rev = sys.argv[1] if len(sys.argv) > 1 else None
    files = public_files(rev)
    found = 0

    print(f"1. Working notes in {'the commit ' + rev if rev else 'what a commit would hold'}:")
    notes = sorted(n for n in files if n.lower() in NOTES)
    for n in notes:
        print(f"   {n}")
    print("   none" if not notes else f"   {len(notes)} found")
    found += len(notes)

    print("2. Folders of this computer:")
    # Made-up users may be named: x in the tests, reviewer in the pictures of the guide. On Windows
    # a user's folder is C:\Users\name.
    places = re.compile(r"/Volumes/\w|/Users/(?!x/|reviewer/)\w|~/\.\w|[A-Za-z]:\\+Users\\+(?!x\\|reviewer\\)\w")
    volume = REPO.parts[2] if len(REPO.parts) > 2 and REPO.parts[1] == "Volumes" else None
    hits = 0
    for name, text in files.items():
        if name.lower() in NOTES or name.startswith(OTHERS_TEXT) or name == "tools/check_public.py":
            continue
        for no, line in enumerate(text.splitlines(), 1):
            if places.search(line) or (volume and volume in line):
                hits += 1
                print(f"   {name}:{no}  {line.strip()[:120]}")
    print("   none" if not hits else f"   {hits} lines")
    found += hits

    print("3. Text from the ESIA reports in eia/:")
    esia = text_of("eia")
    for store in glob.glob(str(REPO / "data" / "cache" / "text" / "*.ocr1*.json")):     # the scanned pages, as read
        try:
            for piece in strings(json.loads(Path(store).read_text(encoding="utf-8"))):
                esia |= runs(piece)
        except (OSError, ValueError):
            continue
    if not esia:
        print("   not checked: there are no ESIA reports in eia/ on this computer")
    else:
        esia -= text_of("regulations")             # the wording of a law is anybody's
        esia = {r for r in esia if not any(g in r for g in GENERIC)}
        hits = 0
        for name, text in files.items():
            if name.lower() in NOTES or name.startswith(OTHERS_TEXT):
                continue                           # the notes are counted under 1
            for no, line in enumerate(text.splitlines(), 1):
                w = words(line)
                n = sum(1 for i in range(len(w) - N + 1) if " ".join(w[i:i + N]) in esia)
                if n:
                    hits += 1
                    print(f"   {name}:{no}  ({n + N - 1} words)  {line.strip()[:110]}")
        print("   none" if not hits else f"   {hits} lines")
        found += hits

    print("4. Words of the author's own list:")
    try:
        listed = [w.strip() for w in word_list().read_text(encoding="utf-8").splitlines()]
    except OSError:
        listed = []
    listed = [w for w in listed if w and not w.startswith("#")]
    if not listed:
        print("   not checked: there is no list on this computer")
    else:
        # a word stands by itself: a short one is not found inside a longer word
        one_of = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in listed), re.I)
        hits = 0
        for name, text in files.items():
            if name.lower() in NOTES or name.startswith(OTHERS_TEXT):
                continue
            for no, line in enumerate(text.splitlines(), 1):
                if one_of.search(line):
                    hits += 1
                    print(f"   {name}:{no}  {line.strip()[:120]}")
        print("   none" if not hits else f"   {hits} lines")
        found += hits

    print("Nothing found." if not found else f"FOUND: {found}. Not ready to be public.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
