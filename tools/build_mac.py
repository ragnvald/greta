#!/usr/bin/env python3
"""Build GRETA.app for macOS (Apple Silicon): GRETA with its own Python inside, for a Mac that
has neither Python nor the code.

    python3.14 -m venv .venv_build && .venv_build/bin/pip install -r requirements_build.txt    (once)
    .venv_build/bin/python tools/build_mac.py [--results-from .] [--dmg]

PyInstaller freezes the program, the app is signed, and a disk image can be made of it. What
is particular to GRETA:

- **The app holds the program and the guide, nothing else.** Laws, ESIA reports, the database,
  the settings (which may hold an API key) and the finished reports stay in the working folder.
  A built app works in Documents/GRETA (`config.working_folder`) and is never written to, so its
  signature stays valid. `verify()` stops the build if a document or working data got inside.
- **Only the parts of Qt that GRETA uses are taken along** (PyInstaller finds them from the
  imports, and `prune()` takes out what it finds too much of).
- **The OCR program comes along** (`ocr()`): Tesseract as Homebrew has installed it on this
  computer, the libraries it loads and the language data of every language in GRETA's library
  (English, Norwegian; `brew install tesseract-lang` brings the Norwegian). GRETA in the app uses its
  own (`pdf_text.find_tesseract`), so nothing has to be installed on the Mac that receives it.
  `verify()` stops the build if anything in the app would still load a library from this
  computer. --no-tesseract leaves it out.
- **The app says what it is made of, and carries its own source** (`legal()`). GRETA's code is
  MIT. The app contains PyMuPDF (AGPL-3.0) and Qt/PySide6 (LGPL-3.0), and their licences set
  conditions for passing it on: the app as a whole goes out under the AGPL, the person who
  receives it must be able to get the source code and read the licences, and must be able to
  put another version of Qt in. So Contents/Resources/licenses holds NOTICE.txt (what is
  inside, under which licence, where its source is), the text of every licence, and GRETA's
  source code exactly as built, and the About window of the app leads there. The list is made
  from what PyInstaller in fact collected, never from what was meant to be collected.
- **Parts of Qt that GRETA does not use are taken out** (`prune()`): PyInstaller brings the
  virtual keyboard (not LGPL but GPL), QtPdf, QtQuick and QtQml along because plugins name
  them. What is left of Qt must be on the list QT_PARTS; a new part stops the build until
  somebody has looked at its licence.
- **The app is tried before it is handed over.** `GRETA --selfcheck` (greta/selfcheck.py) runs
  inside the built app: it writes a PDF and a Word file, reads a page, draws every tab, finds the
  guide and the certificates. With --results-from it also writes the real report of an analysed
  ESIA, from a copy of that working folder.

Signing. Without --sign-id the app is signed "ad hoc": enough for this Mac; on another Mac
Gatekeeper refuses it until the user allows it in System Settings, Privacy & Security (a
right-click and Open no longer does it). For an app that opens
anywhere without a warning, three things are needed, in this order:

  1. a Developer ID signature with Apple's timestamp and the hardened runtime:
         --sign-id "Developer ID Application: NAME (TEAMID)" --timestamp
     (the 40 characters `security find-identity -v -p codesigning` prints before the name do as well)
  2. Apple's notary service looks through the app and issues a ticket:   --notarize PROFILE
     PROFILE is made once with `xcrun notarytool store-credentials`. THIS SENDS THE APP TO APPLE.
  3. the ticket is fastened to the app ("stapled"; done by --notarize), and only then the disk
     image is made (--dmg), so that the app inside it carries the ticket.

The Team ID, the name and the notary password are never written into this repository.
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
NAME = "GRETA"
BUNDLE_ID = "io.github.ragnvald.greta"          # after the repository the code lives in
ENTITLEMENTS = REPO / "tools" / "greta.entitlements"
OWN_ICON = REPO / "tools" / "icon.png"          # a square picture, 1024 pixels: used in place of the drawn one

# Packages whose licence Homebrew does not install as a file: it stands at the top of this header
# (for SQLite, which is in the public domain, the author's words in place of a licence).
LICENCE_IN_HEADER = {"leptonica": "include/leptonica/allheaders.h", "sqlite": "include/sqlite3.h"}
LICENCE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|copyright)")
LEGAL_FILE = re.compile(r"(?i)^(licen[cs]e|copying|notice|authors|copyright)")
GNU_TEXTS = REPO / "tools" / "licenses"         # AGPL-3.0, GPL-3.0 and LGPL-3.0, word for word
DOCS_LICENCE = "CC-BY-4.0.txt"                  # there too: the licence of the guide, the demonstration documents and the icon
SYSTEM = ("/usr/lib/", "/System/")              # part of every Mac

# The parts of Qt the app may hold: all of them under the LGPL. Qt also has parts that are GPL
# only (the virtual keyboard, charts, 3D); a part that is not listed here stops the build.
QT_PARTS = {"QtCore", "QtGui", "QtWidgets", "QtNetwork", "QtDBus", "QtSvg", "QtOpenGL"}
# Plugins GRETA has no use for, and that drag the unlisted parts in: the on-screen keyboard
# (QtVirtualKeyboard, QtQuick, QtQml) and PDFs shown as pictures (QtPdf; GRETA reads PDFs with PyMuPDF).
QT_PLUGINS_OUT = ("platforminputcontexts/libqtvirtualkeyboardplugin.dylib", "imageformats/libqpdf.dylib")
# PySide6 and shiboken6 carry no licence file; the notice names them and the GNU texts cover them.
QT_PACKAGES = {"pyside6", "pyside6-essentials", "pyside6-addons", "shiboken6"}
# What goes into the copy of GRETA's source code inside the app: what is needed to build, run and change it.
SOURCE_PARTS = ("app.py", "LICENSE", "README.md", ".gitignore", "greta/", "tools/", "tests/")

# Working data and documents: never inside the app.
NOT_IN_THE_APP = {"regulations", "eia", "data", "reports", "tests", "tools", "docs", ".git",
                  "settings.json", "llm_stats.json", "run.lock", "greta-errors.log",
                  "agents.md", "history.md", "learning.md"}
DOCUMENT_ENDINGS = {".pdf", ".doc", ".docx", ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3"}
# GRETA has no use for these, and PyInstaller would take them along if a library names them.
EXCLUDES = ["pytest", "_pytest", "tkinter", "_tkinter", "IPython", "numpy", "matplotlib", "pandas",
            "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtQml", "PySide6.QtQuick"]


def say(text: str) -> None:
    print(f"[build_mac] {text}", flush=True)


def stop(text: str) -> None:
    sys.exit(f"[build_mac] {text}")


def run(cmd: list, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], **kw)


def version() -> str:
    sys.path.insert(0, str(REPO))
    from greta import __version__
    return __version__


def icon(work: Path) -> Path:
    """GRETA.icns: GRETA's own icon, drawn in code (greta/icon_art.py, taken through tools/icon_art.py), with its simpler drawing for
    the smallest sizes; or the picture in tools/icon.png when there is one, at every size."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QImage
    import icon_art
    app = QGuiApplication.instance() or QGuiApplication(["icon", "-platform", "offscreen"])
    if OWN_ICON.is_file():
        own = QImage(str(OWN_ICON)).scaled(1024, 1024, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if own.isNull():
            stop(f"{OWN_ICON} is not a picture that can be read.")
        at = lambda pixels: own.scaled(pixels, pixels, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    else:
        at = lambda pixels: icon_art.at(pixels, icon_art.MAC_TILE)      # the size and corners of a Mac app icon
    iconset = work / f"{NAME}.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir(parents=True)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
            at(size * scale).save(str(iconset / name))
    icns = work / f"{NAME}.icns"
    if run(["iconutil", "-c", "icns", iconset, "-o", icns]).returncode != 0:
        stop("iconutil could not make the icon (it comes with Xcode's command line tools).")
    del app
    return icns


def loads(binary: Path) -> tuple[list[str], list[str]]:
    """What a program or library loads when it starts, and the folders it is told to look in."""
    out = run(["otool", "-l", binary], capture_output=True, text=True).stdout.splitlines()
    libs, folders = [], []
    for i, line in enumerate(out[:-2]):
        cmd = line.split()[-1] if line.strip().startswith("cmd ") else ""
        m = re.match(r"\s*(?:name|path) (.+) \(offset \d+\)$", out[i + 2])
        if m and cmd in ("LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB", "LC_LAZY_LOAD_DYLIB"):
            libs.append(m.group(1))
        elif m and cmd == "LC_RPATH":
            folders.append(m.group(1))
    return libs, folders


def ocr(work: Path) -> list:
    """PyInstaller's arguments for taking the OCR program along, and the folder build/ocr with
    the language data of every language in GRETA's library (`pdf_text.OCR_LANGS`) and the one
    setting GRETA asks for (tsv). The program is given to
    PyInstaller as it is; PyInstaller finds the libraries it loads, puts them in the app and
    points the program at them. Where a library of the same name is already in the app (Pillow
    brings its own png, tiff, webp, openjpeg and lzma), the program gets that one: `legal()`
    therefore lists what is in the app, not what Tesseract was built with."""
    from greta import pdf_text
    exe = pdf_text.find_tesseract()
    if not exe or not pdf_text.ocr_program():
        stop("Tesseract is not installed on this computer (brew install tesseract), so it cannot "
             "be put into the app. --no-tesseract builds an app without it.")
    exe = os.path.realpath(exe)
    said = run([exe, "--list-langs"], capture_output=True, text=True)
    where = re.search(r'"([^"]+)"', (said.stdout + said.stderr).splitlines()[0])
    data = Path(where.group(1)) if where else Path("/nowhere")
    wanted = [f"{name}.traineddata" for name in pdf_text.OCR_LANGS]
    missing = [name for name in wanted if not (data / name).is_file()]
    if missing or not (data / "configs" / "tsv").is_file():
        stop(f"Tesseract's language data is not all where it says it is ({data}): missing "
             f"{', '.join(missing) or 'configs/tsv'}. The app carries the data of every language in GRETA's library "
             "(brew install tesseract-lang, or the files from https://github.com/tesseract-ocr/tessdata_fast).")

    stage = work / "ocr"
    shutil.rmtree(stage, ignore_errors=True)
    (stage / "tessdata" / "configs").mkdir(parents=True)
    for name in wanted:
        shutil.copy2(data / name, stage / "tessdata")
    shutil.copy2(data / "configs" / "tsv", stage / "tessdata" / "configs")
    say(f"OCR program: {pdf_text.ocr_program()} from {Path(exe).parent.parent}, with the language data "
        f"{', '.join(pdf_text.OCR_LANGS)}")
    return ["--add-binary", f"{exe}{os.pathsep}ocr", "--add-data", f"{stage / 'tessdata'}{os.pathsep}ocr/tessdata"]


def freeze(dist: Path, work: Path, icns: Path, clean: bool, more: list) -> Path:
    args = ["--windowed", "--noconfirm", "--log-level=WARN", "--name", NAME, "--icon", icns,
            "--osx-bundle-identifier", BUNDLE_ID,
            "--distpath", dist, "--workpath", work / "pyinstaller", "--specpath", work,
            "--add-data", f"{REPO / 'greta' / 'help'}{os.pathsep}greta/help",     # the guide and its pictures
            "--add-data", f"{REPO / 'greta' / 'demo' / 'atlantia'}{os.pathsep}greta/demo/atlantia",    # the demo documents' texts
            # All of python-docx, as files: it finds its header and footer templates by way of
            # docx/parts/../templates, and that path only exists when the folder docx/parts does.
            "--collect-all", "docx"]
    for mod in EXCLUDES:
        args += ["--exclude-module", mod]
    if clean:
        args.append("--clean")
    args += more
    t0 = time.perf_counter()
    if run([sys.executable, "-m", "PyInstaller", *args, REPO / "app.py"], cwd=REPO).returncode != 0:
        stop("PyInstaller failed.")
    shutil.rmtree(dist / NAME, ignore_errors=True)             # the same files as a bare folder; the app is what counts
    app = dist / f"{NAME}.app"
    say(f"{app.name} made in {time.perf_counter() - t0:.0f} s")
    return app


def machos(app: Path):
    """Every program and library in the app (not the links to them)."""
    for p in app.rglob("*"):
        if not p.is_symlink() and p.is_file():
            with open(p, "rb") as f:
                if f.read(4) in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                    yield p


def qt_parts(app: Path) -> dict[str, Path]:
    return {p.name.removesuffix(".framework"): p for p in (app / "Contents" / "Frameworks" / "PySide6" / "Qt" / "lib").glob("*.framework")}


def prune(app: Path) -> None:
    """Take out the plugins GRETA has no use for, and then every part of Qt that nothing left in
    the app loads. PyInstaller links the two halves of the app (Frameworks, Resources) to each
    other, so what is removed leaves links to nothing behind; they are removed as well, or the
    signature would not hold."""
    def remove(rel: str) -> None:
        for half in ("Frameworks", "Resources"):
            p = app / "Contents" / half / rel
            if p.is_symlink() or p.is_file():
                p.unlink()
            elif p.is_dir():
                shutil.rmtree(p)

    for plugin in QT_PLUGINS_OUT:
        remove(f"PySide6/Qt/plugins/{plugin}")
    remove("PySide6/Qt/qml")                                    # GRETA has no QML
    gone: list[str] = []
    while True:                                                 # a part may have been needed only by a part now gone
        # PyInstaller has rewritten every reference to "@rpath/QtCore": the name alone says which part it is.
        used = {Path(lib).name for p in machos(app) for lib in loads(p)[0]}
        unused = sorted(set(qt_parts(app)) - used)
        if not unused:
            break
        for name in unused:
            remove(f"PySide6/Qt/lib/{name}.framework")
            gone.append(name)
    while True:
        dangling = [p for p in app.rglob("*") if p.is_symlink() and not p.exists()]
        if not dangling:
            break
        for p in dangling:
            p.unlink()
    say(f"taken out of Qt, not used by GRETA: {', '.join(gone) or 'nothing'}; kept: {', '.join(sorted(qt_parts(app)))}")


def inside(app: Path, work: Path) -> tuple[dict, dict]:
    """What is in fact in the app, by where it came from: Python packages (name → distribution)
    and Homebrew packages (name → folder). Read from PyInstaller's own lists of what it
    collected, less what `prune` has taken out again."""
    import ast
    from importlib import metadata
    site = Path(sysconfig.get_paths()["purelib"]).resolve()
    owner = {str(f): d for d in metadata.distributions() for f in (d.files or [])}
    packages, kegs, unknown = {}, {}, set()
    for toc in ("COLLECT-00.toc", "PYZ-00.toc"):
        listed = ast.literal_eval((work / "pyinstaller" / NAME / toc).read_text())
        for _dest, src, kind in next(x for x in listed if isinstance(x, list) and x and isinstance(x[0], tuple)):
            if kind == "SYMLINK" or not src:
                continue
            if toc.startswith("COLLECT") and not any((app / "Contents" / half / _dest).exists() for half in ("Frameworks", "Resources", "MacOS")):
                continue                                        # taken out by prune()
            real = Path(os.path.realpath(src))
            keg = re.match(r"(.*/Cellar/([^/]+)/[^/]+)/", str(real))
            if real.is_relative_to(site):
                d = owner.get(real.relative_to(site).as_posix())
                if d is None:
                    unknown.add(real.relative_to(site).parts[0])
                else:
                    packages[d.metadata["Name"]] = d
            elif keg:
                kegs[keg.group(2)] = Path(keg.group(1))
            elif not real.is_relative_to(REPO):
                unknown.add(str(real))
    if unknown:
        stop("These are in the app and it is not known whose they are, so their licence cannot be stated:\n  - "
             + "\n  - ".join(sorted(unknown)))
    packages["pyinstaller"] = metadata.distribution("pyinstaller")     # the program that starts the app is its
    return packages, kegs


def licence_of(d) -> str:
    m = d.metadata
    kinds = [c.split("::")[-1].strip() for c in m.get_all("Classifier", []) if c.startswith("License ::")]
    return (m.get("License-Expression") or "; ".join(kinds) or (m.get("License") or "").strip().splitlines()[0][:80]
            or "see its licence file")


def source_archive(to: Path, ver: str) -> Path:
    """GRETA's source code as this app is built from it: the files git tracks or would track, as
    they are in the working folder now, without the notes of the people who write GRETA."""
    r = run(["git", "-C", REPO, "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True)
    if r.returncode != 0:
        stop("git could not list GRETA's files; the copy of the source code is made from that list.")
    names = sorted(n for n in r.stdout.decode().split("\0")
                   if n and (n in SOURCE_PARTS or n.startswith(tuple(x for x in SOURCE_PARTS if x.endswith("/")))
                             or re.fullmatch(r"requirements\w*\.txt|constraints\.txt", n)) and (REPO / n).is_file())
    for must in ("app.py", "LICENSE", "greta/gui.py", "tools/build_mac.py", "requirements_build.txt", "constraints.txt"):
        if must not in names:
            stop(f"{must} is missing from the copy of the source code.")
    out = to / f"{NAME}-{ver}-source.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.write(REPO / n, f"{NAME}-{ver}/{n}")
    return out


def legal(app: Path, work: Path, ver: str) -> None:
    """Contents/Resources/licenses: what the app is made of, under which licences, where the
    source code is, the text of every licence, and GRETA's own source code. Stops the build when
    a part has no licence text to go with it."""
    from importlib import metadata
    from PySide6.QtCore import qVersion
    from greta import COPYRIGHT, SOURCE
    packages, kegs = inside(app, work)
    to = app / "Contents" / "Resources" / "licenses"
    shutil.rmtree(to, ignore_errors=True)
    (to / "GRETA").mkdir(parents=True)
    shutil.copy2(REPO / "LICENSE", to / "GRETA" / "LICENSE")
    for name in ("AGPL-3.0.txt", "GPL-3.0.txt", "LGPL-3.0.txt", DOCS_LICENCE):
        shutil.copy2(GNU_TEXTS / name, to / name)
    archive = source_archive(to, ver)

    rows_py = []
    for name, d in sorted(packages.items(), key=lambda kv: kv[0].lower()):
        rows_py.append(f"  {name} {d.version}   ({licence_of(d)})")
        if name.lower().replace("_", "-") in QT_PACKAGES:
            continue
        dest = to / "python-packages" / f"{name}-{d.version}"
        dest.mkdir(parents=True)
        for f in d.files or []:
            if ".dist-info" in f.parts[0] and LEGAL_FILE.match(f.name) and d.locate_file(f).is_file():
                shutil.copy2(d.locate_file(f), dest / f.name)
        if not any(dest.iterdir()):
            stop(f"The Python package {name} is in the app and carries no licence text.")
    rows_lib = []
    for name, keg in sorted(kegs.items()):
        dest = to / "libraries" / f"{name}-{keg.name}"
        dest.mkdir(parents=True)
        for f in keg.iterdir():
            if f.is_file() and LEGAL_FILE.match(f.name):
                shutil.copy2(f, dest / f.name)
        if name in LICENCE_IN_HEADER and not any(LICENCE_FILE.match(f.name) for f in dest.iterdir()):
            head = (keg / LICENCE_IN_HEADER[name]).read_text(errors="replace")
            (dest / "LICENSE.txt").write_text(f"From {LICENCE_IN_HEADER[name]} of {name} {keg.name}:\n\n{head[:head.index('*/') + 2]}\n")
        if not any(LICENCE_FILE.match(f.name) for f in dest.iterdir()):
            stop(f"No licence text was found for {name} in {keg}; it cannot be handed on without one.")
        try:
            sbom = json.loads((keg / "sbom.spdx.json").read_text())
            kind = next((p.get("licenseConcluded") for p in sbom["packages"] if p.get("name") == name), None)
        except (OSError, ValueError, KeyError):
            kind = None
        rows_lib.append(f"  {name} {keg.name}" + (f"   ({kind})" if kind else ""))

    mu, qt, side = metadata.version("PyMuPDF"), qVersion(), metadata.version("PySide6_Essentials")
    cert = metadata.version("certifi")
    parts = ", ".join(sorted(qt_parts(app)))
    line = "=" * 78
    reads = "tesseract" in kegs                      # not in an app built with --no-tesseract
    among = ("Among them are Python itself and the OCR program Tesseract\n   with its language data (English and "
             "Norwegian: eng.traineddata and nor.traineddata of the\n   Tesseract project, "
             "github.com/tesseract-ocr, Apache-2.0)" if reads else "Among them is Python itself")
    shared = " Tesseract in this\n   app uses several of them." if reads else ""
    (to / "NOTICE.txt").write_text(f"""GRETA {ver} — what this app is made of, the licences, and the source code
{line}

GRETA — Gap and Risk Evaluation Tool for environmental Assessments
{COPYRIGHT}

1. GRETA ITSELF
   GRETA's own source code is free software under the MIT licence: GRETA/LICENSE in this folder.
   The source code, exactly as this app was built from it, is in this folder: {archive.name}
   It is also kept at {SOURCE}
   The guide under Help, the demonstration documents about Atlantia and GRETA's icon are under the
   Creative Commons Attribution 4.0 International licence ({DOCS_LICENCE} in this folder;
   creativecommons.org/licenses/by/4.0). Credit: GRETA, by Ragnvald Larsen, CC BY 4.0.

2. THE APP AS A WHOLE
   The app contains PyMuPDF, which is licensed under the GNU Affero General Public License,
   version 3 (AGPL-3.0.txt in this folder). The app as a whole is therefore passed on under the
   terms of that licence. You may use it, copy it and pass it on under those terms, and you have a
   right to the source code of all of it: point 1 and point 3 say where it is. There is no
   warranty, to the extent the law permits. The parts keep their own licences, listed below.

3. THE PARTS WHOSE LICENCES SET CONDITIONS, AND WHERE THEIR SOURCE CODE IS
   PyMuPDF {mu}, with MuPDF inside it. Copyright Artifex Software, Inc.
      GNU Affero General Public License, version 3 (AGPL-3.0.txt). Not modified (see the end of point 3).
      Source code: https://pypi.org/project/PyMuPDF/{mu}/#files  (pymupdf-{mu}.tar.gz)
                   https://github.com/pymupdf/PyMuPDF  (the tag {mu})  ·  https://mupdf.com/releases

   Qt {qt} and PySide6 {side} (Qt for Python). Copyright The Qt Company Ltd. and other contributors.
      GNU Lesser General Public License, version 3 (LGPL-3.0.txt, which builds on GPL-3.0.txt).
      Not modified. The parts of Qt in the app, as separate libraries in Contents/Frameworks/PySide6:
      {parts}.
      Source code: https://download.qt.io/official_releases/qt/{'.'.join(qt.split('.')[:2])}/{qt}/single/
                   https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-{side}-src/
                   (all versions: https://download.qt.io/official_releases/)
      The licences of code by others inside Qt: https://doc.qt.io/qt-6/licenses-used-in-qt.html
      You may put a version of Qt of your own in the place of this one. The libraries are separate
      files, and tools/build_mac.py in GRETA's source code builds the whole app anew from any
      version of Qt and PySide6. An app that has been changed must be signed again before macOS
      starts it:  codesign --force --deep --sign - GRETA.app

   certifi {cert} (the list of certificates for https). Mozilla Public License 2.0. Not modified.
      Source code: https://pypi.org/project/certifi/{cert}/#files

   "Not modified" here means: the code is as its makers published it. When the app was put
   together, the paths by which the libraries find each other were rewritten, and every file was
   signed with the app.

4. EVERYTHING ELSE INSIDE
   The licence text of each is in the folders python-packages and libraries, under its name.
   Python packages:
{chr(10).join(rows_py)}
   PyInstaller put the app together and its small starting program is part of the app. Its
   licence has an exception that lets an app built with it carry any licence (see its COPYING.txt).

   Programs and libraries, as Homebrew (brew.sh) installs them, unchanged except for the paths
   by which they find each other. {among}:
{chr(10).join(rows_lib)}

   Pillow brings libraries of its own for pictures and packing (png, tiff, jpeg, webp, openjpeg,
   lzma, zlib and others); their licences are part of Pillow's licence file.{shared}
""")
    n = sum(1 for p in to.rglob("*") if p.is_file())
    say(f"licences: {len(packages)} Python packages, {len(kegs)} programs and libraries, the three GNU texts, "
        f"NOTICE.txt and {archive.name} ({archive.stat().st_size // 1024} KB); {n} files in Contents/Resources/licenses")


def describe(app: Path, ver: str) -> None:
    """What the Finder and the system are told about the app."""
    plist = app / "Contents" / "Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info.update({
        "CFBundleName": NAME,
        "CFBundleDisplayName": NAME,
        "CFBundleShortVersionString": ver,
        "CFBundleVersion": time.strftime("%Y%m%d.%H%M"),       # which build this is
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        # Shown by macOS the first time GRETA opens its working folder.
        "NSDocumentsFolderUsageDescription": "GRETA keeps the laws, the ESIA reports and its results in the folder GRETA in Documents.",
    })
    plist.write_bytes(plistlib.dumps(info))


def verify(app: Path, with_ocr: bool) -> None:
    """Stop if a document, working data or developer material is in the app, if the guide is not,
    or if something in the app would load a library from the computer it was built on."""
    problems: list[str] = []
    all_of_them = list(machos(app))
    names = {p.name for p in all_of_them} | {p.name for p in app.rglob("*") if p.is_symlink()}
    for p in all_of_them:
        libs, folders = loads(p)
        for ref in [x for x in libs if not x.startswith(("@",) + SYSTEM)] + [x for x in folders if x.startswith(("/opt/", "/usr/local/"))]:
            problems.append(f"{p.relative_to(app).as_posix()} loads from this computer: {ref}")
        for ref in (x for x in libs if x.startswith("@") and Path(x).name not in names):
            problems.append(f"{p.relative_to(app).as_posix()} loads {ref}, which is not in the app")
    programs = len(all_of_them)
    for part in sorted(set(qt_parts(app)) - QT_PARTS):
        problems.append(f"{part} is a part of Qt that is not on the list QT_PARTS: look at its licence (some parts of Qt "
                        "are GPL only), then take it out (QT_PLUGINS_OUT) or put it on the list")
    res = app / "Contents" / "Resources"
    if with_ocr:
        for must in ("ocr/tesseract", "ocr/tessdata/eng.traineddata", "ocr/tessdata/nor.traineddata", "ocr/tessdata/configs/tsv",
                     "licenses/libraries"):
            if not (res / must).exists():
                problems.append(f"{must} is missing")
    for must in ("licenses/NOTICE.txt", "licenses/GRETA/LICENSE", "licenses/AGPL-3.0.txt", "licenses/GPL-3.0.txt",
                 "licenses/LGPL-3.0.txt", f"licenses/{DOCS_LICENCE}", "greta/help/cc-by.png"):
        if not (res / must).is_file():
            problems.append(f"{must} is missing")
    if not list((res / "licenses").glob(f"{NAME}-*-source.zip")):
        problems.append("the copy of GRETA's source code is missing from licenses")
    for root, dirs, files in os.walk(app):                     # symbolic links are not followed
        here = Path(root)
        for name in dirs + files:
            p = here / name
            rel = p.relative_to(app).as_posix()
            if name in NOT_IN_THE_APP and here.name in ("Resources", "Frameworks", "MacOS"):
                problems.append(f"{rel} must not be in the app")
            elif p.is_file() and not p.is_symlink() and p.suffix.lower() in DOCUMENT_ENDINGS \
                    and "docx/templates" not in rel:           # python-docx's own empty document
                problems.append(f"{rel} looks like a document or working data")
            elif name.endswith(".app") and p != app:
                problems.append(f"{rel}: an app inside the app cannot be signed with it")
    if not (app / "Contents" / "Resources" / "greta" / "help" / "guide.html").is_file():
        problems.append("the guide (greta/help/guide.html) is missing")
    if problems:
        stop("The app is not as it should be:\n  - " + "\n  - ".join(problems))
    say(f"checked: the app holds the program and the guide; no documents, database or settings; "
        f"none of its {programs} programs and libraries loads anything from this computer")


def sign(app: Path, identity: str, timestamp: bool) -> None:
    """One pass over the whole app. '-' is an ad hoc signature (this Mac only). A Developer ID
    signature needs the hardened runtime, and a PyInstaller app needs the three permissions in
    greta.entitlements to run under it."""
    cmd = ["codesign", "--force", "--deep", "--sign", identity]
    if identity != "-":
        cmd += ["--options", "runtime", "--entitlements", ENTITLEMENTS]
    cmd += ["--timestamp" if timestamp else "--timestamp=none", app]
    r = run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        stop(f"codesign failed: {r.stderr.strip()}")
    r = run(["codesign", "--verify", "--deep", "--strict", app], capture_output=True, text=True)
    if r.returncode != 0:
        stop(f"the signature does not hold: {r.stderr.strip()}")
    say("signed " + ("ad hoc (this Mac only)" if identity == "-" else "with the Developer ID" + (", timestamped" if timestamp else "")))


def notarize(app: Path, work: Path, profile: str) -> None:
    """Send the signed app to Apple's notary service, wait for its answer, and fasten the ticket
    to the app. Apple keeps a record of what was sent; it cannot be taken back."""
    packed = work / f"{NAME}.zip"
    packed.unlink(missing_ok=True)
    run(["ditto", "-c", "-k", "--keepParent", app, packed], check=True)
    say("sending the app to Apple's notary service and waiting for the answer (usually some minutes)")
    r = run(["xcrun", "notarytool", "submit", packed, "--keychain-profile", profile, "--wait"], capture_output=True, text=True)
    for line in (r.stdout + r.stderr).strip().splitlines():
        say(f"  {line.strip()}")
    if r.returncode != 0 or "status: Accepted" not in r.stdout:
        stop(f"Apple did not accept the app. `xcrun notarytool log <id> --keychain-profile {profile}` says why.")
    if run(["xcrun", "stapler", "staple", app], capture_output=True, text=True).returncode != 0:
        stop("The ticket could not be fastened to the app (stapler).")
    r = run(["spctl", "--assess", "--type", "execute", "-vv", app], capture_output=True, text=True)
    say("  " + (r.stdout + r.stderr).strip().replace("\n", "; "))
    if r.returncode != 0:
        stop("Gatekeeper does not accept the app although Apple issued a ticket.")
    say("notarized, and the ticket is fastened to the app")


def copy_of(home: Path, to: Path) -> None:
    """A working folder to try the app on: the documents, the stored work and a consistent copy of
    the database. The folder it is taken from is only read."""
    for name in ("regulations", "eia", "data"):
        if (home / name).is_dir():
            shutil.copytree(home / name, to / name, ignore=shutil.ignore_patterns("greta.db*", "run.lock", "*.tmp"))
    db = home / "data" / "greta.db"
    if db.is_file():
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        dst = sqlite3.connect(to / "data" / "greta.db")
        src.backup(dst)                                         # whole and consistent, also while GRETA has it open
        dst.close()
        src.close()


def selfcheck(app: Path, out: Path, results_from: Path | None) -> None:
    shutil.rmtree(out, ignore_errors=True)
    with tempfile.TemporaryDirectory(prefix="greta-selfcheck-") as home:
        if results_from is not None:
            copy_of(results_from, Path(home))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("QT_", "GRETA_", "PYTHON"))}
        r = run([app / "Contents" / "MacOS" / NAME, "--selfcheck", out], env={**env, "GRETA_HOME": home},
                capture_output=True, text=True, timeout=600)
    for line in (r.stdout + r.stderr).strip().splitlines():
        say(f"  {line}")
    if r.returncode != 0:
        stop(f"The built app did not pass its own check (exit {r.returncode}). What it wrote is in {out}.")
    say(f"the built app passed its check; what it wrote is in {out}")


def disk_image(app: Path, out: Path, ver: str) -> None:
    """A compressed disk image with the app and a shortcut to Applications. Make it after
    notarizing and stapling, so that the app inside carries its ticket."""
    out.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="greta-dmg-") as stage:
        run(["ditto", app, Path(stage) / app.name], check=True)
        (Path(stage) / "Applications").symlink_to("/Applications")
        r = run(["hdiutil", "create", "-volname", f"{NAME} {ver}", "-srcfolder", stage, "-format", "UDZO", "-ov", out],
                capture_output=True, text=True)
    if r.returncode != 0:
        stop(f"hdiutil failed: {r.stderr.strip()}")
    say(f"disk image: {out} ({out.stat().st_size / 1e6:.0f} MB)")


def size_mb(path: Path) -> float:
    return sum(p.lstat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink()) / 1e6


def main() -> None:
    ap = argparse.ArgumentParser(description="Build GRETA.app for macOS")
    ap.add_argument("--results-from", metavar="FOLDER",
                    help="a GRETA working folder with results; the built app writes a real report from a copy of it")
    ap.add_argument("--sign-id", default="-", help="'Developer ID Application: NAME (TEAMID)'; default: ad hoc")
    ap.add_argument("--timestamp", action="store_true", help="Apple's timestamp in the signature (needed to notarize)")
    ap.add_argument("--notarize", metavar="PROFILE",
                    help="send the signed app to Apple's notary service (a notarytool keychain profile) and staple the ticket")
    ap.add_argument("--no-tesseract", action="store_true", help="do not put the OCR program into the app")
    ap.add_argument("--dmg", action="store_true", help="also make dist/GRETA-<version>.dmg")
    ap.add_argument("--clean", action="store_true", help="let PyInstaller start from nothing")
    ap.add_argument("--no-check", action="store_true", help="do not run the built app's own check")
    ns = ap.parse_args()

    if sys.platform != "darwin":
        stop("This builds the Mac app and runs on a Mac.")
    try:
        import PyInstaller  # noqa: F401
        import PySide6  # noqa: F401
    except ImportError:
        stop("Run it with the build environment: .venv_build/bin/python tools/build_mac.py (see requirements_build.txt).")
    if ns.notarize and ns.sign_id == "-":
        stop("Only an app signed with a Developer ID can be notarized: give --sign-id as well.")
    ns.timestamp = ns.timestamp or bool(ns.notarize)
    results_from = Path(ns.results_from).expanduser().resolve() if ns.results_from else None
    if results_from is not None and not (results_from / "data" / "greta.db").is_file():
        stop(f"{results_from} is not a GRETA working folder (no data/greta.db).")

    ver, dist, work = version(), REPO / "dist", REPO / "build"
    work.mkdir(exist_ok=True)
    app = freeze(dist, work, icon(work), ns.clean, [] if ns.no_tesseract else ocr(work))
    prune(app)
    legal(app, work, ver)
    describe(app, ver)
    verify(app, not ns.no_tesseract)
    sign(app, ns.sign_id, ns.timestamp)
    if not ns.no_check:
        selfcheck(app, work / "selfcheck", results_from)
    if ns.notarize:
        notarize(app, work, ns.notarize)
    if ns.dmg:
        disk_image(app, dist / f"{NAME}-{ver}.dmg", ver)

    say(f"DONE: {app} ({size_mb(app):.0f} MB, GRETA {ver})")
    say(f"open it:  open {app}")
    if ns.sign_id == "-":
        say("It is signed for this Mac. For other Macs without a warning: --sign-id … --notarize … (see the top of this file).")
    elif not ns.notarize:
        say("It is signed with the Developer ID but not notarized: another Mac still warns. --notarize PROFILE does the rest.")


if __name__ == "__main__":
    main()
