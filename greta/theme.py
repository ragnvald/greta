"""Look of the desktop app: a calm light scheme for review work.

Green-teal is the working colour (environment, "go"); red/amber/green are kept
for finding status only, so colour in the tables always means status. The one red
thing outside them is the Quit button in the header, in a duller red.
"""
from PySide6.QtGui import QColor, QPalette

PRIMARY, PRIMARY_DARK, PRIMARY_SOFT = "#1F5C4D", "#17463B", "#E3EFEB"
BG, PANEL, LINE, TEXT, MUTED = "#F3F5F4", "#FFFFFF", "#CFD8D5", "#1E2A2E", "#5F6F6B"
TAB_IDLE, TAB_LINE = "#E2E8E5", "#B7C4BF"      # a tab that is not open, and the line under the row of tabs

QSS = f"""
QWidget {{ color: {TEXT}; font-size: 13px; }}
QMainWindow, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {BG}; }}
#header {{ background: {PRIMARY}; }}
#header QLabel {{ color: white; }}
#appName {{ font-size: 20px; font-weight: 700; letter-spacing: 1px; }}
#about {{ background: {PRIMARY_SOFT}; border: 1px solid {LINE}; border-left: 4px solid {PRIMARY};
          border-radius: 4px; padding: 10px 14px; margin-bottom: 4px; }}
#appSub {{ color: #CFE3DC; font-size: 12px; }}
#aboutLink {{ background: transparent; color: #CFE3DC; font-size: 12px; border: 1px solid #5E8B7F; border-radius: 4px;
             padding: 2px 10px; }}
#aboutLink:hover {{ color: white; border-color: white; background: transparent; }}
#quitLink {{ background: #A8483F; color: white; font-size: 12px; border: 1px solid #D49A93; border-radius: 4px;
            padding: 2px 12px; }}
#quitLink:hover {{ background: #C0554A; border-color: white; }}
#quitLink:pressed {{ background: #8C3A33; }}
#aboutHead {{ font-size: 15px; font-weight: 700; color: {PRIMARY_DARK}; }}     /* the name of an instruction */

/* About: the band of the main window at the top, the topics at the left, the page beside them. */
#aboutBand {{ background: {PRIMARY}; }}
#aboutBand QLabel {{ color: #CFE3DC; background: transparent; font-size: 13px; }}
#aboutBand #aboutName {{ color: white; font-size: 26px; font-weight: 700; letter-spacing: 2px; }}
#aboutSide {{ background: #E8EDEB; border: none; border-right: 1px solid {LINE}; }}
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
QPushButton:disabled {{ color: #9AA7A3; background: #ECEFEE; }}
QPushButton[primary="true"] {{ background: {PRIMARY}; color: white; border-color: {PRIMARY}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background: {PRIMARY_DARK}; }}
QPushButton[primary="true"]:disabled {{ background: #9DB8B0; border-color: #9DB8B0; color: white; }}

QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {{ background: {PANEL}; border: 1px solid {LINE};
    border-radius: 4px; padding: 4px 6px; selection-background-color: {PRIMARY}; selection-color: white; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {PRIMARY}; }}

QTreeWidget, QTableWidget {{ background: {PANEL}; alternate-background-color: #F7F9F8; border: 1px solid {LINE};
    gridline-color: #E4E9E7; selection-background-color: {PRIMARY_SOFT}; selection-color: {TEXT}; }}
QHeaderView::section {{ background: #E8EDEB; color: {PRIMARY_DARK}; font-weight: 600; padding: 6px 8px;
    border: none; border-right: 1px solid {LINE}; border-bottom: 1px solid {LINE}; }}
QProgressBar {{ border: 1px solid {LINE}; border-radius: 4px; background: {PANEL}; text-align: center; height: 18px; }}
QProgressBar::chunk {{ background: {PRIMARY}; border-radius: 3px; }}
#help {{ background: {PANEL}; border: none; padding: 18px 40px; }}
#caption {{ color: {MUTED}; padding: 2px 2px 4px 2px; }}
#next {{ background: {PRIMARY_SOFT}; border: 1px solid {LINE}; border-left: 4px solid {PRIMARY}; border-radius: 4px; }}
#next QLabel {{ background: transparent; }}
#outcome {{ border: 1px solid {LINE}; border-left: 6px solid {PRIMARY}; border-radius: 4px; background: {PANEL}; }}
#outcome[kind="done"] {{ background: #E3F3E8; border-color: #9CCDAE; border-left-color: #2E8B57; }}
#outcome[kind="cancelled"] {{ background: #FBF3DC; border-color: #E2CF94; border-left-color: #B58900; }}
#outcome[kind="error"] {{ background: #FBE9E6; border-color: #E5B1A9; border-left-color: #C0392B; }}
#outcome QLabel {{ background: transparent; }}
#outcomeHead {{ font-size: 17px; font-weight: 700; }}
#boxSub {{ color: {PRIMARY_DARK}; font-weight: 600; padding: 0 2px 2px 2px; }}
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
code {{ background-color: #ECEFEE; }}
table.grid {{ border: 1px solid {LINE}; border-collapse: collapse; margin-top: 6px; margin-bottom: 10px; }}
table.grid th {{ background-color: #E8EDEB; color: {PRIMARY_DARK}; text-align: left; border: 1px solid {LINE}; }}
table.grid td {{ border: 1px solid {LINE}; }}
"""


ABOUT_CSS = f"""
body {{ font-size: 13px; color: {TEXT}; }}
h1 {{ color: {PRIMARY_DARK}; font-size: 22px; margin-top: 0px; margin-bottom: 12px; }}
h3 {{ color: {PRIMARY}; font-size: 14px; margin-top: 14px; margin-bottom: 3px; }}
p {{ line-height: 135%; margin-top: 0px; margin-bottom: 0px; }}
td.lead {{ background-color: {PRIMARY_SOFT}; border-left: 4px solid {PRIMARY}; font-size: 14px; }}
td.path {{ background-color: #ECEFEE; border: 1px solid {LINE}; font-family: Consolas, Menlo, monospace; }}
a {{ color: {PRIMARY}; }}
"""


def apply(app) -> None:
    app.setStyle("Fusion")            # same look on every platform; tabs can be left-aligned
    pal = QPalette()
    for role, col in ((QPalette.Window, BG), (QPalette.Base, PANEL), (QPalette.AlternateBase, "#F7F9F8"),
                      (QPalette.Text, TEXT), (QPalette.WindowText, TEXT), (QPalette.ButtonText, TEXT),
                      (QPalette.Button, PANEL), (QPalette.Highlight, PRIMARY), (QPalette.HighlightedText, "#FFFFFF"),
                      (QPalette.PlaceholderText, "#9AA7A3"), (QPalette.ToolTipBase, PANEL), (QPalette.ToolTipText, TEXT)):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)               # fixed light palette: readable also when the OS is in dark mode
    app.setStyleSheet(QSS)
