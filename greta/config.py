"""Paths and user settings (model connection, organisation profile)."""
from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path

from . import lang


def working_folder(env_home: str | None, built: bool, code: Path, user_home: Path,
                   documents: Path | None = None) -> Path:
    """Where regulations/, eia/, data/ and reports/ live. GRETA_HOME points GRETA at another
    working folder (used to build the Help screenshots from fictitious data). Started from the
    code it is the folder of the code. A built app never writes into itself: its program files
    are replaced as a whole on upgrade. It works in Documents/GRETA."""
    if env_home:
        return Path(env_home)
    return (documents if documents is not None else user_home / "Documents") / "GRETA" if built else code


def _documents_folder(user_home: Path) -> Path:
    if sys.platform != "win32":
        return user_home / "Documents"
    import ctypes

    folder = ctypes.create_unicode_buffer(32768)
    get_path = ctypes.WinDLL("shell32", use_last_error=True).SHGetFolderPathW
    get_path.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p]
    get_path.restype = ctypes.c_long
    result = get_path(None, 5, None, 0, folder)
    if result < 0:
        raise OSError(result, "Windows could not resolve the user's Documents folder")
    return Path(folder.value)


BUILT = bool(getattr(sys, "frozen", False))          # True in the app PyInstaller makes
ROOT = working_folder(os.environ.get("GRETA_HOME"), BUILT, Path(__file__).resolve().parent.parent, Path.home(),
                      _documents_folder(Path.home()) if BUILT else None)
HELP_DIR = Path(__file__).resolve().parent / "help"  # in a built app: inside the app, read-only
# In a built app: the licence of everything it carries, and GRETA's own source code (tools/build_mac.py, `legal`).
LEGAL_DIR = Path(sys._MEIPASS).parent / "Resources" / "licenses" if BUILT else None
REGS_DIR = ROOT / "regulations"
EIA_DIR = ROOT / "eia"
DATA_DIR = ROOT / "data"
REPORTS_DIR = ROOT / "reports"
CACHE_DIR = DATA_DIR / "cache"
DB_PATH = DATA_DIR / "greta.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
STATS_PATH = DATA_DIR / "llm_stats.json"

PROMPT_VERSION = "2026-11-22a"

# Shared vocabulary so requirements and commitments can be matched by topic.
TOPICS = [
    "air_quality", "water", "waste", "biodiversity", "land_and_resettlement",
    "labour_and_safety", "community_health", "cultural_heritage", "noise",
    "climate", "hazardous_materials", "consultation", "monitoring_reporting",
    "permits_licensing", "decommissioning", "compensation", "other",
]

# What standing a document in regulations/ has. A law or a regulation binds. A guideline or a
# standard recommends, or binds only those who have taken it on. The standing decides how the
# document is read (`extract.plan_requirements`) and where what comes of it stands in a report.
# The user says which it is (`db.set_standing`); a document nothing is said about is a law.
LAW, GUIDANCE = "law", "guidance"


def is_guidance(doc) -> bool:
    """Whether a row of `documents` (or what stands for one) is a guideline or a standard."""
    return "standing" in doc.keys() and doc["standing"] == GUIDANCE


PROVIDERS = {
    "ollama": {"label": "Ollama (native API)", "base_url": "http://localhost:11434"},
    "openai": {"label": "OpenAI-compatible (LM Studio, vLLM, OpenAI, …)",
               "base_url": "http://localhost:1234/v1"},
    "anthropic": {"label": "Anthropic (Claude API)", "base_url": "https://api.anthropic.com"},
}

SCAN_READERS = ("tesseract", "model")

DEFAULTS = {
    "llm": {
        "provider": "ollama",
        "base_url": "http://localhost:11434",
        "api_key": "",
        # `extract` = high-volume reading of documents; `reason` = judgement
        # (applicability, gap assessment, summary). May be the same model.
        # `ocr` = reading scanned pages, when `scan_reader` is "model"; empty = the `extract` model.
        "models": {"extract": "", "reason": "", "ocr": "", "embed": ""},
        # How a page that is only a picture of text is read: "tesseract" (a program on this
        # computer) or "model" (a model that can read pictures, at the endpoint above).
        "scan_reader": "tesseract",
        "parallel_calls": 2,
        "timeout_s": 600,
        "chunk_chars": 6000,
    },
    # The language the laws and the ESIA reports are written in: a code of `lang.ALL`. One for the
    # whole working folder. The window and the fixed text of a report are in English whatever it is.
    "documents": {"language": "en"},
    "org": {
        "name": "",              # institution that approves/reviews the ESIA
        "department": "",
        "country": "",
        "logo_path": "",
        "prepared_by": "",
        "report_footer": "",
    },
    # The report, as chosen on the “Reporting setup” tab.
    # `pdf_after_run`: whether a run writes each ESIA's report as a PDF when the ESIA has been
    # analysed. Without it the findings are on the Results tab, and the report is written from there.
    # `parts`: the parts of a report that may be moved or left out, in the order they come (the
    # front page is always first and “Method and limitations” always last); `left_out`: those of
    # them a report is written without.
    # `finding_order`: how the findings of one status follow each other, one of `FINDING_ORDERS`.
    # `compare_undetermined`: whether a requirement it could not be decided about is compared with
    # the ESIA report all the same.
    # `count_contents`: whether a run asks a model that reads pictures how many tables, maps,
    # photographs and figures every page of each ESIA report holds (`greta/contents.py`).
    "report": {"pdf_after_run": True,
               "parts": ["about", "overview", "result", "findings", "general", "aside", "undetermined"], "left_out": [],
               "finding_order": "severity", "compare_undetermined": True, "count_contents": False},
}

# The parts of a report that may be moved or left out, in their standard order.
REPORT_PARTS = tuple(DEFAULTS["report"]["parts"])

# By severity, grouped by law, by the page of the ESIA report that is quoted, grouped by topic.
FINDING_ORDERS = ("severity", "law", "page", "topic")


def ensure_dirs() -> None:
    for d in (REGS_DIR, EIA_DIR, DATA_DIR, REPORTS_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def write_text_atomic(path: Path, text: str) -> None:
    """Write via a temporary file, so a crash or a second process never leaves half a file.
    GRETA's own files are UTF-8 on every platform: Windows would otherwise write them in the
    encoding of the machine, which cannot hold every character and differs from the Mac's."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    for wait in (0.02, 0.05, 0.1, 0.2, 0.4):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:          # Windows: somebody is reading the file at this very moment
            time.sleep(wait)
    os.replace(tmp, path)


def parts_in_order(raw) -> list[str]:
    """Every part of a report that can be moved, in the order `raw` gives them. A part it does
    not name (a settings file from before the part was) takes its standard place."""
    order: list[str] = []
    for k in raw if isinstance(raw, list) else []:
        if isinstance(k, str) and k in REPORT_PARTS and k not in order:
            order.append(k)
    for i, k in enumerate(REPORT_PARTS):
        if k not in order:
            order.insert(min(i, len(order)), k)
    return order


def report_parts(settings: dict) -> list[str]:
    """The parts a report is written with, in their order, between the front page and the method."""
    report = settings.get("report") or {}
    left = report.get("left_out") or []
    return [k for k in parts_in_order(report.get("parts")) if k not in left]


def _sanitise(s: dict) -> dict:
    """A settings file edited by hand must not be able to stop the program from starting."""
    d, llm, org = DEFAULTS, s["llm"], s["org"]
    if llm.get("provider") not in PROVIDERS:
        llm["provider"] = d["llm"]["provider"]
    for k in ("base_url", "api_key"):
        llm[k] = str(llm.get(k) or "").strip()
    m = llm.get("models") if isinstance(llm.get("models"), dict) else {}
    llm["models"] = {r: str(m.get(r) or "").strip() for r in ("extract", "reason", "ocr", "embed")}
    if llm.get("scan_reader") not in SCAN_READERS:
        llm["scan_reader"] = d["llm"]["scan_reader"]
    for k, lo, hi in (("parallel_calls", 1, 16), ("timeout_s", 10, 7200), ("chunk_chars", 1500, 20000)):
        try:
            llm[k] = min(hi, max(lo, int(llm.get(k))))
        except (TypeError, ValueError):
            llm[k] = d["llm"][k]
    for k in d["org"]:
        org[k] = str(org.get(k) or "")
    for k in ("pdf_after_run", "compare_undetermined", "count_contents"):
        if not isinstance(s["report"].get(k), bool):
            s["report"][k] = d["report"][k]
    s["report"]["parts"] = parts_in_order(s["report"].get("parts"))
    left = s["report"].get("left_out")
    s["report"]["left_out"] = [k for k in s["report"]["parts"] if isinstance(left, list) and k in left]
    if s["report"].get("finding_order") not in FINDING_ORDERS:
        s["report"]["finding_order"] = d["report"]["finding_order"]
    if s["documents"].get("language") not in lang.ALL:
        s["documents"]["language"] = lang.DEFAULT
    return s


def load_settings() -> dict:
    s = copy.deepcopy(DEFAULTS)
    try:
        user = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        user = {}
    if isinstance(user, dict):
        for section in ("llm", "org", "documents", "report"):
            if isinstance(user.get(section), dict):
                _merge(s[section], user[section])
    _sanitise(s)
    env_key = os.environ.get("GRETA_API_KEY")
    if env_key and not s["llm"]["api_key"]:
        s["llm"]["api_key"] = env_key
    return s


_size = {"stamp": None, "chars": DEFAULTS["llm"]["chunk_chars"]}     # the settings as last read, and when


def chunk_chars() -> int:
    """How long a piece of text shown to the model is, as the settings file has it. Asked for
    every time a document's state is looked at, so the file is read again only when it has changed."""
    try:
        stamp = (str(SETTINGS_PATH), SETTINGS_PATH.stat().st_mtime_ns)
    except OSError:
        stamp = (str(SETTINGS_PATH), 0)
    if _size["stamp"] != stamp:
        _size.update(stamp=stamp, chars=load_settings()["llm"]["chunk_chars"])
    return _size["chars"]


def save_settings(s: dict) -> None:
    ensure_dirs()
    write_text_atomic(SETTINGS_PATH, json.dumps(s, indent=2, ensure_ascii=False))
    try:
        SETTINGS_PATH.chmod(0o600)  # may contain an API key
    except OSError:
        pass


LOGO_KINDS = (".png", ".jpg", ".jpeg")


def logo_file(org: dict) -> Path | None:
    """The logo for the report, or None when there is none to show. GRETA keeps a copy of its own
    in the working folder (`keep_logo`), and the settings name it relative to that folder, so the
    folder can be moved as a whole. Settings from before that name the file where the user had it."""
    name = org.get("logo_path") or ""
    if not name:
        return None
    path = Path(name)
    path = path if path.is_absolute() else ROOT / path
    return path if path.is_file() else None


def keep_logo(source: Path | None) -> str:
    """Take a copy of the chosen picture into the working folder as data/logo.<kind> (None: have no
    logo) and write its name to the settings at once; returns that name. Like a PDF that is added,
    the logo is GRETA's own from then on: the file it was chosen from may be moved or deleted.
    Only the logo is changed in the settings file, whatever else stands unsaved in the window."""
    picture = source.read_bytes() if source is not None else None    # before the old one goes: it may be the same file
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for old in DATA_DIR.glob("logo.*"):
        if old.suffix.lower() in LOGO_KINDS:
            old.unlink(missing_ok=True)
    name = ""
    if picture is not None:
        target = DATA_DIR / f"logo{source.suffix.lower()}"
        tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        tmp.write_bytes(picture)
        os.replace(tmp, target)
        name = target.relative_to(ROOT).as_posix()
    _store("org", {"logo_path": name})
    return name


def save_report(**changes) -> None:
    """Write choices about the report to the settings file at once, as the logo is. Nothing that
    stands unsaved on the Settings tab goes with them."""
    _store("report", changes)


def _store(section: str, changes: dict) -> None:
    """Change some settings of one section in the file, and nothing else in it."""
    try:
        user = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        user = {}
    user = user if isinstance(user, dict) else {}
    user[section] = {**(user[section] if isinstance(user.get(section), dict) else {}), **changes}
    save_settings(user)


def model_for(settings: dict, role: str) -> str:
    m = settings["llm"]["models"]
    return m.get(role) or m.get("extract") or m.get("reason") or ""
