"""PySide6 desktop UI: Documents · Analysis · Results · Settings · Help."""
from __future__ import annotations

import html
import json
import re
import sqlite3
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QEvent, QFile, QFileSystemWatcher, QObject, QRect, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QFontDatabase, QIcon, QMovie, QPainter, QPixmap,
                           QTextCursor, QTextDocument)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QProgressBar, QPushButton, QScrollArea, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
    QTextBrowser, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from . import (ABOUT, CONTACT, COPYRIGHT, SOURCE, __version__, config, db as dbm, demo, instructions, lang, llm, pdf_text,
               pipeline, report, search, theme, wording)

STATUS_COLOR = {"missing": "#C0392B", "partial": "#B58900", "covered": "#2E8B57"}
esc = html.escape          # everything that comes from a document is escaped before it meets rich text
TRASH = wording.trash_name(sys.platform == "win32")


def move_to_trash(path: Path) -> bool:
    """To the Trash or the Recycle Bin, from where the user can take the file back."""
    ok = QFile.moveToTrash(str(path))                  # (done, where it went) or just done, by PySide's version
    return bool(ok[0] if isinstance(ok, tuple) else ok)


# ------------------------------------------------------------------ worker
class Worker(QObject):
    progress = Signal(str, int, int, str)
    log = Signal(str)
    done = Signal(str, str)          # error text ("" = none); outcome: "done" | "cancelled" | "error"

    def __init__(self, reg_ids, eia_ids, force, make_reports, laws_only=False, reread_laws=False):
        super().__init__()
        self.reg_ids, self.eia_ids, self.force, self.make_reports = reg_ids, eia_ids, force, make_reports
        self.laws_only, self.reread_laws = laws_only, reread_laws
        self.cancel = threading.Event()
        self.reports = 0                 # PDF reports written at the end of this run

    def run(self):
        err, outcome = "", "error"
        con = dbm.connect()
        try:
            p = pipeline.Pipeline(con, config.load_settings(),
                                  on_progress=self.progress.emit,
                                  on_log=self.log.emit, cancel=self.cancel)
            ok = p.run(self.reg_ids, self.eia_ids, self.force, laws_only=self.laws_only, reread_laws=self.reread_laws)
            outcome = "done" if ok else "cancelled"
            if ok and self.make_reports and not self.laws_only:
                for eid in self.eia_ids:
                    if not con.execute("SELECT 1 FROM gaps WHERE eia_id=? LIMIT 1", (eid,)).fetchone():
                        continue
                    try:                      # one report failing must not hide the others
                        self.log.emit(f"Report written: {report.build_pdf(con, eid).name}")
                        self.reports += 1
                    except Exception as e:
                        title = con.execute("SELECT title FROM documents WHERE id=?", (eid,)).fetchone()[0]
                        self.log.emit(f"The report for “{title}” could not be written ({type(e).__name__}: {e}). "
                                      "The analysis itself is complete — use Export PDF on the Results tab.")
        except pipeline.Busy as e:
            err = str(e)
        except llm.LLMError as e:
            err = f"Model error: {e}"
        except Exception as e:  # surface, never crash the UI thread
            err = f"{type(e).__name__}: {e}"
        finally:
            con.close()
        self.done.emit(err, "error" if err else outcome)


class EstimateWorker(QObject):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, reg_ids, eia_ids, again=(), running=False):
        super().__init__()
        self.reg_ids, self.eia_ids, self.again, self.running = reg_ids, eia_ids, set(again), running

    def run(self):
        con = dbm.connect()
        try:
            self.ready.emit(pipeline.estimate(con, self.reg_ids, self.eia_ids, again=self.again, running=self.running))
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            con.close()


# --------------------------------------------------------------- documents
class DropTree(QTreeWidget):
    files_dropped = Signal(list)
    remove_wanted = Signal()                     # the Delete key (Backspace on a Mac) on the list

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.currentItem() is not None:
            self.remove_wanted.emit()
        else:
            super().keyPressEvent(e)

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile().lower().endswith(".pdf")]
        if paths:
            self.files_dropped.emit(paths)


USE_LABELS = {"esia": "Compared with the ESIA", "general": "General or conditional duty (listed, not compared)",
              "outside": "Administrative (not compared)", "authority": "Binds only the authorities (not compared)",
              None: "Not classified yet"}


class ItemsDialog(QDialog):
    """Browse what was extracted from one document: the requirements of a law,
    or the commitments of an ESIA. The one thing that can be changed: how a requirement
    is compared with a report."""

    def __init__(self, con, doc, parent=None):
        super().__init__(parent)
        self.con, self.doc_id = con, doc["id"]
        self.is_law = doc["kind"] == "regulation"
        what = "Requirements" if self.is_law else "Commitments"
        self.setWindowTitle(f"{what} extracted from {doc['title']}")
        self.resize(1280 if self.is_law else 1150, 720)
        if self.is_law:
            self.rows = self._law_rows()
            cols = ["Page", "Section", "Requirement", "Topic", "How it is used", wording.METHOD_COLUMN]
        else:
            self.rows = [dict(r) for r in con.execute("SELECT * FROM commitments WHERE doc_id=? ORDER BY page, id", (doc["id"],))]
            cols = ["Page", "Commitment", "Topic", "Kind"]
        lay = QVBoxLayout(self)
        intro = QLabel(
            f"<b>{esc(doc['title'])}</b> — {len(self.rows)} {what.lower()} extracted. "
            + ("Each row is one duty found in the law. “How it is used” shows whether it takes part in the comparison. "
               if self.is_law else "Each row is one promise found in the report. ")
            + "Click a row to see the exact wording in the document.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        if self.is_law:
            about = QLabel(wording.METHOD_ABOUT, objectName="caption")
            about.setWordWrap(True)
            lay.addWidget(about)
        top = QHBoxLayout()
        self.search = QLineEdit(placeholderText="Search the text…", clearButtonEnabled=True)
        self.search.textChanged.connect(self.fill)
        top.addWidget(self.search, 1)
        self.use = QComboBox()
        self.topic = QComboBox()
        if self.is_law:
            self.use.addItem("All uses", "*")
            for k in ("esia", "general", "outside", "authority", None):
                n = sum(1 for r in self.rows if r["use"] == k)
                if n:
                    self.use.addItem(f"{USE_LABELS[k]} ({n})", k)
            self.use.currentIndexChanged.connect(self.fill)
            top.addWidget(self.use)
        self.topic.addItem("All topics", "*")
        for t in sorted({r["topic"] or "other" for r in self.rows}):
            self.topic.addItem(t.replace("_", " "), t)
        self.topic.currentIndexChanged.connect(self.fill)
        top.addWidget(self.topic)
        lay.addLayout(top)
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels(cols)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setWordWrap(True)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        h = self.table.horizontalHeader()
        text_col = 2 if self.is_law else 1
        for i in range(len(cols)):
            h.setSectionResizeMode(i, QHeaderView.Stretch if i == text_col else QHeaderView.Interactive)
        for i, w in ((0, 55), (1, 110), (3, 140), (4, 230), (5, 150)) if self.is_law else ((0, 55), (2, 170), (3, 150)):
            self.table.setColumnWidth(i, w)
        h.sectionResized.connect(lambda *_: self.table.resizeRowsToContents())
        self.table.itemSelectionChanged.connect(self._show_quote)
        lay.addWidget(self.table, 1)
        self.count = QLabel()
        lay.addWidget(self.count)
        self.quote = QTextEdit(readOnly=True)
        self.quote.setFixedHeight(130)
        self.quote.setPlaceholderText("Exact wording in the document (select a row)")
        lay.addWidget(self.quote)
        self.words_box = QWidget()                      # the search words of a requirement looked up in a report's text
        box = QVBoxLayout(self.words_box)
        box.setContentsMargins(0, 0, 0, 0)
        line = QHBoxLayout()
        line.addWidget(QLabel(wording.WORDS_LABEL))
        self.words = QLineEdit()
        self.words.setPlaceholderText(wording.WORDS_NOT_YET)
        self.words.returnPressed.connect(self.save_words)
        line.addWidget(self.words, 1)
        self.b_words = QPushButton(wording.WORDS_SAVE)
        self.b_words.clicked.connect(lambda _=False: self.save_words())
        self.b_words_back = QPushButton(wording.WORDS_RESET)
        self.b_words_back.clicked.connect(lambda _=False: self.reset_words())
        for b in (self.b_words, self.b_words_back):
            b.setAutoDefault(False)                    # Enter in the field saves; it presses no other button
            line.addWidget(b)
        box.addLayout(line)
        self.words_about = QLabel("", objectName="caption")
        self.words_about.setWordWrap(True)
        box.addWidget(self.words_about)
        self.words_box.hide()
        lay.addWidget(self.words_box)
        foot = QHBoxLayout()
        self.change = QPushButton(wording.METHOD_CHANGE["promise"])
        self.change.clicked.connect(self.change_method)
        self.change.setVisible(self.is_law)
        foot.addWidget(self.change)
        self.note = QLabel("", objectName="caption")
        self.note.setWordWrap(True)
        foot.addWidget(self.note, 1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        lay.addLayout(foot)
        self.fill()

    def _law_rows(self) -> list[dict]:
        return [dict(r, use="authority" if r["addressee"] == "authority" else r["scope"]) for r in self.con.execute(
            "SELECT * FROM requirements WHERE doc_id=? ORDER BY page, id", (self.doc_id,))]

    def _selected_row(self) -> dict | None:
        i = self.table.currentRow()
        return self.shown[i] if 0 <= i < len(self.shown) and self.table.selectedItems() else None

    def _show_change(self):
        """The button says what it would do, and can be pressed for a requirement that is compared."""
        if not self.is_law:
            return
        r = self._selected_row()
        can = bool(r and r["use"] == "esia" and r["method"])
        self.change.setText(wording.METHOD_CHANGE[r["method"] if can else "promise"])
        self.change.setEnabled(can)
        looked = can and r["method"] == "report"
        self.words_box.setVisible(looked)
        if looked:
            self.words.setText(", ".join(json.loads(r["terms"] or "[]")))
            self.words_about.setText(f"{wording.words_state(bool(r['terms_own']))} {wording.WORDS_ABOUT}")
            self.b_words_back.setEnabled(bool(r["terms_own"]))

    def change_method(self):
        r = self._selected_row()
        if not r or r["use"] != "esia" or not r["method"]:
            return
        method = "promise" if r["method"] == "report" else "report"
        self._store(r["id"], lambda: dbm.set_method(self.con, r["id"], method), wording.method_changed(method))

    def save_words(self):
        r = self._selected_row()
        if not r or r["use"] != "esia" or r["method"] != "report":
            return
        used, left = search.own_words(self.words.text())
        self._store(r["id"], lambda: dbm.set_terms(self.con, r["id"], used), wording.words_saved(len(used), left))

    def reset_words(self):
        r = self._selected_row()
        if r and r["terms_own"]:
            self._store(r["id"], lambda: dbm.set_terms(self.con, r["id"], None), wording.WORDS_BACK)

    def _store(self, req_id: int, change, said: str):
        """One change of the user's to a requirement: not while an analysis runs; the row stays chosen."""
        if pipeline.RunLock().in_use():
            self.note.setText(wording.METHOD_BUSY)
            return
        try:
            change()
        except sqlite3.OperationalError:
            self.con.rollback()
            self.note.setText(wording.METHOD_BUSY)
            return
        self.note.setText(said)
        self.rows = self._law_rows()
        self.fill()
        for i, row in enumerate(self.shown):
            if row["id"] == req_id:
                self.table.selectRow(i)

    def fill(self):
        q = self.search.text().strip().lower()
        use = self.use.currentData() if self.is_law else "*"
        topic = self.topic.currentData()
        self.shown = [r for r in self.rows
                      if (use == "*" or r["use"] == use) and (topic == "*" or (r["topic"] or "other") == topic)
                      and (not q or q in (r["text"] or "").lower() or q in (r["quote"] or "").lower())]
        self.table.setRowCount(len(self.shown))
        for i, r in enumerate(self.shown):
            topic_txt = (r["topic"] or "other").replace("_", " ")
            vals = ([str(r["page"] or ""), r["section"] or "", r["text"] or "", topic_txt, USE_LABELS.get(r["use"], ""),
                     wording.METHOD_LABELS.get(r["method"], "—") if r["use"] == "esia" else "—"]
                    if self.is_law else [str(r["page"] or ""), r["text"] or "", topic_txt, (r["ctype"] or "").replace("_", " ")])
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if self.is_law and r["use"] != "esia":
                    it.setForeground(QColor(theme.MUTED))
                self.table.setItem(i, j, it)
        self.table.resizeRowsToContents()
        self.count.setText(f"Showing {len(self.shown)} of {len(self.rows)}")
        self.quote.clear()
        self._show_change()

    def showEvent(self, e):                 # row heights depend on the final column widths
        super().showEvent(e)
        QTimer.singleShot(0, self.table.resizeRowsToContents)

    def _show_quote(self):
        self._show_change()
        i = self.table.currentRow()
        if 0 <= i < len(self.shown):
            r = self.shown[i]
            src = f"p.{r['page']}" + (f", {r['section']}" if self.is_law and r["section"] else "")
            why = (f"<br><span style='color:{theme.MUTED}'>Classification: {esc(r['scope_reason'])}</span>"
                   if self.is_law and r.get("scope_reason") else "")
            self.quote.setHtml(f"<b>Exact wording ({esc(src)}):</b><br>“{esc(r['quote'] or '')}”{why}")


TWO_PARTS = ("<b>Two parts.</b> The laws are read once and kept: this is general preparation, not tied to any "
             "project, and it is the slow part. Each ESIA is then analysed against the prepared laws; only that "
             "part is repeated for a new ESIA.")


class Wrapped(QLabel):
    """A label of several lines that is never given less height than its text needs at the
    width it has. A plain word-wrapped label says it can do with far less; when the window
    is short it is squeezed, and its text is drawn over what stands above it (the warnings
    under the table on the Analysis tab were). Not done with `setMinimumHeight`: a label
    never reports a height below its own minimum again, so the height could only grow."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.setWordWrap(True)

    def minimumSizeHint(self):
        m = super().minimumSizeHint()
        h = self.heightForWidth(self.width()) if self.width() > 0 else -1
        return QSize(m.width(), h) if h > 0 else m

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.size().width() != e.oldSize().width():
            self.updateGeometry()             # another width, another number of lines


_MARKS: dict[str, QIcon] = {}


def mark(kind: str) -> QIcon:
    """The sign before a step in the table on the Analysis tab: "done" ✓, "run" ▶, or ""
    (an empty picture of the same size, so that the names of the steps stay in line)."""
    if kind not in _MARKS:
        pm = QPixmap(28, 28)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        if kind:
            p = QPainter(pm)
            f = QFont(p.font())
            f.setPixelSize(13)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(STATUS_COLOR["covered"] if kind == "done" else theme.PRIMARY))
            p.drawText(0, 0, 14, 14, Qt.AlignCenter, "✓" if kind == "done" else "▶")
            p.end()
        _MARKS[kind] = QIcon(pm)
    return _MARKS[kind]


class Outcome(QFrame):
    """What is said when a run has ended: a coloured strip with a headline (finished,
    cancelled, stopped: when) and a sentence on what was done. The lines of the log are
    for looking things up; this is for seeing at a glance that it is over."""
    SIGN = {"done": "✓", "cancelled": "■", "error": "⚠"}

    def __init__(self):
        super().__init__(objectName="outcome")
        col = QVBoxLayout(self)
        col.setContentsMargins(16, 10, 16, 10)
        col.setSpacing(2)
        self.head = QLabel(objectName="outcomeHead")
        self.rest = Wrapped()
        col.addWidget(self.head)
        col.addWidget(self.rest)
        self.hide()

    def show_outcome(self, kind: str, head: str, rest: str):
        self.setProperty("kind", kind)
        self.style().unpolish(self)          # the colour follows the property
        self.style().polish(self)
        self.head.setText(f"{self.SIGN.get(kind, '')}  {head}")
        self.rest.setText(rest)
        self.show()


class NextStep(QFrame):
    """The foot of a tab: what to do next, and a button that leads there. The tabs follow
    the work from left to right without numbers; this says where the user stands."""
    go = Signal(str)                 # "documents" | "analysis" | "results"

    def __init__(self):
        super().__init__(objectName="next")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 8, 10, 8)
        self.text = QLabel()
        self.text.setTextFormat(Qt.RichText)
        self.text.setWordWrap(True)
        self.btn = QPushButton()
        self.btn.setProperty("primary", True)
        self.btn.clicked.connect(lambda _=False: self.go.emit(self._target))
        self._target = ""
        row.addWidget(self.text, 1)
        row.addWidget(self.btn)

    def show_step(self, step: tuple[str, str]):
        text, self._target = step
        self.text.setText(f"<b>Next step</b> &nbsp; {esc(text)}")
        self.btn.setVisible(bool(self._target))
        self.btn.setText(wording.GO.get(self._target, ""))


class DocumentsTab(QWidget):
    changed = Signal()
    reread = Signal(int)             # the user confirmed "read this law again"
    reanalyse = Signal(int)          # the user confirmed "analyse this ESIA again"

    def __init__(self, con):
        super().__init__()
        self.con = con
        self._busy = self._loading = False
        self._tips: dict[tuple, str] = {}             # how each file's pages were read (see _reading_tip)
        lay = QVBoxLayout(self)
        about = QLabel(f"<b>What GRETA does</b><br>{ABOUT}<br>{TWO_PARTS}", objectName="about")
        about.setWordWrap(True)
        lay.addWidget(about)
        how = QLabel("Tick the documents to include. Add PDFs with the buttons, by drag-and-drop, "
                     "or by placing them in the <b>regulations</b> / <b>eia</b> folders and pressing Rescan. "
                     "Double-click a document to browse what was extracted from it.")
        how.setWordWrap(True)              # a label that cannot wrap sets the smallest width of the window
        lay.addWidget(how)
        split = QSplitter()
        self.trees, self.captions, self._locked = {}, {}, []
        # A group-box title cannot wrap and would set the smallest width of the whole window,
        # so the title stays short and the message goes in a line that wraps.
        for kind, title, sub, folder in (
                ("regulation", "Regulations (laws, rules, guidelines)",
                 "Read once and kept — reused for every ESIA.", config.REGS_DIR),
                ("eia", "Impact assessments (ESIA / EIA)",
                 "Each ticked ESIA is analysed against all ticked laws and gets its own report.", config.EIA_DIR)):
            box = QGroupBox(title)
            v = QVBoxLayout(box)
            head = QLabel(sub, objectName="boxSub")
            head.setWordWrap(True)
            v.addWidget(head)
            tree = DropTree()
            law_list = kind == "regulation"                # a law or a guideline: the list says which
            tree.setHeaderLabels(["Document", "Pages", "Status"] + ([wording.STANDING_COLUMN] if law_list else []))
            tree.setRootIsDecorated(False)
            tree.header().setStretchLastSection(False)
            tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
            for col in (1, 2, 3)[:3 if law_list else 2]:
                tree.header().setSectionResizeMode(col, QHeaderView.ResizeToContents)
            tree.itemChanged.connect(self._item_changed)
            tree.files_dropped.connect(lambda paths, k=kind: self.add_files(paths, k))
            tree.itemDoubleClicked.connect(lambda _it, _col, k=kind: self.view_items(k))
            self.trees[kind] = tree
            v.addWidget(tree)
            cap = QLabel("", objectName="caption")
            cap.setWordWrap(True)
            self.captions[kind] = cap
            v.addWidget(cap)               # a line of its own (empty for the ESIAs, so the lists stay level)
            act = QHBoxLayout()            # what can be done with the highlighted document
            act.addStretch()
            v.addLayout(act)
            row = QHBoxLayout()            # adding documents and ticking them
            b_up = QPushButton("Upload PDFs…")
            b_up.clicked.connect(lambda _=False, k=kind: self.upload(k))
            b_open = QPushButton("Open folder")
            b_open.clicked.connect(lambda _=False, f=folder: QDesktopServices.openUrl(QUrl.fromLocalFile(str(f))))
            b_all = QPushButton("Select all")
            b_all.clicked.connect(lambda _=False, k=kind: self.set_all(k, True))
            b_none = QPushButton("None")
            b_none.clicked.connect(lambda _=False, k=kind: self.set_all(k, False))
            for b in (b_up, b_open, b_all, b_none):
                row.addWidget(b)
            row.addStretch()
            self._locked.append(b_up)
            if kind == "regulation":
                b_again = QPushButton("Read again…")
                b_again.setToolTip("Read the highlighted law again from the start. Rarely needed: a law is read "
                                   "again by itself when its file changes.")
                b_again.clicked.connect(lambda _=False: self.read_again())
            else:
                b_again = QPushButton(wording.ANALYSE_AGAIN)
                b_again.setToolTip("Analyse the highlighted ESIA report again from the start, against the ticked laws. "
                                   "Rarely needed: an ESIA is analysed again by itself when its file changes.")
                b_again.clicked.connect(lambda _=False: self.analyse_again())
            if kind == "regulation":
                b_as = QPushButton(wording.STANDING_BUTTON)
                b_as.setToolTip(wording.STANDING_TIP)
                b_as.clicked.connect(lambda _=False: self.set_standing())
                act.addWidget(b_as)
                self._locked.append(b_as)
            act.addWidget(b_again)
            self._locked.append(b_again)
            b_view = QPushButton("View requirements…" if kind == "regulation" else "View commitments…")
            b_view.setToolTip("Browse what was extracted from the highlighted document (or double-click it).")
            b_view.clicked.connect(lambda _=False, k=kind: self.view_items(k))
            act.addWidget(b_view)
            b_remove = QPushButton(wording.REMOVE)
            b_remove.setToolTip(f"Remove the highlighted document: its file is moved to the {TRASH} and it is taken "
                                "off the list. You are asked to confirm first.")
            b_remove.clicked.connect(lambda _=False, k=kind: self.remove(k))
            act.addWidget(b_remove)
            self._locked.append(b_remove)
            tree.remove_wanted.connect(lambda k=kind: self.remove(k))
            v.addLayout(row)
            split.addWidget(box)
        lay.addWidget(split, 1)
        foot = QHBoxLayout()
        b = QPushButton("Rescan folders")
        b.clicked.connect(lambda _=False: self.rescan())
        foot.addWidget(b)
        self.b_demo = QPushButton(wording.DEMO_ADD)             # in sight only while there is no document (see refresh)
        self.b_demo.setToolTip(wording.DEMO_TIP)
        self.b_demo.clicked.connect(lambda _=False: self.add_demo())
        foot.addWidget(self.b_demo)
        self.folder_note = QLabel("", objectName="caption")     # what happened when files changed outside GRETA
        self.folder_note.setWordWrap(True)
        foot.addWidget(self.folder_note, 1)
        lay.addLayout(foot)
        self._locked += [b, self.b_demo]
        where = QHBoxLayout()              # where the user's work is: in sight on the tab GRETA opens on
        kept = self.kept = QLabel(wording.working_folder_line(str(config.ROOT)), objectName="caption",
                                  textFormat=Qt.PlainText)
        kept.setWordWrap(True)
        kept.setTextInteractionFlags(Qt.TextSelectableByMouse)
        where.addWidget(kept, 1)
        b_work = QPushButton(wording.OPEN_WORKING_FOLDER)
        b_work.clicked.connect(lambda _=False: QDesktopServices.openUrl(QUrl.fromLocalFile(str(config.ROOT))))
        where.addWidget(b_work)
        lay.addLayout(where)
        self.next = NextStep()
        lay.addWidget(self.next)
        # Files put into (or taken out of) the two folders by hand are noticed without Rescan:
        # the folders are watched, and checked again whenever the window comes to the front.
        self._fingerprint, self._rescan_pending = None, False
        self._settle = QTimer(self, singleShot=True, interval=1500)      # let a copy finish first
        self._settle.timeout.connect(self._folders_settled)
        self._watcher = QFileSystemWatcher([str(config.REGS_DIR), str(config.EIA_DIR)], self)
        self._watcher.directoryChanged.connect(lambda _path: self._settle.start())
        self.rescan()

    # ---- what the worker must not be surprised by: no folder changes while it runs
    def set_busy(self, busy: bool):
        self._busy = busy
        if not busy and self._rescan_pending:
            self._rescan_pending = False
            self._settle.start()
        for b in self._locked:
            if b.property("tip") is None:
                b.setProperty("tip", b.toolTip())
            b.setEnabled(not busy)
            b.setToolTip("Not available while an analysis is running." if busy else b.property("tip"))

    def _current(self, kind):
        it = self.trees[kind].currentItem()
        if it is None:
            QMessageBox.information(self, "No document highlighted", "Click a document in the list first.")
            return None
        return self.con.execute("SELECT * FROM documents WHERE id=?", (it.data(0, Qt.UserRole),)).fetchone()

    def view_items(self, kind):
        doc = self._current(kind)
        if doc is None:
            return
        table = "requirements" if kind == "regulation" else "commitments"
        if not self.con.execute(f"SELECT 1 FROM {table} WHERE doc_id=? LIMIT 1", (doc["id"],)).fetchone():
            if kind == "regulation":
                QMessageBox.information(self, "Not read yet", "This law has not been read yet. Tick it and press "
                                        "“Prepare laws only” on the Analysis tab.")
            else:
                QMessageBox.information(self, "Not analysed yet", "Nothing has been extracted from this report yet. "
                                        "Tick it and press “Run analysis” on the Analysis tab.")
            return
        ItemsDialog(self.con, doc, self).exec()
        self.refresh_status()
        self.changed.emit()

    def read_again(self):
        doc = self._current("regulation")
        if doc is None or self._busy:
            return
        used = self.con.execute("SELECT COUNT(DISTINCT a.eia_id) FROM applicability a JOIN requirements r "
                                "ON r.id=a.req_id WHERE r.doc_id=?", (doc["id"],)).fetchone()[0]
        text = f"“{doc['title']}”\n\n" + wording.reread_question(1, used)
        if QMessageBox.question(self, "Read the law again", text, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) == QMessageBox.Yes:
            self.reread.emit(doc["id"])

    def set_standing(self):
        """Say what the highlighted document is: a law or regulation, or a guideline or standard.
        The two are read in different ways, so the document is due to be read again."""
        if self._busy or pipeline.RunLock().in_use():     # this window's run, or one started from the command line
            QMessageBox.information(self, wording.STANDING_TITLE, wording.STANDING_BUSY)
            return
        doc = self._current("regulation")
        if doc is None:
            return
        now = doc["standing"] or config.LAW
        other = config.GUIDANCE if now == config.LAW else config.LAW
        read, used = dbm.removal_effects(self.con, doc["id"])
        box = QMessageBox(QMessageBox.Question, wording.STANDING_TITLE,
                          wording.standing_question(doc["title"], now, read, used), parent=self)
        yes = box.addButton(wording.STANDING_TO[other], QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton(QMessageBox.Cancel))
        box.exec()
        if box.clickedButton() is not yes:
            return
        try:
            dbm.set_standing(self.con, doc["id"], other)
        except sqlite3.OperationalError:
            self.con.rollback()
            QMessageBox.information(self, "Busy", "GRETA is writing results right now. Try again in a moment.")
            return
        self.refresh_status()
        self.changed.emit()

    def analyse_again(self):
        """One ESIA report from the start, against the ticked laws: for the highlighted report what
        “Analyse the ticked ESIAs again” on the Analysis tab is for all the ticked ones."""
        doc = self._current("eia")
        if doc is None or self._busy:
            return
        laws = self.selected("regulation")
        if not laws:
            QMessageBox.information(self, "No law ticked", "Tick at least one law in the list on the left. "
                                    "An ESIA is always analysed against the ticked laws.")
            return
        if not self.con.execute("SELECT 1 FROM step_state WHERE doc_id=? LIMIT 1", (doc["id"],)).fetchone():
            QMessageBox.information(self, "Not analysed yet", "This report has not been analysed yet. "
                                    "Tick it and press “Run analysis” on the Analysis tab.")
            return
        text = f"“{doc['title']}”\n\n" + wording.reanalyse_question(len(laws))
        if QMessageBox.question(self, "Analyse the ESIA again", text, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) == QMessageBox.Yes:
            self.reanalyse.emit(doc["id"])

    def remove(self, kind):
        """A document that should not be here: its file goes to the Trash, its row and everything
        read from it go from the database."""
        if self._busy or pipeline.RunLock().in_use():     # this window's run, or one started from the command line
            QMessageBox.information(self, wording.REMOVE_TITLE, wording.REMOVE_RUNNING)
            return
        doc = self._current(kind)
        if doc is None:
            return
        path = dbm.doc_abspath(doc["relpath"])
        there = path.is_file()
        read, used = dbm.removal_effects(self.con, doc["id"])
        question = wording.remove_question(doc["title"], kind, there, read, used, TRASH)
        if QMessageBox.question(self, wording.REMOVE_TITLE, question, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        trashed = there and move_to_trash(path)
        if there and not trashed:
            if QMessageBox.question(self, wording.REMOVE_TITLE, wording.trash_failed(TRASH),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                path.unlink(missing_ok=True)
            except OSError as e:
                QMessageBox.warning(self, wording.REMOVE_TITLE, wording.delete_failed(str(e)))
                return
        try:
            dbm.remove_document(self.con, doc["id"])
        except sqlite3.OperationalError:         # the file is gone: Rescan takes the row, and asks first
            self.con.rollback()
            QMessageBox.information(self, "Busy", "GRETA is writing results right now. Press Rescan folders in a "
                                    "moment to take the document off the list.")
            return
        # Only this file is no news to the folder watch; other changes in the folders still are.
        if self._fingerprint is not None:
            self._fingerprint = tuple(f for f in self._fingerprint if f[0] != doc["relpath"])
        self.folder_note.setText(wording.removed_note(doc["title"], there, trashed, TRASH))
        self.refresh()

    def add_demo(self):
        """The documents about Atlantia (greta/demo), into a working folder that holds none."""
        if self._busy:
            return
        language = lang.current()
        question = wording.demo_question(None if language.code == "en" else language.name)
        if QMessageBox.question(self, wording.DEMO_TITLE, question, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.Yes) != QMessageBox.Yes:
            return
        try:
            demo.add()
        except demo.NotEmpty:
            QMessageBox.information(self, wording.DEMO_TITLE, wording.DEMO_NOT_EMPTY)
        except OSError as e:
            QMessageBox.warning(self, "Could not add the file", str(e))
        self.rescan()

    def upload(self, kind):
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose PDF files", "", "PDF (*.pdf)")
        if paths:
            self.add_files(paths, kind)

    def add_files(self, paths, kind):
        if self._busy:
            QMessageBox.information(self, "Analysis running", "Add documents when the analysis has finished.")
            return
        try:
            dbm.import_files(paths, kind)
        except OSError as e:
            QMessageBox.warning(self, "Could not add the file", str(e))
        self.rescan()

    def rescan(self):
        if self._busy:
            return
        loss = dbm.pending_losses(self.con)
        if loss["gone"] or loss["replaced"]:
            if QMessageBox.question(self, "Files have changed", wording.losses_question(loss["gone"], loss["replaced"]),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                self._fingerprint = dbm.folder_fingerprint()
                self.refresh()
                return
        self._fingerprint = dbm.folder_fingerprint()
        self.folder_note.setText(wording.folders_note(*self._counts(dbm.scan_folders(self.con))))
        self.refresh()

    @staticmethod
    def _counts(r: dict) -> tuple[int, int, int, int]:
        return r["added"], r["changed"], r["renamed"], r["removed"]

    def check_folders(self):
        """Called when the window comes to the front: has anything changed in the folders?"""
        if self._fingerprint is not None and dbm.folder_fingerprint() != self._fingerprint:
            self._settle.start()

    def _folders_settled(self):
        """Files changed outside GRETA. New and renamed files are taken in at once. A file with
        results that was removed or replaced is never dropped here: the user presses Rescan
        and says yes."""
        now = dbm.folder_fingerprint()
        if getattr(self, "_seen", None) != now:        # still being copied: wait until two looks agree
            self._seen = now
            self._settle.start()
            return
        if now == self._fingerprint:
            return
        if self._busy:
            self._rescan_pending = True
            self.folder_note.setText(wording.FOLDERS_BUSY)
            return
        loss = dbm.pending_losses(self.con)
        if loss["gone"] or loss["replaced"]:
            self.folder_note.setText(wording.FOLDERS_GONE)
            return
        self._fingerprint = now
        self.folder_note.setText(wording.folders_note(*self._counts(dbm.scan_folders(self.con))))
        self.refresh()

    def refresh(self):
        """Rebuild both lists from the database."""
        self._loading = True
        for kind, tree in self.trees.items():
            cur = tree.currentItem().data(0, Qt.UserRole) if tree.currentItem() else None
            tree.clear()
            for d in dbm.documents(self.con, kind):
                it = QTreeWidgetItem([d["title"], "", ""])
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked if d["selected"] else Qt.Unchecked)
                it.setData(0, Qt.UserRole, d["id"])
                it.setToolTip(0, d["relpath"])
                tree.addTopLevelItem(it)
                if d["id"] == cur:
                    tree.setCurrentItem(it)
        self._loading = False
        self.b_demo.setVisible(not dbm.documents(self.con))     # never beside documents of the user's own
        self.refresh_status()
        self.changed.emit()

    def refresh_status(self):
        """Rewrite only the Pages and Status columns and the caption. Safe to call while
        an analysis runs: the lists are not rebuilt and nothing is re-estimated."""
        was, self._loading = self._loading, True          # setText fires itemChanged
        seen = {}                                         # kind → (listed, ticked, ticked but not ready)
        for kind, tree in self.trees.items():
            docs = {d["id"]: d for d in dbm.documents(self.con, kind)}
            table = "requirements" if kind == "regulation" else "commitments"
            ticked = not_ready = 0
            for i in range(tree.topLevelItemCount()):
                it = tree.topLevelItem(i)
                d = docs.get(it.data(0, Qt.UserRole))
                if d is None:
                    continue
                n = self.con.execute(f"SELECT COUNT(*) FROM {table} WHERE doc_id=?", (d["id"],)).fetchone()[0]
                bad = bool(d["scanned"])
                if kind == "regulation":
                    st = pipeline.law_status(self.con, d)
                    text, done = wording.law_status_text(st, n, bad), st == "ready"
                    it.setText(3, wording.STANDING_SHORT[d["standing"] or config.LAW])
                    it.setToolTip(3, wording.STANDING_TIP)
                    it.setToolTip(2, "" if bad else " ".join(x for x in (
                        wording.LAW_TIP["ready" if done else "other"], self._reading_tip(d)) if x))
                    if d["selected"] and not bad:
                        ticked += 1
                        not_ready += not done
                else:
                    st = pipeline.esia_status(self.con, d)
                    text, done = wording.esia_status_text(st, n, bad), st == "analysed"
                    it.setToolTip(2, "" if bad else self._reading_tip(d))
                    ticked += bool(d["selected"] and not bad)
                it.setText(1, str(d["pages"] or ""))
                it.setText(2, text)
                it.setForeground(2, QColor(theme.TEXT if done and not bad else theme.MUTED))
            if kind == "regulation":
                self.captions[kind].setText(wording.laws_caption(tree.topLevelItemCount(), ticked, not_ready))
            seen[kind] = (tree.topLevelItemCount(), ticked, not_ready)
        self.next.show_step(wording.next_documents(*seen["regulation"], *seen["eia"][:2]))
        self._loading = was

    def _reading_tip(self, d) -> str:
        """How the pages of a document were read: scanned pages, pages left out, a law that
        is a scan. Kept per file, because working it out means opening the stored text."""
        who = pdf_text.scan_reader()
        key = (d["sha"], who["tag"], pdf_text.ocr_mark(d["sha"] or ""))
        if key not in self._tips:
            r = pdf_text.reading(pdf_text.page_states(d["relpath"], d["sha"]), who["name"])
            scan = wording.SCAN_TIP if r["pages"] and r["scan"] >= 0.5 * r["pages"] else ""
            self._tips[key] = " ".join(x for x in (scan, wording.reading_tip(r)) if x)
        return self._tips[key]

    def _select(self, doc_id, on) -> bool:
        try:
            dbm.set_selected(self.con, doc_id, on)
            return True
        except sqlite3.OperationalError:       # the database is busy for longer than it should ever be
            QMessageBox.information(self, "Busy", "GRETA is writing results right now. Try again in a moment.")
            return False

    def _item_changed(self, item, _col):
        if self._loading:
            return
        on = item.checkState(0) == Qt.Checked
        if not self._select(item.data(0, Qt.UserRole), on):
            self._loading = True
            item.setCheckState(0, Qt.Unchecked if on else Qt.Checked)
            self._loading = False
            return
        self.refresh_status()
        self.changed.emit()

    def set_all(self, kind, on):
        tree = self.trees[kind]
        self._loading = True                   # one refresh and one estimate for the lot, not one per row
        for i in range(tree.topLevelItemCount()):
            it = tree.topLevelItem(i)
            if self._select(it.data(0, Qt.UserRole), on):
                it.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
            else:
                break
        self._loading = False
        self.refresh_status()
        self.changed.emit()

    def selected(self, kind) -> list[int]:
        return [d["id"] for d in dbm.documents(self.con, kind) if d["selected"]]


# ---------------------------------------------------------------- analysis
class AnalysisTab(QWidget):
    """Two parts, shown as two bands in one table: preparing the laws (once per law,
    reused) and analysing the ESIAs (once per report). Each step's line says what is done
    and found, what is left and how long that takes; the table is looked at afresh for
    every document of a run, so after a run it is the overview of what was done.
    "Run analysis" does both parts; "Prepare laws only" does the first alone and needs no ESIA."""
    finished = Signal()
    running = Signal(bool)
    state = Signal(str)                  # for the window's header, seen from every tab: running, finished… ("" = neither)

    def __init__(self, con, docs: DocumentsTab):
        super().__init__()
        self.con, self.docs = con, docs
        self._thread = self.worker = None
        self._run: dict | None = None        # the document in progress: step, done, total, at (see `_left`)
        self._again: set[str] = set()        # steps the table was last worked out as "done from the start" for
        self._run_t0 = self._drawn = 0.0     # when the run started; when the table was last drawn
        self._ethread = self._eworker = None
        self._est_pending = self._running = self._laws_only = False
        self._est: pipeline.Estimate | None = None
        lay = QVBoxLayout(self)
        self.sel_label = QLabel()
        self.sel_label.setTextFormat(Qt.RichText)        # the line has no tags when nothing is ticked
        lay.addWidget(self.sel_label)
        box = QGroupBox(wording.STATUS_TITLE)
        v = QVBoxLayout(box)
        self.table = QTableWidget(0, 4)                 # step | done so far | still to do | estimated time
        self.table.setHorizontalHeaderLabels(wording.STATUS_COLUMNS)
        for col in (0, 1):                              # the two that carry sentences share what is left
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Stretch)
        for col, width in ((2, 150), (3, 130)):
            self.table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Fixed)
            self.table.setColumnWidth(col, width)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setIconSize(QSize(14, 14))
        self.table.setFixedHeight(342)          # until the first estimate arrives
        v.addWidget(self.table)
        self.total_label = Wrapped()
        v.addWidget(self.total_label)
        v.addWidget(Wrapped(wording.LAWS_HINT, objectName="caption"))
        lay.addWidget(box)
        row = QHBoxLayout()
        self.laws_again = QCheckBox(wording.LAWS_AGAIN)
        self.laws_again.setToolTip("Normally leave this unticked: a law is read once, and again by itself when its file "
                                   "changes. With it, the ticked laws are read from the start the next time you press "
                                   "“Prepare laws only” or “Run analysis”. You are asked to confirm first.")
        self.force = QCheckBox(wording.ESIAS_AGAIN)
        self.force.setToolTip("Normally leave this unticked. With it, every step for the ticked ESIA reports is done "
                              "again and the model is asked anew. The laws are not read again. It applies to the next "
                              "“Run analysis” only.")
        for box_ in (self.laws_again, self.force):      # doing it again is work: the table must count it
            box_.toggled.connect(lambda _on: self._selection_changed())
        self.make_pdf = QCheckBox("Write a PDF report for each ESIA")
        self.make_pdf.setChecked(True)
        row.addWidget(self.laws_again)
        row.addWidget(self.force)
        row.addWidget(self.make_pdf)
        row.addStretch()
        lay.addLayout(row)
        row = QHBoxLayout()                 # a row of its own: the window must also fit a small screen
        row.addStretch()
        self.btn_est = QPushButton("Update estimate")
        self.btn_est.clicked.connect(lambda _=False: self.update_estimate())
        self.btn_prepare = QPushButton("Prepare laws only")
        self.btn_prepare.setToolTip("Reads the ticked laws that are not ready yet. No ESIA is needed. Each law is "
                                    "read once; the result is kept and reused for every ESIA.")
        self.btn_prepare.clicked.connect(lambda _=False: self.start(laws_only=True))
        self.btn_run = QPushButton("▶  Run analysis")
        self.btn_run.setProperty("primary", True)
        self.btn_run.setToolTip("Reads any ticked law that is not ready yet, then analyses each ticked ESIA "
                                "against the ticked laws.")
        self.btn_run.clicked.connect(lambda _=False: self.start())
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(lambda _=False: self.cancel())
        for b in (self.btn_est, self.btn_prepare, self.btn_run, self.btn_cancel):
            row.addWidget(b)
        lay.addLayout(row)
        self.outcome = Outcome()                # shown when a run has ended, in place of the two below
        lay.addWidget(self.outcome)
        self.step_label = QLabel("Idle")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)          # the line above already says 23/46
        lay.addWidget(self.step_label)
        lay.addWidget(self.bar)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(44)           # gives way first when the window is short
        lay.addWidget(self.log, 1)
        self.next = NextStep()
        lay.addWidget(self.next)
        self._est_current = False               # is self._est the estimate for what is ticked now?
        self._step, self._t0 = None, 0.0
        docs.changed.connect(self._selection_changed)
        self._est_timer = QTimer(singleShot=True, interval=600)
        self._est_timer.timeout.connect(self.update_estimate)
        self._selection_changed()

    # ------------------------------------------------------------ what is ticked
    def _counts(self) -> tuple[int, int, int, int]:
        """(readable ticked laws, of which ready, readable ticked ESIAs, unreadable ticked documents)."""
        laws = [d for d in dbm.documents(self.con, "regulation") if d["selected"]]
        esias = [d for d in dbm.documents(self.con, "eia") if d["selected"]]
        bad = sum(1 for d in laws + esias if d["scanned"])
        laws = [d for d in laws if not d["scanned"]]
        ready = sum(1 for d in laws if pipeline.law_status(self.con, d) == "ready")
        return len(laws), ready, sum(1 for d in esias if not d["scanned"]), bad

    def _selection_changed(self):
        laws, ready, esias, bad = self._counts()
        self.sel_label.setText(wording.selection_line(laws, ready, esias, bad))
        self.total_label.setText("Estimate out of date…")
        self._est_current = False
        self._update_buttons(laws > ready)
        self._update_next()
        self._est_timer.start()

    def _update_next(self):
        """The foot of the tab: press Run, wait, or go on to the results."""
        laws, ready, esias, _bad = self._counts()
        todo = self._est.esias_todo if self._est is not None and self._est_current else None
        self.next.show_step(wording.next_analysis(laws, ready, esias, todo, self._running, self._laws_only))

    def _update_buttons(self, laws_to_read: bool | None = None):
        if laws_to_read is None:
            laws, ready, _e, _b = self._counts()
            laws_to_read = laws > ready
        self.btn_prepare.setEnabled(not self._running and (laws_to_read or self.laws_again.isChecked()))
        self.btn_run.setEnabled(not self._running)
        self.btn_cancel.setEnabled(self._running)

    # ------------------------------------------------------------------ estimate
    def update_estimate(self):
        if self._ethread is not None and self._ethread.isRunning():
            self._est_pending = True      # one at a time; re-run when it returns
            return
        r, e = self.docs.selected("regulation"), self.docs.selected("eia")
        # What is done from the start is asked of the model anew: by the run that is going on,
        # or by the next one when an "again" box is ticked. Stored answers are then not "kept".
        on = self._running and self.worker is not None
        again = (pipeline.steps_again(self.worker.force, self.worker.laws_only, self.worker.reread_laws) if on else
                 pipeline.steps_again(self.force.isChecked(), reread_laws=self.laws_again.isChecked()))
        self.total_label.setText("Calculating… (reads every selected PDF the first time)")
        self._ethread = QThread()
        self._eworker = EstimateWorker(r, e, again, on)
        self._asked_again = set(again) if on else set()
        self._eworker.moveToThread(self._ethread)
        self._ethread.started.connect(self._eworker.run)
        self._eworker.ready.connect(self._show_estimate)
        self._eworker.failed.connect(lambda m: self.total_label.setText(f"Estimate failed: {esc(m)}"))
        for sig in (self._eworker.ready, self._eworker.failed):
            sig.connect(self._ethread.quit)
        self._ethread.finished.connect(self._estimate_finished)
        self._ethread.start()

    def _estimate_finished(self):
        if self._est_pending:
            self._est_pending = False
            self.update_estimate()

    def _show_estimate(self, est: pipeline.Estimate):
        self._est, self._est_current = est, not self._est_pending and not self._est_timer.isActive()
        self._again = getattr(self, "_asked_again", set())
        if self._run is not None:            # how far the document in progress had come when the table was worked out
            self._run["at"] = self._run["done"] if self._est_current else None
        self._render_estimate()
        self._update_next()

    def _left(self, s) -> tuple[int, float]:
        """Model calls and seconds left in a step: the table's figures, and for the step
        that is running those figures counted down with every call that comes back."""
        left, r = max(s.calls - s.cached, 0), self._run
        if r is None or r["step"] != s.step:
            return left, s.seconds
        return pipeline.counted_down(left, s.seconds, r["done"], r["total"], r["at"], s.approx or s.step in self._again)

    def _render_estimate(self):
        est = self._est
        if est is None:
            return
        self._drawn = time.time()
        fmt, r = pipeline.fmt_duration, self._run
        steps = {s.step: s for s in est.steps}
        left = {s.step: self._left(s) for s in est.steps}            # step → (model calls, seconds) left
        work = {s.step: s.calls > 0 for s in est.steps}              # something to go through, if only kept answers

        def band(kind, title, state, keys):
            secs = sum(left[k][1] for k in keys if k in left)
            return (kind, title, state, f"≈ {fmt(secs)}" if secs >= 1 else wording.MOMENT if any(work.get(k) for k in keys) else "—")

        calls, secs = sum(n for n, _ in left.values()), sum(t for _, t in left.values())
        gone = time.time() - self._run_t0
        percent = round(100 * gone / (gone + secs)) if self._running and gone + secs > 0 else None
        total = wording.total_state(calls, any(s.approx and left[s.step][0] for s in est.steps),
                                    kept_only=any(work.values()), percent=percent)
        rows = ([band("law", wording.LAW_BAND, wording.law_band_state(est.laws_total, est.laws_ready), pipeline.LAW_STEPS)]
                + [steps[k] for k in pipeline.LAW_STEPS if k in steps]
                + [band("esia", wording.ESIA_BAND, wording.esia_band_state(est.esias_total, est.esias_todo), pipeline.ESIA_STEPS)]
                + [steps[k] for k in pipeline.ESIA_STEPS if k in steps]
                + [band("all", wording.TOTAL_BAND, total, pipeline.STEPS)])
        self.table.clearSpans()
        self.table.clearContents()
        self.table.setRowCount(len(rows))
        self.table.setFixedHeight(self.table.horizontalHeader().height() + self.table.verticalHeader().length()
                                  + 2 * self.table.frameWidth() + 2)          # every row visible, no scrolling
        for i, s in enumerate(rows):
            tips, sign, live = [""] * 4, None, False
            if isinstance(s, tuple):         # a band: title | state (two columns) | subtotal
                _kind, title, state, time_ = s
                vals = [title, state, "", time_]
                self.table.setSpan(i, 1, 1, 2)
            else:                            # a step: what is done and found | what is left | how long that takes
                n, t = left[s.step]
                live = r is not None and r["step"] == s.step
                done, tips[1] = wording.step_done(s.step, s.done, s.of, s.found)
                if live:                     # the step that is running: how far the document in progress has come
                    done = wording.step_running(s.done, s.of, s.step in pipeline.LAW_STEPS, r["done"], r["total"])
                    todo, tips[2] = wording.step_left(n, 0, s.approx)
                else:
                    todo, tips[2] = wording.step_left(s.calls, s.cached, s.approx)
                sign = "run" if live else "done" if s.of and s.done == s.of and not s.calls else ""
                vals = [" " + pipeline.STEP_LABELS[s.step], done, todo,
                        wording.step_time(fmt(t) if t >= 1 else "", n if live else s.calls, s.approx)]
            for j, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setToolTip(tips[j] or (val if j < 2 else ""))      # a narrow window cuts the sentence short
                if j == 0 and sign is not None:
                    it.setIcon(mark(sign))
                if isinstance(s, tuple) or live:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                if isinstance(s, tuple):
                    it.setBackground(QColor(theme.PRIMARY_SOFT))
                    it.setForeground(QColor(theme.PRIMARY_DARK))
                self.table.setItem(i, j, it)
        txt = wording.first_sentence(est.laws_total, est.laws_ready, est.esias_total, est.esias_todo,
                                     fmt(est.law_seconds), fmt(est.esia_seconds), fmt(est.seconds))
        if est.seconds:                      # how the times were arrived at: only when there are times
            txt += " " + wording.rest_of_estimate(est.measured)
        for note in wording.again_notes(self.laws_again.isChecked(), self.force.isChecked(), est.laws_total, est.esias_total):
            txt += "<br>" + esc(note)
        if est.warnings:
            txt += "<br><span style='color:#B58900'>" + "<br>".join("⚠ " + esc(w) for w in est.warnings) + "</span>"
        self.total_label.setText(txt)
        if percent is not None:
            self.state.emit(f"▶  Analysis running · {percent} % done")

    # ----------------------------------------------------------------------- run
    def start(self, laws_only: bool = False, only_law: int | None = None, only_esia: int | None = None):
        """Run analysis (both parts), Prepare laws only, read one law again (`only_law`), or analyse
        one ESIA again against the ticked laws (`only_esia`)."""
        if self._running:
            return
        r, e, force = self.docs.selected("regulation"), self.docs.selected("eia"), self.force.isChecked()
        reread = self.laws_again.isChecked()
        if only_law is not None:               # "Read again…" on the Documents tab: confirmed there
            r, e, laws_only, force, reread = [only_law], [], True, False, True
        elif only_esia is not None:            # "Analyse again…" on the Documents tab: confirmed there
            e, laws_only, force, reread = [only_esia], False, True, False
        elif laws_only:
            e, force = [], False
        if not r:
            QMessageBox.information(self, "No law ticked", "Tick at least one law on the Documents tab. "
                                    "An ESIA is always analysed against the ticked laws.")
            return
        if not laws_only and not e:
            QMessageBox.information(self, "No ESIA report ticked",
                                    "Run analysis needs at least one ticked ESIA report. To read the ticked laws now "
                                    "and add ESIA reports later, press “Prepare laws only”.")
            return
        if not config.model_for(config.load_settings(), "extract"):
            QMessageBox.warning(self, "No model", "Choose a model on the Settings tab first.")
            return
        if reread and only_law is None and not self._confirm_reread(r):
            return
        self.laws_again.setChecked(False)      # a deliberate choice for this run only: it must not stick
        if force:                              # the same for the ESIAs, when this run is the one that does it
            self.force.setChecked(False)
        self.log.clear()
        self._laws_only = laws_only
        self._thread = QThread()
        self.worker = Worker(r, e, force, self.make_pdf.isChecked(), laws_only, reread)
        self.worker.moveToThread(self._thread)
        self._thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._progress)
        self.worker.log.connect(self.log.appendPlainText)
        self.worker.done.connect(self._done)
        self._step = self._run = None
        self._run_t0 = time.time()
        self.outcome.hide()
        for w in (self.step_label, self.bar):
            w.show()
        self.bar.setValue(0)
        self._set_running(True)
        self.step_label.setText("Starting…")
        self.state.emit("▶  Analysis running")
        self._thread.start()

    def _confirm_reread(self, law_ids: list[int]) -> bool:
        q = ",".join("?" * len(law_ids))
        used = self.con.execute(f"SELECT COUNT(DISTINCT a.eia_id) FROM applicability a JOIN requirements r "
                                f"ON r.id=a.req_id WHERE r.doc_id IN ({q})", law_ids).fetchone()[0]
        return QMessageBox.question(self, "Read the laws again", wording.reread_question(len(law_ids), used),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def _set_running(self, on: bool):
        self._running = on
        self._update_buttons()
        self._update_next()
        self.running.emit(on)

    def cancel(self):
        if self.worker and self._running:
            self.worker.cancel.set()
            self.btn_cancel.setEnabled(False)
            self.step_label.setText("Cancelling after the current model call…")

    def _progress(self, step, done, total, label):
        new = (step, label) != self._step
        if new:
            self._step, self._t0 = (step, label), time.time()
            self.docs.refresh_status()         # laws turn "Ready" one by one while a long run goes on
            self._est_timer.start()            # … and the table above is worked out again for this document
        # Between two such looks the table counts down by itself with every call that comes back.
        self._run = {"step": step, "done": done, "total": total, "at": None if new or self._run is None else self._run["at"]}
        if new or done >= total or time.time() - self._drawn > 0.25:      # stored answers come back by the hundred
            self._render_estimate()
        eta = ""
        if done and total > done:
            eta = f" — about {pipeline.fmt_duration((time.time() - self._t0) / done * (total - done))} left for this document"
        part = "Preparing the laws" if step in pipeline.LAW_STEPS else "Analysing the ESIAs"
        text = f"{part} · {pipeline.STEP_LABELS.get(step, step)} · {label}: {done}/{total}{eta}"
        if step == "scans":                     # before either part: a model reads the scanned pages
            text = f"{pipeline.STEP_LABELS[step]} · {label}: {done}/{total} pages{eta}"
        if not (self.worker and self.worker.cancel.is_set()):
            self.step_label.setText(text)
        self.bar.setMaximum(max(total, 1))
        self.bar.setValue(done)

    def _done(self, err, outcome):
        self._thread.quit()
        self._thread.wait()
        self._run = None
        self._set_running(False)
        w = self.worker
        usable = {d["id"] for d in dbm.documents(self.con) if not d["scanned"]}
        head, rest = wording.run_outcome(
            outcome, time.strftime("%H:%M"), pipeline.fmt_duration(time.time() - self._run_t0),
            len(usable & set(w.reg_ids)), len(usable & set(w.eia_ids)),
            w.reports if w.make_reports and not w.laws_only else None, w.laws_only, err)
        self.outcome.show_outcome(outcome, head, rest)       # in large, where the progress line was
        for x in (self.step_label, self.bar):
            x.hide()
        self.state.emit(f"{Outcome.SIGN.get(outcome, '')}  {head}")
        QApplication.alert(self.window())                    # the Dock icon asks for attention if GRETA is in the background
        if err:
            self.log.appendPlainText("STOPPED: " + err)
            QMessageBox.warning(self, "Analysis stopped", err)
        self.docs.refresh_status()
        self.finished.emit()
        self._selection_changed()              # new counts, new estimate


# ----------------------------------------------------------------- results
class ResultsTab(QWidget):
    def __init__(self, con):
        super().__init__()
        self.con = con
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("ESIA:"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(350)
        self.combo.currentIndexChanged.connect(self.load)
        top.addWidget(self.combo)
        self.flt = QComboBox()
        self.flt.addItems(["All statuses", "missing", "partial", "covered"])
        self.flt.currentIndexChanged.connect(self.load)
        top.addWidget(self.flt)
        top.addStretch()
        for text, fn in (("Export PDF", self.export_pdf), ("Export Word", self.export_docx),
                         ("Open reports folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(config.REPORTS_DIR))))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            top.addWidget(b)
        lay.addLayout(top)
        self.info = QTextEdit()
        self.info.setReadOnly(True)
        self.info.setMaximumHeight(230)
        lay.addWidget(self.info)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Status", "Severity", wording.METHOD_COLUMN, "Requirement", "Source",
                                              "ESIA says", "Assessment"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setWordWrap(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        h = self.table.horizontalHeader()
        for i, w in enumerate((90, 70, 105, 265, 140, 260, 240)):
            h.resizeSection(i, w)
        lay.addWidget(self.table, 1)
        self.refresh_list()

    def refresh_list(self):
        cur = self.combo.currentData()
        self.combo.blockSignals(True)
        self.combo.clear()
        for d in dbm.documents(self.con, "eia"):
            n = self.con.execute("SELECT COUNT(*) FROM gaps WHERE eia_id=?", (d["id"],)).fetchone()[0]
            if n:
                self.combo.addItem(d["title"], d["id"])
        i = self.combo.findData(cur)
        self.combo.setCurrentIndex(max(i, 0))
        self.combo.blockSignals(False)
        self.load()

    def load(self):
        eid = self.combo.currentData()
        self.table.setRowCount(0)
        if eid is None:
            self.info.setHtml("<i>No results yet — run an analysis.</i>")
            return
        d = report.collect(self.con, eid)
        c, g = d["counts"], d.get("guide")
        facts = "".join(f"<tr><td><b>{lbl}</b></td><td>{esc(report.with_km2(d['facts'][k]) if k == 'area_size' else d['facts'][k])}</td></tr>"
                        for k, lbl in report.FACT_LABELS if k in d["facts"])
        facts += "".join(f"<tr><td><b>{esc(lbl)}</b></td><td>{esc(report.with_km2(val))}</td></tr>" for lbl, val in d["profile"])
        coords = esc("; ".join(v for v, _ in d["coords"][:3]))
        note = f"<p><b>Note. {esc(d['incomplete'])}</b></p>" if d["incomplete"] else ""
        note += f"<p>Documents read as {esc(lang.get(d['language']).name)}.</p>"
        for caveat in (wording.unread_caveat(d["reading"]), wording.model_read_note(d["reading"])):
            if caveat:
                note += f"<p><span style='color:#B58900'>⚠ {esc(caveat)}</span></p>"
        self.info.setHtml(
            f"<h3>{esc(report.project_title(d))}</h3>{note}<table cellpadding=2>{facts}"
            f"{'<tr><td><b>Coordinates</b></td><td>' + coords + '</td></tr>' if coords else ''}</table>"
            f"<p>{esc(report.with_km2(d['summary']))}</p><p>{esc(report.glance_text(d)[0])}</p>"
            + (f"<p><b>Covered {c['covered']} · Partial {c['partial']} · Missing {c['missing']} · "
               f"Set aside {c['n/a']} · Undetermined {d['unclear']} · General duties {d['n_general']}</b> — indicative "
               f"coverage {d['coverage']:.0f}%</p>" if d["n_selected"] or not g else "")
            + (f"<p><b>{esc(report.TALLY_GUIDES)}: Covered {g['counts']['covered']} · Partial {g['counts']['partial']} · "
               f"Missing {g['counts']['missing']} · Set aside {g['na']} · Undetermined {g['unclear']} · General duties "
               f"{g['general']}</b></p>" if g else ""))
        flt = self.flt.currentText()
        items = [f for f in d["findings"] + (g["findings"] if g else []) if flt.startswith("All") or f["status"] == flt]
        self.table.setRowCount(len(items))
        for r, f in enumerate(items):
            src = f"{f['law']}{', ' + f['section'] if f['section'] else ''}, p.{f['rpage']}"
            src += f" · {wording.GUIDE_MARK}" if f["guide"] else ""
            vals = [f["status"] + (f" · {wording.CHECK_QUOTE}" if f["doubt"] else ""), f["severity"],
                    wording.METHOD_LABELS["report" if f["method"] == "report" else "promise"], f["req"], src,
                    report._ev_text(f, scanned=d["reading"]["ocr"]), f["rationale"]]
            for ci, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if ci == 0:
                    it.setForeground(QColor(STATUS_COLOR[f["status"]]))
                self.table.setItem(r, ci, it)
        self.table.resizeRowsToContents()

    def _export(self, fn, label):
        eid = self.combo.currentData()
        if eid is None:
            return
        try:
            p = fn(self.con, eid)
        except Exception as e:
            QMessageBox.warning(self, "Export failed", f"{type(e).__name__}: {e}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def export_pdf(self):
        self._export(report.build_pdf, "PDF")

    def export_docx(self):
        self._export(report.build_docx, "Word")


# ---------------------------------------------------------------- settings
class SettingsTab(QWidget):
    saved = Signal()
    tested = Signal(str)             # result of "Test connection", sent from a background thread
    seen = Signal(str, object)       # (model, can it read pictures: True / False / None), from a background thread
    read_tested = Signal(str)        # result of "Test reading", from a background thread
    instructions_wanted = Signal()   # the button that opens the window with the instructions (prompts)

    def __init__(self):
        super().__init__()
        s = config.load_settings()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        outer.addWidget(scroll)
        page = QWidget()
        scroll.setWidget(page)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(18)

        def roomy(form):      # macOS keeps fields at their size hint unless told otherwise
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            form.setContentsMargins(18, 16, 18, 16)
            form.setHorizontalSpacing(16)
            form.setVerticalSpacing(12)

        # The language the laws and the reports are written in comes first: everything that is read
        # and found depends on it (`lang`). It is not the language of the window, which is English.
        lg = QGroupBox(wording.LANGUAGE_TITLE)
        fl = QFormLayout(lg)
        roomy(fl)
        self.language = QComboBox()
        for x in lang.ALL.values():
            self.language.addItem(x.name, x.code)
        self.language.setCurrentIndex(max(self.language.findData(s["documents"]["language"]), 0))
        self.language.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        lr0 = QHBoxLayout()
        lr0.addWidget(self.language)
        lr0.addStretch()
        fl.addRow(wording.LANGUAGE_LABEL, lr0)
        self.language_caution = Wrapped(objectName="boxSub")     # what is to be known about the chosen language
        fl.addRow(self.language_caution)
        about_language = QLabel(f"<small>{esc(wording.LANGUAGE_ABOUT)}<br>{esc(wording.LANGUAGE_CHANGE)}</small>")
        about_language.setWordWrap(True)
        fl.addRow(about_language)
        lay.addWidget(lg)

        g = QGroupBox("Language model connection")
        f = QFormLayout(g)
        roomy(f)
        self.provider = QComboBox()
        for k, v in config.PROVIDERS.items():
            self.provider.addItem(v["label"], k)
        self.provider.setCurrentIndex(max(self.provider.findData(s["llm"]["provider"]), 0))
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.base_url = QLineEdit(s["llm"]["base_url"])
        self.api_key = QLineEdit(s["llm"]["api_key"])
        self.api_key.setEchoMode(QLineEdit.Password)
        self.api_key.setPlaceholderText("not needed for local Ollama")
        self.m_extract = QComboBox(editable=True)
        self.m_reason = QComboBox(editable=True)
        self.m_extract.setCurrentText(s["llm"]["models"]["extract"])
        self.m_reason.setCurrentText(s["llm"]["models"]["reason"])
        self.parallel = QSpinBox(minimum=1, maximum=16, value=s["llm"]["parallel_calls"])
        f.addRow("Provider", self.provider)
        f.addRow("Base URL", self.base_url)
        f.addRow("API key", self.api_key)
        f.addRow("Model – reading documents", self.m_extract)
        f.addRow("Model – judging && summarising", self.m_reason)
        f.addRow("Parallel calls", self.parallel)
        row = QHBoxLayout()
        b1 = QPushButton("Fetch model list")
        b1.clicked.connect(self.fetch_models)
        b2 = QPushButton("Test connection")
        b2.clicked.connect(self.test)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch()
        f.addRow(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        f.addRow(self.status)
        note = QLabel("<small>The first model reads many pieces of text (speed matters); the second makes the judgements "
                        "(quality matters). They may be the same. Document text is sent to the configured endpoint — "
                        "use a local model for confidential material.</small>")
        note.setWordWrap(True)
        f.addRow(note)

        # What the model is told. Not a tab of its own: beside "Help" a tab named "Instructions"
        # reads as instructions for the user. Here it stands beside the model it concerns: the
        # connection takes two thirds of the width, the prompts one third, at the same height.
        p = QGroupBox(wording.INSTRUCTIONS_TITLE)
        pl = QVBoxLayout(p)
        pl.setContentsMargins(18, 16, 18, 16)
        pl.setSpacing(10)
        for text in wording.instructions_about(len(instructions.ORDER)):
            pl.addWidget(Wrapped(text))
        pl.addSpacing(4)
        b_prompts = QPushButton(wording.INSTRUCTIONS_OPEN)
        b_prompts.clicked.connect(self.instructions_wanted)
        pl.addWidget(b_prompts, 0, Qt.AlignLeft)
        self.own_wordings = Wrapped(objectName="boxSub")     # how many are in the user's own words
        pl.addWidget(self.own_wordings)
        pl.addStretch()
        model = QHBoxLayout()
        model.setSpacing(18)
        model.addWidget(g, 2)
        model.addWidget(p, 1)
        lay.addLayout(model)
        self.show_own_wordings()

        sc = QGroupBox("Scanned pages")
        f3 = QFormLayout(sc)
        roomy(f3)
        self._f3 = f3
        self.reader = QComboBox()
        for key in ("tesseract", "same", "other"):
            self.reader.addItem(wording.READER_LABELS[key], key)
        chosen = "tesseract" if s["llm"]["scan_reader"] != "model" else ("other" if s["llm"]["models"]["ocr"] else "same")
        self.reader.setCurrentIndex(self.reader.findData(chosen))
        self.m_ocr = QComboBox(editable=True)
        self.m_ocr.setCurrentText(s["llm"]["models"]["ocr"])
        self.m_ocr.lineEdit().setPlaceholderText("the name of a model that can read pictures")
        f3.addRow("Read scanned pages with", self.reader)
        f3.addRow("Model for scanned pages", self.m_ocr)
        self.ocr = QLabel()
        self.ocr.setWordWrap(True)
        f3.addRow("Status", self.ocr)
        self.b_read = QPushButton("Test reading")
        self.b_read.setToolTip("Shows the model a small test picture and checks that it reads what is on it.")
        self.b_read.clicked.connect(self.test_reading)
        rr = QHBoxLayout()
        rr.addWidget(self.b_read)
        rr.addStretch()
        f3.addRow(rr)
        self.reader_hint = QLabel()
        self.reader_hint.setWordWrap(True)
        f3.addRow(self.reader_hint)
        lay.addWidget(sc)

        o = QGroupBox("Organisation (used in the report)")
        f2 = QFormLayout(o)
        roomy(f2)
        org = s["org"]
        self.org_name = QLineEdit(org["name"])
        self.org_name.setPlaceholderText("Institution that reviews/approves the ESIA")
        self.org_dept = QLineEdit(org["department"])
        self.org_country = QLineEdit(org["country"])
        self.prepared_by = QLineEdit(org["prepared_by"])
        self.footer = QLineEdit(org["report_footer"])
        # The logo is not a path to type: the user chooses a picture, GRETA takes a copy into the
        # working folder and shows it. Nothing depends on the chosen file after that.
        if Path(org["logo_path"]).is_absolute() and Path(org["logo_path"]).is_file():
            try:
                config.keep_logo(Path(org["logo_path"]))    # settings from before GRETA kept its own copy
            except OSError:
                pass                                        # it stays where it is, and is used from there
        self.preview = QLabel()
        self.logo_note = Wrapped(objectName="caption")
        bl = QPushButton("Choose logo…")
        bl.clicked.connect(self.pick_logo)
        self.b_no_logo = QPushButton("Remove logo")
        self.b_no_logo.clicked.connect(lambda: self.set_logo(None))
        lr = QHBoxLayout()
        lr.setSpacing(12)
        lr.addWidget(self.preview)
        lr.addWidget(self.logo_note, 1)
        lr.addWidget(bl)
        lr.addWidget(self.b_no_logo)
        for lbl, w in (("Institution", self.org_name), ("Department / unit", self.org_dept), ("Country", self.org_country),
                       ("Reviewed by", self.prepared_by), ("Report footer text", self.footer)):
            f2.addRow(lbl, w)
        f2.addRow("Logo", lr)
        lay.addWidget(o)
        sv = QPushButton("Save settings")
        sv.setProperty("primary", True)
        sv.clicked.connect(self.save)
        lay.addWidget(sv, 0, Qt.AlignLeft)
        lay.addStretch()
        self._testing = False
        self.tested.connect(self._tested)
        self._logo_preview()
        self._seen_for = None            # scanned pages: the model last asked whether it reads pictures
        self.seen.connect(self._seen)
        self.read_tested.connect(self._read_tested)
        for box in (self.m_ocr, self.m_extract):
            box.currentIndexChanged.connect(self._reader_changed)
            box.lineEdit().editingFinished.connect(self._reader_changed)
        for box in (self.reader, self.provider):
            box.currentIndexChanged.connect(self._reader_changed)
        self.base_url.editingFinished.connect(self._reader_changed)
        self.language.currentIndexChanged.connect(self._language_changed)
        self._language_changed()                 # also says whether the scanned pages can be read (_reader_changed)

    def _language_changed(self, *_):
        chosen = lang.get(self.language.currentData())
        self.language_caution.setText(chosen.caution)
        self.language_caution.setVisible(bool(chosen.caution))
        self._reader_changed()                   # the text recognition program reads one language at a time

    def show_own_wordings(self):
        self.own_wordings.setText(wording.instructions_count(len(instructions.changed())))

    def set_busy(self, busy: bool):
        """A run is made with one language from its first question to its last."""
        self.language.setEnabled(not busy)
        self.language.setToolTip(wording.LANGUAGE_BUSY if busy else "")

    def _provider_changed(self):
        k = self.provider.currentData()
        self.base_url.setText(config.PROVIDERS[k]["base_url"])

    def pick_logo(self):
        p, _ = QFileDialog.getOpenFileName(self, "Logo", "", "Images (*.png *.jpg *.jpeg)")
        if p:
            self.set_logo(Path(p))

    def set_logo(self, source: Path | None):
        """The chosen picture becomes GRETA's own copy at once, as an added PDF does (None: no logo)."""
        if source is not None and (source.suffix.lower() not in config.LOGO_KINDS or QPixmap(str(source)).isNull()):
            QMessageBox.warning(self, "Logo", wording.LOGO_NOT_A_PICTURE)
            return
        try:
            config.keep_logo(source)
        except OSError as e:
            QMessageBox.warning(self, "Logo", f"The logo could not be kept: {e}")
            return
        self._logo_preview()

    def _logo_preview(self):
        org = config.load_settings()["org"]
        kept = config.logo_file(org)
        pm = QPixmap(str(kept)) if kept else QPixmap()
        self.preview.setPixmap(pm.scaled(220, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not pm.isNull() else QPixmap())
        self.preview.setVisible(not pm.isNull())
        self.logo_note.setText(wording.logo_note(org["logo_path"], kept is not None))
        self.b_no_logo.setEnabled(bool(org["logo_path"]))

    def _scan_model(self) -> str:
        """The model that would read the scanned pages with the choices as they stand ('' = none)."""
        kind = self.reader.currentData()
        return {"tesseract": "", "same": self.m_extract.currentText().strip(),
                "other": self.m_ocr.currentText().strip()}[kind]

    def _reader_changed(self, *_):
        """Show what belongs to the chosen reader of scanned pages, and say whether it can do the job."""
        kind = self.reader.currentData()
        self._f3.setRowVisible(self.m_ocr, kind == "other")
        self.b_read.setVisible(kind != "tesseract")
        points = wording.READER_HINT["tesseract" if kind == "tesseract" else "model"] + (wording.READER_CHANGE,)
        self.reader_hint.setText("<small>" + "<br>".join(f"• {esc(x)}" for x in points) + "</small>")
        if kind == "tesseract":
            self._seen_for = None
            chosen = lang.get(self.language.currentData())
            self.ocr.setText(wording.ocr_status(pdf_text.ocr_engine(chosen), pdf_text.carried(), pdf_text.ocr_program(),
                                                chosen.name, chosen.tesseract))
            return
        model, s = self._scan_model(), self.current()
        if not model:
            self._seen_for = None
            self.ocr.setText(wording.reader_model_status("", None, kind == "same"))
            return
        if (model, s["llm"]["provider"], s["llm"]["base_url"]) == self._seen_for:
            return
        self._seen_for = (model, s["llm"]["provider"], s["llm"]["base_url"])
        self.ocr.setText(f"Asking whether {model} can read pictures…")
        threading.Thread(target=lambda: self.seen.emit(model, llm.sees_pictures(s["llm"], model)), daemon=True).start()

    def _seen(self, model, sees):
        if self.reader.currentData() == "tesseract" or model != self._scan_model():
            return                              # the choice changed while the question was out
        secs, measured = llm.seconds_per_picture(self.current())
        self.ocr.setText(wording.reader_model_status(model, sees, self.reader.currentData() == "same", secs, measured))

    def test_reading(self):
        """Show the chosen model a test picture — in a background thread, like "Test connection"."""
        model = self._scan_model()
        if self._testing or not model:
            return
        self._testing = True
        self.ocr.setText(f"Showing {model} a test picture… (a model on your own computer can take a minute to load)")
        s = self.current()

        def work():
            t0 = time.time()
            try:
                ok, said = pdf_text.model_sees(s)
                msg = wording.reader_test(ok, model, time.time() - t0, said)
            except Exception as e:
                msg = f"Failed: {e}"
            self.read_tested.emit(msg)
        threading.Thread(target=work, daemon=True).start()

    def _read_tested(self, msg):
        self._testing = False
        self.ocr.setText(msg)

    def current(self) -> dict:
        s = config.load_settings()
        kind = self.reader.currentData()
        s["llm"].update(provider=self.provider.currentData(), base_url=self.base_url.text().strip(),
                        api_key=self.api_key.text().strip(), parallel_calls=self.parallel.value(),
                        scan_reader="tesseract" if kind == "tesseract" else "model")
        s["llm"]["models"] = {"extract": self.m_extract.currentText().strip(), "reason": self.m_reason.currentText().strip(),
                              "ocr": self.m_ocr.currentText().strip() if kind == "other" else ""}
        s["documents"]["language"] = self.language.currentData()
        s["org"].update(name=self.org_name.text().strip(), department=self.org_dept.text().strip(),
                        country=self.org_country.text().strip(), prepared_by=self.prepared_by.text().strip(),
                        report_footer=self.footer.text().strip())       # the logo is kept when it is chosen
        return s

    def save(self):
        config.save_settings(self.current())
        self.status.setText("Settings saved.")
        self.saved.emit()

    def fetch_models(self):
        try:
            models = llm.list_models(self.current()["llm"])
        except Exception as e:
            self.status.setText(f"Could not fetch models: {e}")
            return
        for cb in (self.m_extract, self.m_reason, self.m_ocr):
            cur = cb.currentText()
            cb.blockSignals(True)
            cb.clear()
            cb.addItems(models)
            cb.setCurrentText(cur)
            cb.blockSignals(False)
        self.status.setText(f"{len(models)} models found.")

    def test(self):
        """In a background thread: a local model can take a minute to load, and the
        window must not freeze (or look crashed) while it does."""
        if self._testing:
            return
        self._testing = True
        self.status.setText("Testing… (a model on your own computer can take a minute to load)")
        s = self.current()

        def work():
            try:
                msg = llm.test_connection(s)
            except Exception as e:
                msg = f"Failed: {e}"
            self.tested.emit(msg)
        threading.Thread(target=work, daemon=True).start()

    def _tested(self, msg):
        self._testing = False
        self.status.setText(msg)


# -------------------------------------------------------------------- main
class InstructionsPanel(QWidget):
    """What the model is told at each step, in GRETA's standard wording or the user's own. It is
    the content of the window the Settings tab opens (`InstructionsDialog`).

    The wording in force is `instructions.current(key)`; this panel only reads and saves it. Nothing
    is discarded when a wording is saved: the steps it concerns are due again and are done on
    the next run, which the Analysis tab shows as soon as `saved` is sent."""
    saved = Signal()

    def __init__(self):
        super().__init__()
        self._key, self._busy, self._loading = None, False, False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 16)
        lay.setSpacing(10)
        lay.addWidget(Wrapped(wording.INSTRUCTIONS_INTRO))
        self.count = QLabel(objectName="boxSub")
        lay.addWidget(self.count)
        split = QSplitter()
        lay.addWidget(split, 1)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 10, 0)
        self.list = QListWidget()
        self.list.setMinimumWidth(300)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideRight)
        self.list.setSpacing(1)
        bold = QFont(self.list.font())
        bold.setBold(True)
        for phase, keys in ((wording.PHASE_LAWS, [k for k in instructions.ORDER if k in wording.LAW_INSTRUCTIONS]),
                            (wording.PHASE_ESIA, [k for k in instructions.ORDER if k not in wording.LAW_INSTRUCTIONS])):
            head = QListWidgetItem(phase)                 # a heading in the list: cannot be chosen
            head.setFlags(Qt.NoItemFlags)
            head.setFont(bold)
            head.setForeground(QColor(theme.PRIMARY_DARK))
            self.list.addItem(head)
            for key in keys:
                it = QListWidgetItem()
                it.setData(Qt.UserRole, key)
                self.list.addItem(it)
        self.list.currentItemChanged.connect(self._picked)
        ll.addWidget(self.list, 1)
        ll.addWidget(Wrapped(wording.SET_ABOUT, objectName="caption"))
        sets = QHBoxLayout()
        self.btn_import = QPushButton(wording.SET_IMPORT)
        self.btn_import.setToolTip(wording.SET_IMPORT_TIP)
        self.btn_import.clicked.connect(lambda _=False: self.import_set())
        self.btn_export = QPushButton(wording.SET_SAVE)
        self.btn_export.setToolTip(wording.SET_SAVE_TIP)
        self.btn_export.clicked.connect(lambda _=False: self.export_set())
        sets.addWidget(self.btn_import)
        sets.addWidget(self.btn_export)
        ll.addLayout(sets)
        self.btn_all = QPushButton("Standard wording for all…")
        self.btn_all.clicked.connect(lambda: self.reset(None))
        ll.addWidget(self.btn_all)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(10, 0, 0, 0)
        rl.setSpacing(6)
        self.name = QLabel(objectName="aboutHead")
        self.where = QLabel(objectName="caption")
        self.what = Wrapped()
        self.state = QLabel(objectName="boxSub")
        self.edit = QPlainTextEdit()
        self.edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.edit.setTabChangesFocus(True)
        self.edit.textChanged.connect(self._edited)
        self.keep = QLabel()                              # the sentence that must stay: plain text, can be copied
        self.keep.setTextFormat(Qt.PlainText)
        self.keep.setWordWrap(True)
        self.keep.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.keep.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.added = Wrapped(objectName="caption")        # what the language of the documents adds for the model
        self.added.setTextFormat(Qt.PlainText)
        self.effect = Wrapped(objectName="caption")
        self.msg = Wrapped()
        self.msg.setTextFormat(Qt.PlainText)
        self.btn_save = QPushButton("Save")
        self.btn_save.setProperty("primary", True)
        self.btn_save.clicked.connect(self.save)
        self.btn_undo = QPushButton("Discard changes")
        self.btn_undo.clicked.connect(lambda: self.show_instruction(self._key))
        self.btn_std = QPushButton("Standard wording…")
        self.btn_std.clicked.connect(lambda: self.reset(self._key))
        row = QHBoxLayout()
        row.addWidget(self.btn_save)
        row.addWidget(self.btn_undo)
        row.addStretch()
        row.addWidget(self.btn_std)
        for w in (self.name, self.where, self.what, self.state):
            rl.addWidget(w)
        rl.addWidget(self.edit, 1)
        rl.addWidget(Wrapped(wording.INSTRUCTION_KEEP, objectName="caption"))
        rl.addWidget(self.keep)
        rl.addWidget(self.added)
        rl.addWidget(self.effect)
        rl.addLayout(row)
        rl.addWidget(self.msg)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([320, 900])
        self.select(instructions.ORDER[0])

    # ---- what is shown
    def _item(self, key):
        return next(self.list.item(i) for i in range(self.list.count()) if self.list.item(i).data(Qt.UserRole) == key)

    def select(self, key: str):
        self._loading = True
        self.list.setCurrentItem(self._item(key))
        self._loading = False
        self.show_instruction(key)

    def show_instruction(self, key: str, message: str = ""):
        self._key = key
        self._loading = True
        self.edit.setPlainText(instructions.wording(key))
        self._loading = False
        self.name.setText(wording.instruction_name(key))
        self.where.setText(wording.instruction_where(key))
        self.what.setText(wording.INSTRUCTION[key][2])
        self.keep.setText(instructions.get(key).keep)
        added = lang.current().note()                     # documents not in English: what the model is told besides
        self.added.setText(wording.language_note(added) if added else "")
        self.added.setVisible(bool(added))
        self.effect.setText(wording.instruction_effect(key) + " " + wording.INSTRUCTION_BACK)
        self.msg.setText(wording.INSTRUCTIONS_BUSY if self._busy else message)
        self._refresh()

    def _refresh(self):
        own = instructions.changed()
        for i in range(self.list.count()):
            key = self.list.item(i).data(Qt.UserRole)
            if key:
                self.list.item(i).setText("    " + wording.instruction_item(key, key in own))
        self.count.setText(wording.instructions_count(len(own)))
        self._edited()

    def dirty(self) -> bool:
        return (self._key is not None
                and instructions.tidy(self.edit.toPlainText()) != instructions.tidy(instructions.wording(self._key)))

    def _edited(self):
        if self._loading or self._key is None:
            return
        own, dirty = instructions.is_own(self._key), self.dirty()
        standard = instructions.tidy(self.edit.toPlainText()) == instructions.tidy(instructions.get(self._key).standard)
        self.state.setText(wording.instruction_state(own, dirty))
        self.edit.setReadOnly(self._busy)
        self.btn_save.setEnabled(dirty and not self._busy)
        self.btn_undo.setEnabled(dirty and not self._busy)
        self.btn_std.setEnabled((own or not standard) and not self._busy)
        self.btn_all.setEnabled(bool(instructions.changed()) and not self._busy)
        self.btn_export.setEnabled(bool(instructions.changed()) or (dirty and not self._busy))
        self.btn_import.setEnabled(not self._busy)

    def set_busy(self, busy: bool):
        """While an analysis runs the instructions can be read, not changed: a run must be made
        with one wording from its first question to its last."""
        self._busy = busy
        self.msg.setText(wording.INSTRUCTIONS_BUSY if busy else "")
        self._edited()

    def showEvent(self, e):
        super().showEvent(e)
        if not self.dirty():
            self._refresh()

    # ---- what is done
    def _picked(self, cur, prev):
        key = cur.data(Qt.UserRole) if cur else None
        if self._loading or key is None or key == self._key:
            return
        if not self.leave():                          # unsaved changes, and the user chose to stay
            self._loading = True
            self.list.setCurrentItem(prev)
            self._loading = False
            return
        self.show_instruction(key)

    def leave(self) -> bool:
        """Before another instruction is shown or the window closes: save, discard, or stay."""
        if not self.dirty() or self._busy:
            return True
        ans = QMessageBox.question(self, "Instructions", wording.instruction_unsaved_question(self._key),
                                   QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if ans == QMessageBox.Save:
            return self.save()
        return ans == QMessageBox.Discard

    def _locked(self) -> bool:
        if not pipeline.RunLock().in_use():           # this window's run, or one started from the command line
            return False
        QMessageBox.information(self, "Instructions", wording.INSTRUCTIONS_BUSY)
        return True

    def save(self) -> bool:
        key, text = self._key, self.edit.toPlainText()
        bad = instructions.problems(key, instructions.tidy(text))
        if bad:
            QMessageBox.warning(self, "Instructions", wording.instruction_problem(bad[0]))
            return False
        if self._locked():
            return False
        changed = instructions.save(key, text)
        self.show_instruction(key, wording.instruction_saved(key, changed, instructions.is_own(key)))
        if changed:
            self.saved.emit()
        return True

    def reset(self, key: str | None):
        """GRETA's standard wording back: for one instruction, or (key None) for all."""
        own = instructions.changed()
        if key is not None and key not in own:        # nothing saved: only what stands in the field goes
            self.show_instruction(key)
            return
        if self._locked():
            return
        if QMessageBox.question(self, "Instructions", wording.instruction_reset_question(key, len(own))) != QMessageBox.Yes:
            return
        if instructions.reset(key):
            self.show_instruction(self._key, wording.instruction_reset_done(key))
            self.saved.emit()

    # ---- sets: the user's wordings as a file, kept or handed on. Both begin in the working folder.
    def _path_to_save(self) -> Path | None:
        dlg = QFileDialog(self, "Save the set of instructions", str(config.ROOT), wording.SET_FILTER)
        dlg.setAcceptMode(QFileDialog.AcceptSave)
        dlg.setDefaultSuffix(instructions.SET_SUFFIX.lstrip("."))
        dlg.selectFile("my" + instructions.SET_SUFFIX)
        return Path(dlg.selectedFiles()[0]) if dlg.exec() and dlg.selectedFiles() else None

    def _path_to_import(self) -> Path | None:
        path, _ = QFileDialog.getOpenFileName(self, "Import a set of instructions", str(config.ROOT),
                                              wording.SET_FILTER + ";;All files (*)")
        return Path(path) if path else None

    def export_set(self):
        if self.dirty() and not self._busy:           # what is saved goes into the file: ask about what is not
            if not self.leave():
                return
            self.show_instruction(self._key)
        if not instructions.changed():                # the unsaved change was discarded: nothing of one's own
            return
        path = self._path_to_save()
        if path is None:
            return
        try:
            n = instructions.save_set(path)
        except OSError as e:
            QMessageBox.warning(self, "Instructions", wording.set_not_written(path.name, str(e)))
            return
        self.msg.setText(wording.set_saved(path.name, n))

    def import_set(self):
        if self._busy or not self.leave() or self._locked():
            return
        self.show_instruction(self._key)
        path = self._path_to_import()
        if path is None:
            return
        try:
            found = instructions.read_set(path)
        except instructions.SetError as e:
            QMessageBox.warning(self, "Instructions", wording.set_problem(str(e), path.name))
            return
        if not instructions.would_change(found.wordings):
            QMessageBox.information(self, "Instructions", wording.set_same(path.name))
            return
        lost = instructions.would_lose(found.wordings)
        question = wording.set_question(path.name, [k for k in instructions.ORDER if k in found.wordings], lost,
                                        found.unusable, found.unknown)
        if QMessageBox.question(self, "Import a set of instructions", question, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes or self._locked():
            return
        copy = config.ROOT / f"before-import-{time.strftime('%Y-%m-%d-%H%M%S')}{instructions.SET_SUFFIX}"
        writing = copy
        try:
            if lost:                                  # nothing the user wrote is gone without a copy of it
                instructions.save_set(copy)
            writing = instructions.STORE
            instructions.use_set(found.wordings)
        except OSError as e:
            QMessageBox.warning(self, "Instructions", wording.set_not_written(writing.name, str(e)))
            return
        self.show_instruction(self._key, wording.set_imported(path.name, copy.name if lost else ""))
        self.saved.emit()


class InstructionsDialog(QDialog):
    """The window with the instructions (prompts), opened from the Settings tab. It does not block
    the main window: the results can be read while an instruction is put in other words. It is
    made once and kept, so that what is shown in it follows the analysis (`set_busy`)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(wording.INSTRUCTIONS_TITLE)
        self.panel = InstructionsPanel()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.panel, 1)
        row = QHBoxLayout()
        row.setContentsMargins(24, 0, 24, 16)
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        lay.addLayout(row)
        for b in self.findChildren(QPushButton):      # in a dialog Enter presses a button: not here, where
            b.setAutoDefault(False)                   # the nearest one would bring the standard wording back
        screen = (parent.screen() if parent is not None else QApplication.primaryScreen()).availableGeometry()
        self.resize(min(1150, screen.width() - 40), min(780, screen.height() - 60))

    def open_(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def reject(self):
        """Close, Esc and the cross all come here: a wording changed and not saved is asked about."""
        if self.panel.leave():
            super().reject()


class PictureDialog(QDialog):
    """A picture from the guide at full size. It shrinks to fit the window (never
    enlarges), so the reader can make the window as big as the screen allows."""

    def __init__(self, path: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("GRETA user guide — picture")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.pm = QPixmap(str(path))
        self.label = QLabel(alignment=Qt.AlignCenter)
        self.label.setMinimumSize(1, 1)                 # or the picture's size becomes the smallest window
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(self.label, 1)
        screen = (parent.screen() if parent is not None else QApplication.primaryScreen()).availableGeometry()
        self.resize(min(self.pm.width() + 16, int(screen.width() * 0.92)),
                    min(self.pm.height() + 16, int(screen.height() * 0.88)))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        room = self.size().shrunkBy(self.layout().contentsMargins())
        fits = self.pm.width() <= room.width() and self.pm.height() <= room.height()
        self.label.setPixmap(self.pm if fits else self.pm.scaled(room, Qt.KeepAspectRatio, Qt.SmoothTransformation))


class HelpTab(QWidget):
    """The user guide (greta/help/guide.html). Its screenshots are generated from
    fictitious data by tools/make_help.py: small ones in the text, and clicking one
    opens the full-size picture in its own window. The one moving picture (a GIF, what GRETA
    does) runs while the tab is open; clicking it stops it and lets it run again."""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = QTextBrowser(objectName="help")
        self.view.setOpenLinks(False)                   # links are handled in _clicked
        self.view.anchorClicked.connect(self._clicked)
        self._pictures: list[PictureDialog] = []
        self.film, self.held = None, False              # the moving picture, and whether the reader stopped it
        self.view.document().setDefaultStyleSheet(theme.HELP_CSS)
        guide = config.HELP_DIR / "guide.html"
        if guide.exists():
            self.view.setSource(QUrl.fromLocalFile(str(guide)))
            self._find_film()
        else:
            self.view.setHtml("<p>The user guide is missing (greta/help/guide.html).</p>")
        lay.addWidget(self.view)

    def _find_film(self):
        """The GIF in the guide, made to move. Rich text in Qt shows only the first frame of a GIF,
        so the frames are handed to the page one at a time: each takes the place of the picture
        the page asked for, and the lines it stands on are drawn again."""
        doc = self.view.document()
        at = doc.find("￼")                         # a picture is one character of this kind in the text
        while not at.isNull():
            form = at.charFormat()
            if form.isImageFormat() and form.toImageFormat().name().lower().endswith(".gif"):
                break
            at = doc.find("￼", at)
        else:
            return
        form = form.toImageFormat()
        self.film_url = self.view.source().resolved(QUrl(form.name()))
        film = QMovie(self.film_url.toLocalFile(), parent=self)
        if not film.isValid():                          # a GIF Qt cannot read stays the still picture it is
            return
        self.film = film
        self.film_size = QSize(int(form.width()), int(form.height()))
        self.film_at = QTextCursor(doc)
        self.film_at.setPosition(at.selectionStart())
        film.frameChanged.connect(self._frame)
        film.jumpToFrame(0)                             # the first frame is on the page before it is first drawn

    def _frame(self, *_):
        """The film's frame of the moment, at the size it has on the page and as sharp as the screen is."""
        frame = self.film.currentPixmap()
        if frame.isNull():
            return
        ratio = self.view.devicePixelRatioF()
        size = self.film_size if self.film_size.isValid() and not self.film_size.isEmpty() else frame.size()
        frame = frame.scaled(size * ratio, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        frame.setDevicePixelRatio(ratio)
        self.view.document().addResource(QTextDocument.ImageResource, self.film_url, frame)
        line = self.view.cursorRect(self.film_at)       # the line of text the picture stands on, as high as the picture
        port = self.view.viewport()
        port.update(QRect(0, line.top() - 2, port.width(), line.height() + 4))

    def showEvent(self, e):
        super().showEvent(e)
        if self.film is not None and not self.held:
            self.film.start()                           # from the beginning, each time the guide is opened

    def hideEvent(self, e):
        super().hideEvent(e)
        if self.film is not None:
            self.film.stop()                            # nothing moves, and nothing is worked out, where nobody looks

    def _hold(self):
        self.held = not self.held
        if self.held:
            self.film.setPaused(True)
        elif self.film.state() == QMovie.Paused:
            self.film.setPaused(False)
        else:
            self.film.start()

    def _clicked(self, url: QUrl):
        here = self.view.source()
        url = here.resolved(url)
        if url.isLocalFile() and url.toLocalFile().lower().endswith(".gif"):
            if self.film is not None:
                self._hold()
        elif url.isLocalFile() and url.toLocalFile().lower().endswith(".png"):
            if Path(url.toLocalFile()).is_file():       # not modal: the picture can stay open beside the text
                dlg = PictureDialog(Path(url.toLocalFile()), self)
                self._pictures = [d for d in self._pictures if d.isVisible()] + [dlg]
                dlg.show()
        elif url.hasFragment() and url.path() == here.path():
            self.view.scrollToAnchor(url.fragment())    # the table of contents
        elif url.scheme() in ("http", "https"):
            QDesktopServices.openUrl(url)


class AboutDialog(QDialog):
    """How GRETA's findings are to be read, whose it is and under which licences, where the
    user's work is kept, and why it has its name and whom to ask for advice: one page each, in
    that order, with the topics at the left and Back and Next at the foot. The licences of PyMuPDF and Qt require the way to the licence texts and the
    source code to be easy to find; it is the button on the licence page. How GRETA is used is not
    told here: the window points to the Help tab."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(wording.ABOUT_TITLE)
        self.to_help = False                          # the user asked for the Help tab: the main window opens it
        self.folder = str(config.ROOT)
        self.pages = wording.about_pages(COPYRIGHT, SOURCE, CONTACT, config.BUILT, self.folder)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        band = QFrame(objectName="aboutBand")
        bl = QHBoxLayout(band)
        bl.setContentsMargins(24, 14, 24, 16)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(QLabel("GRETA", objectName="aboutName"))
        names.addWidget(QLabel(wording.ABOUT_NAME))
        bl.addLayout(names)
        bl.addStretch()
        bl.addWidget(QLabel(f"Version {__version__}"), 0, Qt.AlignBottom)
        lay.addWidget(band)

        body = QHBoxLayout()
        body.setSpacing(0)
        side = QFrame(objectName="aboutSide")
        side.setFixedWidth(214)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 12, 1, 14)
        self.topics = QListWidget(objectName="aboutTopics")
        self.topics.addItems([title for title, _, _ in self.pages])
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sl.addWidget(self.topics, 1)
        to_help = QVBoxLayout()                       # how GRETA is used is told on the Help tab, not here
        to_help.setContentsMargins(16, 0, 14, 0)
        to_help.addWidget(Wrapped(wording.ABOUT_HELP, objectName="aboutHint"))
        if parent is not None:
            b = QPushButton(wording.OPEN_HELP)
            b.setAutoDefault(False)
            b.clicked.connect(self._help)
            to_help.addWidget(b)
        sl.addLayout(to_help)
        body.addWidget(side)
        self.view = QTextBrowser(objectName="aboutPage")
        self.view.setOpenLinks(False)                 # the address of the source code opens in the web browser
        self.view.anchorClicked.connect(QDesktopServices.openUrl)
        self.view.document().setDefaultStyleSheet(theme.ABOUT_CSS)
        body.addWidget(self.view, 1)
        lay.addLayout(body, 1)

        foot = QFrame(objectName="aboutFoot")
        row = QHBoxLayout(foot)
        row.setContentsMargins(16, 10, 16, 12)
        self.leads = {}                               # title of a page → the button that belongs to it
        work = QPushButton(wording.OPEN_WORKING_FOLDER)
        work.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder)))
        self.leads[wording.ABOUT_WORK] = work
        if config.LEGAL_DIR is not None and config.LEGAL_DIR.is_dir():
            legal = QPushButton(wording.ABOUT_FOLDER)
            legal.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(config.LEGAL_DIR))))
            self.leads[wording.ABOUT_LICENCE] = legal
        for b in self.leads.values():
            row.addWidget(b)
        row.addStretch()
        self.count = QLabel()
        row.addWidget(self.count)
        row.addSpacing(8)
        self.back, self.next, close = QPushButton("Back"), QPushButton("Next"), QPushButton("Close")
        self.back.clicked.connect(lambda: self.topics.setCurrentRow(self.topics.currentRow() - 1))
        self.next.clicked.connect(lambda: self.topics.setCurrentRow(self.topics.currentRow() + 1))
        close.clicked.connect(self.accept)
        for b in (*self.leads.values(), self.back, self.next):
            b.setAutoDefault(False)                   # Enter closes the window, whatever was pressed last
        close.setDefault(True)
        for b in (self.back, self.next, close):
            row.addWidget(b)
        lay.addWidget(foot)

        self.topics.currentRowChanged.connect(self._show)
        self.topics.setCurrentRow(0)
        screen = (parent.screen() if parent is not None else QApplication.primaryScreen()).availableGeometry()
        self.resize(min(900, screen.width() - 40), min(710, screen.height() - 60))    # every page in full where there is room
        self.setMinimumSize(680, 440)

    def _show(self, at: int):
        title, lead, sections = self.pages[at]
        said = [f"<h1>{esc(title)}</h1>", self._box("lead", self._linked(lead))]
        for head, text in sections:
            said.append(f"<h3>{esc(head)}</h3>")
            said.append(self._box("path", esc(text)) if text == self.folder else f"<p>{self._linked(text)}</p>")
        self.view.setHtml("".join(said))
        for row in range(self.topics.count()):        # the open topic in bold, as the open tab is
            item = self.topics.item(row)
            font = item.font()
            font.setBold(row == at)
            item.setFont(font)
        for name, button in self.leads.items():
            button.setVisible(name == title)
        self.count.setText(f"{at + 1} of {len(self.pages)}")
        self.back.setEnabled(at > 0)
        self.next.setEnabled(at < len(self.pages) - 1)

    @staticmethod
    def _box(kind: str, inner: str) -> str:
        """A paragraph on a ground of its own. Rich text in Qt gives room around text in a table
        cell only, so the box is a table of one cell."""
        return (f"<table width='100%' cellspacing='0' cellpadding='10'><tr><td class='{kind}'>{inner}</td></tr>"
                "</table>")

    @staticmethod
    def _linked(text: str) -> str:
        """GRETA's own sentence as rich text: escaped, and a web address in it made a link."""
        return re.sub(r"https?://[^\s<]*[^\s<.,;:)]", lambda m: f"<a href=\"{m[0]}\">{m[0]}</a>", esc(text))

    def _help(self):
        self.to_help = True
        self.accept()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("GRETA — Gap and Risk Evaluation Tool for environmental Assessments")
        self.resize(1250, 820)
        config.ensure_dirs()
        self.con = dbm.connect()
        tabs = self.tabs = QTabWidget()
        self.docs = DocumentsTab(self.con)
        self.analysis = AnalysisTab(self.con, self.docs)
        self.results = ResultsTab(self.con)
        self.settings = SettingsTab()
        self.prompts = InstructionsDialog(self)      # opened from the Settings tab
        self.instructions = self.prompts.panel
        self.help = HelpTab()
        for w, name in ((self.docs, "Documents"), (self.analysis, "Analysis"), (self.results, "Results"), (self.settings, "Settings"),
                        (self.help, "Help")):
            tabs.addTab(w, name)
        self.settings.instructions_wanted.connect(self.prompts.open_)
        self.instructions.saved.connect(self.settings.show_own_wordings)
        self.analysis.finished.connect(self.results.refresh_list)
        self.analysis.running.connect(self.docs.set_busy)
        self.docs.reread.connect(lambda doc_id: (tabs.setCurrentWidget(self.analysis),
                                                 self.analysis.start(only_law=doc_id)))
        self.docs.reanalyse.connect(lambda doc_id: (tabs.setCurrentWidget(self.analysis),
                                                    self.analysis.start(only_esia=doc_id)))
        self.settings.saved.connect(self.analysis.update_estimate)
        self.settings.saved.connect(self.docs.refresh_status)                # another language: nothing is "Ready" as it was
        self.settings.saved.connect(lambda: self.instructions.show_instruction(self.instructions._key)
                                    if not self.instructions.dirty() else None)   # …and the instructions say what is added
        self.instructions.saved.connect(self.analysis.update_estimate)       # another wording: steps are due again
        self.analysis.running.connect(self.instructions.set_busy)
        self.analysis.running.connect(self.settings.set_busy)
        where = {"documents": self.docs, "analysis": self.analysis, "results": self.results}
        for strip in (self.docs.next, self.analysis.next):       # "next step" at the foot of the first two tabs
            strip.go.connect(lambda name: tabs.setCurrentWidget(where[name]))
        tabs.currentChanged.connect(lambda i: self.results.refresh_list() if i == 2 else None)
        tabs.setDocumentMode(False)        # the pane draws the line under the row of tabs (see theme.QSS)
        head = QWidget(objectName="header")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(20, 10, 20, 10)
        hl.addWidget(QLabel("GRETA", objectName="appName"))
        hl.addSpacing(12)
        hl.addWidget(QLabel("Gap and Risk Evaluation Tool for environmental Assessments", objectName="appSub"))
        hl.addStretch()
        flow = "Select documents  →  run the analysis  →  review the findings"
        self.flow = QLabel(flow, objectName="appSub")        # while and after a run: what the run is doing
        self.analysis.state.connect(lambda text: self.flow.setText(text or flow))
        hl.addWidget(self.flow)
        hl.addSpacing(14)
        about = QPushButton("About", objectName="aboutLink")     # the licences and the source code: always in sight
        about.setCursor(Qt.PointingHandCursor)
        about.setToolTip("Disclaimer, licences, and where your work is kept")
        about.clicked.connect(self.about)
        hl.addWidget(about)
        hl.addSpacing(8)
        leave = QPushButton("Quit", objectName="quitLink")      # the same way out as the window's own close button
        leave.setCursor(Qt.PointingHandCursor)
        leave.setFocusPolicy(Qt.TabFocus)                        # never holds the keyboard unless it is tabbed to
        leave.setToolTip("Close GRETA. While an analysis is running you are asked first; finished work is kept.")
        leave.clicked.connect(self.close)                        # so closeEvent asks what it always asks
        hl.addWidget(leave)
        if QApplication.platformName() == "cocoa":            # and where a Mac user looks for it: the app's own menu
            act = self.menuBar().addMenu("Help").addAction(wording.ABOUT_TITLE)
            act.setMenuRole(QAction.AboutRole)
            act.triggered.connect(self.about)
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(head)
        cl.addWidget(tabs, 1)
        self.setCentralWidget(central)
        if not config.model_for(config.load_settings(), "extract"):
            tabs.setCurrentWidget(self.settings)


    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            self.docs.check_folders()          # a file may have been added while GRETA was in the background
        super().changeEvent(e)

    def about(self):
        dlg = AboutDialog(self)
        dlg.exec()
        if dlg.to_help:
            self.tabs.setCurrentWidget(self.help)

    def closeEvent(self, e):
        a = self.analysis
        if not self.instructions.leave():             # a wording that was changed and not saved
            e.ignore()
            return
        if a._thread is not None and a._thread.isRunning():
            if QMessageBox.question(self, "Analysis running",
                                    "An analysis is running. Stop it and quit? Finished work is kept.") != QMessageBox.Yes:
                e.ignore()
                return
            a.worker.cancel.set()
            a._thread.quit()
            a._thread.wait(120000)
        if a._ethread is not None and a._ethread.isRunning():
            a._ethread.quit()
            a._ethread.wait(30000)
        e.accept()
        if any(t is not None and t.isRunning() for t in (a._thread, a._ethread)):
            # A model call that outlasts the wait cannot be interrupted. Leaving through the
            # normal exit would destroy a running thread and crash; results are already safe.
            import os
            os._exit(0)


def install_excepthook():
    """An error in a button handler must be seen and recorded, not vanish into a terminal
    nobody is looking at. The program keeps running."""
    last = {"t": 0.0}

    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        try:
            config.ensure_dirs()
            with open(config.DATA_DIR / "greta-errors.log", "a", encoding="utf-8", errors="backslashreplace") as f:
                f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n")
        except OSError:
            pass
        sys.__excepthook__(etype, value, tb)
        if (QApplication.instance() and threading.current_thread() is threading.main_thread()
                and time.time() - last["t"] > 5):      # never a storm of dialogs
            last["t"] = time.time()
            QMessageBox.warning(None, "Something went wrong",
                                f"{etype.__name__}: {value}\n\nGRETA keeps running. The details were written to "
                                f"{config.DATA_DIR / 'greta-errors.log'}.")
    sys.excepthook = hook


def main():
    app = QApplication(sys.argv)
    icon = Path(getattr(sys, "_MEIPASS", "")) / "GRETA.ico"     # the Windows app (tools/build_windows.py) carries it;
    if sys.platform == "win32" and icon.is_file():              # a Mac app's windows need none
        app.setWindowIcon(QIcon(str(icon)))
    theme.apply(app)
    install_excepthook()
    try:
        config.ensure_dirs()
    except OSError as e:        # a Mac asks before an app may use Documents, and the answer can be no
        QMessageBox.critical(None, wording.NO_FOLDER_TITLE, wording.no_working_folder(
            str(config.ROOT), e.strerror or str(e), "Documents" in config.ROOT.parts))
        sys.exit(1)
    w = MainWindow()
    w.show()
    sys.exit(app.exec())
