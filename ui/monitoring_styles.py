"""Qt styles for the Glass Control Desk specified by the HTML brief."""

from pathlib import Path
import sys

from vlui_native_typography import scaled_native_stylesheet


def monitoring_stylesheet(_appearance, _palette: dict[str, str], scale: str) -> str:
    assets = Path(sys._MEIPASS) / "assets" if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1] / "assets"
    if (Path(__file__).resolve().parents[2] / "information/alpha-manifest.json").is_file():
        assets = Path(__file__).resolve().parents[2] / "assets"
    switch_on = (assets / "switch-on.svg").as_posix()
    switch_off = (assets / "switch-off.svg").as_posix()
    return scaled_native_stylesheet(f"""
QWidget {{ font-family:"Segoe UI", "Microsoft YaHei UI", sans-serif; color:#e7eef6; font-size:15px; }}
QMainWindow {{ background:#070c13; }}
QWidget#root {{ border:1px solid rgba(151,174,198,59); border-radius:18px; }}
QFrame#commandBar {{
    background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #0d1826,stop:1 #0a121e);
    border:0;
    border-bottom:1px solid rgba(151,174,198,36);
}}
QFrame#monitoringNavigation {{
    background:rgba(8,15,25,170);
    border:0;
    border-right:1px solid rgba(151,174,198,36);
}}
QFrame#monitoringNavigation[navigationRail="false"] {{
    border-right:0;
    border-bottom:1px solid rgba(151,174,198,36);
}}
QFrame#missionTaskPanel, QFrame#missionTaskColumn {{ background:transparent; border:0; }}
QScrollArea#deskAdvancedScroll, QWidget#deskAdvancedList,
QScrollArea#deskAdvancedScroll QWidget#qt_scrollarea_viewport {{
    background:#0b141f; border:0;
}}
QFrame#monitoringFooter, QFrame#telemetryStrip {{
    background:#070e17;
    border:0;
}}
QFrame#monitoringFooter {{ border-top:1px solid rgba(151,174,198,36); }}
QLabel#deskBrandmark {{
    background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba(97,223,181,34),stop:1 rgba(97,223,181,9));
    color:#61dfb5;
    border:1px solid rgba(97,223,181,85);
    border-radius:12px;
    font-size:21px;
    font-weight:800;
}}
QLabel#monitoringBrand {{ font-size:15px; font-weight:750; color:#e7eef6; }}
QLabel#deskBrandSubtitle, QLabel#deskTopLabel, QLabel#deskNavLabel, QLabel#deskEyebrow {{
    color:#a5b8ca;
    font-size:12px;
    font-weight:700;
    letter-spacing:1px;
}}
QFrame#deskTopField {{
    background:#0b1521;
    border:1px solid rgba(151,174,198,36);
    border-radius:9px;
}}
QFrame#deskTopField QComboBox {{
    background:transparent;
    border:1px solid transparent;
    min-height:20px;
    font-size:14px;
    font-weight:650;
    padding:2px 19px 2px 3px;
}}
QFrame#deskTopField QComboBox:focus {{ border:1px solid #61dfb5; }}
QLabel#deskPill, QLabel#deskTag {{
    background:#0b1521;
    color:#a9bacb;
    border:1px solid rgba(151,174,198,36);
    border-radius:7px;
    padding:5px 7px;
    font-size:13px;
}}
QLabel#deskTag {{ font-size:12px; padding:3px 7px; border-radius:6px; }}
QLabel#deskTag[tone="mint"], QLabel#deskPill[tone="mint"] {{
    background:rgba(97,223,181,16); color:#a5f2d8; border-color:rgba(97,223,181,68);
}}
QLabel#deskTag[tone="amber"], QLabel#deskPill[tone="amber"] {{
    background:rgba(234,187,119,16); color:#f0d0a1; border-color:rgba(234,187,119,68);
}}
QLabel#deskTag[tone="cyan"], QLabel#deskPill[tone="cyan"] {{
    background:rgba(115,201,239,16); color:#a9dff6; border-color:rgba(115,201,239,68);
}}
QPushButton#monitoringTab {{
    background:transparent;
    color:#aab8c8;
    border:1px solid transparent;
    border-radius:9px;
    text-align:left;
    padding:9px 11px;
    min-height:20px;
    font-size:14px;
    font-weight:500;
}}
QPushButton#monitoringTab:hover {{ background:rgba(255,255,255,8); color:#edf5fb; }}
QPushButton#monitoringTab:checked {{
    background:rgba(97,223,181,22);
    border-color:rgba(97,223,181,43);
    color:#b5f4df;
}}
QPushButton#monitoringTab:focus {{ border-color:#61dfb5; }}
QToolButton#deskAdvanced, QPushButton#monitoringMore, QToolButton#monitoringMore {{
    text-align:left;
    background:#0c1622;
    color:#9eafc1;
    border:1px solid rgba(151,174,198,36);
    border-radius:9px;
    min-width:0;
    max-width:16777215px;
    padding:8px 10px;
    font-size:13px;
    font-weight:700;
}}
QToolButton#deskAdvanced:hover, QToolButton#monitoringMore:hover {{ border-color:rgba(97,223,181,68); color:#d9e6f2; }}
QToolButton#monitoringMore[hiddenPageActive="true"] {{ background:#14282f; border-color:#326457; color:#b5f4df; }}
QFrame#deskSidebarStatus {{ border:0; border-top:1px solid rgba(151,174,198,36); }}
QLabel#deskSideLabel, QLabel#deskFootnote {{ color:#b0c1d2; font-size:12px; }}
QLabel#deskSideValue {{ color:#b4c5d5; font-size:12px; font-weight:650; }}
QLabel#hudLabel {{ color:#a5b8ca; font-size:12px; }}
QLabel#hudValue, QLabel#missionFooterState {{ color:#a0b2c4; font-size:12px; }}
QFrame#monitoringPreview, QFrame#monitoringReadiness, QFrame#controlDeskCard,
QFrame#monitoringPipeline, QFrame#monitoringActivity, QFrame#missionTaskCard,
QFrame#monitoringMetric, QFrame#metricCard, QFrame#settingsTabs {{
    background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba(20,34,53,204),stop:1 rgba(13,24,38,232));
    border:1px solid rgba(151,174,198,36);
    border-radius:13px;
}}
QFrame#settingsTabs QFrame#settingsCard, QFrame#missionTaskCard QFrame#settingsCard {{
    background:transparent;
    border:0;
    border-bottom:1px solid rgba(255,255,255,10);
    border-radius:0;
}}
QLabel#missionCardTitle, QLabel#deskCardTitle {{ color:#e7eef6; font-size:16px; font-weight:750; }}
QLabel#deskMetricValue, QLabel#monitoringValue, QLabel#metricValue {{
    color:#e7eef6; font-size:22px; font-weight:750;
}}
QLabel#deskMetricHint {{ color:#b0c1d2; font-size:13px; }}
QLabel#deskCheckTitle {{ color:#e7eef6; font-size:14px; font-weight:650; }}
QLabel#detail, QLabel#fieldDescription, QLabel#deskCardSubtitle, QLabel#deskFieldHint {{
    color:#a5b8ca;
    font-size:13px;
}}
QLabel#fieldTitle, QLabel#deskFieldLabel {{ color:#ccdaea; font-size:14px; font-weight:550; }}
QLabel#deskStatusValue {{ color:#e7eef6; font-size:14px; font-weight:750; }}
QListView#deskModelList {{
    background:#0e1824; border:1px solid #243447; border-radius:8px; outline:0;
}}
QListView#deskModelList::item {{ min-height:24px; padding:6px 9px; border-bottom:1px solid #1e2b3a; }}
QListView#deskModelList::item:selected {{ background:#14282f; color:#b5f4df; }}
QFrame#deskProfileItem {{ background:#101b29; border:1px solid #243447; border-radius:9px; }}
QFrame#deskProfileItem[selected="true"] {{ background:#12262d; border-color:#325349; }}
QFrame#deskCheckRow {{
    border:0;
    border-bottom:1px solid rgba(255,255,255,10);
}}
QLabel#deskCheckStatus {{
    background:rgba(97,223,181,20); color:#61dfb5; border-radius:7px; font-size:14px;
}}
QLabel#deskCheckStatus[tone="amber"] {{ background:rgba(234,187,119,18); color:#eabb77; }}
QFrame#pageHeading {{ background:transparent; border:0; }}
QLabel#pageTitle {{ color:#e7eef6; font-size:23px; font-weight:750; }}
QLabel#policyPreviewCaption, QLabel#policyPreviewStatus,
QLabel#policyControlLabel, QLabel#policyMetricDetail {{ color:#b0c1d2; font-size:13px; }}
QLabel#pageSubtitle, QLabel#policyWorkspaceSubtitle {{ color:#a5b8ca; font-size:14px; }}
QFrame#deskPreviewScreen {{
    background:qradialgradient(cx:.48,cy:.42,radius:.72,stop:0 #26384c,stop:1 #0b1420);
    border:1px solid #2a4057;
    border-radius:10px;
}}
QLabel#previewSurface, QLabel#policyPreviewSurface {{
    background:transparent; border:0; color:#a5b8ca;
}}
QFrame#policyPreviewFooter {{ background:transparent; border:0; }}
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{
    background:#09131f;
    color:#dce7f1;
    border:1px solid #31445a;
    border-radius:8px;
    font-size:14px;
    min-height:18px;
    padding:6px 8px;
    selection-background-color:#61dfb5;
    selection-color:#070c13;
}}
QComboBox, QSpinBox, QDoubleSpinBox {{ padding-right:22px; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border:1px solid #61dfb5;
}}
QLineEdit QToolButton {{
    min-width:0; max-width:16777215px; min-height:0; padding:0; border:0; background:transparent;
}}
QLineEdit QToolButton:hover {{ background:#24394e; }}
QPushButton, QToolButton {{
    color:#d9e5f0;
    background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #17263a,stop:1 #101b2a);
    border:1px solid rgba(151,174,198,59);
    border-radius:8px;
    padding:6px 10px;
    min-height:17px;
    font-size:14px;
    font-weight:650;
}}
QPushButton:hover, QToolButton:hover {{ background:#172b3b; border-color:rgba(97,223,181,102); }}
QPushButton:focus, QToolButton:focus {{ border-color:#61dfb5; }}
QPushButton#primaryButton, QPushButton[missionPrimary="true"] {{
    background:qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 rgba(97,223,181,44),stop:1 rgba(97,223,181,21));
    color:#aff4dd; border:1px solid rgba(97,223,181,102);
}}
QPushButton#primaryButton:hover {{ background:#17383b; }}
QPushButton#dangerButton {{
    background:rgba(241,138,149,21); color:#ffb6bc; border:1px solid rgba(241,138,149,85);
}}
QPushButton#dangerButton:hover {{ background:#382831; }}
QPushButton:disabled, QToolButton:disabled, QPushButton#primaryButton:disabled {{
    background:#0b1521; border-color:rgba(151,174,198,36); color:#93a6ba;
}}
QPushButton#deskDevice, QPushButton#deskSegment {{
    text-align:left; background:#0e1a28; border:1px solid #233548; padding:8px 10px;
}}
QPushButton#deskDevice {{ min-height:{round(39 * float(scale))}px; }}
QPushButton#deskSegment {{ text-align:center; }}
QPushButton#deskDevice:checked, QPushButton#deskSegment:checked {{
    background:#14282f; border-color:#326457; color:#b5f4df;
}}
QFrame#deskNumericTile {{ background:rgba(7,15,23,87); border:1px solid rgba(151,174,198,29); border-radius:8px; }}
QFrame#deskNumericTile QDoubleSpinBox {{ padding-top:2px; padding-bottom:2px; min-height:17px; }}
QToolButton#deskCommandMenu {{ min-width:17px; padding:4px 7px; }}
QToolButton#deskCommandMenu::menu-indicator {{ image:none; width:0; height:0; }}
QToolButton#monitoringMore {{ padding-right:23px; }}
QToolButton#guideBulb {{ min-width:0; min-height:0; padding:0; background:transparent; border:1px solid transparent; }}
QToolButton#guideBulb:hover, QToolButton#guideBulb:focus {{ background:#172b3b; border-color:#3a615d; }}
QPushButton#deskSelectButton {{ text-align:left; background:#09131f; border-color:#31445a; }}
QPushButton#deskLink {{ color:#9eb4c9; background:transparent; border:1px solid transparent; padding:4px 6px; font-size:13px; }}
QPushButton#deskLink:hover, QPushButton#deskLink:focus {{ color:#61dfb5; border-color:rgba(151,174,198,36); }}
QCheckBox {{ font-size:13px; spacing:8px; }}
QCheckBox[missionSwitch="true"]::indicator {{
    width:31px; height:17px; border:0; background:transparent; image:url("{switch_off}");
}}
QCheckBox[missionSwitch="true"]::indicator:checked {{ background:transparent; image:url("{switch_on}"); }}
QSlider::groove:horizontal {{ height:5px; background:#31445a; border-radius:2px; }}
QSlider::sub-page:horizontal, QSlider[barAccent]::sub-page:horizontal {{ background:#61dfb5; }}
QSlider::handle:horizontal, QSlider[barAccent]::handle:horizontal {{
    background:#61dfb5; width:10px; border-radius:5px; margin:-3px 0; border:0;
}}
QFrame#secondaryTabRail {{ background:#0c1521; border:0; border-bottom:1px solid rgba(151,174,198,36); }}
QPushButton#secondaryTabButton {{ font-size:14px; min-height:36px; }}
QPushButton#secondaryTabButton:checked {{ color:#b5f4df; background:#142636; border-bottom:2px solid #61dfb5; }}
QFrame#settingAccent {{ background:transparent; min-width:0; max-width:0; }}
QFrame#sectionRule, QFrame#sectionDot {{ background-color:#223245; border:0; }}
QScrollBar:vertical {{ border:0; width:9px; background:#0b1420; margin:0; }}
QScrollBar::handle:vertical {{ border:0; border-radius:4px; background:#31445a; min-height:22px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height:0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background:transparent; }}
QLabel#sectionLabel {{ color:#b2c1d0; font-size:14px; letter-spacing:0; }}
QLabel#statusPill {{ background:#0b1521; color:#a5b8ca; border:1px solid rgba(151,174,198,36); border-radius:7px; padding:5px 7px; font-size:13px; }}
QLabel#statusPill[state="running"] {{ background:#182e35; border-color:#61dfb5; color:#a5f2d8; }}
QLabel#statusPill[state="error"] {{ border-color:#f18a95; color:#ffb6bc; }}
QLabel#statusPill[state="stopping"] {{ border-color:#eabb77; color:#f0d0a1; }}
""", scale)
