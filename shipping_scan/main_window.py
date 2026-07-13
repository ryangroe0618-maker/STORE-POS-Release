from datetime import datetime
from pathlib import Path
import platform
import sys

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .dialogs import StatCard
from .config import data_root
from .models import OutboundItem, ProductInfo
from .repository import ShipmentRepository
from .scan_tab import ScanTab
from .tabs import TAB_CONFIGS


SHIPMENT_UPLOAD_SHEET_NAME = "출고 내역"
GROW_STORE_NAME = "그로우"
GROW_TAB_DISPLAY_NAMES = {
    "OT": "POIZON",
    "KS": "KASHION",
    "RB": "BUYMA",
    "WS": "LIVE",
    "ONLINE": "ONLINE (TNF)",
    "B": "BRAND",
    "P": "FULLMAKE",
    "KR": "KREAM",
    "WY": "ONLINE (PM)",
    "기타": "기타",
}


def is_grow_store(store_name: str) -> bool:
    return str(store_name or "").replace(" ", "").lower() == GROW_STORE_NAME


def runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parents[1]


def current_app_version() -> str:
    version_file = data_root() / ".grow_erp_version"
    try:
        version = version_file.read_text(encoding="utf-8").strip()
    except OSError:
        return "버전 확인 중"
    return version or "버전 확인 중"


class ShippingScanWindow(QMainWindow):
    def __init__(
        self,
        product_index: dict[str, ProductInfo],
        repository: ShipmentRepository,
        poizon_outbound_items: list[OutboundItem],
        outbound_items_by_tab: dict[str, list[OutboundItem]] | None = None,
        store_name: str = "스퀘어원",
        shipment_upload_web_app_url: str = "",
        shipment_upload_spreadsheet_id: str = "",
        open_pos_callback=None,
    ):
        super().__init__()
        self.product_index = product_index
        self.repository = repository
        self.poizon_outbound_items = poizon_outbound_items
        self.outbound_items_by_tab = outbound_items_by_tab or {}
        self.store_name = store_name
        self.shipment_upload_web_app_url = shipment_upload_web_app_url
        self.shipment_upload_spreadsheet_id = shipment_upload_spreadsheet_id
        self.use_store_shipment_upload = bool(
            shipment_upload_web_app_url and shipment_upload_spreadsheet_id
        )
        self.open_pos_callback = open_pos_callback
        self.scan_tabs: dict[str, ScanTab] = {}
        self.app_dir = runtime_root()
        self.squareone_pos_process: QProcess | None = None
        self.shipment_history_window = None
        self.closeout_flag_path = data_root() / "pos_closeout_done.flag"
        self.closing_from_pos_closeout = False

        self.setWindowTitle("GROW ERP - 출고 스캔")
        self.resize(1540, 920)
        self.setMinimumSize(1320, 740)

        self._build_ui()
        self._apply_style()
        self._refresh_stats()
        self._start_closeout_monitor()
        QTimer.singleShot(100, self._focus_current_tab)

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(12)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        title = QLabel("출고 스캔")
        title.setObjectName("pageTitle")
        version_label = QLabel(f"현재 버전 {current_app_version()}")
        version_label.setObjectName("pageSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(version_label)

        self.clock_label = QLabel()
        self.clock_label.setObjectName("clockBadge")
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._update_clock)
        self.clock_timer.start(1000)
        self._update_clock()

        header.addLayout(title_box)
        header.addStretch(1)
        if is_grow_store(self.store_name):
            self.shipment_history_button = QPushButton("출고 내역")
            self.shipment_history_button.setObjectName("posButton")
            self.shipment_history_button.clicked.connect(
                self._open_shipment_history_window
            )
            header.addWidget(self.shipment_history_button)
        self.open_pos_button = QPushButton(f"{self.store_name} POS")
        self.open_pos_button.setObjectName("posButton")
        self.open_pos_button.clicked.connect(self._open_squareone_pos)
        header.addWidget(self.open_pos_button)
        header.addWidget(self.clock_label)
        outer.addLayout(header)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.completed_card = StatCard("전체 완료 운송장", "0건", "#2563EB")
        self.product_card = StatCard("전체 스캔 상품", "0개", "#0F766E")
        self.current_card = StatCard("현재 탭 스캔", "0개", "#7C3AED")
        stats.addWidget(self.completed_card)
        stats.addWidget(self.product_card)
        stats.addWidget(self.current_card)
        outer.addLayout(stats)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("platformTabs")
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setElideMode(Qt.TextElideMode.ElideNone)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        for tab_config in TAB_CONFIGS:
            tab_name = tab_config.name
            display_name = (
                GROW_TAB_DISPLAY_NAMES.get(tab_name, tab_name)
                if is_grow_store(self.store_name)
                else tab_name
            )
            if tab_config.uses_outbound_plan:
                outbound_items = self.outbound_items_by_tab.get(
                    tab_name,
                    self.poizon_outbound_items if tab_name == "OT" else [],
                )
            else:
                outbound_items = None
            scan_tab = tab_config.tab_class(
                display_name,
                self.product_index,
                self.repository,
                outbound_items=outbound_items,
                target_store=self.store_name,
                upload_web_app_url=(
                    self.shipment_upload_web_app_url
                    if self.use_store_shipment_upload
                    else None
                ),
                upload_spreadsheet_id=(
                    self.shipment_upload_spreadsheet_id
                    if self.use_store_shipment_upload
                    else None
                ),
                upload_sheet_name=(
                    SHIPMENT_UPLOAD_SHEET_NAME
                    if self.use_store_shipment_upload
                    else None
                ),
                upload_append=self.use_store_shipment_upload,
                outbound_source_name=(
                    display_name if is_grow_store(self.store_name) else None
                ),
                outbound_import_text=(
                    f"{display_name} 가져오기"
                    if is_grow_store(self.store_name)
                    else None
                ),
            )
            scan_tab.stats_changed.connect(self._refresh_stats)
            scan_tab.status_changed.connect(self._set_status)
            self.scan_tabs[display_name] = scan_tab
            self.tabs.addTab(scan_tab, display_name)
        outer.addWidget(self.tabs, 1)

    def _current_scan_tab(self) -> ScanTab:
        return self.tabs.currentWidget()

    def _on_tab_changed(self, _index: int) -> None:
        self._refresh_stats()
        QTimer.singleShot(0, self._focus_current_tab)

    def _focus_current_tab(self) -> None:
        self._current_scan_tab().focus_scan_input()

    def _refresh_stats(self) -> None:
        completed_count = self.repository.count_final()
        product_count = self.repository.count_products()
        current_tab = self._current_scan_tab()
        current_count = (
            len(current_tab.current_shipment.products)
            if current_tab.current_shipment
            else 0
        )
        self.completed_card.set_value(f"{completed_count:,}건")
        self.product_card.set_value(f"{product_count:,}개")
        self.current_card.set_value(f"{current_count:,}개")

    def _set_status(self, message: str, error: bool = False) -> None:
        color = "#B42318" if error else "#027A48"
        self.statusBar().showMessage(message, 5000)
        self.statusBar().setStyleSheet(
            f"QStatusBar {{ color: {color}; font-weight: 750; }}"
        )

    def _open_squareone_pos(self) -> None:
        if self.open_pos_callback is not None:
            self.open_pos_callback()
            self.statusBar().showMessage("POS로 전환했습니다.", 5000)
            return

        pos_script = self.app_dir / "pos" / "pos.py"
        if not pos_script.exists():
            QMessageBox.warning(
                self,
                "POS 실행 실패",
                f"POS 파일을 찾을 수 없습니다.\n{pos_script}",
            )
            return

        if (
            self.squareone_pos_process is not None
            and self.squareone_pos_process.state()
            != QProcess.ProcessState.NotRunning
        ):
            self._activate_squareone_pos_process()
            self.statusBar().showMessage("실행 중인 POS로 전환했습니다.", 5000)
            return

        self.squareone_pos_process = QProcess(self)
        self.squareone_pos_process.setWorkingDirectory(str(pos_script.parent))
        self.squareone_pos_process.finished.connect(
            self._clear_squareone_pos_process
        )
        self.squareone_pos_process.start(sys.executable, [str(pos_script)])
        if not self.squareone_pos_process.waitForStarted(3000):
            QMessageBox.warning(
                self,
                "POS 실행 실패",
                "POS를 실행하지 못했습니다.",
            )
            self.squareone_pos_process = None
            return

        self.statusBar().showMessage("POS를 실행했습니다.", 5000)

    def _open_shipment_history_window(self) -> None:
        try:
            pos_dir = self.app_dir / "pos"
            if str(pos_dir) not in sys.path:
                sys.path.insert(0, str(pos_dir))
            from pos_history_windows import ShipmentHistoryWindow

            if self.shipment_history_window is None:
                self.shipment_history_window = ShipmentHistoryWindow(
                    self.repository.database_path,
                    parent=self,
                    tabs=list(GROW_TAB_DISPLAY_NAMES.values()),
                )
                self.shipment_history_window.finished.connect(
                    self._clear_shipment_history_window
                )
            else:
                self.shipment_history_window.refresh()

            self.shipment_history_window.show()
            self.shipment_history_window.raise_()
            self.shipment_history_window.activateWindow()
        except Exception as exc:
            self.shipment_history_window = None
            QMessageBox.warning(
                self,
                "출고 내역 오류",
                f"출고 내역 창을 열지 못했습니다.\n\n{exc}",
            )

    def _clear_shipment_history_window(self) -> None:
        self.shipment_history_window = None

    def _clear_squareone_pos_process(self, _exit_code: int, _exit_status) -> None:
        self.squareone_pos_process = None

    def _activate_squareone_pos_process(self) -> None:
        if self.squareone_pos_process is None:
            return
        pid = int(self.squareone_pos_process.processId())
        if platform.system() != "Darwin" or pid <= 0:
            return
        script = (
            'tell application "System Events" to set frontmost of '
            f'(first process whose unix id is {pid}) to true'
        )
        QProcess.startDetached("osascript", ["-e", script])

    def _start_closeout_monitor(self) -> None:
        try:
            self.closeout_flag_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
        self.closeout_timer = QTimer(self)
        self.closeout_timer.timeout.connect(self._check_pos_closeout_flag)
        self.closeout_timer.start(1000)

    def _check_pos_closeout_flag(self) -> None:
        if not self.closeout_flag_path.exists():
            return
        try:
            self.closeout_flag_path.unlink()
        except OSError:
            pass
        self.closing_from_pos_closeout = True
        self.close()

    def closeEvent(self, event) -> None:
        if self.closing_from_pos_closeout:
            event.accept()
            return
        working_tabs = [
            name
            for name, tab in self.scan_tabs.items()
            if tab.current_shipment and tab.current_shipment.products
        ]
        detail = (
            "\n\n현재 작업 중인 탭: " + ", ".join(working_tabs)
            if working_tabs
            else ""
        )
        answer = QMessageBox.question(
            self,
            "출고 스캔 종료",
            "출고 스캔 프로그램을 종료할까요?"
            f"{detail}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            event.ignore()
            return
        event.accept()

    def _update_clock(self) -> None:
        self.clock_label.setText(
            datetime.now().strftime("%Y-%m-%d  %H:%M:%S")
        )

    def _apply_style(self) -> None:
        app_font = QFont("Pretendard")
        app_font.setPointSize(11)
        QApplication.instance().setFont(app_font)

        self.setStyleSheet(
            """
            QWidget#root {
                background: #F3F6FA;
            }
            QLabel#pageTitle {
                color: #101828;
                font-size: 28px;
                font-weight: 900;
            }
            QLabel#pageSubtitle, QLabel#mutedText {
                color: #667085;
                font-size: 12px;
                font-weight: 600;
            }
            QLabel#clockBadge, QLabel#readyBadge {
                border-radius: 13px;
                padding: 8px 13px;
                font-weight: 800;
            }
            QLabel#clockBadge {
                background: #101828;
                color: #FFFFFF;
            }
            QLabel#readyBadge {
                background: #ECFDF3;
                color: #027A48;
                border: 1px solid #ABEFC6;
            }
            QFrame#panel, QFrame#statCard {
                background: #FFFFFF;
                border: 1px solid #E4E7EC;
                border-radius: 20px;
            }
            QLabel#statTitle {
                color: #667085;
                font-size: 12px;
                font-weight: 700;
            }
            QLabel#statValue {
                font-size: 22px;
                font-weight: 900;
            }
            QLabel#sectionTitle {
                color: #101828;
                font-size: 18px;
                font-weight: 900;
            }
            QLabel#fieldLabel, QLabel#smallLabel {
                color: #344054;
                font-size: 12px;
                font-weight: 800;
            }
            QLabel#stepBadge {
                background: #EEF4FF;
                color: #3538CD;
                border-radius: 12px;
                padding: 9px 12px;
                font-weight: 800;
            }
            QLabel#countBadge {
                background: #ECFDF3;
                color: #027A48;
                border-radius: 14px;
                padding: 8px 13px;
                font-weight: 900;
            }
            QLineEdit#scanInput {
                min-height: 31px;
                background: #F9FAFB;
                border: 2px solid #D0D5DD;
                border-radius: 14px;
                padding: 10px 13px;
                color: #101828;
                font-size: 15px;
                font-weight: 750;
            }
            QLineEdit#scanInput:focus {
                background: #FFFFFF;
                border-color: #2563EB;
            }
            QLineEdit#scanInput:disabled {
                background: #F2F4F7;
                color: #98A2B3;
            }
            QFrame#currentBox, QFrame#productPreview {
                background: #F8FAFC;
                border: 1px solid #E4E7EC;
                border-radius: 15px;
            }
            QFrame#productPreview {
                background: #F0FDF9;
                border-color: #A6F4C5;
            }
            QFrame#outboundSummary {
                background: #F8FAFC;
                border: 1px solid #D0D5DD;
                border-radius: 12px;
            }
            QLabel#summaryTitle {
                color: #344054;
                font-size: 13px;
                font-weight: 900;
            }
            QLabel#summaryLabel {
                color: #667085;
                font-size: 12px;
                font-weight: 750;
            }
            QLabel#remainingTotal, QLabel#scannedTotal {
                min-width: 58px;
                padding: 5px 10px;
                border-radius: 9px;
                font-size: 14px;
                font-weight: 900;
            }
            QLabel#remainingTotal {
                background: #FFF7ED;
                color: #C2410C;
            }
            QLabel#scannedTotal {
                background: #ECFDF3;
                color: #027A48;
            }
            QLabel#trackingValue {
                color: #101828;
                font-size: 17px;
                font-weight: 900;
            }
            QLabel#productName {
                color: #101828;
                font-size: 14px;
                font-weight: 900;
            }
            QFrame#helpBox {
                background: #FFFAEB;
                border: 1px solid #FEDF89;
                border-radius: 14px;
            }
            QLabel#helpText {
                color: #7A2E0E;
                font-size: 12px;
                font-weight: 650;
            }
            QPushButton {
                min-height: 39px;
                border-radius: 13px;
                padding: 5px 13px;
                font-weight: 850;
            }
            QPushButton#primaryButton {
                background: #2563EB;
                color: #FFFFFF;
                border: none;
            }
            QPushButton#primaryButton:hover {
                background: #1D4ED8;
            }
            QPushButton#draftButton {
                background: #FFFAEB;
                color: #B54708;
                border: 1px solid #FEC84B;
            }
            QPushButton#draftButton:hover {
                background: #FEF0C7;
            }
            QPushButton#importButton {
                min-height: 34px;
                background: #ECFDF3;
                color: #027A48;
                border: 1px solid #75E0A7;
                padding: 3px 14px;
            }
            QPushButton#importButton:hover {
                background: #D1FADF;
            }
            QPushButton#cancelOutboundButton {
                min-height: 34px;
                background: #FFF1F3;
                color: #C01048;
                border: 1px solid #FECDD6;
                padding: 3px 14px;
            }
            QPushButton#cancelOutboundButton:hover {
                background: #FFE4E8;
            }
            QPushButton#posButton {
                min-height: 34px;
                background: #111827;
                color: #FFFFFF;
                border: none;
                border-radius: 13px;
                padding: 5px 14px;
                font-weight: 900;
            }
            QPushButton#posButton:hover {
                background: #374151;
            }
            QPushButton#secondaryButton {
                background: #F2F4F7;
                color: #344054;
                border: 1px solid #D0D5DD;
            }
            QPushButton#dangerButton {
                background: #FFF1F3;
                color: #C01048;
                border: 1px solid #FECDD6;
            }
            QPushButton:disabled {
                background: #EAECF0;
                color: #98A2B3;
                border-color: #EAECF0;
            }
            QTabWidget::pane {
                border: none;
                background: transparent;
            }
            QTabBar::tab {
                min-width: 74px;
                background: #E4E7EC;
                color: #475467;
                border: none;
                border-radius: 11px;
                padding: 10px 15px;
                margin-right: 8px;
                font-size: 14px;
                font-weight: 900;
            }
            QTabBar::tab:selected {
                background: #2563EB;
                color: #FFFFFF;
            }
            QTabBar::tab:hover:!selected {
                background: #D0D5DD;
            }
            QTableWidget#dataTable, QTableWidget#historyTable {
                background: #FFFFFF;
                alternate-background-color: #F9FAFB;
                border: 1px solid #E4E7EC;
                border-radius: 14px;
                outline: 0;
                gridline-color: #EAECF0;
                selection-background-color: #EAF2FF;
                selection-color: #101828;
            }
            QTableView {
                outline: 0;
            }
            QTableWidget::item {
                padding: 9px;
                border-bottom: 1px solid #F2F4F7;
            }
            QTableWidget::item:selected {
                background: #EAF2FF;
                color: #101828;
                border: none;
            }
            QTableWidget::item:focus {
                outline: none;
                border: none;
            }
            QTableView::item:focus {
                outline: none;
                border: none;
            }
            QHeaderView::section {
                background: #F2F4F7;
                color: #344054;
                border: none;
                border-right: 1px solid #E4E7EC;
                padding: 9px;
                font-weight: 850;
            }
            QLabel#historyNote {
                background: #F8FAFC;
                color: #667085;
                border-radius: 10px;
                padding: 10px;
                font-size: 11px;
                font-weight: 650;
            }
            QStatusBar {
                background: #FFFFFF;
                border-top: 1px solid #E4E7EC;
                padding-left: 16px;
            }
            """
        )
