from pathlib import Path

_ICON_DIR = Path(__file__).resolve().parent.parent / "resources" / "icons"
_SPIN_UP = (_ICON_DIR / "spin_up.png").as_posix()
_SPIN_DOWN = (_ICON_DIR / "spin_down.png").as_posix()

APP_STYLE = """
QMainWindow, QWidget { background: #f4f6f8; color: #202833; font-family: 'Segoe UI'; font-size: 10pt; }
QMenuBar, QMenu { background: #ffffff; }
QToolBar { background: #ffffff; border: 0; spacing: 6px; padding: 5px; }
QGroupBox { background: #ffffff; border: 1px solid #dce2e8; border-radius: 7px; margin-top: 12px; padding: 12px 9px 9px 9px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
QLineEdit, QComboBox { background: #ffffff; border: 1px solid #cbd3dc; border-radius: 4px; padding: 5px; min-height: 20px; }
QSpinBox, QDoubleSpinBox {
    background: #ffffff;
    border: 1px solid #cbd3dc;
    border-radius: 4px;
    padding: 4px 22px 4px 5px;
    min-height: 22px;
}
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 19px;
    border-left: 1px solid #cbd3dc;
    border-bottom: 1px solid #e3e8ed;
    border-top-right-radius: 3px;
    background: #f5f7f9;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 19px;
    border-left: 1px solid #cbd3dc;
    border-bottom-right-radius: 3px;
    background: #f5f7f9;
}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
    background: #e4ebf2;
}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url("__SPIN_UP__");
    width: 10px;
    height: 10px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url("__SPIN_DOWN__");
    width: 10px;
    height: 10px;
}
QPushButton { background: #e8edf2; border: 1px solid #cbd3dc; border-radius: 5px; padding: 7px 12px; }
QPushButton:hover { background: #dce7f2; }
QPushButton#primaryButton { background: #2367b1; color: white; border-color: #2367b1; font-weight: 600; }
QTabWidget::pane { border: 1px solid #dce2e8; background: #f4f6f8; }
QTabBar::tab { background: #e9edf1; padding: 9px 18px; margin-right: 2px; }
QTabBar::tab:selected { background: #ffffff; font-weight: 600; }
QTableWidget { background: white; border: 1px solid #dce2e8; gridline-color: #e8edf1; }
QStatusBar { background: #ffffff; }
"""

APP_STYLE = APP_STYLE.replace("__SPIN_UP__", _SPIN_UP).replace("__SPIN_DOWN__", _SPIN_DOWN)
