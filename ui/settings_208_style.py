"""Native rendering of the supplied VaporLock 2.0.8 settings design.

Fonts and fluid atmosphere come from the user's HTML reference. Both the native
controls and the dynamically deformed backdrop render at device resolution.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import sys
from time import monotonic

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QThreadPool, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QSlider, QStyle, QStyleOptionSlider, QWidget

from vlui_native_typography import scaled_native_stylesheet
from settings_208_vapor import (SoftwareFrameWorker,VaporGLSurface,paint_software_vapor,
                               software_frame)

UI_FAMILY = "Inter"
MONO_FAMILY = "DM Mono"
BRAND_FAMILY = "Barlow Condensed"

REFERENCE_COLORS = {
    "canvas": "#050b15", "atmosphere_base": "#040d1f", "chrome": "#061225",
    "panel": "#07182e", "input": "#041122", "text": "#f2f8ff",
    "secondary": "#b2cbe4", "accent": "#72e8ff", "number": "#8ddaff",
    "blue": "#2877ff", "primary": "#164d91", "switch": "#217dff",
    "border": "#244366", "danger": "#ff92ab",
}
VAPOR_LEVELS = (.44, .73, 1., 0.)
BASE_TEXT_SIZE = 15
FIELD_TEXT_SIZE = 15
NAV_TEXT_SIZE = 13
CHROME_TEXT_SIZE = 14


def asset_path(name: str) -> Path:
    if not name or Path(name).name != name:
        raise ValueError("Expected a settings asset filename")
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    # Source-export installs keep authored Python in app/ and assets beside it.
    if (Path(__file__).resolve().parents[2] / "information/alpha-manifest.json").is_file():
        root = Path(__file__).resolve().parents[2]
    return root / "assets" / "settings208" / name


def install_reference_fonts(application: QApplication) -> tuple[str, ...]:
    """Register the embedded OFL fonts once per Qt application."""
    cached = getattr(application, "_settings208_font_families", None)
    if cached is not None:
        return cached
    families = []
    for filename in ("Inter-Regular.ttf", "Inter-Bold.ttf", "DMMono-Regular.ttf", "Barlow-Condensed-BoldItalic.ttf"):
        font_id = QFontDatabase.addApplicationFont(str(asset_path(filename)))
        loaded = QFontDatabase.applicationFontFamilies(font_id)
        if font_id < 0 or not loaded:
            raise RuntimeError("A bundled settings font is missing or unreadable: " + filename)
        families.extend(loaded)
    application._settings208_font_families = tuple(dict.fromkeys(families))
    application.setFont(reference_font())
    return application._settings208_font_families


def reference_font(role: str = "ui", pixel_size: int = BASE_TEXT_SIZE) -> QFont:
    if role not in ("ui", "strong", "mono", "brand"):
        raise ValueError("Unknown reference font role")
    font = QFont(BRAND_FAMILY if role == "brand" else MONO_FAMILY if role == "mono" else UI_FAMILY)
    font.setPixelSize(max(1, int(pixel_size)))
    if role in ("strong", "brand"):
        font.setWeight(QFont.Weight.Bold)
    if role == "brand":
        font.setItalic(True)
    if role == "mono":
        font.setStyleHint(QFont.StyleHint.Monospace)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.NoSubpixelAntialias)
    return font


def reference_stylesheet(scale: str = "1", visual_scale: float = 1.) -> str:
    """Append after older workspace rules so the supplied design wins."""
    if isinstance(visual_scale,bool) or not isinstance(visual_scale,(int,float)) or not math.isfinite(visual_scale) or visual_scale<1:
        raise ValueError('Expected a finite presentation zoom of at least one')
    factor = float(scale)
    up = (asset_path("Inter-Regular.ttf").parents[1] / "arrow-up-light.svg").as_posix()
    down = (asset_path("Inter-Regular.ttf").parents[1] / "arrow-down-light.svg").as_posix()
    check = (asset_path("Inter-Regular.ttf").parents[1] / "check-dark.svg").as_posix()
    switch_on = asset_path("switch-on.svg").as_posix()
    switch_off = asset_path("switch-off.svg").as_posix()
    source=scaled_native_stylesheet(f'''
QWidget {{ font-family:"Inter", "Microsoft YaHei UI", sans-serif; font-size:15px;
    color:#f2f8ff; selection-background-color:#1d559d; selection-color:#f2f8ff; }}
QMainWindow {{ background:#050b15; }}
QWidget#root {{ background:transparent; border:0; border-radius:0; }}
QScrollArea, QScrollArea::viewport, QScrollArea > QWidget > QWidget,
QStackedWidget, QStackedWidget > QWidget, QWidget#settingsTabContent,
QWidget#deskAdvancedList, QFrame#missionTaskPanel, QFrame#missionTaskColumn,
QFrame#settings208Columns {{ background:transparent; border:0; }}
QDialog {{ background:#071c35; border:1px solid #335f88; }}
QDialog QWidget {{ background:transparent; }}
QFrame#commandBar, QFrame#settings208Header {{ background:rgba(6,18,37,250);
    border:0; border-bottom:1px solid rgba(124,186,250,69); border-radius:0; }}
QFrame#navigationDeck, QFrame#monitoringNavigation, QFrame#settings208Navigation {{
    background:rgba(6,18,37,240); border:0; border-right:1px solid rgba(146,202,255,34); border-radius:0; }}
QFrame#telemetryStrip, QFrame#settings208Footer {{ background:rgba(6,18,37,238);
    border:0; border-top:1px solid rgba(176,223,255,41); border-radius:0; }}
QFrame#settingsCard, QFrame#settings208Card, QFrame#metricCard, QFrame#signalPanel,
QFrame#policyCommandDeck, QFrame#policyInspectorCard, QFrame#policyInspector {{
    background:rgba(8,26,48,220); border:1px solid rgba(157,215,255,40); border-radius:6px; }}
QFrame#settingsCard:hover, QFrame#metricCard:hover {{ background:rgba(8,26,48,225);
    border:1px solid rgba(157,215,255,66); }}
QFrame#settingRow, QFrame#settings208Row {{ background:transparent; border:0; border-radius:4px; }}
QFrame#settingRow:hover, QFrame#settings208Row:hover {{ background:rgba(136,202,255,17); }}
QFrame#settings208FieldRow {{ background:transparent; border:0; border-radius:4px; }}
QFrame#settings208FieldRow:hover {{ background:rgba(136,202,255,17); }}
QFrame#settings208SectionBar {{ background:rgba(7,24,46,218);
    border:1px solid rgba(157,215,255,32); border-radius:6px; }}
QFrame#settings208Drawer {{ background:rgba(3,15,34,225);
    border:1px solid rgba(178,234,255,70); border-radius:8px; }}
QFrame#settings208Profile {{ background:transparent; border:0; }}
QLabel {{ background:transparent; border:0; }}
QLabel#fieldTitle, QLabel#settings208FieldLabel {{ color:#e2ecfa; font-size:15px; font-weight:400; }}
QFrame[quickSetting="true"] QLabel#settings208FieldLabel {{ font-size:14px; }}
QLabel#fieldDescription, QLabel#muted, QLabel#detail, QLabel#settings208Help,
QLabel#settings208Subtitle, QLabel#metricCaption, QLabel#policyWorkspaceSubtitle {{
    color:#b2cbe4; font-size:14px; font-weight:400; }}
QLabel#pageTitle, QLabel#settings208Title, QLabel#policyWorkspaceTitle {{
    color:#f2f8ff; font-family:"Inter"; font-size:17px; font-weight:700; }}
QLabel#pageTitle {{ font-size:22px; }}
QLabel#pageKicker, QLabel#brandKicker {{ color:#89bddf; font-size:11px; letter-spacing:1px; }}
QLabel#sectionLabel, QLabel#policyCardTitle, QLabel#fieldGroupTitle {{
    color:#89bddf; font-size:15px; font-weight:700; }}
QLabel#settings208CardTitle {{ color:#89bddf; font-size:15px; font-weight:700; }}
QLabel#settings208OffsetHelp {{ color:#b2cbe4; font-size:12px; }}
QPushButton#settings208RestoreOffsets {{
    background:transparent; color:#72e8ff; font-size:13px; font-weight:700;
    border:0; padding:0; min-height:{round(22 * factor)}px; }}
QPushButton#settings208RestoreOffsets:hover {{ background:#153553; }}
QLabel#settings208SectionTitle {{ color:#f2f8ff; font-size:16px; font-weight:700; }}
QFrame#settings208SectionBar QPushButton {{ font-size:14px; min-height:{round(22*factor)}px; padding:1px 6px; }}
QToolButton#settings208Filter {{ min-width:0; min-height:0; padding:0; border:0; background:transparent; }}
QToolButton#settings208Filter:hover, QToolButton#settings208Filter:checked {{
    background:#184277; border:1px solid #397ac1; }}
QFrame#settings208SectionBar[quickHeader="true"] QPushButton#settings208Action {{
    font-size:13px; padding:0 4px; min-height:{round(23*factor)}px; }}
QPushButton[settings208ActivationMode="hold"], QPushButton[settings208ActivationMode="toggle"] {{
    background:#0b1e34; color:#b2cbe4; border:1px solid transparent; border-radius:4px; }}
QPushButton[settings208ActivationMode="hold"]:checked, QPushButton[settings208ActivationMode="toggle"]:checked {{
    background:#184277; color:#b4eaff; border-color:#184277; }}
QLabel#settings208Number, QLabel#policyControlValue, QLabel#metricValue,
QLabel#signalValue, QLabel#hudValue {{ color:#8ddaff; font-family:"Inter"; font-weight:700; }}
QLabel#settings208Brand, QLabel#brandWordmark {{ font-family:"Barlow Condensed";
    font-style:italic; font-size:23px; font-weight:700; color:#f2f8ff; }}
QLabel#settings208Status {{ color:#b2cbe4; font-size:14px; }}
QFrame#sectionRule, QFrame#secondaryTabDivider, QFrame#brandDivider,
QFrame#navDivider, QFrame#signalDivider {{ background:rgba(144,206,255,32); border:0; }}
QFrame#pageHeading {{ background:transparent; border:0; }}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit,
QTextBrowser, QKeySequenceEdit {{ background:rgba(4,17,34,210); color:#f2f8ff;
    border:1px solid rgba(162,220,255,45); border-radius:4px;
    min-height:25px; padding:2px 7px; selection-background-color:#1d559d; }}
QSpinBox, QDoubleSpinBox {{ color:#8ddaff; font-weight:700; }}
QLineEdit#settings208Search {{ background:#041020; border:1px solid rgba(184,220,255,51);
    min-height:24px; border-radius:5px; padding:2px 9px; font-weight:400; }}
QLineEdit {{ placeholder-text-color:#b2cbe4; }}
QComboBox::drop-down {{ border:0; width:22px; }}
QComboBox::down-arrow {{ image:url("{down}"); width:9px; height:6px; }}
QComboBox[settings208SideChoice="true"]::down-arrow {{ image:none; width:0; height:0; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin:border;
    subcontrol-position:top right; width:18px; background:transparent; border:0; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin:border;
    subcontrol-position:bottom right; width:18px; background:transparent; border:0; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image:url("{up}"); width:9px; height:6px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image:url("{down}"); width:9px; height:6px; }}
QComboBox QAbstractItemView {{ background:#071c35; color:#f2f8ff;
    border:1px solid #335f88; selection-background-color:#246ed3; selection-color:#f2f8ff; }}
QPushButton, QToolButton {{ background:rgba(12,40,69,150); color:#d4e8ff;
    border:1px solid rgba(175,218,255,50); border-radius:5px; min-height:25px;
    padding:3px 9px; font-size:15px; font-weight:400; }}
QToolButton {{ min-width:26px; max-width:16000000px; padding:2px 5px; }}
QPushButton:hover, QToolButton:hover {{ background:rgba(34,82,138,135);
    border-color:#72e8ff; color:#f2f8ff; }}
QPushButton#settings208Action, QToolButton#settings208Action {{ background:transparent; border:1px solid transparent;
    min-height:24px; padding:2px 7px; font-size:14px; }}
QPushButton#settings208Action:hover, QToolButton#settings208Action:hover {{ background:rgba(136,187,238,22); border-color:#335f88; }}
QPushButton#settings208Action:checked, QPushButton#settings208PageButton:checked,
QPushButton#settings208Choice:checked {{ background:#184277; color:#b4eaff; border-color:#397ac1; }}
QPushButton#settings208Action[settings208ActivationMode] {{ background:#0b1e34; color:#b2cbe4; border-color:transparent; }}
QPushButton#settings208Action[settings208ActivationMode]:checked {{ background:#184277; color:#b4eaff; }}
QPushButton#settings208Action[workflowTab="true"] {{ background:rgba(22,67,114,110); color:#a4eaff;
    border-radius:3px; border-bottom:2px solid #3176ab; padding:1px 3px; }}
QPushButton#settings208Action[workflowTab="true"]:hover, QPushButton#settings208Action[workflowTab="true"]:focus {{
    background:#163e69; border-bottom-color:#72e8ff; color:#effbff; }}
QFrame#settings208Footer QPushButton#settings208Action {{ text-align:left; background:#0f2c4a; color:#c9eaff;
    border:0; min-height:{round(18*factor)}px; max-height:{round(22*factor)}px; padding:0 7px; font-size:13px; }}
QFrame#settings208Footer QPushButton#settings208Action:hover {{ background:#184277; }}
QPushButton#settings208Action[settings208Details="true"] {{ background:rgba(22,67,114,130); color:#72e8ff; }}
QToolButton#settings208Save {{ background:#164d91; color:#def5ff; border:1px solid #397ac1;
    border-radius:5px; min-height:24px; padding:2px 8px; font-size:14px; font-weight:700; }}
QPushButton#primaryButton, QPushButton[missionPrimary="true"],
QPushButton#primaryButton:hover, QPushButton[missionPrimary="true"]:hover {{
    background:#164d91; color:#def5ff; border:1px solid #397ac1; font-weight:700; }}
QPushButton#dangerButton, QPushButton#dangerButton:hover {{ background:rgba(96,33,59,160);
    color:#ffb1c1; border:1px solid #b75d78; }}
QPushButton:disabled, QToolButton:disabled, QLineEdit:disabled, QComboBox:disabled,
QSpinBox:disabled, QDoubleSpinBox:disabled {{ background:rgba(8,24,43,150);
    color:#6c8aa9; border-color:rgba(136,184,224,34); }}
QPushButton#settings208NavButton, QPushButton#navButton, QPushButton#monitoringTab {{
    background:transparent; color:#bfd1e6; border:0; border-left:2px solid transparent;
    border-radius:0; min-height:0; padding:2px 6px; text-align:left;
    font-size:14px; font-weight:400; }}
QPushButton#settings208NavButton:hover, QPushButton#navButton:hover,
QPushButton#monitoringTab:hover {{ background:rgba(32,124,255,28); color:#f2f8ff; }}
QPushButton#settings208NavButton:checked, QPushButton#navButton:checked,
QPushButton#monitoringTab:checked {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0,
    stop:0 rgba(32,124,255,85),stop:1 rgba(29,132,236,0));
    color:#f2f8ff; border-left:2px solid #72e8ff; font-weight:700; }}
QComboBox#settings208NavCombo {{ background:#081e38; color:#f2f8ff; min-height:28px; }}
QPushButton#settings208NavButton {{ font-size:{NAV_TEXT_SIZE}px; padding:1px 0 1px 10px; }}
QFrame#settings208NavDivider {{ margin:4px 17px; border:0; background:rgba(172,218,255,39); }}
QFrame#secondaryTabRail {{ background:rgba(6,18,37,180);
    border:0; border-bottom:1px solid rgba(172,218,255,39); }}
QPushButton#secondaryTabButton {{ background:transparent; color:#b2cbe4;
    border:0; border-bottom:2px solid transparent; border-radius:0;
    min-height:26px; padding:4px 10px; font-size:15px; }}
QPushButton#secondaryTabButton:checked {{ background:rgba(34,82,138,90);
    border-bottom:2px solid #72e8ff; color:#f2f8ff; }}
QFrame#settingsTabs {{ background:transparent; border:0; }}
QFrame#settingsTabs QFrame#settingsCard {{ background:rgba(8,26,48,220);
    border:1px solid rgba(157,215,255,40); border-radius:6px; }}
QFrame#settingsTabs QFrame#settingsCard:hover {{ background:rgba(8,26,48,225); }}
QCheckBox, QRadioButton {{ background:transparent; color:#e2ecfa; spacing:8px; }}
QCheckBox::indicator {{ width:17px; height:17px; border:1px solid #6986a1;
    border-radius:3px; background:#20344b; }}
QCheckBox::indicator:checked {{ image:url("{check}"); background:#72e8ff; border:1px solid #81deff; }}
QCheckBox[missionStateCaption="true"]::indicator {{ image:none; width:33px; height:17px;
    border-radius:8px; background:#20344b; border:1px solid #6986a1; }}
QCheckBox[missionStateCaption="true"]::indicator:checked {{ image:none;
    background:#217dff; border-color:#81deff; }}
QCheckBox[missionSwitch="true"]::indicator {{ width:{round(33*factor)}px; height:{round(17*factor)}px;
    border:0; border-radius:0; background:transparent; image:url("{switch_off}"); }}
QCheckBox[missionSwitch="true"]::indicator:checked {{ background:transparent; image:url("{switch_on}"); }}
QRadioButton::indicator {{ width:15px; height:15px; background:#20344b;
    border:1px solid #6986a1; border-radius:8px; }}
QRadioButton::indicator:checked {{ background:#72e8ff; border:4px solid #153553; }}
QSlider {{ background:transparent; min-height:24px; }}
QSlider::groove:horizontal {{ background:rgba(153,202,250,66); height:6px; border:0; }}
QSlider::sub-page:horizontal {{ background:qlineargradient(x1:0,y1:0,x2:1,y2:0,
    stop:0 #2877ff,stop:.52 #369fff,stop:1 #66eeff); border:0; }}
QSlider::handle:horizontal {{ background:transparent; border:0; width:1px; margin:0; }}
QScrollBar:vertical {{ background:rgba(4,16,32,145); width:7px; margin:0; border:0; }}
QScrollBar:horizontal {{ background:rgba(4,16,32,145); height:7px; margin:0; border:0; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background:#335b80;
    min-width:22px; min-height:22px; border-radius:3px; }}
QScrollBar::handle:hover {{ background:#72e8ff; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height:0; width:0; border:0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
QMenu, QToolTip {{ background:#071c35; color:#f2f8ff; border:1px solid #335f88; padding:6px; }}
QMenu::item:selected {{ background:#1d559d; color:#f2f8ff; }}
QListWidget, QTreeWidget, QTableWidget, QListView, QTreeView, QTableView {{
    background:rgba(4,17,34,210); color:#f2f8ff; border:1px solid rgba(162,220,255,45);
    border-radius:5px; alternate-background-color:#0b203a; gridline-color:#244366;
    selection-background-color:#1d559d; selection-color:#f2f8ff; }}
QHeaderView::section {{ background:#0b203a; color:#b2cbe4; border:0;
    border-bottom:1px solid #244366; padding:6px; font-size:14px; }}
QProgressBar {{ background:#041122; color:#f2f8ff; border:1px solid #244366;
    border-radius:4px; text-align:center; min-height:20px; }}
QProgressBar::chunk {{ background:#2877ff; border-radius:3px; }}
QLabel#previewSurface, QLabel#policyPreviewSurface {{
    background:rgba(3,16,35,168); border:1px solid rgba(132,207,255,64);
    border-radius:8px; color:#b2cbe4; }}
QPushButton:focus, QToolButton:focus, QComboBox:focus, QLineEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QKeySequenceEdit:focus, QPlainTextEdit:focus,
QTextEdit:focus, QCheckBox:focus, QRadioButton:focus {{ border:1px solid #72e8ff; }}
QPushButton#guideLink {{ color:#72e8ff; background:transparent; border:0; padding:2px; }}
QLabel#editionBadge, QLabel#deskTag, QLabel#deskPill, QLabel#statusPill {{
    color:#b2cbe4; background:rgba(12,40,69,100); border:1px solid #244366; border-radius:4px; }}
QLabel#deskTag[tone="mint"], QLabel#deskPill[tone="mint"], QLabel#statusPill[state="running"] {{
    background:rgba(33,125,255,35); border-color:#397ac1; color:#8af7ff; }}
QFrame#settings208FieldRow QComboBox, QFrame#settings208FieldRow QLineEdit,
QFrame#settings208FieldRow QSpinBox, QFrame#settings208FieldRow QDoubleSpinBox,
QFrame#settings208FieldRow QKeySequenceEdit, QFrame#settings208ResponseDrawer QDoubleSpinBox,
QFrame#settings208ResponseDrawer QComboBox {{ min-height:{round(22*factor)}px; max-height:{round(22*factor)}px;
    padding:0 {round(6*factor)}px; font-size:15px; }}
QFrame#settings208FieldRow QSlider, QFrame#settings208ResponseDrawer QSlider {{
    min-height:{round(22*factor)}px; max-height:{round(24*factor)}px; }}
QFrame#settings208FieldRow QComboBox::drop-down, QFrame#settings208ResponseDrawer QComboBox::drop-down {{
    width:{round(16*factor)}px; }}
QFrame#settings208FieldRow QComboBox {{ padding:0 {round(4*factor)}px; font-size:14px; }}
QFrame#settings208FieldRow[quickSetting="true"] QComboBox {{ padding:0 {round(6*factor)}px; font-size:15px; }}
QFrame#settings208ResponseDrawer QSpinBox, QFrame#settings208ResponseDrawer QDoubleSpinBox {{
    background:transparent; border:1px solid transparent; padding:0 1px; }}
QFrame#settings208ResponseDrawer QSpinBox:focus, QFrame#settings208ResponseDrawer QDoubleSpinBox:focus {{
    background:#041122; border-color:#72e8ff; }}
QFrame#settings208ResponseDrawer QPushButton {{ padding:0 4px; min-height:{round(22*factor)}px; font-size:13px; }}
QFrame#settings208Card QPushButton#settings208Choice {{ padding:1px 5px; min-height:{round(22*factor)}px; font-size:14px; }}
QFrame#settings208FieldRow QSpinBox, QFrame#settings208FieldRow QDoubleSpinBox {{
    background:transparent; border:1px solid transparent; padding:0 1px; }}
QFrame#settings208FieldRow QDoubleSpinBox QLineEdit,
QFrame#settings208ResponseDrawer QDoubleSpinBox QLineEdit {{
    margin:0; padding:0; border:0; min-height:0; background:transparent; }}
QFrame#settings208FieldRow QSpinBox:hover, QFrame#settings208FieldRow QDoubleSpinBox:hover {{
    background:rgba(4,17,34,120); border-color:rgba(162,220,255,45); }}
QFrame#settings208FieldRow QSpinBox:focus, QFrame#settings208FieldRow QDoubleSpinBox:focus {{
    background:#041122; border-color:#72e8ff; }}
QFrame#settings208FieldRow QPushButton {{
    background:rgba(4,17,34,144); border:1px solid rgba(162,220,255,32); border-radius:3px;
    text-align:left; min-height:{round(22*factor)}px; padding:0 7px; font-size:14px; }}
QFrame#settings208FieldRow QPushButton:hover, QFrame#settings208FieldRow QPushButton:focus {{
    background:#153553; border-color:#72e8ff; }}
QFrame#settings208FieldRow QToolButton#settings208ResetField {{ min-width:{round(19*factor)}px; max-width:{round(19*factor)}px;
    min-height:{round(19*factor)}px; max-height:{round(22*factor)}px; padding:0; border:0; background:transparent;
    color:#89bddf; font-size:14px; }}
QFrame#settings208FieldRow QToolButton#settings208ResetField:hover {{ color:#f2f8ff;
    background:rgba(136,202,255,25); }}
QFrame#commandBar QWidget {{ font-size:14px; }}
QFrame#commandBar QComboBox {{ min-height:{round(20*factor)}px; padding:1px 6px; }}
QFrame#commandBar QPushButton#primaryButton,
QFrame#commandBar QPushButton#dangerButton {{ min-height:{round(22*factor)}px;
    padding:2px 7px; font-size:14px; }}
QFrame#commandBar QPushButton, QFrame#commandBar QToolButton {{
    min-height:{round(22*factor)}px; max-height:{round(24*factor)}px;
    padding:1px 4px; font-size:14px; letter-spacing:0px; }}
QFrame#commandBar QComboBox, QFrame#commandBar QLineEdit {{
    min-height:{round(20*factor)}px; max-height:{round(22*factor)}px;
    padding:1px 6px; font-size:14px; }}
QFrame#commandBar QPushButton#primaryButton, QFrame#commandBar QPushButton#dangerButton {{
    min-height:{round(22*factor)}px; max-height:{round(24*factor)}px;
    padding:1px 5px; font-size:14px; }}
QFrame#commandBar QToolButton#deskCommandMenu {{ min-height:{round(22*factor)}px;
    max-height:{round(24*factor)}px; padding:0 3px; font-size:14px; }}
QFrame#commandBar QToolButton#settings208Save {{ min-height:{round(22*factor)}px;
    max-height:{round(24*factor)}px; padding:1px 5px; font-size:12px; }}
QFrame#commandBar QPushButton#settings208Action, QFrame#commandBar QToolButton#settings208Action {{
    padding:1px 2px; font-size:13px; color:#b2cbe4; }}
QFrame#commandBar QPushButton#settings208Action:disabled, QFrame#commandBar QToolButton#settings208Action:disabled {{
    color:#6c8aa9; }}
QFrame#settings208Footer QToolButton {{ min-height:{round(18*factor)}px;
    max-height:{round(22*factor)}px; padding:1px 7px; font-size:14px; }}
QFrame#settings208Footer QLabel {{ font-size:13px; }}
QFrame#settings208Footer QToolButton#settings208Action {{ background:#0f2c4a; color:#a4eaff; border:0; padding:0 7px; }}
QFrame#settings208Footer QToolButton#settings208Action:hover {{ background:#184277; }}
QFrame#commandBar QPushButton#settings208Action:checked {{ background:#153553; color:#72e8ff; }}
QFrame#commandBar QFrame#settings208Profile QComboBox {{
    background:transparent; border:1px solid transparent; font-weight:700; color:#f2f8ff; }}
QFrame#commandBar QFrame#settings208Profile QComboBox:hover,
QFrame#commandBar QFrame#settings208Profile QComboBox:focus {{ border-color:#335f88; }}
QFrame#commandBar QLineEdit#settings208Search {{ background:#041020; color:#f2f8ff;
    min-height:{round(24*factor)}px; max-height:{round(24*factor)}px; }}
''', scale)
    # Preserve the separately validated personal text preference. Viewport
    # zoom applies to native font outlines and every authored pixel dimension,
    # rather than enlarging a rendered image or altering saved preferences.
    if visual_scale!=1:
        source=re.sub(r'(?<![\w.])([0-9]+(?:\.[0-9]+)?)px',
                      lambda match:str(round(float(match[1])*visual_scale))+'px',source)
    return source


class ReferenceSlider(QSlider):
    """The reference's 25 slanted segments, with ordinary QSlider semantics."""
    def paintEvent(self, event):
        if self.orientation() != Qt.Orientation.Horizontal:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(.45)
        scale = max(.1, self.height() / 24.)
        painter.scale(scale, scale)
        margin, y = 2., 11.
        width = max(1., self.width() / scale - 2 * margin)
        percentage = (self.value() - self.minimum()) / max(1, self.maximum() - self.minimum())
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        reverse = bool(option.upsideDown)
        if reverse:
            painter.translate(self.width() / scale, 0)
            painter.scale(-1, 1)
        gradient = QLinearGradient(margin, y, margin + max(26., width * percentage), y)
        for point, color in ((0., "#2877ff"), (.52, "#369fff"), (1., "#66eeff")):
            gradient.setColorAt(point, QColor(color))
        half_height = 4.8 if self.underMouse() else 3.5
        # A long typed value may leave a short track. Keep the stripes
        # wider than the 2.2-unit gaps even at the narrowest editor size.
        span = max(3.5, width - 7)
        count = min(25, max(1, int(span / 4)))
        step = span / count
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(count):
            x = margin + index * step
            shape = QPainterPath()
            shape.moveTo(x + 6, y - half_height)
            shape.lineTo(x + step + 3.8, y - half_height)
            shape.lineTo(x + step - 2.2, y + half_height)
            shape.lineTo(x, y + half_height)
            shape.closeSubpath()
            painter.fillPath(shape, QColor(153, 202, 250, 66))
            fraction = max(0., min(1., percentage * count - index))
            if fraction:
                painter.save()
                painter.setClipRect(QRectF(x, y-half_height, (step+6)*fraction, half_height*2))
                painter.fillPath(shape, gradient)
                painter.restore()
        point = max(margin + 3, min(margin + width - 4, margin + percentage * width))
        radius = min(11., point, self.width() / scale - point)
        glow = QRadialGradient(QPointF(point, y), radius)
        glow.setColorAt(0, QColor(64, 196, 255, 92))
        glow.setColorAt(1, Qt.GlobalColor.transparent)
        painter.fillRect(QRectF(point - radius, y - radius, radius * 2, radius * 2), glow)
        triangle = QPainterPath()
        triangle.moveTo(point - 2.5, y + 9)
        triangle.lineTo(point + 2.5, y + 9)
        triangle.lineTo(point, y + 6)
        triangle.closeSubpath()
        painter.fillPath(triangle, QColor("#f2f8ff" if self.hasFocus() else "#abebff"))
        if self.hasFocus():
            painter.resetTransform()
            painter.setPen(QPen(QColor("#72e8ff"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 3, 3)


def paint_vapor_background(painter: QPainter, rect, intensity: float = .73, phase: float = .4):
    """Native-pixel software fallback with actual moving texture deformation."""
    paint_software_vapor(painter,rect,asset_path('vapor-reference.png'),intensity,phase)


class VaporBackdrop(QWidget):
    """Fluid shader under native controls; pause only explicitly or offscreen."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self._intensity_index = 1
        self._vapor_motion = True
        self._capture_active = False
        self._phase = .4
        self._last_tick = monotonic()
        self._gpu = None
        self._renderer_error = ''
        self._software_frame = None
        self._software_key = None
        self._software_pending = False
        self._software_worker = None
        self._software_interval = 80
        self._watched_window = None
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._advance)
        self.setAutoFillBackground(False)
        application = QApplication.instance()
        if application is not None:
            application.applicationStateChanged.connect(self._refresh_timer)
            if application.platformName() not in ('offscreen','minimal'):
                self._gpu = VaporGLSurface(asset_path('vapor-reference.png'),self)
                self._gpu.initialized.connect(self._renderer_initialized)
                self._gpu.setGeometry(self.rect())
                self._gpu.lower()

    def _renderer_initialized(self, ready, detail):
        self._renderer_error = '' if ready else detail
        if not ready and self._gpu is not None:
            self._gpu.hide()
        elif ready:
            self._gpu.set_parameters(self._phase,VAPOR_LEVELS[self._intensity_index])
        self._refresh_timer()
        self.update()

    @property
    def vapor_renderer(self):
        return 'gpu-native' if self._gpu is not None and self._gpu.ready else 'software-native'

    @property
    def vapor_intensity(self):
        return self._intensity_index

    @property
    def vapor_motion(self):
        return self._vapor_motion

    def set_vapor_intensity(self, index):
        if type(index) is not int or not 0 <= index < len(VAPOR_LEVELS):
            raise ValueError("Expected one of the four vapor levels")
        if index != self._intensity_index:
            self._intensity_index = index
            self._render_frame()
        self._refresh_timer()

    def set_vapor_motion(self, enabled):
        self._vapor_motion = bool(enabled)
        self._refresh_timer()

    def set_capture_active(self, active):
        # Capture does not override the user's explicit Play/Pause preference.
        self._capture_active = bool(active)

    set_intensity = set_vapor_intensity
    set_motion = set_vapor_motion

    def _refresh_timer(self, *_args):
        application = QApplication.instance()
        active = application is not None and application.applicationState() == Qt.ApplicationState.ApplicationActive
        should_animate = (self._vapor_motion and self._intensity_index != 3
                          and self.isVisible() and not self.window().isMinimized() and active)
        self._timer.setInterval(16 if self.vapor_renderer=='gpu-native' else self._software_interval)
        if should_animate:
            if not self._timer.isActive():
                self._last_tick = monotonic()
                self._timer.start()
        else:
            self._timer.stop()

    def _advance(self):
        now=monotonic()
        self._phase += max(0.,min(.25,now-self._last_tick))
        self._last_tick=now
        self._render_frame()

    def _render_frame(self):
        if self._gpu is not None and self._gpu.ready:
            self._gpu.set_parameters(self._phase,VAPOR_LEVELS[self._intensity_index])
        else:
            application=QApplication.instance()
            if application is not None and application.platformName() not in ('offscreen','minimal'):
                self._queue_software_frame()
            self.update()

    def _frame_key(self):
        ratio=self.devicePixelRatioF()
        return (round(self.width()*ratio),round(self.height()*ratio),
                VAPOR_LEVELS[self._intensity_index],self._phase)

    def _queue_software_frame(self):
        if self._software_pending:return
        self._software_pending=True
        worker=SoftwareFrameWorker(asset_path('vapor-reference.png'),self._frame_key())
        self._software_worker=worker  # read its render time when the frame arrives
        worker.signals.finished.connect(self._software_ready)
        QThreadPool.globalInstance().start(worker)

    def _software_ready(self,key,frame):
        self._software_pending=False
        # Keep the compatibility renderer to about a fifth of one CPU core.
        # It shares Python's interpreter lock with the interface.
        self._software_interval=max(80,min(1000,round(self._software_worker.seconds*5000)))
        if self.vapor_renderer!='gpu-native':self._timer.setInterval(self._software_interval)
        if key[:3]==self._frame_key()[:3]:
            self._software_key,self._software_frame=key,frame
            self._software_frame.setDevicePixelRatio(self.devicePixelRatioF())
            self.update()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if self._gpu is not None:
            self._gpu.setGeometry(self.rect())
            self._gpu.lower()
        self._software_key=None

    def showEvent(self, event):
        super().showEvent(event)
        window=self.window()
        if window is not self._watched_window:
            if self._watched_window is not None:self._watched_window.removeEventFilter(self)
            self._watched_window=window
            window.installEventFilter(self)
        self._refresh_timer()

    def eventFilter(self,watched,event):
        if watched is self._watched_window and event.type() in (
            QEvent.Type.WindowStateChange,QEvent.Type.Hide,QEvent.Type.Show,QEvent.Type.ActivationChange):
            self._refresh_timer()
        return super().eventFilter(watched,event)

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._refresh_timer()

    def paintEvent(self, event):
        painter = QPainter(self)
        if self._gpu is not None and self._gpu.ready:
            painter.fillRect(self.rect(),QColor(REFERENCE_COLORS['atmosphere_base']))
        else:
            key=self._frame_key()
            application=QApplication.instance()
            headless=application is not None and application.platformName() in ('offscreen','minimal')
            if headless and key!=self._software_key:
                self._software_frame=software_frame(asset_path('vapor-reference.png'),*key)
                self._software_frame.setDevicePixelRatio(self.devicePixelRatioF())
                self._software_key=key
            if self._software_frame is not None and self._software_key is not None and self._software_key[:3]==key[:3]:
                painter.drawImage(QPointF(0,0),self._software_frame)
            else:
                painter.fillRect(self.rect(),QColor(REFERENCE_COLORS['atmosphere_base']))
                if not headless:self._queue_software_frame()
        painter.end()
