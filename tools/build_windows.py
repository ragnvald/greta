#!/usr/bin/env python3
"""Build and self-check the Windows desktop app (unsigned unless --sign is given).

    .venv_build_win\\Scripts\\python.exe tools\\build_windows.py

The result is a portable one-folder app in dist\\GRETA.

The OCR program comes along (`ocr()`), as in the Mac app: Tesseract as it is installed on this
computer (winget install -e --id tesseract-ocr.tesseract, the installer of the Tesseract
project), the libraries it loads, and the language data of GRETA's languages: eng.traineddata
and nor.traineddata of tessdata_fast must lie in its tessdata folder (the installer's file holds
neither). --tesseract names another folder that holds the program. A version older than
TESSERACT_AT_LEAST stops the build. The app uses its own (`pdf_text.find_tesseract`), so nothing
has to be installed on the computer that receives it. --no-tesseract leaves it out; scanned pages
then need an installed Tesseract or a picture-reading model.

What goes into the app comes from the build environment, from Python and from Windows, and from
nowhere else: PyInstaller takes libraries from whatever is on the search path, so it is run with a
short one (`search_path`), and a file from elsewhere stops the build (`foreign`). The apps of
0.4.0 and 0.5.0 built on one computer held an old OpenSSL that had come from Git that way.

--installer also makes dist\\GRETA-<version>-setup.exe with Inno Setup (tools\\greta.iss): one
file to hand on, which installs for the user who runs it, without administrator rights.

Signing. Without --sign the app is not signed: Windows calls its publisher unknown and warns
before it starts. --sign signs with what secrets\\signing.ini says. That file is in neither git
nor the app:

    [signing]
    ; Azure Artifact Signing: the key stays with Microsoft, and access is the login.
    ; Log in first:  az login --tenant <tenant id>
    endpoint = https://<region>.codesigning.azure.net
    account  = <Artifact Signing account>
    profile  = <certificate profile>

    ; or, instead of those three, a certificate in the Windows certificate store or on a key
    ; thumbprint = <40 hex characters>

    ; optional: timestamp_url = …, signtool = <path>, dlib = <path to Azure.CodeSigning.Dlib.dll>

Every program and library in the app that does not carry a signature Windows accepts is signed
and timestamped: GRETA.exe, and the libraries whose makers did not sign them. Those of Qt,
Python and Microsoft keep the signature of their makers. The self-check then runs on the
signed app, and --installer has Inno Setup sign the installer and its uninstaller the same way.
--sign-check signs one throwaway file and stops: does the signer answer today?
signtool.exe comes with the Windows SDK; Azure's library with
winget install -e --id Microsoft.Azure.ArtifactSigningClientTools (it needs the .NET 8 runtime).

The name Windows shows as the verified publisher is the one in the certificate. PUBLISHER below
is what the app says of itself (Properties, the list of installed apps); the two need not be the same.
"""
from __future__ import annotations

import argparse
import ast
import atexit
import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from importlib import metadata
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
NAME = "GRETA"
PUBLISHER = "Mindland Consulting"                    # who GRETA is published through (README)
OWN_ICON = REPO / "tools" / "icon.png"               # the app's icon, when there is one of its own
INSTALLER = REPO / "tools" / "greta.iss"
SIGNING = REPO / "secrets" / "signing.ini"           # who signs (see the top); in neither git nor the app
TIMESTAMP = "http://timestamp.acs.microsoft.com"     # Azure's; it also stamps signatures made with other certificates
PROGRAMS = (".exe", ".dll", ".pyd")                  # what Windows runs, and what a signature goes on
# Azure's signing library tries every way of logging in in turn. Left in: environment variables
# (a service principal) and the `az login` session. The others only add waiting.
NOT_THESE_LOGINS = ["ManagedIdentityCredential", "WorkloadIdentityCredential", "SharedTokenCacheCredential",
                    "VisualStudioCredential", "VisualStudioCodeCredential", "AzurePowerShellCredential",
                    "AzureDeveloperCliCredential", "InteractiveBrowserCredential"]
GNU_TEXTS = REPO / "tools" / "licenses"
DOCS_LICENCE = "CC-BY-4.0.txt"                       # there too: the licence of the guide, the demonstration documents and the icon
LEGAL_FILE = re.compile(r"(?i)^(licen[cs]e|copying|notice|authors|copyright)")
sys.path.insert(0, str(REPO))

TESSERACT_AT_LEAST = (5, 5, 3)      # the installer of 5.4.0 (June 2024) carried libraries with many published faults

# What the OCR program is made of, as the installer of the Tesseract project carries it: name → (licence,
# where the source code is, its files). The licence text of each is in tools/licenses/windows-ocr
# under its name, as its makers publish it; Tesseract's own comes from the installation. A
# library that tesseract.exe loads and that is not on this list stops the build: look at its
# licence, put its text in that folder and the library on the list.
OCR_LICENCES = GNU_TEXTS / "windows-ocr"
OCR_PARTS = {
    "tesseract": ("Apache-2.0", "https://github.com/tesseract-ocr/tesseract", ("tesseract.exe", "libtesseract-5.dll")),
    "tessdata_fast": ("Apache-2.0", "https://github.com/tesseract-ocr/tessdata_fast", ("eng.traineddata", "nor.traineddata")),
    "leptonica": ("BSD-2-Clause", "https://github.com/DanBloomberg/leptonica", ("libleptonica-6.dll",)),
    "libarchive": ("BSD-2-Clause", "https://github.com/libarchive/libarchive", ("libarchive-13.dll",)),
    "libb2": ("CC0-1.0", "https://github.com/BLAKE2/libb2", ("libb2-1.dll",)),
    "bzip2": ("bzip2-1.0.6", "https://sourceware.org/bzip2/", ("libbz2-1.dll",)),
    "brotli": ("MIT", "https://github.com/google/brotli", ("libbrotlicommon.dll", "libbrotlidec.dll")),
    "curl": ("curl", "https://github.com/curl/curl", ("libcurl-4.dll",)),
    "gettext-runtime": ("LGPL-2.1-or-later", "https://ftp.gnu.org/pub/gnu/gettext/", ("libintl-8.dll",)),
    "libidn2": ("LGPL-3.0-or-later OR GPL-2.0-or-later", "https://ftp.gnu.org/gnu/libidn/", ("libidn2-0.dll",)),
    "libpsl": ("MIT, with parts under BSD-3-Clause and MPL-2.0", "https://github.com/rockdaboot/libpsl", ("libpsl-5.dll",)),
    "libssh2": ("BSD-3-Clause", "https://github.com/libssh2/libssh2", ("libssh2-1.dll",)),
    "libunistring": ("LGPL-3.0-or-later OR GPL-2.0-or-later", "https://ftp.gnu.org/gnu/libunistring/", ("libunistring-5.dll",)),
    "libdeflate": ("MIT", "https://github.com/ebiggers/libdeflate", ("libdeflate.dll",)),
    "expat": ("MIT", "https://github.com/libexpat/libexpat", ("libexpat-1.dll",)),
    "gcc-runtime": ("GPL-3.0-or-later WITH GCC-exception-3.1", "https://gcc.gnu.org/releases.html",
                    ("libgcc_s_seh-1.dll", "libstdc++-6.dll")),
    "giflib": ("MIT", "https://sourceforge.net/projects/giflib/", ("libgif-7.dll",)),
    "libiconv": ("LGPL-2.1-or-later", "https://ftp.gnu.org/pub/gnu/libiconv/", ("libiconv-2.dll",)),
    "jbigkit": ("GPL-2.0-or-later", "https://www.cl.cam.ac.uk/~mgk25/jbigkit/", ("libjbig-0.dll",)),
    "libjpeg-turbo": ("IJG AND BSD-3-Clause AND Zlib", "https://github.com/libjpeg-turbo/libjpeg-turbo", ("libjpeg-8.dll",)),
    "lerc": ("Apache-2.0", "https://github.com/Esri/lerc", ("liblerc.dll",)),
    "lz4": ("BSD-2-Clause", "https://github.com/lz4/lz4", ("liblz4.dll",)),
    "xz": ("0BSD", "https://github.com/tukaani-project/xz", ("liblzma-5.dll",)),
    "openjpeg": ("BSD-2-Clause", "https://github.com/uclouvain/openjpeg", ("libopenjp2-7.dll",)),
    "libpng": ("libpng-2.0", "https://github.com/pnggroup/libpng", ("libpng16-16.dll",)),
    "libwebp": ("BSD-3-Clause", "https://github.com/webmproject/libwebp",
                ("libwebp-7.dll", "libwebpmux-3.dll", "libsharpyuv-0.dll")),
    "libtiff": ("libtiff", "https://gitlab.com/libtiff/libtiff", ("libtiff-6.dll",)),
    "winpthreads": ("MIT AND BSD-3-Clause", "https://github.com/mingw-w64/mingw-w64", ("libwinpthread-1.dll",)),
    "zstd": ("BSD-3-Clause", "https://github.com/facebook/zstd", ("libzstd.dll",)),
    "zlib": ("Zlib", "https://github.com/madler/zlib", ("zlib1.dll",)),
    # Not a file of its own: the start-up code and helpers the compiler puts into each of the above.
    "mingw-w64-runtime": ("ZPL-2.1 and others, see its text", "https://github.com/mingw-w64/mingw-w64", ()),
}


def say(text: str) -> None:
    encoding = sys.stdout.encoding or "utf-8"
    text = text.encode(encoding, errors="replace").decode(encoding)
    print(f"[build_windows] {text}", flush=True)


def stop(text: str) -> None:
    sys.exit(f"[build_windows] {text}")


def source_archive(to: Path, version: str) -> Path:
    parts = ("app.py", "LICENSE", "README.md", ".gitignore", "constraints.txt", "greta/", "tools/", "tests/")
    result = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-co", "--exclude-standard", "-z"],
        capture_output=True,
    )
    if result.returncode:
        stop("Git could not list the source files for the required source archive.")
    names = sorted(
        name for name in result.stdout.decode().split("\0")
        if name and (name in parts or name.startswith(tuple(p for p in parts if p.endswith("/")))
                     or re.fullmatch(r"requirements\w*\.txt", name))
        and (REPO / name).is_file()
    )
    for required in ("app.py", "LICENSE", "greta/gui.py", "tools/build_windows.py",
                     "requirements_build_win.txt", "constraints.txt"):
        if required not in names:
            stop(f"{required} is missing from the source archive.")
    archive = to / f"{NAME}-{version}-source.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as source:
        for name in names:
            source.write(REPO / name, f"{NAME}-{version}/{name}")
    return archive


def icon(work: Path) -> Path:
    """GRETA.ico: GRETA's own icon, drawn in code (greta/icon_art.py, taken through tools/icon_art.py) as the Mac app has it, with its
    simpler drawing for the smallest sizes; or the picture in tools/icon.png when there is one, at
    every size. The file holds every size Windows asks for, each as a PNG."""
    import struct
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QGuiApplication, QImage
    import icon_art
    app = QGuiApplication.instance() or QGuiApplication(["icon"])
    if OWN_ICON.is_file():
        own = QImage(str(OWN_ICON)).scaled(1024, 1024, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if own.isNull():
            stop(f"{OWN_ICON} is not a picture that can be read.")
        sized = lambda pixels: own.scaled(pixels, pixels, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    else:
        sized = lambda pixels: icon_art.at(pixels, icon_art.WINDOWS_TILE)     # a Windows icon fills its square
    img = sized(1024)
    pictures = []
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        small = sized(size)
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.WriteOnly)
        small.save(buffer, "PNG")
        buffer.close()
        pictures.append((small.width(), small.height(), bytes(data)))
    head, at = struct.pack("<HHH", 0, 1, len(pictures)), 6 + 16 * len(pictures)
    for wide, high, png in pictures:                            # 0 stands for 256
        head += struct.pack("<BBBBHHII", wide % 256, high % 256, 0, 0, 1, 32, len(png), at)
        at += len(png)
    ico = work / f"{NAME}.ico"
    ico.write_bytes(head + b"".join(png for _, _, png in pictures))
    img.save(str(work / f"{NAME}-icon.png"))
    del app
    return ico


def version_file(work: Path, version: str) -> Path:
    """What Windows says about GRETA.exe where it shows a program's name, version and maker:
    Properties, the Task Manager, the question it asks before a program is let in."""
    from greta import COPYRIGHT
    numbers = tuple(int(n) for n in re.findall(r"\d+", version)[:4])
    numbers += (0,) * (4 - len(numbers))
    told = {"CompanyName": PUBLISHER, "FileDescription": NAME, "FileVersion": version, "InternalName": NAME,
            "LegalCopyright": COPYRIGHT, "OriginalFilename": f"{NAME}.exe", "ProductName": NAME,
            "ProductVersion": version}
    rows = ",\n      ".join(f"StringStruct({key!r}, {value!r})" for key, value in told.items())
    path = work / "version_info.txt"
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      {rows}])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding="utf-8")
    return path


def signing(config: Path) -> dict:
    """Who signs, from signing.ini: {"command": signtool's command up to the files to sign,
    "env": what to run it in (None: as it is), "by": a word for the log}."""
    if not config.is_file():
        stop(f"{config} is missing. The top of this file says what goes in it.")
    parser = configparser.ConfigParser()
    parser.read(config, encoding="utf-8")
    if not parser.has_section("signing"):
        stop(f"{config} has no [signing] section.")
    cfg = parser["signing"]

    tool = cfg.get("signtool") or shutil.which("signtool")
    if not tool:
        kits = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits" / "10" / "bin"
        found = sorted(kits.glob("10.*/x64/signtool.exe"), key=lambda p: [int(n) for n in p.parts[-3].split(".")])
        tool = str(found[-1]) if found else ""
    if not tool or not Path(tool).is_file():
        stop("signtool.exe was not found. It comes with the Windows SDK; or set signtool = <path> in signing.ini.")
    stamp = (cfg.get("timestamp_url") or TIMESTAMP).strip()        # required: Azure's certificate lasts three days
    command = [tool, "sign", "/fd", "SHA256", "/tr", stamp, "/td", "SHA256"]

    if cfg.get("thumbprint"):
        thumbprint = cfg["thumbprint"].replace(" ", "").strip()
        return {"command": [*command, "/sha1", thumbprint], "env": None, "by": f"the certificate {thumbprint[:8]}…"}
    wanted = [key for key in ("endpoint", "account", "profile") if not (cfg.get(key) or "").strip()]
    if wanted:
        stop(f"{config} names no signer: set endpoint, account and profile (missing: {', '.join(wanted)}), or thumbprint.")

    dlib = cfg.get("dlib") or next(
        (str(found) for root in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)") if os.environ.get(root)
         for folder in (Path(os.environ[root]) / "Microsoft").glob("*SigningClientTools*")
         for found in sorted(folder.rglob("Azure.CodeSigning.Dlib.dll"),
                             key=lambda p: "x64" not in [part.lower() for part in p.parts])), "")
    if not dlib or not Path(dlib).is_file():
        stop("Azure.CodeSigning.Dlib.dll was not found. Install it with\n"
             "  winget install -e --id Microsoft.Azure.ArtifactSigningClientTools\nor set dlib = <path> in signing.ini.")
    # The library is told who signs in a file. It names the account, so it is made outside the
    # folder of the code and taken away when the build is over.
    folder = Path(tempfile.mkdtemp(prefix="greta_sign_"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    (folder / "metadata.json").write_text(json.dumps({
        "Endpoint": cfg["endpoint"].strip(), "CodeSigningAccountName": cfg["account"].strip(),
        "CertificateProfileName": cfg["profile"].strip(), "ExcludeCredentials": NOT_THESE_LOGINS}), encoding="utf-8")
    # The library logs in through az, and says "Azure CLI not installed" in a terminal that was
    # opened before az was installed: give it the folder az is in.
    env = None
    if not shutil.which("az"):
        for root in ("ProgramFiles", "ProgramFiles(x86)"):
            wbin = Path(os.environ.get(root) or "-") / "Microsoft SDKs" / "Azure" / "CLI2" / "wbin"
            if (wbin / "az.cmd").is_file():
                env = {**os.environ, "PATH": os.environ.get("PATH", "") + os.pathsep + str(wbin)}
                break
    return {"command": [*command, "/dlib", dlib, "/dmdf", str(folder / "metadata.json")], "env": env,
            "by": f"Azure Artifact Signing, profile {cfg['profile'].strip()}"}


def trusted(tool: str, file: Path) -> bool:
    """Does Windows accept the signature this file carries (its own, or one in a catalogue)?"""
    return subprocess.run([tool, "verify", "/pa", "/a", "/q", str(file)], capture_output=True).returncode == 0


def sign_files(signer: dict, files: list[Path]) -> None:
    """Sign and timestamp these files, and stop unless Windows accepts every signature."""
    for at in range(0, len(files), 25):
        result = subprocess.run([*signer["command"], *map(str, files[at:at + 25])], capture_output=True, text=True,
                                errors="replace", env=signer["env"])
        if result.returncode:                                   # without the .NET stack frames that bury the reason
            said = [line for line in (result.stdout + "\n" + result.stderr).splitlines()
                    if line.strip() and not line.lstrip().startswith("at ")]
            stop(f"signtool could not sign (exit {result.returncode}). Not logged in? az login --tenant …\n"
                 + "\n".join(said[-25:]))
    refused = [p for p in files if not trusted(signer["command"][0], p)]
    if refused:
        stop(f"{len(files)} files were signed, but Windows does not accept the signature (first: {refused[0].name}). "
             "The certificate must come from an authority Windows trusts.")


def sign_check(signer: dict) -> None:
    """Sign a throwaway copy of a program: does the signer answer today?"""
    with tempfile.TemporaryDirectory(prefix="greta_sign_check_") as folder:
        probe = Path(folder) / "sign_check.exe"
        shutil.copy2(sys.executable, probe)
        started = time.perf_counter()
        sign_files(signer, [probe])
    say(f"the signer answers: {signer['by']} signed a throwaway file in {time.perf_counter() - started:.0f} seconds")


def sign(signer: dict, app: Path) -> None:
    """Sign every program and library in the app that carries no signature Windows accepts.
    Those of Qt, Python and Microsoft keep the signature of their makers."""
    programs = sorted(p for p in app.rglob("*") if p.is_file() and p.suffix.lower() in PROGRAMS)
    ours = [p for p in programs if not trusted(signer["command"][0], p)]
    started = time.perf_counter()
    sign_files(signer, ours)
    say(f"signed {len(ours)} programs and libraries with {signer['by']} in {time.perf_counter() - started:.0f} "
        f"seconds, {NAME}.exe among them; {len(programs) - len(ours)} others carry the signature of their makers")


def installer(app: Path, ico: Path, version: str, signer: dict | None) -> Path:
    """dist\\GRETA-<version>-setup.exe, made by Inno Setup from tools\\greta.iss. With a signer
    Inno Setup signs the installer and the uninstaller it puts beside the app."""
    command = signer["command"] if signer else None
    from greta import SOURCE
    places = [Path(os.environ.get(root) or "-") / "Inno Setup 6" / "ISCC.exe"
              for root in ("ProgramFiles(x86)", "ProgramFiles")]
    places.append(Path(os.environ.get("LOCALAPPDATA") or "-") / "Programs" / "Inno Setup 6" / "ISCC.exe")
    iscc = shutil.which("iscc") or next((str(p) for p in places if p.is_file()), None)
    if not iscc:
        stop("Inno Setup was not found (winget install JRSoftware.InnoSetup); it makes the installer.")
    made = app.parent / f"{NAME}-{version}-setup.exe"
    made.unlink(missing_ok=True)
    args = [iscc, "/Q", f"/DAppVersion={version}", f"/DPublisher={PUBLISHER}", f"/DUrl={SOURCE}",
            f"/DSource={app}", f"/DOutputDir={app.parent}", f"/DIcon={ico}"]
    if command:
        args += ["/DSign", "/Sgreta=" + " ".join(f"$q{a}$q" if " " in a else a for a in command) + " $f"]
    result = subprocess.run([*args, str(INSTALLER)], capture_output=True, text=True, errors="replace",
                            env=signer["env"] if signer else None)
    if result.returncode or not made.is_file():
        stop("Inno Setup could not make the installer:\n" + (result.stdout + result.stderr).strip())
    if command and not trusted(command[0], made):
        stop(f"Windows does not accept the signature of {made.name}.")
    say(f"installer: {made} ({made.stat().st_size / 1e6:.0f} MB{', signed' if command else ', not signed'})")
    return made


def loads(binary: Path) -> set[str]:
    """The names of the libraries a program or library asks Windows for, in lower case."""
    import pefile                                               # comes with PyInstaller on Windows
    pe = pefile.PE(str(binary), fast_load=True)
    try:
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                                   pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]])
        return {entry.dll.decode().lower()
                for table in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT")
                for entry in getattr(pe, table, [])}
    finally:
        pe.close()


def version_of(name: str) -> tuple[int, ...]:
    """(5, 5, 3) of 'Tesseract v5.5.3.20260724'; () when the name holds no version."""
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", name)
    return tuple(map(int, found.groups())) if found else ()


def ocr(app: Path, folder: Path | None = None) -> dict:
    """Put the OCR program into the app, in _internal\\ocr: tesseract.exe as it is installed on
    this computer (or in `folder`), the libraries it loads (and those they load), the language data of every
    language in GRETA's library (`pdf_text.OCR_LANGS`: English, Norwegian) and the one setting
    GRETA asks for (tsv). Windows looks for a program's libraries beside the
    program first, so they lie beside it, apart from the libraries of the app itself. The
    training programs of the installation and their libraries are left behind."""
    from greta import pdf_text
    exe = str(folder / "tesseract.exe") if folder else pdf_text.find_tesseract()
    engine = pdf_text._probe(exe)[0] if exe and Path(exe).is_file() else ""
    wanted_version = ".".join(map(str, TESSERACT_AT_LEAST))
    how = (f"Install Tesseract {wanted_version} or newer (winget install -e --id tesseract-ocr.tesseract) or name its "
           "folder with --tesseract. --no-tesseract builds an app without it.")
    if not engine:
        stop(f"There is no Tesseract to put into the app{f' in {folder}' if folder else ''}. {how}")
    if version_of(engine) < TESSERACT_AT_LEAST:
        stop(f"{engine} in {Path(exe).parent} is too old to hand on: it brings libraries with published faults. {how}")
    home = Path(exe).resolve().parent
    data = home / "tessdata"
    wanted = [f"{name}.traineddata" for name in pdf_text.OCR_LANGS]
    if sorted(wanted) != sorted(OCR_PARTS["tessdata_fast"][2]):
        stop(f"GRETA's library of languages reads {wanted}, but OCR_PARTS lists {OCR_PARTS['tessdata_fast'][2]}: "
             "bring the list (and the notice made from it) up to date.")
    missing = [name for name in wanted if not (data / name).is_file()]
    if missing or not (data / "configs" / "tsv").is_file():
        stop(f"Tesseract's language data is not all beside it ({data}): missing {', '.join(missing) or 'configs/tsv'}. "
             "The app carries the data of every language in GRETA's library; the files are at "
             "https://github.com/tesseract-ocr/tessdata_fast and go into that folder.")

    beside = {p.name.lower(): p for p in home.glob("*.dll")}
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    libraries: dict[str, Path] = {}
    todo = [home / Path(exe).name]
    while todo:
        binary = todo.pop()
        for name in sorted(loads(binary)):
            if name in beside:
                if name not in libraries:
                    libraries[name] = beside[name]
                    todo.append(beside[name])
            elif not name.startswith(("api-ms-win-", "ext-ms-")) and not (windows / name).is_file():
                stop(f"{binary.name} loads {name}, which is neither beside it nor a part of Windows.")
    part_of = {file: part for part, (_, _, files) in OCR_PARTS.items() for file in files}
    unknown = sorted(p.name for name, p in libraries.items() if name not in part_of)
    if unknown:
        stop("Tesseract loads libraries that are not on the list OCR_PARTS, so their licences are not known: "
             + ", ".join(unknown))

    to = app / "_internal" / "ocr"
    if to.exists():
        shutil.rmtree(to)
    (to / "tessdata" / "configs").mkdir(parents=True)
    for source in [home / Path(exe).name, *libraries.values()]:
        shutil.copy2(source, to / source.name)
    for name in wanted:
        shutil.copy2(data / name, to / "tessdata")
    shutil.copy2(data / "configs" / "tsv", to / "tessdata" / "configs")
    size = sum(p.stat().st_size for p in to.rglob("*") if p.is_file())
    say(f"OCR program: {engine} from {home}, with the language data {', '.join(pdf_text.OCR_LANGS)} "
        f"and {len(libraries)} libraries ({size / 1e6:.0f} MB)")
    return {"engine": engine, "home": home,
            "parts": sorted({part_of[name] for name in libraries} | {"tesseract", "tessdata_fast", "mingw-w64-runtime"})}


def legal(app: Path, version: str, carried: dict | None) -> None:
    to = app / "Resources" / "licenses"
    if to.exists():
        shutil.rmtree(to)
    greta = to / "GRETA"
    greta.mkdir(parents=True)
    shutil.copy2(REPO / "LICENSE", greta / "LICENSE")
    for name in ("AGPL-3.0.txt", "GPL-3.0.txt", "LGPL-3.0.txt", DOCS_LICENCE):
        shutil.copy2(GNU_TEXTS / name, to / name)
    archive = source_archive(to, version)

    included = {p.name for p in (app / "_internal").iterdir()}
    qt_packages = {"pyside6", "pyside6-addons", "pyside6-essentials", "pyside6-pdf",
                   "pyside6-webengine", "shiboken6"}
    rows = []
    distributions = {d.metadata["Name"]: d for d in metadata.distributions() if d.metadata.get("Name")}
    for name, distribution in sorted(distributions.items(), key=lambda item: item[0].lower()):
        roots = {Path(f).parts[0] for f in distribution.files or []
                 if Path(f).parts and ".dist-info" not in Path(f).parts[0]}
        if name.lower().replace("_", "-") not in qt_packages and not any(root in included for root in roots):
            continue
        rows.append(f"  {name} {distribution.version} ({distribution.metadata.get('License-Expression') or distribution.metadata.get('License') or 'see bundled licence'})")
        if name.lower().replace("_", "-") in qt_packages:
            continue
        destination = to / "python-packages" / f"{name}-{distribution.version}"
        found = []
        for file in distribution.files or []:
            if ".dist-info" not in Path(file).parts[0] or not LEGAL_FILE.match(Path(file).name):
                continue
            source = Path(distribution.locate_file(file))
            if source.is_file():
                found.append(source)
        if not found:
            stop(f"No licence text was found for included Python package {name} {distribution.version}.")
        destination.mkdir(parents=True)
        for source in found:
            shutil.copy2(source, destination / source.name)

    python_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        stop(f"Python's licence text is missing: {python_license}.")
    shutil.copy2(python_license, to / "Python-LICENSE.txt")
    pyinstaller = metadata.distribution("pyinstaller")
    pyinstaller_licenses = [
        Path(pyinstaller.locate_file(file))
        for file in pyinstaller.files or []
        if ".dist-info" in Path(file).parts[0] and LEGAL_FILE.match(Path(file).name)
        and Path(pyinstaller.locate_file(file)).is_file()
    ]
    if not pyinstaller_licenses:
        stop("PyInstaller's licence text is missing.")
    destination = to / f"pyinstaller-{pyinstaller.version}"
    destination.mkdir(parents=True)
    for source in pyinstaller_licenses:
        shutil.copy2(source, destination / source.name)

    ocr_text = ""
    if carried:
        ocr_rows = []
        for part in carried["parts"]:
            licence, source, files = OCR_PARTS[part]
            destination = to / "libraries" / part
            destination.mkdir(parents=True)
            installed = part == "tesseract"                      # its own text comes with the installation
            origin = carried["home"] / "doc" if installed else OCR_LICENCES / part
            for text in sorted(origin.iterdir()) if origin.is_dir() else []:
                if text.is_file() and (not installed or LEGAL_FILE.match(text.name)):
                    shutil.copy2(text, destination / text.name)
            if not any(destination.iterdir()):
                stop(f"No licence text was found for {part} in {origin}; it cannot be handed on without one.")
            inside = [f for f in files if any((app / "_internal" / "ocr").rglob(f))]
            ocr_rows.append(f"  {part} ({licence})\n      {', '.join(inside) or 'built into the files above'}\n"
                            f"      Source code: {source}")
        ocr_text = f"""
The app includes the OCR program {carried['engine']} with its language data (English, Norwegian) and the
libraries it loads, as the Windows installer of the Tesseract project carries them
(https://github.com/tesseract-ocr/tesseract/releases). None of them is modified. They are separate
files in _internal\\ocr, apart from the rest of the app, and may be replaced with compatible
versions. The licence text of each is in the folder libraries, under its name; GPL-3.0.txt
belongs to gcc-runtime as well, whose exception lets a program built with GCC carry any licence.
{chr(10).join(ocr_rows)}
"""

    import pymupdf
    import PySide6
    from PySide6.QtCore import qVersion

    (to / "NOTICE.txt").write_text(
        f"""GRETA {version} — licences and source code

GRETA's source code is under the MIT licence (GRETA/LICENSE). The source code exactly as built
is in {archive.name}.

The guide under Help, the demonstration documents about Atlantia and GRETA's icon are under the
Creative Commons Attribution 4.0 International licence ({DOCS_LICENCE};
creativecommons.org/licenses/by/4.0). Credit: GRETA, by Ragnvald Larsen, CC BY 4.0.

The app includes PyMuPDF {pymupdf.__version__}, licensed under AGPL-3.0. The app as a whole is
therefore passed on under AGPL-3.0; see AGPL-3.0.txt. Its source is available from
https://pypi.org/project/PyMuPDF/{pymupdf.__version__}/#files
https://github.com/pymupdf/PyMuPDF and https://mupdf.com/releases.

The app includes Qt {qVersion()} and PySide6 {PySide6.__version__}, used under LGPL-3.0; see
LGPL-3.0.txt and GPL-3.0.txt. The Qt libraries are separate files in PySide6 and may be
replaced with compatible versions. Sources:
https://download.qt.io/official_releases/qt/{'.'.join(qVersion().split('.')[:2])}/{qVersion()}/single/
https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-{PySide6.__version__}-src/

Python {sys.version.split()[0]}'s licence is in Python-LICENSE.txt; its source is at
https://www.python.org/downloads/release/python{''.join(str(v) for v in sys.version_info[:3])}/.
The licences of the bundled Python packages are in python-packages; PyInstaller's licence is
in pyinstaller-{pyinstaller.version}.
Included Python packages:
{chr(10).join(rows)}
{ocr_text}""",
        encoding="utf-8",
    )


def off_the_list(constraints: str, installed: dict[str, str]) -> list[str]:
    """Of the packages installed, those that are not at the version constraints.txt fixes."""
    key = lambda name: name.lower().replace("_", "-")
    fixed = {key(m[1]): m[2] for line in constraints.splitlines() if (m := re.match(r"([A-Za-z0-9_.-]+)==([^\s#]+)", line))}
    return sorted((f"{name} {version} (listed: {fixed.get(key(name), 'not at all')})" for name, version in installed.items()
                   if key(name) != "pip" and fixed.get(key(name)) != version), key=str.lower)


def check_versions() -> None:
    installed = {d.metadata["Name"]: d.version for d in metadata.distributions() if d.metadata.get("Name")}
    wrong = off_the_list((REPO / "constraints.txt").read_text(encoding="utf-8"), installed)
    if wrong:
        stop("The build environment does not hold the versions of constraints.txt:\n  " + "\n  ".join(wrong)
             + "\nMake it anew: py -3.14 -m venv --clear .venv_build_win, then install requirements_build_win.txt into it.")


def search_path() -> str:
    """The search path PyInstaller is run with: the build environment, Python and Windows."""
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    return os.pathsep.join(map(str, (Path(sys.executable).parent, Path(sys.base_prefix), windows / "System32",
                                     windows, windows / "System32" / "Wbem")))


def foreign(collected, homes: list[Path]) -> list[str]:
    """Of the programs and libraries PyInstaller collected (the content of its COLLECT list), those
    that come from outside the folders `homes`: "name  ←  where it was taken from"."""
    inside = [os.path.normcase(os.path.abspath(h)) + os.sep for h in homes]
    out, todo = set(), [collected]
    while todo:
        node = todo.pop()
        if isinstance(node, tuple) and len(node) == 3 and all(isinstance(x, str) for x in node):
            name, source, kind = node
            if kind in ("BINARY", "EXTENSION") and not os.path.normcase(os.path.abspath(source)).startswith(tuple(inside)):
                out.add(f"{name}  ←  {source}")
        elif isinstance(node, (list, tuple)):
            todo.extend(node)
    return sorted(out)


def check_origins(work: Path) -> None:
    listed = work / "pyinstaller" / NAME / "COLLECT-00.toc"
    if not listed.is_file():
        stop(f"PyInstaller's list of what it collected is missing ({listed}), so where it came from cannot be checked.")
    found = foreign(ast.literal_eval(listed.read_text(encoding="utf-8")),
                    [Path(sys.prefix), Path(sys.base_prefix), work, Path(os.environ.get("SystemRoot", r"C:\Windows"))])
    if found:
        stop("The app would hold programs or libraries from outside the build environment, Python and Windows:\n  "
             + "\n  ".join(found))


def verify_distribution(app: Path, with_ocr: bool) -> None:
    ocr_files = (
        app / "_internal" / "ocr" / "tesseract.exe",
        *(app / "_internal" / "ocr" / "tessdata" / name for name in OCR_PARTS["tessdata_fast"][2]),
        app / "_internal" / "ocr" / "tessdata" / "configs" / "tsv",
        app / "Resources" / "licenses" / "libraries" / "tesseract" / "LICENSE",
    ) if with_ocr else ()
    required = (
        *ocr_files,
        app / f"{NAME}.exe",
        app / "_internal" / f"{NAME}.ico",
        app / "Resources" / "licenses" / "NOTICE.txt",
        app / "Resources" / "licenses" / "GRETA" / "LICENSE",
        app / "Resources" / "licenses" / "AGPL-3.0.txt",
        app / "Resources" / "licenses" / "GPL-3.0.txt",
        app / "Resources" / "licenses" / "LGPL-3.0.txt",
        app / "Resources" / "licenses" / DOCS_LICENCE,
    )
    missing = [str(path.relative_to(app)) for path in required if not path.is_file()]
    if missing or not list((app / "Resources" / "licenses").glob(f"{NAME}-*-source.zip")):
        stop("The distribution is missing required licence/source files: " + ", ".join(missing or ["source archive"]))
    forbidden_folders = {"regulations", "eia", "data", "reports"}
    forbidden_files = {"settings.json", "greta.db", "signing.ini", "metadata.json"}
    for path in app.rglob("*"):
        relative = path.relative_to(app)
        if relative.parent == Path(".") and path.is_dir() and path.name.lower() in forbidden_folders:
            stop(f"User data must not be in the app: {path.relative_to(app)}.")
        if path.is_file() and path.name.lower() in forbidden_files:
            stop(f"User data must not be in the app: {path.relative_to(app)}.")
        if path.is_file() and path.suffix.lower() in {".pdf", ".doc", ".docx", ".db", ".sqlite", ".sqlite3"}:
            if "docx/templates" not in path.as_posix().lower():
                stop(f"A document or database must not be in the app: {path.relative_to(app)}.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Build and self-check the Windows app.")
    ap.add_argument("--no-tesseract", action="store_true", help="do not put the OCR program into the app")
    ap.add_argument("--tesseract", metavar="FOLDER", type=Path, help="the folder of the Tesseract to put into the app")
    ap.add_argument("--installer", action="store_true", help="also make dist\\GRETA-<version>-setup.exe (Inno Setup)")
    ap.add_argument("--sign", action="store_true", help="sign the app (and the installer) as secrets\\signing.ini says")
    ap.add_argument("--sign-check", action="store_true", help="sign one throwaway file and stop: does the signer answer?")
    ap.add_argument("--sign-config", metavar="FILE", type=Path, default=SIGNING, help=f"the signing.ini to use (default {SIGNING})")
    ns = ap.parse_args()
    if sys.platform != "win32":
        stop("Build the Windows app on Windows.")
    if sys.version_info < (3, 14):
        stop("Build GRETA for Windows with Python 3.14 or newer.")
    try:
        import PyInstaller  # noqa: F401
        import PySide6  # noqa: F401
    except ImportError:
        stop("Install requirements_build_win.txt in .venv_build_win first.")

    from greta import __version__

    dist = REPO / "dist"
    work = REPO / "build" / "windows"
    app = dist / NAME
    exe = app / f"{NAME}.exe"
    work.mkdir(parents=True, exist_ok=True)
    signer = signing(ns.sign_config) if ns.sign or ns.sign_check else None
    if ns.sign_check:
        sign_check(signer)
        return

    check_versions()
    if app.exists():
        shutil.rmtree(app)

    ico = icon(work)
    args = [
        sys.executable, "-m", "PyInstaller",
        "--onedir", "--windowed", "--noconfirm", "--clean", "--log-level=WARN",
        "--name", NAME,
        "--icon", str(ico),
        "--version-file", str(version_file(work, __version__)),
        "--add-data", f"{ico};.",                   # for the app's windows and the taskbar (gui.main)
        "--distpath", str(dist),
        "--workpath", str(work / "pyinstaller"),
        "--specpath", str(work),
        "--add-data", f"{REPO / 'greta' / 'help'};greta/help",
        "--add-data", f"{REPO / 'greta' / 'demo' / 'atlantia'};greta/demo/atlantia",    # the demonstration documents' texts
        "--collect-all", "docx",
        "--collect-all", "certifi",
        str(REPO / "app.py"),
    ]
    started = time.perf_counter()
    result = subprocess.run(args, cwd=REPO, env={**os.environ, "PATH": search_path()})
    if result.returncode != 0:
        stop("PyInstaller failed.")
    check_origins(work)
    # Qt's way of making an encrypted connection with OpenSSL: GRETA makes none through Qt (it
    # reaches a model with Python's own), and the plugin would look for an OpenSSL on the computer.
    for plugin in app.rglob("qopensslbackend.dll"):
        plugin.unlink()
    if not exe.is_file():
        stop(f"PyInstaller did not make {exe}.")
    if not any(app.rglob("guide.html")):
        stop("The built app is missing GRETA's help guide.")
    carried = None if ns.no_tesseract else ocr(app, ns.tesseract)
    legal(app, __version__, carried)
    verify_distribution(app, bool(carried))
    if signer:
        sign(signer, app)
    say(f"built GRETA {__version__} in {time.perf_counter() - started:.0f} seconds")

    check_out = work / "selfcheck"
    if check_out.exists():
        shutil.rmtree(check_out)
    with tempfile.TemporaryDirectory(prefix="greta-windows-check-") as home:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("QT_", "GRETA_", "PYTHON"))}
        env.update({"GRETA_HOME": home, "PYTHONUTF8": "1"})
        result = subprocess.run(
            [str(exe), "--selfcheck", str(check_out)],
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
        )
    log = check_out / "selfcheck.log"
    output = "\n".join(part for part in (
        result.stdout, result.stderr,
        log.read_text(encoding="utf-8") if log.is_file() else "",
    ) if part.strip())
    for line in output.splitlines():
        say(line)
    if result.returncode != 0:
        stop(f"The built app failed its self-check (exit {result.returncode}). See {check_out}.")
    if carried and "the one in the app" not in output:
        stop("The built app did not read a scanned page with the OCR program it carries.")
    made = installer(app, ico, __version__, signer) if ns.installer else None
    say(f"DONE: {app} (GRETA {__version__}, {'signed' if signer else 'not signed'})")
    say(f"Run it with: {exe}" + (f"   ·   hand it on as: {made}" if made else ""))
    if not signer:
        say("It is not signed: Windows calls its publisher unknown. --sign signs it (see the top of this file).")


if __name__ == "__main__":
    main()
