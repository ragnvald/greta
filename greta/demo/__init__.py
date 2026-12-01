"""Atlantia: demonstration documents about a country that does not exist.

Six laws and three ESIA reports — a hospital, a hydropower dam and a gravel pit — written to
try GRETA with. Nothing in them is real. What the reports were written to show, requirement by
requirement, is in docs/atlantia.md.

The texts are kept here as plain text (atlantia/laws/*.txt and atlantia/assessments/*.txt) and
made into PDFs when the user asks for them: on the Documents tab, or by the tick box of the
Windows installer (`GRETA --add-demo`). They are added only to a working folder that holds no
documents: every ticked ESIA is compared with every ticked law, so a made-up law among real
ones would spoil an analysis.

The markup of the texts, one thing to a line:

    = title            the first line
    ~ line             on the front page, under the title
    # heading          a part of a law, a chapter of a report
    ## heading         a section
    - item             an item of a list
    | cell | cell |    a row of a table; the first row of a table names its columns

An empty line ends a paragraph. Every other line is text of a paragraph. The characters are
those of Windows-1252: the standard fonts of a PDF have no others.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from .. import config

SOURCE = Path(__file__).resolve().parent / "atlantia"
NOTICE = ("This document is fictitious. The Republic of Atlantia does not exist. The document was written to "
          "demonstrate GRETA, and any resemblance to real laws, projects, organisations or places is coincidental.")
HEADER = "Fictitious document, made to demonstrate GRETA. The Republic of Atlantia does not exist."


class NotEmpty(Exception):
    """The working folder holds documents already."""


def sources() -> list[tuple[str, Path]]:
    """(kind of document, the file with its text), the laws first."""
    # Not folders named regulations and eia: .gitignore leaves every folder of those names out, so that
    # nobody's documents are committed.
    return [(kind, path) for kind, folder in (("regulation", "laws"), ("eia", "assessments"))
            for path in sorted((SOURCE / folder).glob("*.txt"))]


def blocks(text: str) -> list[tuple[str, object]]:
    """The text as a list of (what it is, what it says), as the markup above has it."""
    out: list[tuple[str, object]] = []
    paragraph: list[str] = []
    table: list[list[str]] = []

    def close() -> None:
        if paragraph:
            out.append(("text", " ".join(paragraph)))
            paragraph.clear()
        if table:
            out.append(("table", [row[:] for row in table]))
            table.clear()

    marks = (("## ", "section"), ("# ", "part"), ("= ", "title"), ("~ ", "cover"), ("- ", "item"))
    for line in (raw.strip() for raw in text.splitlines()):
        if line.startswith("|"):
            if paragraph:
                close()
            table.append([cell.strip() for cell in line.strip("|").split("|")])
            continue
        mark = next(((m, what) for m, what in marks if line.startswith(m)), None)
        if mark or not line:
            close()
            if mark:
                out.append((mark[1], line[len(mark[0]):].strip()))
        else:
            if table:
                close()
            paragraph.append(line)
    close()
    return out


def render(source: Path, target: Path) -> None:
    """Write one document as a PDF. The same text always gives the same file, so that work
    GRETA has done on a document still holds if it is added again."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    base = getSampleStyleSheet()["Normal"]
    body = ParagraphStyle("body", parent=base, fontName="Helvetica", fontSize=10.5, leading=15, spaceAfter=7)
    style = {
        "body": body,
        "title":ParagraphStyle("title", parent=body, fontName="Helvetica-Bold", fontSize=22, leading=28, spaceAfter=18),
        "cover": ParagraphStyle("cover", parent=body, fontSize=13, leading=19, spaceAfter=3),
        "notice": ParagraphStyle("notice", parent=body, fontName="Helvetica-Oblique", borderWidth=0.8, borderPadding=9,
                                 borderColor=colors.grey, leftIndent=9, rightIndent=9),
        "part": ParagraphStyle("part", parent=body, fontName="Helvetica-Bold", fontSize=13, leading=17,
                               spaceBefore=12, spaceAfter=8, keepWithNext=1),
        "section": ParagraphStyle("section", parent=body, fontName="Helvetica-Bold", spaceBefore=5, spaceAfter=4,
                                  keepWithNext=1),
        "item": ParagraphStyle("item", parent=body, leftIndent=18, firstLineIndent=-10, spaceAfter=3),
        "cell": ParagraphStyle("cell", parent=body, fontSize=9, leading=12, spaceAfter=0),
        "head": ParagraphStyle("head", parent=body, fontName="Helvetica-Bold", fontSize=9, leading=12, spaceAfter=0),
    }
    width = A4[0] - 50 * mm
    parts = blocks(source.read_text(encoding="utf-8"))
    title = next(said for what, said in parts if what == "title")
    flow: list = [Spacer(1, 45 * mm)]
    front = True
    held: list = []             # a heading and what stands under it: kept on one page, so that no sentence is cut

    def release() -> None:
        if held:
            flow.append(KeepTogether(held[:]))
            held.clear()

    for what, said in parts:
        if front and what not in ("title", "cover"):          # the front page ends where the text begins
            flow += [Spacer(1, 25 * mm), Paragraph(NOTICE, style["notice"]), PageBreak()]
            front = False
        if what in ("part", "section") and any(getattr(x, "style", None) is not style["part"] for x in held):
            release()
        into = held if held or what in ("part", "section") else flow
        if what == "table":
            columns = len(said[0])
            longest = [max(12, min(45, max(len(row[i]) for row in said if i < len(row)))) for i in range(columns)]
            rows = [[Paragraph(escape(row[i] if i < len(row) else ""), style["head" if n == 0 else "cell"])
                     for i in range(columns)] for n, row in enumerate(said)]
            table = Table(rows, colWidths=[width * x / sum(longest) for x in longest], repeatRows=1)
            table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                       ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke)]))
            into += [table, Spacer(1, 8)]
        elif what == "item":
            into.append(Paragraph("– " + escape(said), style["item"]))
        else:
            into.append(Paragraph(escape(said), style["body" if what == "text" else what]))
    release()

    def furniture(canvas, doc) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawString(25 * mm, A4[1] - 14 * mm, HEADER)          # on every page, so no page can pass as real
        canvas.drawRightString(A4[0] - 25 * mm, 12 * mm, str(doc.page))
        canvas.restoreState()

    SimpleDocTemplate(str(target), pagesize=A4, leftMargin=25 * mm, rightMargin=25 * mm, topMargin=22 * mm,
                      bottomMargin=22 * mm, title=title, author="GRETA demonstration", subject=NOTICE,
                      invariant=1).build(flow, onFirstPage=furniture, onLaterPages=furniture)


def folder_has_documents() -> bool:
    """Is there a PDF in regulations/ or eia/ already, listed by GRETA or not?"""
    return any(p.suffix.lower() == ".pdf" and not p.name.startswith(".") and p.is_file()
               for folder in (config.REGS_DIR, config.EIA_DIR) for p in folder.rglob("*"))


def add() -> list[Path]:
    """Write the demonstration documents into the working folder; returns the files made.
    All of them are made before the first is put in its folder: it is all or nothing."""
    config.ensure_dirs()
    if folder_has_documents():
        raise NotEmpty("The working folder holds documents already.")
    with tempfile.TemporaryDirectory(dir=config.ROOT, prefix=".atlantia-") as made:   # the same disk: a move is one step
        ready = []
        for kind, source in sources():
            draft = Path(made) / f"{source.stem}.pdf"
            render(source, draft)
            ready.append((draft, (config.REGS_DIR if kind == "regulation" else config.EIA_DIR) / draft.name))
        for draft, target in ready:
            os.replace(draft, target)
    return [target for _, target in ready]


def main() -> int:
    """`GRETA --add-demo`, which the installer runs when its box is ticked. A working folder
    that holds documents is left as it is, and that is no failure."""
    try:
        add()
    except NotEmpty:
        return 0
    except Exception as e:
        print(f"The demonstration documents could not be added: {e}")     # in a built app there may be nowhere to print
        return 1
    return 0
