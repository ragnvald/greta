"""Look of the desktop app: a calm light scheme for review work.

Dark green is the working colour (environment, "go"), and it is the only green: it marks what
can be pressed and what is open. Everything it lies on is a warm, neutral grey, like paper. The
surfaces were once tinted with the green (a pale mint on every box and line); with a box under
every tab that became the colour of the whole window. Red/amber/green are kept for finding
status only, so colour in the tables always means status. Outside them a duller red marks what
ends things: Quit in the header, and Stop (beside “Run analysis”, and in the header during a run).
"""
from PySide6.QtGui import QColor, QPalette

PRIMARY, PRIMARY_DARK = "#1F5C4D", "#17463B"   # the icon is drawn in these too (icon_art)
PRIMARY_SOFT = "#EEEBE3"                       # the ground of a box that explains, a band of a table, a button under the mouse
BG, PANEL, LINE, TEXT, MUTED = "#F6F5F2", "#FFFFFF", "#D9D5CC", "#20262A", "#666A64"
TAB_IDLE, TAB_LINE = "#E9E6DF", "#C6C1B6"      # a tab that is not open, and the line under the row of tabs
HEAD = "#ECE9E2"                               # the head of a list or a table, and the side of the About window
FAINT, DIM = "#F0EEE9", "#A2A39B"              # what is switched off: its ground and its words
ALT, GRID = "#FAF9F6", "#E9E6DF"               # every other row of a list, and the lines between rows
ON_PRIMARY, ON_PRIMARY_LINE = "#E3E6DC", "#7D9A8B"      # small words and a thin line on the dark green
PRIMARY_OFF = "#A9B5AB"                        # the one filled button, when it cannot be pressed
BOX_LINE = "#7F9C8E"                           # the frame of a box that explains: green, the same all the way round,
                                               # and fainter than the frame of the open tab (thinner, and paler)

QSS = f"""
QWidget {{ color: {TEXT}; font-size: 13px; }}
QMainWindow, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {BG}; }}
#header {{ background: {PRIMARY}; }}
#header QLabel {{ color: white; }}
#appName {{ font-size: 20px; font-weight: 700; letter-spacing: 1px; }}
#pageBox {{ background: {PRIMARY_SOFT}; border: 1px solid {BOX_LINE}; border-radius: 4px; }}
#pageBox QLabel {{ background: transparent; }}
#appSub {{ color: {ON_PRIMARY}; font-size: 12px; }}
#aboutLink {{ background: transparent; color: {ON_PRIMARY}; font-size: 12px; border: 1px solid {ON_PRIMARY_LINE}; border-radius: 4px;
             padding: 2px 10px; }}
#aboutLink:hover {{ color: white; border-color: white; background: transparent; }}
#quitLink {{ background: #A8483F; color: white; font-size: 12px; border: 1px solid #D49A93; border-radius: 4px;
            padding: 2px 12px; }}
#quitLink:hover {{ background: #C0554A; border-color: white; }}
#quitLink:pressed {{ background: #8C3A33; }}
/* Stop: red while a run can be stopped, like Quit; plain and grey when there is nothing to stop. */
QPushButton#stopButton:enabled {{ background: #A8483F; color: white; border: 1px solid #8C3A33; font-weight: 600; }}
QPushButton#stopButton:enabled:hover {{ background: #C0554A; }}
QPushButton#stopButton:enabled:pressed {{ background: #8C3A33; }}
#aboutHead {{ font-size: 15px; font-weight: 700; color: {PRIMARY_DARK}; }}     /* the name of an instruction */

/* About: the band of the main window at the top, the topics at the left, the page beside them. */
#aboutBand {{ background: {PRIMARY}; }}
#aboutBand QLabel {{ color: {ON_PRIMARY}; background: transparent; font-size: 13px; }}
#aboutBand #aboutName {{ color: white; font-size: 26px; font-weight: 700; letter-spacing: 2px; }}
#aboutSide {{ background: {HEAD}; border: none; border-right: 1px solid {LINE}; }}
#aboutTopics {{ background: transparent; border: none; outline: none; font-size: 14px; }}
#aboutTopics::item {{ color: {MUTED}; padding: 10px 12px 10px 14px; border-left: 4px solid transparent; }}
#aboutTopics::item:hover {{ color: {TEXT}; background: {PRIMARY_SOFT}; }}
#aboutTopics::item:selected {{ color: {PRIMARY_DARK}; background: {PANEL}; border-left: 4px solid {PRIMARY}; }}
#aboutHint {{ color: {MUTED}; font-size: 12px; background: transparent; }}
#aboutPage {{ background: {PANEL}; border: none; padding: 18px 26px; }}
#aboutFoot {{ background: {BG}; border: none; border-top: 1px solid {LINE}; }}
#aboutFoot QLabel {{ color: {MUTED}; background: transparent; }}

/* Tabs that look like tabs. One green line, drawn by the pane, runs under the whole row; the row
   lies 2px over it and is transparent, so the line is seen through it. A tab that is not open
   stops 2px short of the bottom (its grey sides never reach the line). The open tab goes all the
   way down and covers the line with the colour of the page, and its own sides and top are the
   same green at the same width: the line goes up, round the name and down again, unbroken. */
QTabWidget::pane {{ border: none; border-top: 2px solid {PRIMARY}; background: {BG}; top: -2px; }}
QTabWidget::tab-bar {{ alignment: left; left: 16px; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: {TAB_IDLE}; color: {MUTED}; font-size: 14px; padding: 8px 24px; margin: 10px 4px 2px 0;
               border: 1px solid {TAB_LINE}; border-bottom: none;
               border-top-left-radius: 6px; border-top-right-radius: 6px; }}
QTabBar::tab:hover:!selected {{ color: {TEXT}; background: {PRIMARY_SOFT}; }}
QTabBar::tab:selected {{ background: {BG}; color: {PRIMARY_DARK}; font-weight: 700;
                        margin: 6px 4px 0 0; padding: 11px 23px 10px 23px;
                        border: 2px solid {PRIMARY}; border-bottom: none; }}

QGroupBox {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 6px; margin-top: 22px; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 4px; top: 2px; color: {PRIMARY_DARK}; }}
QGroupBox QLabel {{ font-weight: 400; }}

QPushButton {{ background: {PANEL}; border: 1px solid {LINE}; border-radius: 5px; padding: 6px 14px; }}
QPushButton:hover {{ border-color: {PRIMARY}; background: {PRIMARY_SOFT}; }}
QPushButton:disabled {{ color: {DIM}; background: {FAINT}; }}
QPushButton[primary="true"] {{ background: {PRIMARY}; color: white; border-color: {PRIMARY}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {PRIMARY_DARK}; }}
QPushButton[primary="true"]:disabled {{ background: {PRIMARY_OFF}; border-color: {PRIMARY_OFF}; color: white; }}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{ background: {PANEL}; border: 1px solid {LINE};
    border-radius: 4px; padding: 4px 6px; selection-background-color: {PRIMARY}; selection-color: white; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {PRIMARY}; }}

QTreeWidget, QTableWidget {{ background: {PANEL}; alternate-background-color: {ALT}; border: 1px solid {LINE};
    gridline-color: {GRID}; selection-background-color: {PRIMARY_SOFT}; selection-color: {TEXT}; }}
QHeaderView::section {{ background: {HEAD}; color: {PRIMARY_DARK}; font-weight: 600; padding: 6px 8px;
    border: none; border-right: 1px solid {LINE}; border-bottom: 1px solid {LINE}; }}
QProgressBar {{ border: 1px solid {LINE}; border-radius: 4px; background: {PANEL}; text-align: center; height: 18px; }}
QProgressBar::chunk {{ background: {PRIMARY}; border-radius: 3px; }}
#help {{ background: {PANEL}; border: none; padding: 18px 40px; }}
#caption {{ color: {MUTED}; padding: 2px 2px 4px 2px; }}
#next {{ background: {PRIMARY_SOFT}; border: 1px solid {BOX_LINE}; border-radius: 4px; }}
#next QLabel {{ background: transparent; }}
#outcome {{ border: 1px solid {LINE}; border-left: 6px solid {PRIMARY}; border-radius: 4px; background: {PANEL}; }}
#outcome[kind="done"] {{ background: #E3F3E8; border-color: #9CCDAE; border-left-color: #2E8B57; }}
#outcome[kind="cancelled"] {{ background: #FBF3DC; border-color: #E2CF94; border-left-color: #B58900; }}
#outcome[kind="error"] {{ background: #FBE9E6; border-color: #E5B1A9; border-left-color: #C0392B; }}
#outcome QLabel {{ background: transparent; }}
#outcomeHead {{ font-size: 17px; font-weight: 700; }}
#boxSub {{ color: {PRIMARY_DARK}; font-weight: 600; padding: 0 2px 2px 2px; }}
/* Reporting setup: the parts of a report as lines that can be dragged, between two that stay put. */
#partList {{ background: transparent; border: none; outline: none; }}      /* the lines are drawn by gui.PartLine */
QLabel#fixedPart {{ background: {HEAD}; color: {MUTED}; border: 1px solid {LINE}; border-radius: 5px; padding: 5px 10px; }}
QSplitter::handle {{ background: {LINE}; }}
"""


HELP_CSS = f"""
body {{ font-size: 14px; color: {TEXT}; }}
h1 {{ color: {PRIMARY_DARK}; font-size: 26px; }}
h2 {{ color: {PRIMARY_DARK}; font-size: 20px; margin-top: 28px; }}
h3 {{ color: {PRIMARY}; font-size: 15px; margin-top: 16px; }}
p, li {{ line-height: 140%; }}
p.lead {{ font-size: 16px; }}
p.pic, td.pic {{ line-height: 100%; }}
.hint {{ color: {MUTED}; font-size: 12px; }}
p.note {{ background-color: {PRIMARY_SOFT}; padding: 10px; }}
a {{ color: {PRIMARY}; }}
code {{ background-color: {FAINT}; }}
table.grid {{ border: 1px solid {LINE}; border-collapse: collapse; margin-top: 6px; margin-bottom: 10px; }}
table.grid th {{ background-color: {HEAD}; color: {PRIMARY_DARK}; text-align: left; border: 1px solid {LINE}; }}
table.grid td {{ border: 1px solid {LINE}; }}
"""


ABOUT_CSS = f"""
body {{ font-size: 13px; color: {TEXT}; }}
h1 {{ color: {PRIMARY_DARK}; font-size: 22px; margin-top: 0px; margin-bottom: 12px; }}
h3 {{ color: {PRIMARY}; font-size: 14px; margin-top: 14px; margin-bottom: 3px; }}
p {{ line-height: 135%; margin-top: 0px; margin-bottom: 0px; }}
td.lead {{ background-color: {PRIMARY_SOFT}; border-left: 4px solid {PRIMARY}; font-size: 14px; }}
td.path {{ background-color: {FAINT}; border: 1px solid {LINE}; font-family: Consolas, Menlo, monospace; }}
a {{ color: {PRIMARY}; }}
"""


def apply(app) -> None:
    app.setStyle("Fusion")            # same look on every platform; tabs can be left-aligned
    pal = QPalette()
    for role, col in ((QPalette.Window, BG), (QPalette.Base, PANEL), (QPalette.AlternateBase, ALT),
                      (QPalette.Text, TEXT), (QPalette.WindowText, TEXT), (QPalette.ButtonText, TEXT),
                      (QPalette.Button, PANEL), (QPalette.Highlight, PRIMARY), (QPalette.HighlightedText, "#FFFFFF"),
                      (QPalette.PlaceholderText, DIM), (QPalette.ToolTipBase, PANEL), (QPalette.ToolTipText, TEXT)):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)               # fixed light palette: readable also when the OS is in dark mode
    app.setStyleSheet(QSS)
