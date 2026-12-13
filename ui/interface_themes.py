"""Fixed reference palette for the VaporLock 2.0.8 settings interface."""
from dataclasses import dataclass
from pathlib import Path
import sys

CONTROL_DESK_COLORS = {
    "steel": "#b2cbe4",
    "cobalt": "#2877ff",
    "ice": "#f2f8ff",
    "baby": "#72e8ff",
    "ultraviolet": "#8ddaff",
    "carbon": "#07182e",
    "pink": "#ff92ab",
    "highlight": "#ffd492",
    "border": "#244366",
    "button_text": "#061225",
}


def painted_role(widget, role, fallback):
    return {
        "input": "#041122",
        "surface": "#07182e",
        "text": CONTROL_DESK_COLORS["ice"],
        "secondary": CONTROL_DESK_COLORS["steel"],
    }.get(role, fallback)


@dataclass(frozen=True)
class ControlDeskTheme:
    name: str = "VaporLock Settings 2.0.8"
    canvas: str = "#050b15"
    panel: str = "#07182e"
    accent: str = "#72e8ff"

    def palette(self):
        return dict(CONTROL_DESK_COLORS)


CONTROL_DESK = ControlDeskTheme()


def theme_stylesheet():
    theme = CONTROL_DESK
    colors = theme.palette()
    text, muted, border, accent = (colors[role] for role in ("ice", "steel", "border", "baby"))
    panel = theme.panel
    card = chrome = panel
    selected, selected_ink = "#172e35", "#b5f4df"
    input_base = "#09131f"
    button_text = colors["button_text"]
    selection_text = "#05070a"
    assets = Path(sys._MEIPASS) / "assets" if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1] / "assets"
    if (Path(__file__).resolve().parents[2]/'information/alpha-manifest.json').is_file():
        assets=Path(__file__).resolve().parents[2]/'assets'
    checkmark = (assets / "check-dark.svg").as_posix()
    up_arrow = (assets / "arrow-up-light.svg").as_posix()
    down_arrow = (assets / "arrow-down-light.svg").as_posix()
    return f'''
    QMainWindow, QDialog {{ background:{theme.canvas}; color:{text}; }}
    QWidget {{ color:{text}; selection-color:{selection_text}; selection-background-color:{accent}; }}
    QDialog QWidget {{ background:{panel}; }}
    QFrame#commandBar, QFrame#navigationDeck, QFrame#telemetryStrip {{ background:{chrome}; border-color:{border}; }}
    QFrame#updateBanner {{ background:{panel}; border:2px solid {colors['highlight']}; }}
    QScrollArea#policyReasonScroll, QScrollArea#policyReasonScroll QWidget {{ background:{panel}; border:0; }}
    QFrame#settingsCard, QFrame#metricCard, QFrame#signalPanel, QFrame#policyCommandDeck,
    QFrame#policyInspectorCard, QFrame#settingsTabs, QFrame#policyInspector, QFrame#secondaryTabRail,
    QFrame#policyTopMetric, QFrame#policyPreviewFooter {{ background:{card}; border-color:{border}; }}
    QFrame#settingsTabs QFrame#settingsCard, QFrame#policyInspector QFrame#policyInspectorCard {{ background:transparent; }}
    QFrame#settingsCard:hover, QFrame#metricCard:hover,
    QFrame#settingsTabs QFrame#settingsCard:hover {{ border-color:{accent}; }}
    QPushButton#guideLink {{ background:transparent; color:{accent}; border:0; text-decoration:underline; text-align:left; }}
    QPushButton#guideLink:hover {{ color:{text}; }}
    QPushButton#guideLink:focus {{ border:2px solid {accent}; }}
    QLabel#brandWordmark, QLabel#headerPage, QLabel#pageTitle, QLabel#fieldTitle, QLabel#metricValue,
    QLabel#policyWorkspaceTitle, QLabel#policyInspectorTitle, QLabel#policyCardTitle,
    QLabel#policyMetricValue, QLabel#policyTrackMetric, QLabel#policyConfidenceMetric,
    QLabel#signalValue, QLabel#hudValue, QLabel#policyControlValue {{ color:{text}; }}
    QLabel#muted, QLabel#detail, QLabel#fieldDescription, QLabel#headerProfile, QLabel#headerKicker, QLabel#brandPath, QLabel#metricCaption,
    QLabel#policyPreviewCaption, QLabel#policyWorkspaceSubtitle, QLabel#policyControlLabel,
    QLabel#policyMetricDetail, QLabel#signalCaption, QLabel#hudLabel {{ color:{muted}; }}
    QLabel#navGroup, QLabel#pageKicker, QLabel#sectionLabel, QLabel#brandKicker,
    QLabel#policyMetricCaption, QLabel#policyPreviewStatus {{ color:{accent}; }}
    QFrame#sectionRule, QFrame#secondaryTabDivider, QFrame#brandDivider, QFrame#signalDivider, QFrame#headerDivider, QFrame#navDivider {{ background:{border}; }}
    QFrame#pageHeading, QFrame#policyMainSurface {{ border-color:{border}; }}
    QFrame#sectionDot {{ background:{colors['pink']}; }}
    QLabel#navigationLogo {{ background:transparent; border:0; }}
    QLabel#editionBadge {{ background:{panel}; color:{muted}; border:1px solid {border}; }}
    QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit, QTextBrowser,
    QKeySequenceEdit {{ background:{input_base}; color:{text}; border:1px solid {border};
        selection-background-color:{accent}; selection-color:{selection_text}; }}
    QLineEdit {{ placeholder-text-color:{muted}; }}
    QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin:border; subcontrol-position:top right; width:20px; background:{panel}; border-left:1px solid {border}; }}
    QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin:border; subcontrol-position:bottom right; width:20px; background:{panel}; border-left:1px solid {border}; border-top:1px solid {border}; }}
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image:url("{up_arrow}"); width:10px; height:6px; }}
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QComboBox::down-arrow {{ image:url("{down_arrow}"); width:10px; height:6px; }}
    QComboBox QAbstractItemView, QListView, QListWidget, QTreeWidget, QTableWidget {{ background:{panel};
        color:{text}; alternate-background-color:{theme.canvas}; border:1px solid {border};
        selection-background-color:{selected}; selection-color:{selected_ink}; gridline-color:{border}; }}
    QListView::item:hover, QListWidget::item:hover, QTreeWidget::item:hover {{ background:{theme.canvas}; color:{text}; }}
    QListView::item:selected, QListWidget::item:selected, QTreeWidget::item:selected,
    QDialog#officialModelDialog QTreeWidget::item:selected {{ background:{selected}; color:{selected_ink}; }}
    QDialog#officialModelDialog QTreeWidget::item:selected:active,
    QDialog#officialModelDialog QTreeWidget::item:selected:!active {{ background:{selected}; color:{selected_ink}; }}
    QDialog#officialModelDialog, QDialog#officialModelDialog QTreeWidget {{ background:{panel}; color:{text}; }}
    QTabBar#officialModelGameTabs::tab, QTabBar#officialModelTypeTabs::tab {{ background:{panel}; color:{text}; border:1px solid {border}; padding:9px 14px; }}
    QTabBar#officialModelGameTabs::tab:selected, QTabBar#officialModelTypeTabs::tab:selected {{ background:{theme.canvas}; color:{accent}; border-bottom:3px solid {accent}; }}
    QTabBar#officialModelGameTabs::tab:focus, QTabBar#officialModelTypeTabs::tab:focus {{ border:2px dashed {accent}; }}
    QHeaderView::section, QDialog#officialModelDialog QHeaderView::section {{ background:{theme.canvas};
        color:{text}; border-color:{border}; }}
    QPushButton, QToolButton {{ background:{panel}; color:{text}; border:1px solid {border}; }}
    QPushButton:hover, QToolButton:hover {{ background:{theme.canvas}; color:{text}; border-color:{accent}; }}
    QPushButton#primaryButton, QPushButton#primaryButton:hover, QPushButton[missionPrimary="true"] {{ background:{accent}; color:{button_text}; border-color:{accent}; }}
    QPushButton#dangerButton, QPushButton#dangerButton:hover {{ background:{panel}; color:{colors['pink']}; border:2px solid {colors['pink']}; }}
    QPushButton:disabled, QToolButton:disabled {{ background:{panel}; color:{muted}; border-color:{border}; }}
    QPushButton#primaryButton:disabled, QPushButton#dangerButton:disabled {{ background:{panel}; color:{muted}; border:1px solid {border}; }}
    QCheckBox, QRadioButton {{ color:{text}; }}
    QCheckBox:disabled, QRadioButton:disabled, QComboBox:disabled, QLineEdit:disabled,
    QSpinBox:disabled, QDoubleSpinBox:disabled {{ color:{muted}; background:{panel}; }}
    QCheckBox::indicator {{ width:18px; height:18px; border-radius:3px; border:1px solid {border}; background:{panel}; }}
    QCheckBox::indicator:checked {{ background:{accent}; border:2px solid {selection_text}; image:url("{checkmark}"); }}
    QCheckBox::indicator:indeterminate {{ background:{accent}; border:3px dashed {selection_text}; }}
    QPushButton#navButton {{ background:transparent; color:{text}; border:0; border-left:3px solid transparent; }}
    QPushButton#navButton:hover {{ background:{theme.canvas}; color:{text}; }}
    QPushButton#navButton:checked {{ background:{theme.canvas}; color:{accent}; border-left:3px solid {accent}; font-weight:750; }}
    QPushButton#secondaryTabButton {{ background:transparent; color:{muted}; border:0; border-bottom:2px solid transparent; }}
    QPushButton#secondaryTabButton:hover {{ background:{theme.canvas}; color:{text}; }}
    QPushButton#secondaryTabButton:checked {{ background:{theme.canvas}; color:{accent}; border-bottom:3px solid {accent}; }}
    QPushButton:focus, QToolButton:focus, QComboBox:focus, QLineEdit:focus, QSpinBox:focus,
    QDoubleSpinBox:focus, QPlainTextEdit:focus, QTextBrowser:focus, QKeySequenceEdit:focus,
    QCheckBox:focus, QRadioButton:focus {{ border:2px solid {accent}; }}
    QMenu, QMenuBar, QToolTip {{ background:{panel}; color:{text}; border:1px solid {border}; }}
    QMenu::item:selected {{ background:{accent}; color:{selection_text}; }}
    QProgressBar {{ background:{panel}; color:{text}; border:1px solid {border}; }}
    QProgressBar::chunk {{ background:{accent}; }}
    QSlider::groove:horizontal {{ background:{border}; }}
    QSlider::sub-page:horizontal {{ background:{accent}; }}
    QSlider::handle:horizontal {{ background:{accent}; border:2px solid {selection_text}; width:10px; margin:-3px 0; }}
    QScrollBar:vertical, QScrollBar:horizontal {{ background:{panel}; }}
    QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background:{border}; }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background:{accent}; }}
    QLabel#statusPill, QLabel#statusPill[state="running"], QLabel#statusPill[state="stopping"] {{ background:{panel}; color:{text}; }}
    QLabel#statusPill[state="running"] {{ border-color:{accent}; }}
    QLabel#statusPill[state="stopping"] {{ border-color:{colors['highlight']}; }}
    QLabel#statusPill[state="error"] {{ background:{panel}; color:{text}; border-color:{colors['pink']}; }}
    QLabel#previewSurface, QLabel#policyPreviewSurface {{ background:#080D16; color:#B4BFCD; border-color:{border}; }}
    QWidget#datasetReviewCanvas {{ background:{panel}; color:{muted}; border-color:{border}; }}
    '''
