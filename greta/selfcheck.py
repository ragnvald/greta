"""Does this copy of GRETA have everything it needs?

    GRETA.app/Contents/MacOS/GRETA --selfcheck <folder>     (from the code: python app.py --selfcheck <folder>)

A built app can start and still lack a file that is first asked for an hour into an analysis:
the template of a Word document, the certificates of an https connection, the pictures of the
guide. `tools/build_mac.py` and `tools/build_windows.py` run this inside the app they have built. Every check uses the part of
GRETA it names and writes what it makes to <folder>; in a working folder that holds results the
real report of the first ESIA is written too. GRETA is started as on a normal start, so
GRETA_HOME should point at a folder made for the purpose.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from . import __version__, config


def run(out: Path) -> int:
    """Print one line per check; 0 when all passed."""
    out.mkdir(parents=True, exist_ok=True)
    failed: list[str] = []

    def check(name: str, fn) -> None:
        try:
            print(f"ok    {name}: {fn()}", flush=True)
        except Exception as e:                                   # whatever is wrong is the finding
            failed.append(name)
            print(f"FAIL  {name}: {type(e).__name__}: {e}", flush=True)

    def folders() -> str:
        from . import db
        config.ensure_dirs()
        con = db.connect()
        n = len(db.documents(con))
        con.close()
        return f"{config.ROOT} ({n} documents)"

    def pdf() -> str:
        import pymupdf
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate
        p, sentence = out / "selfcheck.pdf", "A page is written and read back."
        SimpleDocTemplate(str(p)).build([Paragraph(f"<b>GRETA</b> {sentence}", getSampleStyleSheet()["Normal"])])
        with pymupdf.open(p) as doc:
            text, picture = doc[0].get_text(), doc[0].get_pixmap(dpi=72).tobytes("png")
        if sentence not in text or not picture.startswith(b"\x89PNG"):
            raise ValueError("the page did not come back as it was written")
        return f"written with reportlab, read and drawn with PyMuPDF {pymupdf.__version__}"

    def word() -> str:
        from docx import Document
        d = Document()                                           # each of the three needs a template inside python-docx
        d.add_heading("GRETA", 1)
        d.add_paragraph("A Word file can be written.")
        d.sections[0].header.paragraphs[0].text = "header"
        d.sections[0].footer.paragraphs[0].text = "footer"
        d.save(str(out / "selfcheck.docx"))
        return "selfcheck.docx, with header and footer"

    def https() -> str:
        import ssl
        import certifi
        import httpx
        n = len(ssl.create_default_context(cafile=certifi.where()).get_ca_certs())
        if n < 50:                                               # a built app has no certificates but the ones it carries
            raise ValueError(f"only {n} certificates in {certifi.where()}")
        httpx.Client(timeout=5).close()                          # the connection to a model is made the same way
        return f"{n} certificates for a model reached over https"

    def stopping() -> str:
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import httpx
        from . import llm
        over = threading.Event()

        class Silent(BaseHTTPRequestHandler):                    # a model server that does not answer
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                over.wait(30)

            def log_message(self, *a):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Silent)   # on this computer, and heard by nobody else
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        began = time.monotonic()
        try:
            with llm.breakable(lambda: time.monotonic() - began > 0.5), httpx.Client(timeout=20) as client:
                llm._send(client, f"http://127.0.0.1:{server.server_address[1]}/", {}, {})
        except llm.Stopped:
            return f"a question to a model is broken off ({time.monotonic() - began:.1f} s, Stop after 0.5 s)"
        finally:
            over.set()
            server.shutdown()
            server.server_close()
        raise RuntimeError("the question was not broken off")

    def guide() -> str:
        text = (config.HELP_DIR / "guide.html").read_text(encoding="utf-8")
        pictures = set(re.findall(r'(?:src|href)="(img/[^"#]+)"', text))
        missing = sorted(p for p in pictures if not (config.HELP_DIR / p).is_file())
        if missing or not pictures:
            raise FileNotFoundError(", ".join(missing[:3]) or "no pictures named in the guide")
        return f"guide.html and its {len(pictures)} pictures"

    def demonstration() -> str:
        import pymupdf
        from . import demo
        folder = out / "demo"
        folder.mkdir(exist_ok=True)
        pages = 0
        for _kind, source in demo.sources():                     # the texts are files beside the code
            made = folder / f"{source.stem}.pdf"
            demo.render(source, made)
            with pymupdf.open(made) as doc:
                pages += len(doc)
        if len(demo.sources()) != 9:
            raise FileNotFoundError(f"{len(demo.sources())} of the 9 texts are in {demo.SOURCE}")
        return f"9 documents about Atlantia made as PDF, {pages} pages"

    def window() -> str:
        from PySide6.QtCore import Qt, qVersion
        from PySide6.QtWidgets import QApplication, QTabWidget
        from . import gui, theme
        app = QApplication.instance() or QApplication(sys.argv[:1])
        theme.apply(app)
        gui.SettingsTab.AUTO_LIST = False        # the check asks no service
        gui.ReportingTab.AUTO_COSTS = False
        w = gui.MainWindow()
        w.setAttribute(Qt.WA_DontShowOnScreen)                   # drawn as on a screen, not shown
        w.show()
        tabs = w.findChild(QTabWidget)
        for i in range(tabs.count()):                            # every tab is built and drawn once
            tabs.setCurrentIndex(i)
            app.processEvents()
            if not w.grab().save(str(out / f"window_{tabs.tabText(i).lower()}.png")):
                raise OSError("the picture of the window could not be written")
        w.prompts.setAttribute(Qt.WA_DontShowOnScreen)            # the window Settings opens: the instructions
        w.prompts.open_()
        app.processEvents()
        if not w.prompts.grab().save(str(out / "window_instructions.png")):
            raise OSError("the picture of the instructions could not be written")
        w.prompts.close()
        return f"{tabs.count()} tabs and the instructions drawn with Qt {qVersion()} ({app.platformName()})"

    def report_() -> str:
        from . import db, report
        con = db.connect()
        row = con.execute("SELECT eia_id FROM gaps ORDER BY eia_id LIMIT 1").fetchone()
        if not row:
            return "no results in this working folder, so no report to write"
        a, b = report.build_pdf(con, row[0], out / "selfcheck_report.pdf"), report.build_docx(con, row[0], out / "selfcheck_report.docx")
        return f"{a.name} ({a.stat().st_size // 1024} KB) and {b.name} ({b.stat().st_size // 1024} KB)"

    def reader() -> str:
        import pymupdf
        from . import lang, pdf_text
        english = lang.get("en")                                 # the page is in English, whatever language is chosen
        engine, own = pdf_text.ocr_engine(english), pdf_text.carried()
        if not engine:
            if own:
                raise RuntimeError("the OCR program in the app does not start, or lacks its English data")
            return "Tesseract is not installed (scanned pages need it, or a model)"
        lacks = [x.name for x in lang.ALL.values() if not pdf_text.ocr_engine(x)]
        if own and lacks:                                        # an app that carries the program carries every language
            raise RuntimeError(f"the OCR program in the app has no language data for {', '.join(lacks)}")
        picture = out / "selfcheck_page.png"                     # the page written above, as a scan of it would be
        with pymupdf.open(out / "selfcheck.pdf") as doc:
            doc[0].get_pixmap(dpi=pdf_text.OCR_DPI).save(picture)
        read = pdf_text._tesseract(pdf_text.find_tesseract(), picture, english.tesseract)
        if not read or "written and read back" not in read["text"]:
            raise ValueError(f"a picture of the page was not read: {read}")
        return (f"{engine}, {'the one in the app' if own else pdf_text.find_tesseract()}, read a picture of the page "
                f"(sure of its words: {read['conf']:.0f} of 100)"
                + (f"; it has no language data for {', '.join(lacks)}" if lacks else "; it reads every language in the library"))

    def licences() -> str:
        import zipfile
        from PySide6.QtWidgets import QPushButton
        from . import gui, wording
        folder = config.LEGAL_DIR
        if folder is None:
            return "started from the code: the licence is the file LICENSE beside it"
        for name in ("NOTICE.txt", "GRETA/LICENSE", "AGPL-3.0.txt", "GPL-3.0.txt", "LGPL-3.0.txt"):
            if not (folder / name).is_file():
                raise FileNotFoundError(f"{name} is not in {folder}")
        archive = next(folder.glob("GRETA-*-source.zip"))        # GRETA's source code, as this app was built from it
        with zipfile.ZipFile(archive) as z:
            inside = {n.split("/", 1)[1] for n in z.namelist()}
            if z.testzip() or not {"app.py", "LICENSE", "greta/gui.py", "tools/build_mac.py"} <= inside:
                raise ValueError(f"{archive.name} is not whole")
        about = gui.AboutDialog()                                # the way to all of it from the window
        if wording.ABOUT_FOLDER not in [b.text() for b in about.findChildren(QPushButton)]:
            raise RuntimeError("the About window does not lead to the licences")
        texts = sum(1 for f in folder.rglob("*") if f.is_file())
        return f"NOTICE.txt, {texts} files of licences, and {archive.name} with {len(inside)} files; About leads there"

    print(f"GRETA {__version__} · {'built app' if config.BUILT else 'started from the code'} · Python {sys.version.split()[0]}", flush=True)
    for name, fn in (("working folder", folders), ("PDF", pdf), ("Word", word), ("https", https), ("stop", stopping), ("guide", guide),
                     ("demonstration documents", demonstration), ("window", window), ("licences", licences),
                     ("report", report_), ("scanned pages", reader)):
        check(name, fn)
    print("All checks passed." if not failed else f"FAILED: {', '.join(failed)}", flush=True)
    return 1 if failed else 0


def main(argv: list[str]) -> None:
    """Leaves by SystemExit on Windows; elsewhere without the normal exit: the window has threads
    at work that a normal exit would destroy while they run."""
    out = Path(argv[0]).expanduser() if argv else Path.cwd() / "greta-selfcheck"
    log = None
    if sys.stdout is None or sys.stderr is None:
        out.mkdir(parents=True, exist_ok=True)
        log = (out / "selfcheck.log").open("w", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = log
        if sys.stderr is None:
            sys.stderr = log
    code = run(out)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.flush()
    if sys.platform == "win32":
        raise SystemExit(code)
    if log is not None:
        log.close()
    os._exit(code)
