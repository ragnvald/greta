"""PySide6 desktop UI: Documents · Reporting setup · Analysis · Results · Conversation · Settings · Help."""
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

from PySide6.QtCore import (QEvent, QFile, QFileSystemWatcher, QMimeData, QObject, QPoint, QRect, QSize, Qt, QThread, QTimer, QUrl,
                            Signal)
from PySide6.QtGui import (QAction, QColor, QCursor, QDesktopServices, QFont, QFontDatabase, QFontMetrics, QIcon, QKeySequence, QMovie,
                           QPainter, QPen, QPixmap, QTextCursor, QTextDocument)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit,
    QMenu, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget,
    QStyle, QStyledItemDelegate, QStyleOptionButton, QTextBrowser, QTextEdit, QToolTip, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget)

from . import (ABOUT, CONTACT, COPYRIGHT, SOURCE, __version__, activity, chat, config, db as dbm, demo, icon_art, instructions,
               lang, llm, pdf_text, pipeline, report, search, theme, wording)

STATUS_COLOR = {"missing": "#C0392B", "partial": "#B58900", "covered": "#2E8B57"}
esc = html.escape          # everything that comes from a document is escaped before it meets rich text
TRASH = wording.trash_name(sys.platform == "win32")


def move_to_trash(path: Path) -> bool:
    """To the Trash or the Recycle Bin, from where the user can take the file back."""
    ok = QFile.moveToTrash(str(path))                  # (done, where it went) or just done, by PySide's version
    return bool(ok[0] if isinstance(ok, tuple) else ok)


class LogLines(QObject):
    """A line of the log on its way to the window that shows it. `activity.note` may be called
    from the thread of a run; a signal carries the line over to the thread of the window."""
    line = Signal(str)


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
            err = str(e) if e.kind else f"Model error: {e}"    # a fault of the model says so in its own sentence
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
    or the commitments of an ESIA. What can be changed concerns a requirement: how it is
    compared with a report, and the words it is looked up by in a report's text."""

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


def logo(side: int) -> QLabel:
    """GRETA's own logo, `side` wide and high, for a place in the window: the icon of the app,
    drawn from the same code (`icon_art`), sharp on a dense screen too."""
    screen = QApplication.primaryScreen()
    ratio = screen.devicePixelRatio() if screen is not None else 1.0
    label = QLabel()
    label.setPixmap(QPixmap.fromImage(icon_art.shown(side, ratio)))
    label.setFixedSize(side, side)
    label.setToolTip("GRETA")
    return label


class PageBox(QFrame):
    """The box on the line under the tabs, the same on every tab: what the page is for,
    as a heading and a few lines. `add` puts something to the right of the text that belongs
    to the whole page (on Settings: the button that stores it). The lines are rich text."""

    def __init__(self, head: str, *lines: str):
        super().__init__(objectName="pageBox")
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(14, 10, 12, 10)
        self.row.setSpacing(14)
        self.col = QVBoxLayout()
        self.col.setSpacing(2)
        text = Wrapped("<br>".join((f"<b>{esc(head)}</b>",) + lines))
        text.setTextFormat(Qt.RichText)
        self.col.addWidget(text)
        self.row.addLayout(self.col, 1)

    def add(self, widget: QWidget):
        """To the right of the text."""
        self.row.addWidget(widget)

    def under(self, widget: QWidget):
        """A line of the page's own under the text (on Analysis: what is ticked)."""
        self.col.addWidget(widget)


_MARKS: dict[str, QIcon] = {}


SPIN_FRAMES = 12                                    # the turns of the wheel before a running step


def spinner(frame: int) -> QIcon:
    """The wheel before the step that is running: a pale ring with a green arc that turns.
    A wheel, not an arrow: an arrow before a line reads as something to click and open."""
    key = f"spin{frame % SPIN_FRAMES}"
    if key not in _MARKS:
        pm = QPixmap(28, 28)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        ring = QRect(2, 2, 10, 10)
        pen = QPen(QColor(theme.LINE), 2)
        p.setPen(pen)
        p.drawEllipse(ring)
        pen.setColor(QColor(theme.PRIMARY))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(ring, (90 - frame % SPIN_FRAMES * 360 // SPIN_FRAMES) * 16, -100 * 16)
        p.end()
        _MARKS[key] = QIcon(pm)
    return _MARKS[key]


def mark(kind: str) -> QIcon:
    """The sign before a line in the table on the Analysis tab: "done" ✓, "run" (the wheel,
    `spinner`), "plus" and "minus" (the switch that shows and hides the steps of a part), or ""
    (an empty picture of the same size, so that the names stay in line)."""
    if kind == "run":
        return spinner(0)
    if kind not in _MARKS:
        pm = QPixmap(28, 28)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        if kind in ("plus", "minus"):
            p = QPainter(pm)
            p.fillRect(2, 2, 10, 10, QColor("white"))
            p.setPen(QColor(theme.PRIMARY_DARK))
            p.drawRect(2, 2, 10, 10)
            p.drawLine(4, 7, 10, 7)
            if kind == "plus":
                p.drawLine(7, 4, 7, 10)
            p.end()
        elif kind:
            p = QPainter(pm)
            f = QFont(p.font())
            f.setPixelSize(13)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(STATUS_COLOR["covered"]))
            p.drawText(0, 0, 14, 14, Qt.AlignCenter, "✓")
            p.end()
        _MARKS[kind] = QIcon(pm)
    return _MARKS[kind]


_poor: dict[tuple, bool] = {}        # (file, reader, its readings) → is the reading poor


def poor_read(d) -> bool:
    """Is much of what is scanned in this document left out? Kept until its readings change."""
    if not d["sha"]:
        return False
    key = (d["sha"], pdf_text.scan_reader()["tag"], pdf_text.reading_stamp(d["sha"]))
    if not key[2]:
        return False                  # nothing has been read from pictures
    if key not in _poor:
        _poor[key] = bool(wording.poor(pdf_text.reading(pdf_text.page_states(d["relpath"], d["sha"]))))
    return _poor[key]


def doc_state(con, d, kind: str) -> tuple[str, bool]:
    """The status of a document as its lists show it, on the Documents tab and in “What to run”
    on the Analysis tab: (text, done). Done = a law that is ready, an ESIA report that is analysed."""
    table = "requirements" if kind == "regulation" else "commitments"
    flag = f" · {wording.POOR_FLAG}" if poor_read(d) else ""
    n = con.execute(f"SELECT COUNT(*) FROM {table} WHERE doc_id=?", (d["id"],)).fetchone()[0]
    if kind == "regulation":
        st = pipeline.law_status(con, d)
        return wording.law_status_text(st, n, bool(d["scanned"])) + flag, st == "ready"
    st = pipeline.esia_status(con, d)
    return wording.esia_status_text(st, n, bool(d["scanned"])) + flag, st == "analysed"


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


class TickAll(QCheckBox):
    """The box before "Document" in the head of a list: a click ticks every document, or none
    when all were ticked. Half filled while some are ticked. It lies on the header, which has
    no box of its own, and follows it when the list changes size."""

    def __init__(self, header: QHeaderView):
        super().__init__(header)
        self.setTristate(True)
        self.setToolTip(wording.TICK_ALL_TIP)
        self.setCursor(Qt.PointingHandCursor)
        header.installEventFilter(self)
        self._place()

    def nextCheckState(self):                    # never "some": a click says all, or none
        self.setCheckState(Qt.Unchecked if self.checkState() == Qt.Checked else Qt.Checked)

    def eventFilter(self, obj, e):
        if e.type() in (QEvent.Resize, QEvent.Show):
            self._place()
        return False

    def _place(self):
        size = self.sizeHint()
        self.setGeometry(4, max((self.parentWidget().height() - size.height()) // 2, 0), size.width(), size.height())

    def show_ticked(self, listed: int, ticked: int):
        self.setEnabled(listed > 0)
        self.setCheckState(Qt.Unchecked if ticked == 0 else Qt.Checked if ticked == listed else Qt.PartiallyChecked)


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
        lay.addWidget(PageBox(wording.PAGE_DOCUMENTS, ABOUT, TWO_PARTS))
        how = QLabel(wording.DOCUMENTS_HOW)
        how.setWordWrap(True)              # a label that cannot wrap sets the smallest width of the window
        lay.addWidget(how)
        split = QSplitter()
        self.trees, self.captions, self._locked = {}, {}, []
        self.tick_all: dict[str, TickAll] = {}       # the box in the head of each list
        self._deeds: dict[str, list] = {}            # what can be done with one document of each list
        self._doc_buttons: dict[str, list] = {}      # … and the buttons for it: off while no document is highlighted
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
            tree.setHeaderLabels([wording.DOCUMENT_COLUMN, "Pages", "Status"]
                                 + ([wording.STANDING_COLUMN] if law_list else []))
            self.tick_all[kind] = TickAll(tree.header())
            self.tick_all[kind].clicked.connect(
                lambda _=False, k=kind: self.set_all(k, self.tick_all[k].checkState() == Qt.Checked))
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
            # One row: adding documents to the left, and to the right what can be done with the
            # highlighted one. Ticking all is the box in the head of the list; the folders are
            # reached through "Open working folder" at the foot of the tab.
            row = QHBoxLayout()
            b_up = QPushButton(wording.ADD_PDFS)
            b_up.setToolTip(wording.ADD_PDFS_TIP)
            b_up.clicked.connect(lambda _=False, k=kind: self.upload(k))
            row.addWidget(b_up)
            row.addStretch()
            self._locked.append(b_up)
            # (label, what it says, what it does, off during a run, a button of its own). Doing it
            # again is rarely needed and belongs to the Analysis tab: here it is found by a right-click.
            deeds = [(wording.VIEW[kind], wording.VIEW_TIP, lambda k=kind: self.view_items(k), False, True)]
            if law_list:
                deeds += [(wording.STANDING_BUTTON, wording.STANDING_TIP, self.set_standing, True, True),
                          (wording.READ_AGAIN, "Read the highlighted law again from the start. Rarely needed: a law is "
                           "read again by itself when its file changes.", self.read_again, True, False)]
            else:
                deeds += [(wording.ANALYSE_AGAIN, "Analyse the highlighted ESIA report again from the start, against "
                           "the ticked laws. Rarely needed: an ESIA is analysed again by itself when its file changes.",
                           self.analyse_again, True, False)]
            deeds += [(wording.REMOVE, f"Remove the highlighted document: its file is moved to the {TRASH} and it is "
                       "taken off the list. You are asked to confirm first.", lambda k=kind: self.remove(k), True, True)]
            self._deeds[kind], self._doc_buttons[kind] = deeds, []
            for text, tip, deed, locked, shown in deeds:
                if not shown:
                    continue
                b = QPushButton(text)
                b.setToolTip(tip)
                b.clicked.connect(lambda _=False, d=deed: d())
                row.addWidget(b)
                self._doc_buttons[kind].append((b, tip, locked, deed is deeds[0][2]))     # the first shows what was read
                if locked:
                    self._locked.append(b)
            tree.remove_wanted.connect(lambda k=kind: self.remove(k))
            tree.currentItemChanged.connect(lambda *_: self._highlight_changed())
            tree.setContextMenuPolicy(Qt.CustomContextMenu)
            tree.customContextMenuRequested.connect(lambda pos, k=kind: self._doc_menu(k, pos))
            v.addLayout(row)
            split.addWidget(box)
        lay.addWidget(split, 1)
        foot = QHBoxLayout()
        # The folders are watched, so nothing has to be pressed for a new file. The button is in
        # sight only when the lists wait for the user's yes: a file with results is gone or replaced.
        self.b_rescan = b = QPushButton(wording.RESCAN)
        b.setToolTip(wording.RESCAN_TIP)
        b.clicked.connect(lambda _=False: self.rescan())
        b.hide()
        foot.addWidget(b)
        self.b_demo = QPushButton(wording.DEMO_ADD)             # in sight only while there is no document (see refresh)
        self.b_demo.setToolTip(wording.DEMO_TIP)
        self.b_demo.clicked.connect(lambda _=False: self.add_demo())
        foot.addWidget(self.b_demo)
        self.b_clear = QPushButton(wording.REMOVE_ALL)          # in sight only while there are documents: to start afresh
        self.b_clear.setToolTip(wording.REMOVE_ALL_TIP)
        self.b_clear.clicked.connect(lambda _=False: self.remove_all())
        foot.addWidget(self.b_clear)
        self.folder_note = QLabel("", objectName="caption")     # what happened when files changed outside GRETA
        self.folder_note.setWordWrap(True)
        foot.addWidget(self.folder_note, 1)
        lay.addLayout(foot)
        self._locked += [b, self.b_demo, self.b_clear]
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
        self._highlight_changed()

    def _why_not(self, kind, locked: bool, view: bool) -> str:
        """Why a deed cannot be done with the highlighted document now ("" = it can): no document
        is highlighted, an analysis is running, or nothing has been read from it yet. The answer
        is what the button says when the mouse rests on it, so it tells what to do."""
        item = self.trees[kind].currentItem()
        if item is None:
            return wording.NO_DOCUMENT_TIP
        if locked and self._busy:
            return "Not available while an analysis is running."
        table = "requirements" if kind == "regulation" else "commitments"
        if view and not self.con.execute(f"SELECT 1 FROM {table} WHERE doc_id=? LIMIT 1",
                                         (item.data(0, Qt.UserRole),)).fetchone():
            return wording.NOT_READ[kind][1]
        return ""

    def _highlight_changed(self):
        """The buttons for one document act on the highlighted one. A button that cannot be used
        is off, and says why."""
        for kind, buttons in self._doc_buttons.items():
            for b, tip, locked, view in buttons:
                why = self._why_not(kind, locked, view)
                b.setEnabled(not why)
                b.setToolTip(why or tip)

    def _doc_menu(self, kind, pos):
        """A right-click on a document: everything that can be done with that one document."""
        tree = self.trees[kind]
        item = tree.itemAt(pos)
        if item is None:
            return
        tree.setCurrentItem(item)
        menu = QMenu(tree)
        menu.setToolTipsVisible(True)
        for n, (text, tip, deed, locked, _shown) in enumerate(self._deeds[kind]):
            why = self._why_not(kind, locked, view=n == 0)
            act = menu.addAction(text)
            act.setToolTip(why or tip)
            act.setEnabled(not why)
            act.triggered.connect(lambda _=False, d=deed: d())
        menu.exec(tree.viewport().mapToGlobal(pos))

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
            QMessageBox.information(self, *wording.NOT_READ[kind])      # a double-click on the document comes here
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
        activity.note(wording.log_standing(doc["title"], other == config.GUIDANCE))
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

    def remove_all(self):
        """Start afresh: every document's file goes to the Trash, and its row and everything read
        from it go from the database, as `remove` does for one. Settings, instructions, the log and
        written reports stay. A file that cannot be moved stays listed; nothing is deleted for good."""
        if self._busy or pipeline.RunLock().in_use():
            QMessageBox.information(self, wording.REMOVE_ALL_TITLE, wording.REMOVE_ALL_RUNNING)
            return
        docs = dbm.documents(self.con)
        if not docs:
            return
        laws = sum(d["kind"] == "regulation" for d in docs)
        read = any(dbm.removal_effects(self.con, d["id"])[0] for d in docs)
        if QMessageBox.question(self, wording.REMOVE_ALL_TITLE,
                                wording.remove_all_question(laws, len(docs) - laws, read, TRASH),
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        left, stuck, gone = 0, 0, set()
        for d in docs:
            path = dbm.doc_abspath(d["relpath"])
            if path.is_file() and not move_to_trash(path):
                left += 1                       # stays listed, with what was read from it
                continue
            try:
                dbm.remove_document(self.con, d["id"])
            except sqlite3.OperationalError:    # the file is gone: Rescan takes the row, and asks first
                self.con.rollback()
                self.b_rescan.show()
                stuck += 1
            gone.add(d["relpath"])
        if self._fingerprint is not None:       # these files are no news to the folder watch
            self._fingerprint = tuple(f for f in self._fingerprint if f[0] not in gone)
        said = wording.removed_all_note(len(docs), left, TRASH, stuck)
        self.folder_note.setText(said)
        activity.note(said if left or stuck else wording.log_removed_all(laws, len(docs) - laws))
        self.refresh()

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
            self.b_rescan.show()
            QMessageBox.information(self, "Busy", "GRETA is writing results right now. Press Rescan folders in a "
                                    "moment to take the document off the list.")
            return
        # Only this file is no news to the folder watch; other changes in the folders still are.
        if self._fingerprint is not None:
            self._fingerprint = tuple(f for f in self._fingerprint if f[0] != doc["relpath"])
        self.folder_note.setText(wording.removed_note(doc["title"], there, trashed, TRASH))
        activity.note(wording.log_removed(doc["title"]))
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
            activity.note(wording.LOG_DEMO)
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
            activity.note(wording.log_added(len(paths), kind == "regulation"))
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
                self.folder_note.setText(wording.FOLDERS_GONE)
                self.b_rescan.show()             # the lists still wait for a yes
                self.refresh()
                return
        self._fingerprint = dbm.folder_fingerprint()
        counts = self._counts(dbm.scan_folders(self.con))
        self.folder_note.setText(wording.folders_note(*counts))
        activity.note(wording.log_folders(*counts))
        self.b_rescan.hide()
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
            self.b_rescan.show()
            return
        self._fingerprint = now
        counts = self._counts(dbm.scan_folders(self.con))
        self.folder_note.setText(wording.folders_note(*counts))
        activity.note(wording.log_folders(*counts, by_itself=True))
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
        listed = bool(dbm.documents(self.con))
        self.b_demo.setVisible(not listed)      # never beside documents of the user's own
        self.b_clear.setVisible(listed)
        self._highlight_changed()
        self.refresh_status()
        self.changed.emit()

    def refresh_status(self):
        """Rewrite the columns and tooltips, the boxes in the heads of the lists, the caption and
        the next step. Safe to call while an analysis runs: the lists are not rebuilt and nothing
        is re-estimated."""
        was, self._loading = self._loading, True          # setText fires itemChanged
        seen = {}                                         # kind → (listed, ticked, ticked but not ready)
        for kind, tree in self.trees.items():
            docs = {d["id"]: d for d in dbm.documents(self.con, kind)}
            ticked = not_ready = 0
            for i in range(tree.topLevelItemCount()):
                it = tree.topLevelItem(i)
                d = docs.get(it.data(0, Qt.UserRole))
                if d is None:
                    continue
                bad = bool(d["scanned"])
                text, done = doc_state(self.con, d, kind)
                if kind == "regulation":
                    it.setText(3, wording.STANDING_SHORT[d["standing"] or config.LAW])
                    it.setToolTip(3, wording.STANDING_TIP)
                    it.setToolTip(2, "" if bad else " ".join(x for x in (
                        wording.LAW_TIP["ready" if done else "other"], self._reading_tip(d)) if x))
                    if d["selected"] and not bad:
                        ticked += 1
                        not_ready += not done
                else:
                    it.setToolTip(2, "" if bad else self._reading_tip(d))
                    ticked += bool(d["selected"] and not bad)
                it.setText(1, str(d["pages"] or ""))
                it.setText(2, text)
                it.setForeground(2, QColor(theme.TEXT if done and not bad else theme.MUTED))
            if kind == "regulation":
                self.captions[kind].setText(wording.laws_caption(tree.topLevelItemCount(), ticked, not_ready))
            listed = tree.topLevelItemCount()
            self.tick_all[kind].show_ticked(listed, sum(tree.topLevelItem(i).checkState(0) == Qt.Checked
                                                        for i in range(listed)))
            seen[kind] = (listed, ticked, not_ready)
        self.next.show_step(wording.next_documents(*seen["regulation"], *seen["eia"][:2]))
        self._loading = was
        self._highlight_changed()             # a law that has just been read can be looked at

    def _reading_tip(self, d) -> str:
        """How the pages of a document were read: scanned pages, pages left out, a law that
        is a scan. Kept per file, because working it out means opening the stored text."""
        who = pdf_text.scan_reader()
        key = (d["sha"], who["tag"], pdf_text.reading_stamp(d["sha"] or ""))
        if key not in self._tips:
            r = pdf_text.reading(pdf_text.page_states(d["relpath"], d["sha"]), who["name"])
            scan = wording.SCAN_TIP if r["pages"] and r["scan"] >= 0.5 * r["pages"] else ""
            flag = wording.poor_reading(d["title"], r)
            self._tips[key] = " ".join(x for x in (flag, scan, wording.reading_tip(r)) if x)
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
    The table opens as three lines, the two parts and what they come to; a click on the line
    of a part shows its steps. Under it, “What to run” holds a box for each part with its
    documents and their ticks (those of the Documents tab). "Run analysis" and "Stop" stand at
    the top, beside the box that says what the tab is for. "Run analysis" does what is ticked;
    with “Analyse the ESIA reports” unticked it prepares the laws alone and needs no ESIA. The
    two ticks beside the button have what is done already done again: the table then shows what
    that takes, and the run asks before it starts."""
    finished = Signal()
    running = Signal(bool)
    stopping = Signal()                  # Stop was pressed: the run is ending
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
        self._open: set[str] = set()         # the parts of the table whose steps are shown: "law", "esia"
        self._kept_shut: set[str] = set()    # parts folded by hand during the run that goes on: not opened by it
        self._bands: dict[int, str] = {}     # row of the table → the part it is the line of
        # The tab scrolls when the window is lower than what it holds (both parts of the table
        # open, and the lists of “What to run”): nothing is drawn over anything else. “Next step”
        # stays in sight at the foot, outside what scrolls.
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        outer.addWidget(scroll, 1)
        self._outer = outer
        page = QWidget()
        scroll.setWidget(page)
        lay = QVBoxLayout(page)
        box = PageBox(wording.PAGE_ANALYSIS[0], *map(esc, wording.PAGE_ANALYSIS[1:]))
        self.sel_label = Wrapped()                       # what is ticked: the last line of the box
        self.sel_label.setTextFormat(Qt.RichText)        # the line has no tags when nothing is ticked
        box.under(self.sel_label)
        top = QHBoxLayout()                              # the box of the tab, and beside it what starts and stops a run
        top.setSpacing(10)
        top.addWidget(box, 1)
        top.addWidget(self._run_box())
        lay.addLayout(top)
        self.status = box = QGroupBox(wording.STATUS_TITLE)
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
        # Three lines until a part is opened: the two parts and what they come to. A click on the
        # line of a part shows its steps, and another hides them.
        self.table.setMouseTracking(True)
        self.table.cellClicked.connect(self._band_clicked)
        self.table.cellEntered.connect(self._over_cell)
        self.table.setRowCount(3)               # until the first estimate arrives
        self._fit_table()
        v.addWidget(self.table)
        self.total_label = Wrapped()            # what a run will cost (when a part is open), and warnings
        self.total_label.hide()
        v.addWidget(self.total_label)
        lay.addWidget(box)
        # What to run: a box for each part, and under it
        # the documents with their ticks (the same ticks as on the Documents tab). Analysing an ESIA
        # needs prepared laws, so the box of the laws is held on while the ESIAs are ticked.
        self.choice = QGroupBox(wording.RUN_TITLE)
        cv = QVBoxLayout(self.choice)
        cols = QHBoxLayout()
        self.part: dict[str, QCheckBox] = {}
        self.pick: dict[str, QTreeWidget] = {}
        self._filling = False
        for kind in ("regulation", "eia"):
            col = QVBoxLayout()
            box = QCheckBox(wording.PART[kind])
            box.setChecked(True)
            box.setToolTip(wording.PART_TIP[kind])
            box.toggled.connect(lambda _on: self._parts_changed())
            tree = QTreeWidget()
            tree.setColumnCount(2)
            tree.setHeaderLabels(wording.RUN_COLUMNS[kind])
            tree.setRootIsDecorated(False)
            tree.setUniformRowHeights(True)
            tree.header().setStretchLastSection(False)
            tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
            tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            tree.setMaximumHeight(120)                  # about four documents; more scroll
            tree.itemChanged.connect(self._pick_changed)
            col.addWidget(box)
            col.addWidget(tree)
            cols.addLayout(col, 1)
            self.part[kind], self.pick[kind] = box, tree
        cv.addLayout(cols)
        lay.addWidget(self.choice)
        self.outcome = Outcome()                # shown when a run has ended, in place of the two below
        lay.addWidget(self.outcome)
        self.step_label = QLabel("Idle")
        self.bar = QProgressBar()               # the whole run, in per cent of the time: it fills once and
        self.bar.setRange(0, 100)               # does not start over for each document or step
        self.bar.setTextVisible(False)          # the last line of the table and the header say the figure
        lay.addWidget(self.step_label)
        lay.addWidget(self.bar)
        # The log (greta.activity): what the user has done and what GRETA has done, with the time.
        # It is written wherever something happens and shown here only, the newest line last; it
        # rolls, so the oldest lines leave the window (they stay in the file).
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QPlainTextEdit.NoWrap)       # one event, one line
        self.log.setMaximumBlockCount(1000)
        self.log.setToolTip(wording.LOG_TIP)
        self.log.setMinimumHeight(44)           # gives way first when the window is short
        self.log.setPlainText("\n".join(activity.tail()))
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        # A line over the log is a switch, as the parts of the table are: the log is hidden until it
        # is asked for, and the line then says what happened last, so nothing passes unseen.
        self.log_head = QPushButton()
        self.log_head.setFlat(True)
        self.log_head.setIconSize(QSize(14, 14))
        self.log_head.setCursor(Qt.PointingHandCursor)
        self.log_head.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)   # as wide as the tab, whatever the line says
        self.log_head.setStyleSheet("QPushButton { text-align: left; padding: 2px 4px; border: none; }")
        self.log_head.clicked.connect(lambda _=False: self._show_log(not self.log.isVisible()))
        self._log_last = activity.tail()[-1] if activity.tail() else ""
        self._lines = LogLines(self)            # a line may come from the thread of a run: it crosses over as a signal
        self._lines.line.connect(self.log.appendPlainText, Qt.QueuedConnection)    # in the order they were written, whichever thread wrote them
        self._lines.line.connect(self._log_line, Qt.QueuedConnection)
        activity.listen(self._lines.line.emit)
        lay.addWidget(self.log_head)
        lay.addWidget(self.log, 1000)
        lay.addStretch(1)                       # takes the room the log leaves when it is hidden
        self._show_log(False)
        self.next = NextStep()
        nl = QHBoxLayout()                      # the same margins as the page above it
        m = lay.contentsMargins()
        nl.setContentsMargins(m.left(), 0, m.right(), m.bottom())
        nl.addWidget(self.next)
        self._outer.addLayout(nl)
        self._est_current = False               # is self._est the estimate for what is ticked now?
        self._step, self._t0 = None, 0.0
        self._count = pipeline.CallCount()      # the calls answered for the document in progress, over the rounds of its step
        docs.changed.connect(self._selection_changed)
        self._est_timer = QTimer(singleShot=True, interval=600)
        self._est_timer.timeout.connect(self.update_estimate)
        self._look_again = QTimer(self, interval=self.LOOK_EVERY)       # what changed unseen is found all the same
        self._look_again.timeout.connect(self._refresh_unasked)
        self._look_again.start()
        self._spin_row, self._spin_frame = None, 0   # the row of the step that is running, and the wheel's turn
        self._spin = QTimer(self, interval=90)
        self._spin.timeout.connect(self._turn)
        self._selection_changed()

    LOOK_EVERY = 30_000                  # milliseconds between two looks at the table that nobody asked for

    def _run_box(self) -> QFrame:
        """What starts and stops a run, with the two ticks for doing again what is done."""
        frame = QFrame(objectName="pageBox")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 8, 10, 8)
        row.setSpacing(10)
        ticks = QVBoxLayout()
        ticks.setSpacing(4)
        self.redo: dict[str, QCheckBox] = {}
        for kind in ("regulation", "eia"):
            tick = QCheckBox(wording.REDO[kind])
            tick.setToolTip(wording.REDO_TIP[kind])
            tick.toggled.connect(lambda _on: self._redo_changed())
            ticks.addWidget(tick)
            self.redo[kind] = tick
        row.addLayout(ticks)
        row.addSpacing(8)
        self.btn_run = QPushButton("▶  Run analysis")
        self.btn_run.setProperty("primary", True)
        self.btn_run.setToolTip(wording.RUN_TIP)
        self.btn_run.clicked.connect(lambda _=False: self.run_pressed())
        self.btn_cancel = QPushButton(wording.STOP, objectName="stopButton")
        self.btn_cancel.setToolTip(wording.STOP_TIP)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(lambda _=False: self.cancel())
        row.addWidget(self.btn_run)
        row.addWidget(self.btn_cancel)
        return frame

    def redo_chosen(self) -> tuple[bool, bool]:
        """(read the laws again, analyse the ESIA reports again) as ticked, for the parts that run."""
        return tuple(self.redo[k].isChecked() and self.part[k].isChecked() for k in ("regulation", "eia"))

    def _redo_changed(self):
        self._updating()
        self._est_current = False
        self._update_next()
        self._est_timer.start()

    def run_pressed(self):
        laws_again, esias_again = self.redo_chosen()
        self.start(laws_only=not self.part["eia"].isChecked(), reread=laws_again, force=esias_again)

    def _refresh_unasked(self):
        """The table is worked out again now and then, quietly: only while the tab is in sight and
        nothing else is working it out."""
        if self.isVisible() and not self._running and not self._est_timer.isActive():
            self.update_estimate(quiet=True)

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
        self._fill_lists()
        self._updating()
        self._est_current = False
        self._update_buttons()
        self._update_next()
        self._est_timer.start()

    # ------------------------------------------------------------ what to run
    def _fill_lists(self):
        """The two lists of “What to run” from the database: every document, its tick and its status."""
        self._filling = True                    # setCheckState fires itemChanged
        for kind, tree in self.pick.items():
            top = tree.verticalScrollBar().value()
            tree.clear()
            for d in dbm.documents(self.con, kind):
                text, done = doc_state(self.con, d, kind)
                it = QTreeWidgetItem([d["title"], text])
                it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Checked if d["selected"] else Qt.Unchecked)
                it.setData(0, Qt.UserRole, d["id"])
                it.setToolTip(0, d["title"])
                it.setForeground(1, QColor(theme.TEXT if done and not d["scanned"] else theme.MUTED))
                tree.addTopLevelItem(it)
            tree.verticalScrollBar().setValue(top)
        self._filling = False

    def _pick_changed(self, item, _col):
        """A document ticked or unticked here is ticked or unticked on the Documents tab too."""
        if self._filling:
            return
        on = item.checkState(0) == Qt.Checked
        if not self.docs._select(item.data(0, Qt.UserRole), on):
            self._filling = True
            item.setCheckState(0, Qt.Unchecked if on else Qt.Checked)
            self._filling = False
            return
        QTimer.singleShot(0, self.docs.refresh)  # both tabs from the database; not from inside the list's own signal

    def _parts_changed(self):
        """The box of the laws is held on while the ESIAs are ticked: an ESIA is compared with prepared laws."""
        esias = self.part["eia"].isChecked()
        if esias and not self.part["regulation"].isChecked():
            self.part["regulation"].blockSignals(True)
            self.part["regulation"].setChecked(True)
            self.part["regulation"].blockSignals(False)
        self.part["regulation"].setToolTip(wording.PART_LAWS_HELD if esias else wording.PART_TIP["regulation"])
        self._update_buttons()
        self._update_next()
        self._est_current = False
        self._est_timer.start()

    def _chosen(self) -> tuple[list[int], list[int]]:
        """(laws, ESIA reports) a press on “Run analysis” would run: the ticked ones, and no ESIA
        when “Analyse the ESIA reports” is not ticked."""
        e = self.docs.selected("eia") if self.part["eia"].isChecked() else []
        return self.docs.selected("regulation"), e

    def _update_next(self):
        """The foot of the tab: press Run, wait, or go on to the results."""
        laws, ready, esias, _bad = self._counts()
        if not self.part["eia"].isChecked():
            esias = 0
        todo = self._est.esias_todo if self._est is not None and self._est_current else None
        self.next.show_step(wording.next_analysis(laws, ready, esias, todo, self._running, self._laws_only))

    def _update_buttons(self):
        idle, esias = not self._running, self.part["eia"].isChecked()
        self.part["eia"].setEnabled(idle)
        self.part["regulation"].setEnabled(idle and not esias)
        self.pick["regulation"].setEnabled(idle and self.part["regulation"].isChecked())
        self.pick["eia"].setEnabled(idle and esias)
        for tree in self.pick.values():       # while a run goes on its documents are fixed: the table has the room
            tree.setVisible(idle)
        anything = esias or self.part["regulation"].isChecked()
        self.btn_run.setEnabled(idle and anything)
        self.btn_run.setToolTip(wording.RUN_TIP if anything else wording.NOTHING_TO_RUN)
        for kind, tick in self.redo.items():
            tick.setEnabled(idle and self.part[kind].isChecked())
            tick.setToolTip(wording.REDO_TIP[kind] if self.part[kind].isChecked() else wording.redo_part_off(kind))
        self.btn_cancel.setEnabled(self._running and not (self.worker and self.worker.cancel.is_set()))
        if not self._running:
            self.btn_cancel.setText(wording.STOP)

    # ------------------------------------------------------------------ estimate
    def estimate_soon(self):
        """Work the table out again, after a moment: changes that follow each other closely (parts
        being moved about on the Reporting setup tab) are answered once."""
        self._updating()
        self._est_current = False
        self._est_timer.start()

    def update_estimate(self, quiet: bool = False):
        """Work the table out again, in a background thread. `quiet`: without saying so."""
        if self._ethread is not None and self._ethread.isRunning():
            self._est_pending = True      # one at a time; re-run when it returns
            return
        r, e = self._chosen()
        if self._running and self.worker is not None:   # the table follows the run that goes on, whatever is ticked
            r, e = self.worker.reg_ids, self.worker.eia_ids
        # What the run that is going on does from the start is asked of the model anew: stored
        # answers are then not "kept", and the table counts the work.
        on = self._running and self.worker is not None
        if on:
            again = pipeline.steps_again(self.worker.force, self.worker.laws_only, self.worker.reread_laws)
        else:                                          # what a press on Run would do again, as ticked
            laws_again, esias_again = self.redo_chosen()
            again = pipeline.steps_again(esias_again, False, laws_again)
        if not quiet:
            self._updating()
        self._ethread = QThread()
        self._eworker = EstimateWorker(r, e, again, on)
        self._asked_again = set(again) if on else set()
        self._eworker.moveToThread(self._ethread)
        self._ethread.started.connect(self._eworker.run)
        self._eworker.ready.connect(self._show_estimate)
        self._eworker.failed.connect(self._estimate_failed)
        for sig in (self._eworker.ready, self._eworker.failed):
            sig.connect(self._ethread.quit)
        self._ethread.finished.connect(self._estimate_finished)
        self._ethread.start()

    def _updating(self, on: bool = True):
        """Said after the title of the table, where it moves nothing, while the table is worked out."""
        self.status.setTitle(wording.STATUS_TITLE + (f" · {wording.STATUS_UPDATING}" if on else ""))

    def _estimate_failed(self, message: str):
        self._updating(False)
        self.total_label.setText(f"Estimate failed: {esc(message)}")
        self.total_label.show()

    def _fit_table(self):
        """Every row in sight and nothing more: the table is as tall as its lines."""
        t = self.table
        t.setFixedHeight(t.horizontalHeader().height() + t.verticalHeader().length() + 2 * t.frameWidth() + 2)

    def _band_clicked(self, row: int, _col: int):
        """A click on the line of a part shows its steps, or hides them."""
        kind = self._bands.get(row)
        if kind:
            if self._running:                   # folded by hand while a run goes on: it stays so until the run ends
                (self._kept_shut.add if kind in self._open else self._kept_shut.discard)(kind)
            self._open ^= {kind}
            self._render_estimate()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._log_line("")                      # the newest line is cut to the width there is

    def _show_log(self, on: bool):
        """Show the whole log, or hide it and let the line over it say what happened last."""
        self.log.setVisible(on)
        if on:
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
        self._log_line(self._log_last)

    def _log_line(self, line: str):
        """The line over the log: its name, and while it is hidden the newest line in it."""
        self._log_last = line or self._log_last
        shown = self.log.isVisible()
        last = " ".join(self._log_last.split())
        text = wording.LOG_HEAD if shown or not last else f"{wording.LOG_HEAD}   ·   {last}"
        width = max(200, self.width() - 90)     # the tab's width: the line's own is not settled until it is shown
        self.log_head.setText(self.log_head.fontMetrics().elidedText(text, Qt.ElideRight, width))
        self.log_head.setIcon(mark("minus" if shown else "plus"))
        self.log_head.setToolTip(wording.LOG_HIDE if shown else f"{wording.LOG_SHOW}\n\n{wording.LOG_TIP}")

    def _turn(self):
        """One turn of the wheel before the step that is running; nothing else in the table is drawn anew."""
        it = self.table.item(self._spin_row, 0) if self._spin_row is not None else None
        if it is None:
            self._spin.stop()
            return
        self._spin_frame = (self._spin_frame + 1) % SPIN_FRAMES
        it.setIcon(spinner(self._spin_frame))

    def _over_cell(self, row: int, _col: int):
        if row in self._bands:
            self.table.viewport().setCursor(Qt.PointingHandCursor)
        else:
            self.table.viewport().unsetCursor()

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

        calls = sum(n for k, (n, _) in left.items() if steps[k].unit == "model call")
        pages = sum(n for k, (n, _) in left.items() if steps[k].unit == "page")
        secs = sum(t for _, t in left.values())
        gone = time.time() - self._run_t0
        percent = round(100 * gone / (gone + secs)) if self._running and gone + secs > 0 else None
        total = wording.total_state(calls, any(s.approx and left[s.step][0] for s in est.steps),
                                    kept_only=any(work.values()), percent=percent, pages=pages)
        rows, self._bands = [], {}
        for kind, title, state, keys in (
                ("law", wording.LAW_BAND, wording.law_band_state(est.laws_total, est.laws_ready), pipeline.TABLE_LAW),
                ("esia", wording.ESIA_BAND, wording.esia_band_state(est.esias_total, est.esias_todo), pipeline.TABLE_ESIA)):
            if kind not in self._open and r is not None and r["step"] in keys:
                state = wording.band_now(state, pipeline.STEP_LABELS[r["step"]])     # the steps are hidden: name the one running
            self._bands[len(rows)] = kind
            rows.append(band(kind, title, state, keys))
            if kind in self._open:
                rows += [steps[k] for k in keys if k in steps]
        rows.append(band("all", wording.TOTAL_BAND, total, pipeline.TABLE_STEPS))
        self.table.clearSpans()
        self.table.clearContents()
        self.table.setRowCount(len(rows))
        self._spin_row = None
        self._fit_table()                    # every row visible, no scrolling
        for i, s in enumerate(rows):
            tips, sign, live = [""] * 4, None, False
            if isinstance(s, tuple):         # a part: title | state (two columns) | subtotal
                kind, title, state, time_ = s
                vals = [title, state, "", time_]
                self.table.setSpan(i, 1, 1, 2)
                sign = "" if kind == "all" else "minus" if kind in self._open else "plus"
                if kind != "all":
                    tips[0] = f"{title}\n{wording.BAND_HIDE if kind in self._open else wording.BAND_SHOW}"
            else:                            # a step: what is done and found | what is left | how long that takes
                n, t = left[s.step]
                live = r is not None and r["step"] == s.step
                done, tips[1] = wording.step_done(s.step, s.done, s.of, s.found)
                if live:                     # the step that is running: how far the document in progress has come
                    done = wording.step_running(s.done, s.of, s.step in pipeline.TABLE_LAW, r["done"], r["total"],
                                                s.step in pipeline.SEVERAL_ROUNDS, s.unit)
                    todo, tips[2] = wording.step_left(n, 0, s.approx, s.unit)
                else:
                    todo, tips[2] = wording.step_left(s.calls, s.cached, s.approx, s.unit)
                sign = "run" if live else "done" if s.of and s.done == s.of and not s.calls else ""
                vals = ["     " + pipeline.STEP_LABELS[s.step], done, todo,
                        wording.step_time(fmt(t) if t >= 1 else "", n if live else s.calls, s.approx)]
            for j, val in enumerate(vals):
                it = QTableWidgetItem(val)
                it.setToolTip(tips[j] or (val if j < 2 else ""))      # a narrow window cuts the sentence short
                if j == 0 and sign == "run":
                    self._spin_row = i
                    it.setIcon(spinner(self._spin_frame))
                elif j == 0 and sign is not None:
                    it.setIcon(mark(sign))
                if isinstance(s, tuple) or live:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                if isinstance(s, tuple):
                    it.setBackground(QColor(theme.PRIMARY_SOFT))
                    it.setForeground(QColor(theme.PRIMARY_DARK))
                self.table.setItem(i, j, it)
        if self._spin_row is None:
            self._spin.stop()
        elif not self._spin.isActive():
            self._spin.start()
        # Under the table: what a run will cost, in words, for the one who has opened a part
        # to see the steps; the three lines say the same in figures. Warnings are always shown.
        # While a run goes on the cost is left out: “Run analysis” cannot be pressed, and its
        # figures are those of the last look at the whole, which the table has counted down since
        # (the sentence said "5 min" under a table that said "4 min").
        notes = []
        if self._open:
            txt = "" if self._running else wording.first_sentence(
                est.laws_total, est.laws_ready, est.esias_total, est.esias_todo,
                fmt(est.law_seconds), fmt(est.esia_seconds), fmt(est.seconds))
            if est.seconds:                  # how the times were arrived at: only when there are times
                txt = (txt + " " + wording.rest_of_estimate(est.measured)).strip()
            if txt:
                notes.append(txt)
        if est.warnings:
            notes.append("<span style='color:#B58900'>" + "<br>".join("⚠ " + esc(w) for w in est.warnings) + "</span>")
        self.total_label.setText("<br>".join(notes))
        self.total_label.setVisible(bool(notes))
        self._updating(not self._est_current)
        if percent is not None:
            self.bar.setValue(percent)           # the same figure in the bar, in the last line and in the header
            self.state.emit(f"▶  Analysis running · {percent} % done")

    # ----------------------------------------------------------------------- run
    def start(self, laws_only: bool = False, only_law: int | None = None, only_esia: int | None = None,
              reread: bool = False, force: bool = False):
        """Run analysis (both parts, or the laws alone: `laws_only`), read one law again (`only_law`), or analyse
        one ESIA again against the ticked laws (`only_esia`). With the ticks beside “Run analysis”: the
        ticked laws read from the start (`reread`), every step for the ticked ESIA reports done again
        (`force`), or both; the run asks first."""
        if self._running:
            return
        r, e = self.docs.selected("regulation"), self.docs.selected("eia")
        if only_law is not None:               # "Read again…" on the Documents tab: confirmed there
            r, e, laws_only, force, reread = [only_law], [], True, False, True
        elif only_esia is not None:            # "Analyse again…" on the Documents tab: confirmed there
            e, laws_only, force, reread = [only_esia], False, True, False
        elif laws_only:
            e, force = [], False
        asked_by_tick = (reread and only_law is None) or (force and only_esia is None)
        if not r:
            QMessageBox.information(self, "No law ticked", "Tick at least one law under “Prepare the laws”. "
                                    "An ESIA is always analysed against the ticked laws.")
            return
        if not laws_only and not e:
            QMessageBox.information(self, "No ESIA report ticked",
                                    "Tick at least one ESIA report under “Analyse the ESIA reports”. To read the "
                                    "ticked laws now and add ESIA reports later, untick “Analyse the ESIA reports”.")
            return
        if not config.model_for(config.load_settings(), "extract"):
            QMessageBox.warning(self, "No model", "Choose a model on the Settings tab first.")
            return
        if force and only_esia is None:
            if QMessageBox.question(self, wording.ESIAS_AGAIN,
                                    wording.reanalyse_ticked_question(len(e), len(r), laws_again=reread,
                                                                      others=self._analysed_against(r, e) if reread else 0),
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        elif reread and only_law is None and not self._confirm_reread(r, now=bool(e)):
            return
        if asked_by_tick:                       # done once: the next press does what is not done, as usual
            for tick in self.redo.values():
                tick.setChecked(False)
        activity.note(wording.log_started(laws_only, len(r), len(e), reread, force), activity.STARTED)
        self._laws_only = laws_only
        self._thread = QThread()
        # whether each report is written as a PDF at the end is a setting (Settings, under the report)
        self.worker = Worker(r, e, force, config.load_settings()["report"]["pdf_after_run"], laws_only, reread)
        self.worker.moveToThread(self._thread)
        self._thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._progress)
        self.worker.log.connect(lambda message: activity.note(message))     # what the run tells of goes into the log
        self.worker.done.connect(self._done)
        self._step = self._run = None
        self._kept_shut = set()                # the parts folded by hand during this run
        self._count = pipeline.CallCount()
        self._run_t0 = time.time()
        self.outcome.hide()
        for w in (self.step_label, self.bar):
            w.show()
        self.bar.setValue(0)
        self._set_running(True)
        self.step_label.setText("Starting…")
        self.state.emit("▶  Analysis running")
        self._thread.start()

    def _analysed_against(self, law_ids: list[int], but: list[int] = ()) -> int:
        """How many ESIA reports, apart from those in `but`, have results that rest on these laws."""
        q = ",".join("?" * len(law_ids))
        used = self.con.execute(f"SELECT DISTINCT a.eia_id FROM applicability a JOIN requirements r "
                                f"ON r.id=a.req_id WHERE r.doc_id IN ({q})", law_ids).fetchall()
        return len({row[0] for row in used} - set(but))

    def _confirm_reread(self, law_ids: list[int], now: bool = False) -> bool:
        """`now`: the ticked ESIA reports are analysed in the same run."""
        return QMessageBox.question(self, wording.LAWS_AGAIN,
                                    wording.reread_question(len(law_ids), self._analysed_against(law_ids), now),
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
            self.btn_cancel.setText(wording.STOPPING)
            self.stopping.emit()
            self.step_label.setText(wording.STOPPING_LINE)
            activity.note(wording.LOG_CANCEL)

    def _progress(self, step, done, total, label):
        # A step may ask about one document in several rounds, each counting from nought. The
        # table counts the document's calls over all of them; the line above the bar says which
        # round it is and how far that one has come.
        another, answered, of = self._count.take(step, label, done, total)
        new = (step, label) != self._step
        if new:
            self._step, self._t0 = (step, label), time.time()
            # The part the run has come to is opened, so that its step is seen with the wheel and
            # what is left of it; unless it was folded by hand during this run.
            part = "law" if step in pipeline.TABLE_LAW else "esia" if step in pipeline.TABLE_ESIA else None
            if part and part not in self._kept_shut:
                self._open.add(part)
        if another:
            self.docs.refresh_status()         # laws turn "Ready" one by one while a long run goes on
            self._fill_lists()                 # … here too
            self._est_timer.start()            # … and the table above is worked out again for this document
        # Between two such looks the table counts down by itself with every call that comes back.
        self._run = {"step": step, "done": answered, "total": of,
                     "at": None if another or self._run is None else self._run["at"]}
        if new or done >= total or time.time() - self._drawn > 0.25:      # stored answers come back by the hundred
            self._render_estimate()
        eta = ""
        if done and total > done:               # of a round, where the document has several: not of the document
            eta = (f" — about {pipeline.fmt_duration((time.time() - self._t0) / done * (total - done))} left"
                   + ("" if step in pipeline.SEVERAL_ROUNDS else " for this document"))
        part = "Preparing the laws" if step in pipeline.TABLE_LAW else "Analysing the ESIAs"
        what = " pages" if step in pipeline.SCAN_STEPS and not pdf_text.read_by() else ""
        text = f"{part} · {pipeline.STEP_LABELS.get(step, step)} · {label}: {done}/{total}{what}{eta}"
        if not (self.worker and self.worker.cancel.is_set()):
            self.step_label.setText(text)          # the bar is the whole run: `_render_estimate` moves it

    def _done(self, err, outcome):
        self._thread.quit()
        self._thread.wait()
        self._run = None
        self._set_running(False)
        self._render_estimate()                 # no step is running any more: no wheel, no bold line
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
        activity.note(rest, activity.ERROR if err else "")      # how long it took and what came of it
        if err:
            QMessageBox.warning(self, "Analysis stopped", err)
        self.docs.refresh_status()
        self.finished.emit()
        self._selection_changed()              # new counts, new estimate


# ----------------------------------------------------------------- results
def rows_for_clipboard(headings: list[str], rows: list[list[str]]) -> tuple[str, str]:
    """Rows of a table as they are put on the clipboard, in two forms at once: plain text with
    a tab between the cells and one line to a row, and an HTML table. What receives them takes
    the one it can use: a spreadsheet or a word processor makes a table, a plain editor gets text."""
    flat = lambda cell: " ".join(str(cell).split())               # a line break or a tab inside a cell would break the row
    lines = ["\t".join(map(flat, row)) for row in [headings] + rows]
    cells = lambda row, tag: "".join(f"<{tag}>{esc(str(c)).replace(chr(10), '<br>')}</{tag}>" for c in row)
    table = ("<table border=\"1\" cellspacing=\"0\" cellpadding=\"4\"><thead><tr>" + cells(headings, "th") + "</tr></thead><tbody>"
             + "".join(f"<tr>{cells(row, 'td')}</tr>" for row in rows) + "</tbody></table>")
    return "\n".join(lines), table


class ResultsTab(QWidget):
    def __init__(self, con):
        super().__init__()
        self.con = con
        lay = QVBoxLayout(self)
        copy_key = QKeySequence(QKeySequence.Copy).toString(QKeySequence.NativeText)
        lay.addWidget(PageBox(wording.PAGE_RESULTS[0], esc(wording.PAGE_RESULTS[1]),
                              esc(wording.PAGE_RESULTS[2] + " " + wording.copy_hint(copy_key))))
        top = QHBoxLayout()
        top.addWidget(QLabel("ESIA:"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(350)
        self.combo.currentIndexChanged.connect(self.load)
        top.addWidget(self.combo)
        self.flt = QComboBox()
        self.flt.addItems(["All statuses", "missing", "partial", "covered", wording.UNCERTAIN_FILTER])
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
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)     # several rows: Ctrl or Shift and a click
        # Rows can be taken along: the copy key, or a right-click on the table.
        for text, key, deed in ((wording.COPY_ROWS, QKeySequence.Copy, lambda: self.copy_rows()),
                                (wording.COPY_ALL_ROWS, None, lambda: self.copy_rows(every=True)),
                                (wording.SELECT_ALL_ROWS, QKeySequence.SelectAll, self.table.selectAll)):
            act = QAction(text, self.table)
            if key is not None:
                act.setShortcut(QKeySequence(key))
                act.setShortcutContext(Qt.WidgetShortcut)
            act.triggered.connect(lambda _=False, d=deed: d())
            self.table.addAction(act)
        self.table.setContextMenuPolicy(Qt.ActionsContextMenu)
        h = self.table.horizontalHeader()
        for i, w in enumerate((90, 70, 122, 255, 140, 255, 240)):      # the third holds its heading on Windows too
            h.resizeSection(i, w)
        lay.addWidget(self.table, 1)
        self.refresh_list()

    def copy_rows(self, every: bool = False):
        """The highlighted rows (or all of them) to the clipboard, with the headings, as a table
        and as plain text."""
        t = self.table
        chosen = range(t.rowCount()) if every else sorted({i.row() for i in t.selectedIndexes()})
        if not chosen:
            return
        text = lambda r, c: t.item(r, c).text() if t.item(r, c) is not None else ""
        headings = [t.horizontalHeaderItem(c).text() for c in range(t.columnCount())]
        plain, table = rows_for_clipboard(headings, [[text(r, c) for c in range(t.columnCount())] for r in chosen])
        data = QMimeData()
        data.setText(plain)
        data.setHtml(table)
        QApplication.clipboard().setMimeData(data)
        QToolTip.showText(QCursor.pos(), wording.rows_copied(len(chosen)), t)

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
        for caveat in (wording.unread_caveat(d["reading"]), wording.model_read_note(d["reading"]),
                       wording.unseen_caveat(d["unseen_pages"], d["n_unseen"])):
            if caveat:
                note += f"<p><span style='color:#B58900'>⚠ {esc(caveat)}</span></p>"
        self.info.setHtml(
            f"<h3>{esc(report.project_title(d))}</h3>{note}<table cellpadding=2>{facts}"
            f"{'<tr><td><b>Coordinates</b></td><td>' + coords + '</td></tr>' if coords else ''}</table>"
            f"<p>{esc(report.with_km2(d['summary']))}</p><p>{esc(report.glance_text(d)[0])}</p>"
            + (f"<p><b>Covered {c['covered']} · Partial {c['partial']} · Missing {c['missing']} · "
               f"Set aside {c['n/a']} · Undetermined {d['unclear']}{wording.uncertain_note(d['uncertain_counts'])} · "
               f"General duties {d['n_general']}</b> — indicative "
               f"coverage {d['coverage']:.0f}%</p>" if d["n_selected"] or not g else "")
            + (f"<p><b>{esc(report.TALLY_GUIDES)}: Covered {g['counts']['covered']} · Partial {g['counts']['partial']} · "
               f"Missing {g['counts']['missing']} · Set aside {g['na']} · Undetermined {g['unclear']}"
               f"{wording.uncertain_note(g['uncertain'])} · General duties {g['general']}</b></p>" if g else ""))
        flt = self.flt.currentText()
        # A status shows what applies; the findings on what is undetermined come last, or by themselves.
        counted = d["findings"] + (g["findings"] if g else [])
        items = (counted + d["uncertain"] if flt.startswith("All") else d["uncertain"] if flt == wording.UNCERTAIN_FILTER
                 else [f for f in counted if f["status"] == flt])
        self.table.setRowCount(len(items))
        for r, f in enumerate(items):
            src = f"{f['law']}{', ' + f['section'] if f['section'] else ''}, p.{f['rpage']}"
            src += f" · {wording.GUIDE_MARK}" if f["guide"] else ""
            vals = [f["status"] + (f" · {wording.CHECK_QUOTE}" if f["doubt"] else "")
                    + (f" · {wording.UNSEEN_MARK}" if f["unseen"] else "")
                    + (f" · {wording.UNCERTAIN_MARK}" if f["uncertain"] else ""), f["severity"],
                    wording.METHOD_LABELS["report" if f["method"] == "report" else "promise"], f["req"], src,
                    report._ev_text(f, scanned=d["reading"]["ocr"]),
                    f["rationale"] + (f"\n{wording.why_uncertain(f['applies_why'])}" if f["uncertain"] else "")]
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
            activity.note(f"{label} report could not be written: {type(e).__name__}: {e}", activity.ERROR)
            QMessageBox.warning(self, "Export failed", f"{type(e).__name__}: {e}")
            return
        activity.note(wording.log_export(p.name))
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def export_pdf(self):
        self._export(report.build_pdf, "PDF")

    def export_docx(self):
        self._export(report.build_docx, "Word")


# ---------------------------------------------------------------- conversation
class PageDialog(QDialog):
    """A page of a PDF as it looks, the quotation marked, with the pages around it a step away. The
    same page can be read as the text GRETA took from it, and the file opened elsewhere."""
    WIDE = 820                               # points the page is shown in

    def __init__(self, parent, title: str, page: int, texts: list[str], quote: str, pdf: Path):
        super().__init__(parent)
        self.title, self.texts, self.quote, self.pdf = title, texts, quote, pdf
        self.first, self.page, self.total = page, page, len(texts)
        screen = (parent.screen() if parent is not None else QApplication.primaryScreen()).availableGeometry()
        self.resize(self.WIDE + 60, int(screen.height() * 0.86))
        lay = QVBoxLayout(self)
        self.sheet = QLabel(alignment=Qt.AlignHCenter | Qt.AlignTop)
        self.scroll = QScrollArea(widgetResizable=True)
        self.scroll.setWidget(self.sheet)
        self.text = QTextBrowser()
        lay.addWidget(self.scroll, 1)
        lay.addWidget(self.text, 1)
        self.note = Wrapped()
        lay.addWidget(self.note)
        row = QHBoxLayout()
        self.back = QPushButton("◀")
        self.back.clicked.connect(lambda _=False: self.show_page(self.page - 1))
        self.on = QPushButton("▶")
        self.on.clicked.connect(lambda _=False: self.show_page(self.page + 1))
        self.where = QLabel()
        self.as_text = QCheckBox(wording.PAGE_AS_TEXT)
        self.as_text.toggled.connect(lambda _=False: self.show_page(self.page))
        open_pdf = QPushButton(wording.CHAT_OPEN_PDF)
        open_pdf.setToolTip(wording.CHAT_OPEN_PDF_TIP)
        open_pdf.clicked.connect(lambda _=False: QDesktopServices.openUrl(QUrl.fromLocalFile(str(pdf))))
        close = QPushButton(wording.CHAT_CLOSE)
        close.clicked.connect(self.accept)
        for x in (self.back, self.where, self.on, self.as_text):
            row.addWidget(x)
        row.addStretch()
        row.addWidget(open_pdf)
        row.addWidget(close)
        lay.addLayout(row)
        self.show_page(page)

    def show_page(self, page: int):
        self.page = max(1, min(page, self.total))
        self.setWindowTitle(wording.page_title(self.title, self.page))
        self.where.setText(wording.page_of(self.page, self.total))
        self.back.setEnabled(self.page > 1)
        self.on.setEnabled(self.page < self.total)
        quote = self.quote if self.page == self.first else ""
        self.text.setHtml(self.marked(self.texts[self.page - 1], quote))
        drawn, said, down = False, "", None
        if not self.as_text.isChecked():
            try:
                png, _total, down = pdf_text.page_picture(self.pdf, self.page, quote)
                pm = QPixmap()
                drawn = pm.loadFromData(png)
                ratio = self.devicePixelRatioF()
                pm = pm.scaledToWidth(int(self.WIDE * ratio), Qt.SmoothTransformation)
                pm.setDevicePixelRatio(ratio)
                self.sheet.setPixmap(pm)
                if quote and down is None:
                    said = wording.PAGE_NOT_MARKED
            except Exception:                        # the file has gone, or cannot be drawn
                said = wording.PAGE_NOT_DRAWN
        self.scroll.setVisible(drawn)
        self.text.setVisible(not drawn)
        self.note.setText(said)
        self.note.setVisible(bool(said))
        # to the mark, with a little of what stands before it; otherwise to the head of the page
        at = max(0, int(down * self.sheet.sizeHint().height()) - 120) if drawn and down is not None else 0
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(at))

    @staticmethod
    def marked(text: str, quote: str) -> str:
        """The page's text as rich text, the quotation highlighted where its words are found in a row."""
        words = re.findall(r"\w+", quote or "")
        hit = re.search(r"\W+".join(map(re.escape, words)), text, re.I) if words else None
        if hit:
            text = (esc(text[:hit.start()]) + "<span style='background:#FFE9A8'>" + esc(text[hit.start():hit.end()])
                    + "</span>" + esc(text[hit.end():]))
        else:
            text = esc(text)
        return "<p style='white-space:pre-wrap'>" + text + "</p>"


class ConversationTab(QWidget):
    """Questions about the assessments, answered from passages, requirements and findings (`chat`).
    Nothing here changes a finding or a report."""
    stage = Signal(int, str)                 # (which conversation, what is being done)
    answered = Signal(int, object, object)   # (which conversation, the conversation, the reply)
    failed = Signal(int, str)

    def __init__(self, con):
        super().__init__()
        self.con = con
        self.talk = None                     # the engine, made with the first question
        self.replies: list[dict] = []
        self._turn = 0                       # raised when a conversation is left: late answers are dropped
        self._busy = self._asking = False
        lay = QVBoxLayout(self)
        lay.addWidget(PageBox(wording.PAGE_CONVERSATION[0], *map(esc, wording.PAGE_CONVERSATION[1:])))
        row = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel(f"<b>{esc(wording.CHAT_REPORTS)}</b>"))
        self.reports = QListWidget()
        self.reports.setMaximumWidth(300)
        self.reports.setWordWrap(True)
        self.reports.itemChanged.connect(self._picked)
        left.addWidget(self.reports, 1)
        row.addLayout(left)
        right = QVBoxLayout()
        self.view = QTextBrowser()
        self.view.setOpenLinks(False)
        self.view.anchorClicked.connect(self._open)
        right.addWidget(self.view, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.wheel = QLabel()                    # the wheel of the analysis, while an answer is waited for
        self.wheel.hide()
        self._frame, self._spin = 0, QTimer(self, interval=90)
        self._spin.timeout.connect(self._turn_wheel)
        waiting = QHBoxLayout()
        waiting.addWidget(self.wheel, 0, Qt.AlignTop)
        waiting.addWidget(self.status, 1)
        right.addLayout(waiting)
        ask = QHBoxLayout()
        self.question = QLineEdit()
        self.question.setPlaceholderText(wording.CHAT_PLACEHOLDER)
        self.question.returnPressed.connect(self.ask)
        self.question.textChanged.connect(self._buttons)
        self.b_ask = QPushButton(wording.CHAT_ASK)
        self.b_ask.setProperty("primary", True)
        self.b_ask.clicked.connect(lambda _=False: self.ask())
        ask.addWidget(self.question, 1)
        ask.addWidget(self.b_ask)
        right.addLayout(ask)
        foot = QHBoxLayout()
        self.b_new = QPushButton(wording.CHAT_NEW)
        self.b_new.clicked.connect(lambda _=False: self.start_over())
        self.b_copy = QPushButton(wording.CHAT_COPY)
        self.b_copy.clicked.connect(lambda _=False: QApplication.clipboard().setText(self.view.toPlainText()))
        foot.addWidget(self.b_new)
        foot.addWidget(self.b_copy)
        foot.addStretch()
        right.addLayout(foot)
        row.addLayout(right, 1)
        lay.addLayout(row, 1)
        self.stage.connect(self._stage)
        self.answered.connect(self._answered)
        self.failed.connect(self._failed)
        self.refresh_list()

    def chosen(self) -> list[int]:
        return [self.reports.item(i).data(Qt.UserRole) for i in range(self.reports.count())
                if self.reports.item(i).checkState() == Qt.Checked]

    def refresh_list(self):
        """The reports there are now. The ticks stay (with none, an only analysed report is ticked).
        When anything in the list has changed, and after every run, the conversation is started anew."""
        now = chat.readable(self.con)
        seen = [(d["id"], d["sha"], d["analysed"]) for d in now]
        if seen == getattr(self, "_seen", None):
            return
        first = not hasattr(self, "_seen")
        self._seen = seen
        ticked = set(self.chosen())
        if first or not ticked:
            ticked = {d["id"] for d in now if d["analysed"]} if len([d for d in now if d["analysed"]]) == 1 else set()
        self.reports.blockSignals(True)
        self.reports.clear()
        for d in now:
            it = QListWidgetItem(d["title"] + ("" if d["analysed"] else f"\n({wording.CHAT_NOT_ANALYSED})"))
            it.setData(Qt.UserRole, d["id"])
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if d["id"] in ticked else Qt.Unchecked)
            self.reports.addItem(it)
        self.reports.blockSignals(False)
        self.start_over()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_list()

    def _picked(self, _item=None):
        self.start_over()

    def start_over(self):
        self._turn += 1
        self.talk, self.replies, self._asking = None, [], False
        self.status.setText("")
        self._draw()
        self._buttons()

    def set_busy(self, busy: bool):
        """While an analysis runs the model has enough to do, and the findings are being made."""
        self._busy = busy
        if not busy:
            self._seen = []                  # what the analysis made is read anew
            if self.isVisible():
                self.refresh_list()
        self.status.setText(wording.CHAT_BUSY if busy else "")
        self._buttons()

    def _buttons(self, *_):
        free = not (self._busy or self._asking)
        self.b_ask.setEnabled(free and bool(self.chosen()) and bool(self.question.text().strip()))
        self.reports.setEnabled(free)
        self.b_new.setEnabled(free and bool(self.replies))
        self.b_copy.setEnabled(bool(self.replies))
        self.wheel.setVisible(self._asking)
        if not self._asking:
            self._spin.stop()
        elif not self._spin.isActive():
            self._turn_wheel()
            self._spin.start()

    def _turn_wheel(self):
        self._frame = (self._frame + 1) % SPIN_FRAMES
        self.wheel.setPixmap(spinner(self._frame).pixmap(14, 14))

    def ask(self):
        text, ids = self.question.text().strip(), self.chosen()
        if not text or self._busy or self._asking:
            return
        if not ids:
            self.status.setText(wording.CHAT_NO_REPORT)
            return
        if len(ids) > chat.MAX_REPORTS:
            self.status.setText(wording.CHAT_TOO_MANY.format(n=chat.MAX_REPORTS))
            return
        self._asking = True
        self._buttons()
        self.status.setText(wording.CHAT_LOOKING)
        activity.note(wording.log_question(len(ids)))
        turn, talk = self._turn, self.talk

        def work():
            say = lambda t: self.stage.emit(turn, t)
            try:
                mine = talk
                if mine is None:
                    con = dbm.connect()
                    try:
                        mine = chat.Conversation(con, ids, on_stage=say)
                    finally:
                        con.close()
                self.answered.emit(turn, mine, mine.ask(text, on_stage=say))
            except Exception as e:
                try:
                    self.failed.emit(turn, str(e) or type(e).__name__)
                except RuntimeError:                  # the window has been closed meanwhile
                    pass
        threading.Thread(target=work, daemon=True).start()

    def _stage(self, turn: int, text: str):
        if turn == self._turn:
            self.status.setText(text)

    def _answered(self, turn: int, talk, reply: dict):
        if turn != self._turn:
            return
        self.talk, self._asking = talk, False
        self.replies.append(reply)
        self.question.clear()
        self.status.setText(wording.chat_words_only(getattr(talk, "failed_search", "")) if reply["words_only"] else "")
        self._draw()
        self._buttons()

    def _failed(self, turn: int, message: str):
        if turn != self._turn:
            return
        self._asking = False
        self.status.setText(f"Failed: {message}")
        activity.note(f"A question could not be answered: {message}", activity.ERROR)
        self._buttons()

    @staticmethod
    def reply_html(n: int, r: dict) -> str:
        """One turn as rich text. Whatever the model or a document says is escaped."""
        grey = "<span style='color:#6B6F6D'>{}</span>"
        out = [f"<p><b>{esc(wording.CHAT_YOU)}:</b> {esc(r['question'])}</p>",
               f"<p><b>{esc(wording.CHAT_GRETA)}:</b> {esc(r['answer'] or wording.CHAT_NOTHING)}</p>"]
        if r["not_found"] and r["found"] != "no":
            out.append(f"<p>{esc(wording.chat_not_found(r['not_found']))}</p>")
        if r["evidence"]:
            out.append("<ul>" + "".join(
                f"<li>“{esc(e['quote'])}” — <a href='q:{n}:{i}'>{esc(e['title'])}"
                f"{' (' + esc(wording.CHAT_LAW) + ')' if e['kind'] == 'law' else ''}, p.{e['page']}</a></li>"
                for i, e in enumerate(r["evidence"])) + "</ul>")
        for g, group in enumerate(r["listing"]):
            out.append(f"<p><b>{esc(wording.chat_list_head(group['report'], group['kind'], group['n']))}</b></p><ul>")
            for i, x in enumerate(group["rows"]):
                judged = f" <i>({esc(x['status'])})</i>" if group["kind"] == "undetermined" and x["status"] else ""
                out.append(f"<li>{esc(x['text'])}{judged} — <a href='l:{n}:{g}:{i}'>{esc(x['law'])}"
                           f"{', ' + esc(x['section']) if x['section'] else ''}, p.{x['page']}</a></li>")
            if group["n"] > len(group["rows"]):
                out.append(f"<li>{esc(wording.chat_list_more(group['n'] - len(group['rows'])))}</li>")
            out.append("</ul>")
        small = [wording.chat_looked(r["looked"])] if r["looked"] else []
        if r["dropped"]:
            small.append(wording.chat_dropped(r["dropped"]))
        if r["unanalysed"]:
            small.append(wording.chat_unanalysed(r["unanalysed"]))
        small.append(wording.chat_seconds(r["seconds"]))
        out.append("<p><small>" + grey.format("<br>".join(map(esc, small))) + "</small></p><hr>")
        return "".join(out)

    def _draw(self):
        if not self.replies:
            self.view.setHtml(f"<p><i>{esc(wording.CHAT_EMPTY if self.reports.count() else wording.CHAT_NO_DOCUMENTS)}</i></p>")
            return
        self.view.setHtml("".join(self.reply_html(n, r) for n, r in enumerate(self.replies)))
        QTimer.singleShot(0, lambda: self.view.verticalScrollBar().setValue(self.view.verticalScrollBar().maximum()))

    def _open(self, url: QUrl):
        """A link under an answer: the page, with the quotation marked."""
        try:
            kind, *at = url.toString().split(":")
            at = [int(x) for x in at]
            if kind == "q":
                e = self.replies[at[0]]["evidence"][at[1]]
                doc_id, page, quote = e["doc_id"], e["page"], e["quote"]
            else:
                x = self.replies[at[0]]["listing"][at[1]]["rows"][at[2]]
                doc_id, page, quote = x["law_id"], x["page"], x.get("quote") or x["text"]
            d = self.con.execute("SELECT title, relpath, sha FROM documents WHERE id=?", (doc_id,)).fetchone()
            pages = pdf_text.load_pages(d["relpath"], d["sha"])
        except (ValueError, IndexError, KeyError, TypeError):
            return                            # the document has gone since the answer was given
        if page and 0 < page <= len(pages):
            PageDialog(self, d["title"], page, pages, quote, config.ROOT / d["relpath"]).exec()


# --------------------------------------------------------------- reporting setup
class PartLine(QStyledItemDelegate):
    """A part of the report drawn as a line of a table of contents: a box that says whether it is
    in the report, its number and name, under them what it holds, and a grip to drag it by."""
    BOX, GAP = 16, 8                  # GAP: the room between two lines, half above each and half below

    def sizeHint(self, option, index):
        return QSize(200, 2 * option.fontMetrics.height() + 8 + self.GAP)

    def card(self, rect: QRect) -> QRect:
        return rect.adjusted(0, self.GAP // 2, -1, -(self.GAP // 2))

    def box(self, rect: QRect) -> QRect:
        card = self.card(rect)
        return QRect(card.left() + 10, card.top() + (card.height() - self.BOX) // 2, self.BOX, self.BOX)

    def paint(self, p, option, index):
        on = Qt.CheckState(index.data(Qt.CheckStateRole)) == Qt.Checked
        lifted = self.parent().lifted             # the line being dragged, or None
        moving = lifted == index.row()
        # While something is dragged no line is marked but the one on its way: a marked line under
        # the mouse reads as the one that is to be replaced, and nothing is replaced.
        marked = lifted is None and bool(option.state & QStyle.State_Selected)
        under = lifted is None and bool(option.state & QStyle.State_MouseOver)
        card = self.card(option.rect)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(theme.MUTED if moving else theme.PRIMARY if marked or under else theme.LINE), 1,
                      Qt.DashLine if moving else Qt.SolidLine))
        p.setBrush(QColor(theme.FAINT if moving else theme.PRIMARY_SOFT if marked else theme.PANEL))
        p.drawRoundedRect(card, 5, 5)
        on = on and not moving                     # its words are pale while it is on its way
        tick = QStyleOptionButton()
        tick.rect = self.box(option.rect)
        ticked = Qt.CheckState(index.data(Qt.CheckStateRole)) == Qt.Checked
        tick.state = QStyle.State_Enabled | (QStyle.State_On if ticked else QStyle.State_Off)
        QApplication.style().drawPrimitive(QStyle.PE_IndicatorCheckBox, tick, p)
        name, _, about = index.data(Qt.DisplayRole).partition("\n")
        left, width, line = card.left() + 36, card.width() - 72, option.fontMetrics.height()
        p.setPen(QPen(QColor(theme.PRIMARY if marked or under else theme.MUTED), 1.6))
        for step in (-5, 0, 5):                                # the grip: the sign of a line that can be dragged
            p.drawLine(card.right() - 24, card.center().y() + step, card.right() - 11, card.center().y() + step)
        top = card.top() + (card.height() - 2 * line) // 2
        for i, (text, colour, bold) in enumerate(((name, theme.TEXT, True), (about, theme.MUTED, False))):
            font = QFont(option.font)
            font.setBold(bold)
            p.setFont(font)
            p.setPen(QColor(colour if on else theme.DIM))
            p.drawText(QRect(left, top + i * line, width, line), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetrics(font).elidedText(text, Qt.ElideRight, width))
        p.restore()

    def editorEvent(self, event, model, option, index):
        """A click on the box, or the space bar, puts the part into the report or leaves it out."""
        on_box = (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick)
                  and event.button() == Qt.LeftButton
                  and self.box(option.rect).adjusted(-6, -6, 6, 6).contains(event.position().toPoint()))
        key = event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Space, Qt.Key_Select)
        if key or (on_box and event.type() == QEvent.MouseButtonRelease):
            on = Qt.CheckState(index.data(Qt.CheckStateRole)) == Qt.Checked
            return model.setData(index, Qt.Unchecked if on else Qt.Checked, Qt.CheckStateRole)
        return on_box                      # a press on the box is no beginning of a drag


class PartList(QListWidget):
    """The parts of a report that can be moved: dragged, or moved with the buttons under the list.
    While a part is dragged, a line between two others shows where it will be put in."""
    moved = Signal()

    def __init__(self):
        super().__init__(objectName="partList")
        self.lifted: int | None = None          # the row being dragged
        self.place: int | None = None           # … and the row it would be put in before (count(): after the last)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setItemDelegate(PartLine(self))
        self.setMouseTracking(True)                             # the line under the mouse shows itself
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().setCursor(Qt.OpenHandCursor)          # the lines can be taken hold of

    def place_at(self, pos: QPoint) -> int:
        """Where a part let go at `pos` is put in: before the first line whose middle lies below it.
        This is where Qt's own moving puts it."""
        for row in range(self.count()):
            if pos.y() < self.visualItemRect(self.item(row)).center().y():
                return row
        return self.count()

    def mark_height(self, place: int) -> int:
        """How far down the list the line for a place is drawn: in the room between two parts."""
        half = PartLine.GAP // 2
        if place >= self.count():
            return self.visualItemRect(self.item(self.count() - 1)).bottom() + 1 - half // 2
        top = self.visualItemRect(self.item(place)).top()
        return top + half // 2 if place == 0 else top

    def dragged_to(self, pos: QPoint):
        self.lifted = self.currentRow()
        place = self.place_at(pos)
        self.place = None if place in (self.lifted, self.lifted + 1) else place     # there it is already: no line
        self.viewport().update()

    def drag_over(self):
        self.lifted = self.place = None
        self.viewport().update()

    def startDrag(self, actions):
        try:
            super().startDrag(actions)                  # returns when the part has been let go, or given up
        finally:
            self.drag_over()

    def dragEnterEvent(self, e):
        super().dragEnterEvent(e)
        if e.source() is self:
            self.dragged_to(e.position().toPoint())

    def dragMoveEvent(self, e):
        super().dragMoveEvent(e)
        if e.source() is self:
            self.dragged_to(e.position().toPoint())

    def dragLeaveEvent(self, e):
        super().dragLeaveEvent(e)
        self.place = None                               # outside the list there is nowhere to put it
        self.viewport().update()

    def dropEvent(self, e):
        super().dropEvent(e)
        self.drag_over()
        self.moved.emit()

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.place is None:
            return
        p = QPainter(self.viewport())              # over the thin line Qt draws: one that is seen at once
        p.setRenderHint(QPainter.Antialiasing)
        y, right = self.mark_height(self.place), self.viewport().width() - 6
        p.setPen(QPen(QColor(theme.PRIMARY), 4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(6, y, right, y)
        p.end()

    def shift(self, step: int):
        """Move the highlighted part one line up (-1) or down (1)."""
        row = self.currentRow()
        if row < 0 or not 0 <= row + step < self.count():
            return
        item = self.takeItem(row)
        self.insertItem(row + step, item)
        self.setCurrentRow(row + step)
        self.moved.emit()

    def fit(self):
        """As tall as its lines: the page scrolls, never the list."""
        if not self.count():
            return
        self.doItemsLayout()
        self.verticalScrollBar().setValue(0)
        self.setFixedHeight(self.visualItemRect(self.item(self.count() - 1)).bottom() + 2 * self.frameWidth() + 8)


class ReportingTab(QWidget):
    """What a report holds and in which order, and the choices about it that take time. The parts
    stand here as they follow each other in the report. Every choice is stored at once."""
    changed = Signal()                       # a choice has been stored
    costed = Signal(int, object, str)        # (which asking, what the choices take, error), from a background thread
    AUTO_COSTS = True                        # work out what the choices take (off while GRETA draws itself)

    def __init__(self, docs):
        super().__init__()
        self.docs = docs
        self._filling, self._asking = True, 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(-1, -1, -1, 0)
        outer.addWidget(PageBox(wording.PAGE_REPORTING[0], *map(esc, wording.PAGE_REPORTING[1:])))
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        outer.addWidget(scroll)
        page = QWidget()
        scroll.setWidget(page)
        pair = QHBoxLayout(page)
        pair.setContentsMargins(0, 0, 0, 20)
        pair.setSpacing(18)

        parts = QGroupBox(wording.PARTS_BOX)
        col = QVBoxLayout(parts)
        col.setContentsMargins(16, 12, 16, 10)
        col.setSpacing(6)
        front = QLabel(wording.PART_FRONT, objectName="fixedPart")
        col.addWidget(front)
        self.list = PartList()
        self.list.itemChanged.connect(self._store)
        self.list.moved.connect(self._store)
        self.list.currentRowChanged.connect(lambda *_: self._buttons())
        col.addWidget(self.list)
        self.last = Wrapped(objectName="fixedPart")
        col.addWidget(self.last)
        row = QHBoxLayout()
        self.b_up, self.b_down = QPushButton(wording.PART_UP), QPushButton(wording.PART_DOWN)
        self.b_up.clicked.connect(lambda _=False: self.list.shift(-1))
        self.b_down.clicked.connect(lambda _=False: self.list.shift(1))
        standard = QPushButton(wording.PART_STANDARD)
        standard.setToolTip(wording.PART_STANDARD_TIP)
        standard.clicked.connect(lambda _=False: self.standard())
        row.addWidget(self.b_up)
        row.addWidget(self.b_down)
        row.addStretch()
        row.addWidget(standard)
        col.addLayout(row)
        col.addWidget(Wrapped(wording.PARTS_HINT, objectName="caption"))
        col.addStretch()

        choices = QGroupBox(wording.CHOICES_BOX)
        c = QVBoxLayout(choices)
        c.setContentsMargins(16, 16, 16, 16)
        c.setSpacing(6)

        def head(text):
            if c.count():
                c.addSpacing(14)
            c.addWidget(QLabel(f"<b>{esc(text)}</b>"))

        head(wording.PART_NAMES["findings"])
        self.finding_order = QComboBox()              # how the findings of one status follow each other
        for key in config.FINDING_ORDERS:
            self.finding_order.addItem(wording.ORDER_LABELS[key], key)
        line = QHBoxLayout()
        line.addWidget(QLabel(wording.ORDER_LABEL))
        line.addSpacing(10)
        line.addWidget(self.finding_order, 1)
        c.addLayout(line)
        self.order_note = Wrapped(objectName="caption")
        c.addWidget(self.order_note)
        head(wording.PART_NAMES["undetermined"])
        self.compare = QCheckBox(wording.COMPARE_UNDETERMINED)
        c.addWidget(self.compare)
        c.addWidget(Wrapped(wording.COMPARE_UNDETERMINED_ABOUT, objectName="caption"))
        self.cost_compare = Wrapped(objectName="boxSub")
        c.addWidget(self.cost_compare)
        head(wording.PART_NAMES["method"])
        self.count = QCheckBox(wording.COUNT_CONTENTS)
        self.count.setToolTip(wording.COUNT_CONTENTS_TIP)
        c.addWidget(self.count)
        c.addWidget(Wrapped(wording.COUNT_CONTENTS_TIP, objectName="caption"))
        self.cost_pages = Wrapped(objectName="boxSub")
        c.addWidget(self.cost_pages)
        head(wording.WHEN_ANALYSED)
        self.pdf_each = QCheckBox(wording.PDF_EACH)
        self.pdf_each.setToolTip(wording.PDF_EACH_TIP)
        c.addWidget(self.pdf_each)
        c.addWidget(Wrapped(wording.PDF_EACH_TIP, objectName="caption"))
        self.busy_note = Wrapped(wording.CHOICES_BUSY, objectName="boxSub")
        self.busy_note.hide()
        c.addSpacing(10)
        c.addWidget(self.busy_note)
        c.addStretch()

        pair.addWidget(parts, 1)
        pair.addWidget(choices, 1)
        self.finding_order.currentIndexChanged.connect(self._store)
        for box in (self.compare, self.count, self.pdf_each):
            box.toggled.connect(self._store)
        self.costed.connect(self.show_costs)
        self.fill()

    def fill(self):
        """The page as the settings file has it."""
        s = config.load_settings()["report"]
        self._filling = True
        self.list.clear()
        for key in s["parts"]:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, key)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled)
            item.setCheckState(Qt.Unchecked if key in s["left_out"] else Qt.Checked)
            item.setToolTip(wording.PART_TEXT[key])
            self.list.addItem(item)
        self.finding_order.setCurrentIndex(self.finding_order.findData(s["finding_order"]))
        self.compare.setChecked(s["compare_undetermined"])
        self.count.setChecked(s["count_contents"])
        self.pdf_each.setChecked(s["pdf_after_run"])
        self._filling = False
        self._show()

    def rows(self) -> list[tuple[str, bool]]:
        """(part, is it in the report) in the order of the list."""
        items = (self.list.item(i) for i in range(self.list.count()))
        return [(it.data(Qt.UserRole), it.checkState() == Qt.Checked) for it in items]

    def _show(self):
        """Number the parts as the report will, and set what follows from the choices."""
        rows = self.rows()
        numbers = wording.section_numbers([k for k, on in rows if on])
        was, self._filling = self._filling, True
        for i, (key, on) in enumerate(rows):
            self.list.item(i).setText(wording.part_row(numbers.get(key), key))
        self._filling = was
        self.last.setText(wording.part_fixed_last(numbers["method"]))
        self.order_note.setText(wording.order_about(self.finding_order.currentData()))
        self.list.fit()
        self._buttons()

    def _buttons(self):
        row = self.list.currentRow()
        self.b_up.setEnabled(row > 0)
        self.b_down.setEnabled(0 <= row < self.list.count() - 1)

    def _store(self, *_):
        """Write the choices as they stand."""
        if self._filling:
            return
        rows = self.rows()
        config.save_report(parts=[k for k, _on in rows], left_out=[k for k, on in rows if not on],
                           finding_order=self.finding_order.currentData(), compare_undetermined=self.compare.isChecked(),
                           count_contents=self.count.isChecked(), pdf_after_run=self.pdf_each.isChecked())
        activity.note(wording.LOG_REPORTING)
        self._show()
        self.changed.emit()

    def standard(self):
        """Every part, in the standard order."""
        config.save_report(parts=list(config.REPORT_PARTS), left_out=[])
        activity.note(wording.LOG_REPORTING)
        self.fill()
        self.changed.emit()

    def set_busy(self, busy: bool):
        """A run is made with one answer to what it is to analyse, from its start to its end."""
        for box in (self.compare, self.count):
            box.setEnabled(not busy)
        self.busy_note.setVisible(busy)

    def showEvent(self, event):
        super().showEvent(event)
        self.fill()
        self.list.fit()
        self.refresh_costs()

    def refresh_costs(self):
        """Work out, in a background thread, what the two choices that take time would take for what
        is ticked. Only while the tab is in sight: it is asked again each time it is opened."""
        if not self.AUTO_COSTS or not self.isVisible():
            return
        self._asking += 1
        asked = self._asking
        laws, esias = self.docs.selected("regulation"), self.docs.selected("eia")
        self.cost_compare.setText(wording.COST_WORKING)
        self.cost_pages.setText("")

        def work():
            try:
                con = dbm.connect()
                try:
                    answer = (asked, pipeline.choice_costs(con, laws, esias), "")
                finally:
                    con.close()
            except Exception as e:                    # an estimate that fails costs the figures, nothing else
                answer = (asked, None, str(e))
            try:
                self.costed.emit(*answer)
            except RuntimeError:                      # the window has been closed meanwhile
                pass
        threading.Thread(target=work, daemon=True).start()

    def show_costs(self, asked: int, cost, error: str):
        if asked != self._asking:
            return                                    # an older question
        if cost is None:
            self.cost_compare.setText(f"{wording.COST_UNKNOWN} {error}")
            self.cost_pages.setText("")
            return
        fmt = pipeline.fmt_duration
        self.cost_compare.setText(wording.cost_undetermined(cost["esias"], cost["unscreened"], cost["undetermined_seconds"],
                                                            fmt(cost["undetermined_seconds"])))
        self.cost_pages.setText(wording.cost_count(cost["esias"], cost["pages"], fmt(cost["page_seconds"])))


# ---------------------------------------------------------------- settings
class SettingsTab(QWidget):
    saved = Signal()
    tested = Signal(str)             # result of "Test connection", sent from a background thread
    seen = Signal(str, object)       # (model, can it read pictures: True / False / None), from a background thread
    read_tested = Signal(str)        # result of "Test reading", from a background thread
    listed = Signal(object, object, object, str)   # (connection, models, those that read pictures or None, error)
    AUTO_LIST = True                 # ask the service for its models unasked (off while GRETA draws itself)
    instructions_wanted = Signal()   # the button that opens the window with the instructions (prompts)

    def __init__(self):
        super().__init__()
        s = config.load_settings()
        outer = QVBoxLayout(self)
        # The box under the tabs holds the one button that stores the page. It is not part of the
        # page that scrolls, so the button is in sight wherever the user is.
        box = PageBox(wording.PAGE_SETTINGS[0], *map(esc, wording.PAGE_SETTINGS[1:]))
        self.saved_note = QLabel(objectName="boxSub")        # "Saved at 14:02." after a save
        sv = QPushButton(wording.SETTINGS_SAVE)
        sv.setProperty("primary", True)
        sv.clicked.connect(self.save)
        box.add(self.saved_note)
        box.add(sv)
        outer.setContentsMargins(-1, -1, -1, 0)              # the box stands where the other tabs have theirs
        outer.addWidget(box)
        scroll = QScrollArea(widgetResizable=True, frameShape=QFrame.NoFrame)
        outer.addWidget(scroll)
        page = QWidget()
        scroll.setWidget(page)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 20)                  # in line with the box above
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
        self.m_embed = QComboBox(editable=True)
        self.m_embed.setCurrentText(s["llm"]["models"]["embed"])
        self.m_embed.lineEdit().setPlaceholderText(wording.EMBED_PLACEHOLDER)
        self.m_extract.setCurrentText(s["llm"]["models"]["extract"])
        self.m_reason.setCurrentText(s["llm"]["models"]["reason"])
        self.parallel = QSpinBox(minimum=1, maximum=16, value=s["llm"]["parallel_calls"])
        f.addRow("Provider", self.provider)
        f.addRow("Base URL", self.base_url)
        f.addRow("API key", self.api_key)
        f.addRow("Model – reading documents", self.m_extract)
        f.addRow("Model – judging && summarising", self.m_reason)
        f.addRow(wording.EMBED_LABEL, self.m_embed)
        f.addRow("Parallel calls", self.parallel)
        row = QHBoxLayout()
        b1 = QPushButton("Fetch model list")
        b1.clicked.connect(self.fetch_models)
        self.b_test = b2 = QPushButton(wording.TEST_CONNECTION)      # off until both models are chosen
        b2.clicked.connect(self.test)
        for box in (self.m_extract, self.m_reason):
            box.currentTextChanged.connect(self._models_changed)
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
        for key in ("tesseract", "model"):
            self.reader.addItem(wording.READER_LABELS[key], key)
        self.reader.setCurrentIndex(self.reader.findData("model" if s["llm"]["scan_reader"] == "model" else "tesseract"))
        self.m_ocr = QComboBox(editable=True)
        self.m_ocr.lineEdit().setPlaceholderText(wording.OCR_MODEL_PLACEHOLDER)
        self._offer_readers([], s["llm"]["models"]["ocr"])
        f3.addRow("Read scanned pages with", self.reader)
        f3.addRow("Model for scanned pages", self.m_ocr)
        self.ocr = QLabel()
        self.ocr.setWordWrap(True)
        f3.addRow("Status", self.ocr)
        self.to_get = Wrapped(objectName="caption")
        self.to_get.setTextInteractionFlags(Qt.TextSelectableByMouse)       # the command can be copied
        f3.addRow(self.to_get)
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

        o = QGroupBox(wording.REPORT_BOX)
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
        lb = QHBoxLayout()                 # the two buttons on a line of their own: the box is half the width of the page
        lb.addWidget(bl)
        lb.addWidget(self.b_no_logo)
        lb.addStretch()
        for lbl, w in (("Institution", self.org_name), ("Department / unit", self.org_dept), ("Country", self.org_country),
                       ("Reviewed by", self.prepared_by), ("Report footer text", self.footer)):
            f2.addRow(lbl, w)
        f2.addRow("Logo", lr)
        f2.addRow("", lb)
        f2.addRow(Wrapped(wording.REPORT_BOX_NOTE, objectName="caption"))
        # Side by side, as the model and its instructions above: a few short fields do not need
        # the whole width of the page.
        pair = QHBoxLayout()
        pair.setSpacing(18)
        pair.addWidget(sc, 1)
        pair.addWidget(o, 1)
        lay.addLayout(pair)
        lay.addStretch()
        self._testing = False
        self._asked_for = None           # the connection whose models were last asked for
        self._installed = None           # the models Ollama has, once it has said
        self.listed.connect(self._listed)
        self.tested.connect(self._tested)
        self._models_changed()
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
        self.base_url.editingFinished.connect(self.list_unasked)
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
        self.list_unasked()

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
        if kind == "tesseract":
            return ""
        return self.ocr_value() or self.m_extract.currentText().strip()

    def ocr_value(self) -> str:
        """The model named for scanned pages ('' = the model that reads the documents)."""
        text = self.m_ocr.currentText().strip()
        i = self.m_ocr.findText(text)
        return str(self.m_ocr.itemData(i) or "") if i >= 0 else text

    def _offer_readers(self, models: list[str], chosen: str):
        """Fill the list of models for scanned pages: the one that reads the documents first,
        then the one made for reading pages when it is there, then the others."""
        box, best = self.m_ocr, llm.RECOMMENDED_READER
        box.blockSignals(True)
        box.clear()
        box.addItem(wording.OCR_SAME, "")
        for m in sorted(models, key=lambda m: m != best):
            box.addItem(m + (wording.OCR_RECOMMENDED if m == best else ""), m)
        i = box.findData(chosen)
        if i >= 0:
            box.setCurrentIndex(i)
        else:
            box.setCurrentText(chosen)
        box.blockSignals(False)

    def _reader_changed(self, *_):
        """Show what belongs to the chosen reader of scanned pages, and say whether it can do the job."""
        kind = self.reader.currentData()
        self._f3.setRowVisible(self.m_ocr, kind == "model")
        self.b_read.setVisible(kind != "tesseract")
        missing = (kind == "model" and self.provider.currentData() == "ollama" and self._installed is not None
                   and llm.RECOMMENDED_READER not in self._installed)
        self.to_get.setText(wording.reader_to_get(llm.RECOMMENDED_READER) if missing else "")
        self._f3.setRowVisible(self.to_get, missing)
        points = wording.READER_HINT["tesseract" if kind == "tesseract" else "model"] + (wording.READER_CHANGE,)
        self.reader_hint.setText("<small>" + "<br>".join(f"• {esc(x)}" for x in points) + "</small>")
        if kind == "tesseract":
            self._seen_for = None
            chosen = lang.get(self.language.currentData())
            self.ocr.setText(wording.ocr_status(pdf_text.ocr_engine(chosen), pdf_text.carried(), pdf_text.ocr_program(),
                                                chosen.name, chosen.tesseract))
            return
        model, s = self._scan_model(), self.current()
        same = not self.ocr_value()
        if not model:
            self._seen_for = None
            self.ocr.setText(wording.reader_model_status("", None, same))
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
        self.ocr.setText(wording.reader_model_status(model, sees, not self.ocr_value(), secs, measured))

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
                        scan_reader=kind)
        s["llm"]["models"] = {"extract": self.m_extract.currentText().strip(), "reason": self.m_reason.currentText().strip(),
                              "ocr": self.ocr_value() if kind == "model" else "", "embed": self.m_embed.currentText().strip()}
        s["documents"]["language"] = self.language.currentData()
        s["org"].update(name=self.org_name.text().strip(), department=self.org_dept.text().strip(),
                        country=self.org_country.text().strip(), prepared_by=self.prepared_by.text().strip(),
                        report_footer=self.footer.text().strip())       # the logo is kept when it is chosen
        return s

    def save(self):
        config.save_settings(self.current())
        activity.note(wording.LOG_SETTINGS)
        self.saved_note.setText(wording.settings_saved(time.strftime("%H:%M")))
        self.saved.emit()

    def showEvent(self, event):
        super().showEvent(event)
        if self._asked_for is None:
            self.list_unasked()

    def list_unasked(self):
        """Fill the lists of models without a button: for Ollama, and for the connection that is
        saved. A key is not sent to an address the user is still writing."""
        if not self.AUTO_LIST:
            return
        now, saved = self.current()["llm"], config.load_settings()["llm"]
        if self._connection(now) == self._asked_for:
            return
        if now["provider"] == "ollama" or self._connection(now) == self._connection(saved):
            self.fetch_models()

    @staticmethod
    def _connection(s: dict) -> tuple:
        return s["provider"], s["base_url"], s["api_key"]

    def fetch_models(self):
        """In a background thread: a service that does not answer must not freeze the window."""
        s = self.current()["llm"]
        asked = self._asked_for = self._connection(s)
        self.status.setText("Fetching the list of models…")

        def work():
            try:
                models = llm.list_models(s)
                answer = (asked, models, llm.vision_models(s, models), "")
            except Exception as e:
                answer = (asked, [], None, str(e))
            try:
                self.listed.emit(*answer)
            except RuntimeError:                  # the window has been closed meanwhile
                pass
        threading.Thread(target=work, daemon=True).start()

    def _listed(self, asked, models, vision, error):
        if asked != self._connection(self.current()["llm"]):
            return                                # the connection was changed while the question was out
        for cb in (self.m_extract, self.m_reason, self.m_embed):
            cur = cb.currentText()
            cb.blockSignals(True)
            cb.clear()
            cb.addItems(models)
            cb.setCurrentText(cur)
            cb.blockSignals(False)
        self._offer_readers(models if vision is None else vision, self.ocr_value())
        self._installed = None if error or asked[0] != "ollama" else list(models)
        self._seen_for = None
        self._models_changed()
        self._reader_changed()
        if error:
            self.status.setText(f"Could not fetch models: {error}")
        else:
            pictures = "" if vision is None else f" {len(vision)} of them read pictures."
            self.status.setText(f"{len(models)} models found.{pictures}")

    def test(self):
        """In a background thread: a local model can take a minute to load, and the
        window must not freeze (or look crashed) while it does."""
        if self._testing:
            return
        self._testing = True
        self._models_changed()
        self.status.setText("Testing… (a model on your own computer can take a minute to load)")
        s = self.current()

        def work():
            try:
                msg = wording.connection_ok(llm.test_connection(s))
            except Exception as e:
                msg = f"Failed: {e}"
            self.tested.emit(msg)
        threading.Thread(target=work, daemon=True).start()

    def _tested(self, msg):
        self._testing = False
        self._models_changed()
        self.status.setText(msg)
        activity.note(wording.log_connection(msg), activity.ERROR if msg.startswith("Failed") else "")

    def _models_changed(self, *_):
        """“Test connection” asks both models, so it waits until both are chosen."""
        both = bool(self.m_extract.currentText().strip() and self.m_reason.currentText().strip())
        self.b_test.setEnabled(both and not self._testing)
        self.b_test.setToolTip(wording.TEST_CONNECTION_TIP if both else wording.TEST_CONNECTION_NO_MODEL)


# ------------------------------------------------- instructions, help, about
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
        lay.setContentsMargins(-1, -1, -1, 0)                # the box stands where the other tabs have theirs
        lay.addWidget(PageBox(wording.PAGE_HELP[0], *map(esc, wording.PAGE_HELP[1:])))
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
    user's work is kept, and why it has its name and whom to ask a question: one page each, in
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
        bl.setSpacing(16)
        bl.addWidget(logo(56))                        # the icon of the app, where the app says whose it is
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


# -------------------------------------------------------------------- main
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(wording.window_title(__version__))       # the version in the frame: which GRETA this is
        self.resize(1250, 820)
        config.ensure_dirs()
        self.con = dbm.connect()
        tabs = self.tabs = QTabWidget()
        self.docs = DocumentsTab(self.con)
        self.reporting = ReportingTab(self.docs)
        self.analysis = AnalysisTab(self.con, self.docs)
        self.results = ResultsTab(self.con)
        self.conversation = ConversationTab(self.con)
        self.settings = SettingsTab()
        self.prompts = InstructionsDialog(self)      # opened from the Settings tab
        self.instructions = self.prompts.panel
        self.help = HelpTab()
        for w, name in ((self.docs, "Documents"), (self.reporting, wording.REPORT_TAB), (self.analysis, "Analysis"),
                        (self.results, "Results"), (self.conversation, "Conversation"), (self.settings, "Settings"),
                        (self.help, "Help")):
            tabs.addTab(w, name)
        self.settings.instructions_wanted.connect(self.prompts.open_)
        self.instructions.saved.connect(self.settings.show_own_wordings)
        self.instructions.saved.connect(lambda: activity.note(wording.LOG_INSTRUCTIONS))
        self.analysis.finished.connect(self.results.refresh_list)
        self.analysis.finished.connect(lambda *_: self.reporting.refresh_costs())
        self.reporting.changed.connect(self.analysis.estimate_soon)         # what is compared and counted is a choice there
        self.analysis.running.connect(self.reporting.set_busy)
        self.analysis.running.connect(self.docs.set_busy)
        self.analysis.running.connect(self.conversation.set_busy)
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
        tabs.currentChanged.connect(lambda i: self.results.refresh_list() if tabs.widget(i) is self.results else None)
        tabs.setDocumentMode(False)        # the pane draws the line under the row of tabs (see theme.QSS)
        head = QWidget(objectName="header")
        hl = QHBoxLayout(head)
        hl.setContentsMargins(20, 10, 20, 10)
        hl.addWidget(logo(26))                        # the logo before the name, in sight from every tab
        hl.addSpacing(4)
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
        # Stop, in sight from every tab while a run goes on: the same as Stop on the Analysis tab.
        stop = QPushButton(wording.STOP, objectName="quitLink")
        stop.setCursor(Qt.PointingHandCursor)
        stop.setFocusPolicy(Qt.TabFocus)
        stop.setToolTip(wording.STOP_TIP)
        stop.clicked.connect(lambda _=False: self.analysis.cancel())
        stop.hide()
        self.analysis.running.connect(lambda on: (stop.setText(wording.STOP), stop.setEnabled(True), stop.setVisible(on)))
        self.analysis.stopping.connect(lambda: (stop.setText(wording.STOPPING), stop.setEnabled(False)))
        hl.addWidget(stop)
        hl.addSpacing(8)
        self.stop_head = stop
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
        activity.note(f"{etype.__name__}: {value} (the details are in greta-errors.log)", activity.ERROR)
        sys.__excepthook__(etype, value, tb)
        if (QApplication.instance() and threading.current_thread() is threading.main_thread()
                and time.time() - last["t"] > 5):      # never a storm of dialogs
            last["t"] = time.time()
            QMessageBox.warning(None, "Something went wrong",
                                f"{etype.__name__}: {value}\n\nGRETA keeps running. The details were written to "
                                f"{config.DATA_DIR / 'greta-errors.log'}.")
    sys.excepthook = hook


def instance_name(folder: Path, user: str) -> str:
    """The name one GRETA answers to, per working folder and user: a second GRETA on the same
    folder finds the first by it. Two GRETAs on one folder would share its database and its log."""
    import hashlib
    key = f"{user}\n{str(folder.resolve()).lower() if sys.platform == 'win32' else folder.resolve()}"
    return "GRETA-" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def already_open(name: str) -> bool:
    """Is a GRETA already open on this working folder? If so it is asked to show its window, and
    this start is to end there."""
    from PySide6.QtNetwork import QLocalSocket
    other = QLocalSocket()
    other.connectToServer(name)
    if not other.waitForConnected(700):
        return False
    if sys.platform == "win32":             # Windows lets the window come to the front only with this start's leave
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    other.write(b"show")
    other.flush()
    other.waitForBytesWritten(700)
    other.disconnectFromServer()
    return True


def answer_later_starts(name: str, window: QMainWindow):
    """Listen for a later start of GRETA on this working folder, and show this window to it."""
    from PySide6.QtNetwork import QLocalServer
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.UserAccessOption)
    if not server.listen(name):
        QLocalServer.removeServer(name)     # left behind by a GRETA that did not end in order (Mac, Linux)
        server.listen(name)

    def show():
        while server.hasPendingConnections():
            server.nextPendingConnection().deleteLater()
        if window.isMinimized():
            window.showNormal()
        window.show()
        window.raise_()
        window.activateWindow()
    server.newConnection.connect(show)
    return server


def main():
    app = QApplication(sys.argv)
    import getpass
    name = instance_name(config.ROOT, getpass.getuser())
    if already_open(name):                  # one GRETA at a time on a working folder: that one is shown instead
        sys.exit(0)
    icon = Path(getattr(sys, "_MEIPASS", "")) / "GRETA.ico"     # the Windows app (tools/build_windows.py) carries it;
    if sys.platform == "win32" and icon.is_file():              # a Mac app's windows need none
        app.setWindowIcon(QIcon(str(icon)))
    elif not getattr(sys, "frozen", False):                     # started from its code: no file to take it from, so it is drawn
        app.setWindowIcon(QIcon(QPixmap.fromImage(icon_art.at(256, icon_art.MAC_TILE if sys.platform == "darwin"
                                                              else icon_art.WINDOWS_TILE))))
    theme.apply(app)
    install_excepthook()
    try:
        config.ensure_dirs()
    except OSError as e:        # a Mac asks before an app may use Documents, and the answer can be no
        QMessageBox.critical(None, wording.NO_FOLDER_TITLE, wording.no_working_folder(
            str(config.ROOT), e.strerror or str(e), "Documents" in config.ROOT.parts))
        sys.exit(1)
    activity.note(f"{wording.LOG_OPENED} (GRETA {__version__})")
    app.aboutToQuit.connect(lambda: activity.note(wording.LOG_CLOSED))
    w = MainWindow()
    w.show()
    w._only = answer_later_starts(name, w)
    sys.exit(app.exec())
