# -*- coding: utf-8 -*-

import sqlite3
import sys
import importlib.util
import atexit
import os
import platform
import subprocess
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from pos_config import (
    APP_DIR,
    APP_NAME,
    CLOSING_SHEET_NAME,
    CLOSING_SPREADSHEET_ID,
    PAYMENT_HISTORY_SHEET_NAME,
    PREPUNCH_SPREADSHEET_ID,
    PREPUNCH_SHEET_NAME,
    POS_GOOGLE_PATH,
    POS_PID_PATH,
    SALES_DB_PATH,
    SHIPPING_SCAN_CLOSE_FLAG,
    SHIPPING_SCAN_DB_PATH,
)
from pos_models import (
    CartItem,
    PosSession,
    discount_rate_text,
    merge_visible_note,
    money,
    number,
    shipment_key_for,
    shipment_key_from_note,
    shipment_note_for,
    unpunched_note_for,
    visible_note,
)
from pos_unpunched import (
    combine_unpunched_rows,
    settled_unpunched_keys,
    settled_unpunched_keys_from_closing_rows,
    unpunched_display_note,
    unpunched_row_key,
)
from pos_ui import (
    LoadingWindow,
    LoginDialog,
    ProductLookupWindow,
    ProductSelectionDialog,
    StatCard,
)
from pos_history_windows import (
    HeldCartWindow,
    SalesHistoryWindow,
    ShipmentHistoryWindow,
    fetch_remote_payment_rows,
)
from pos_upload import (
    PAYMENT_COLUMNS,
    PAYMENT_METHODS,
    blank_if_zero,
    closing_rows_for_date,
    fetch_sheet_values,
    normalize_uploaded_rows,
    payment_amounts_from_summary,
    payment_history_rows,
    split_sold_at,
    upload_closing_rows,
    upload_prepunched_rows,
    upload_unpunched_rows,
    upload_payment_history_rows,
)

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QMessageBox,
    QProgressDialog,
)


SHIPMENT_PAYMENT_METHODS = {"GROW", "미펀칭"}

_pos_google_spec = importlib.util.spec_from_file_location("squareone_event_pos_google", POS_GOOGLE_PATH)
if _pos_google_spec is None or _pos_google_spec.loader is None:
    raise ImportError(f"제품 정보 모듈을 찾을 수 없습니다: {POS_GOOGLE_PATH}")
_pos_google = importlib.util.module_from_spec(_pos_google_spec)
sys.modules[_pos_google_spec.name] = _pos_google
_pos_google_spec.loader.exec_module(_pos_google)

ProductInfo = _pos_google.ProductInfo
StockInfo = _pos_google.StockInfo
StoreAccount = _pos_google.StoreAccount
load_pos_data = _pos_google.load_pos_data
load_store_accounts = _pos_google.load_store_accounts
mark_refresh_on_next_start = _pos_google.mark_refresh_on_next_start

POS_STARTUP_ERROR_LOG = APP_DIR / "pos_startup_error.log"


def is_grow_session(session: PosSession) -> bool:
    return str(session.store_name or "").replace(" ", "").lower() == "그로우"


def write_pos_startup_error(context: str, exc: BaseException) -> None:
    try:
        POS_STARTUP_ERROR_LOG.write_text(
            f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {context}\n"
            f"{''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))}",
            encoding="utf-8",
        )
    except Exception:
        pass


def fetch_payment_history_for_session(session: PosSession) -> list[list[str]]:
    url = str(session.payment_lookup_sheet_name or "").strip()
    if not url.startswith("http"):
        return []
    try:
        rows = fetch_remote_payment_rows(url)
    except Exception:
        return []
    if not session.store_name:
        return rows
    return [
        row
        for row in rows
        if row and str(row[0]).strip() == session.store_name
    ]


def load_startup_pos_resources(session: PosSession, force_refresh: bool = True):
    try:
        product_index, stock_index = load_pos_data(
            force_refresh,
            session.current_stock_url,
        )
    except Exception:
        if not is_grow_session(session):
            raise
        product_index, _product_refreshed = _pos_google.load_product_index(
            force_refresh
        )
        stock_index = {}
    payment_history_rows = fetch_payment_history_for_session(session)
    return product_index, stock_index, payment_history_rows


def _is_process_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _activate_process(pid: int) -> None:
    if platform.system() != "Darwin" or not _is_process_running(pid):
        return
    script = (
        'tell application "System Events" to set frontmost of '
        f'(first process whose unix id is {pid}) to true'
    )
    subprocess.Popen(
        ["osascript", "-e", script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _read_running_pos_pid() -> int | None:
    try:
        pid = int(POS_PID_PATH.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if _is_process_running(pid) else None


def _register_single_instance() -> bool:
    running_pid = _read_running_pos_pid()
    if running_pid is not None and running_pid != os.getpid():
        _activate_process(running_pid)
        return False

    POS_PID_PATH.write_text(str(os.getpid()), encoding="utf-8")

    def cleanup_pid_file() -> None:
        try:
            current_pid = int(POS_PID_PATH.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        if current_pid == os.getpid():
            try:
                POS_PID_PATH.unlink()
            except OSError:
                pass

    atexit.register(cleanup_pid_file)
    return True


class PosWindow(QMainWindow):
    def __init__(
        self,
        product_index: dict[str, ProductInfo],
        stock_index: dict[str, list[StockInfo]],
        session: PosSession,
        store_accounts: dict | None = None,
        prefetched_payment_history_rows: list[list[str]] | None = None,
    ):
        super().__init__()
        self.setWindowTitle("GROW POS")
        self.resize(1440, 900)
        self.setMinimumSize(1180, 760)

        self.session = session
        self.store_accounts = store_accounts or {}
        self.cart_items: list[CartItem] = []
        self.checked_cart_rows: set[int] = set()
        self._updating_cart_table = False
        self.product_index = product_index
        self.stock_index = stock_index
        self.discount = 0
        self.payment_method = "카드"
        self.payment_amounts = self._empty_payment_amounts()
        self.last_saved_sale_id = None
        self.sales_history_window = None
        self.shipment_history_window = None
        self.held_cart_window = None
        self.product_lookup_window = None
        self.imported_payment_amounts = None
        self.prefetched_payment_history_rows: list[list[str]] = list(
            prefetched_payment_history_rows or []
        )
        self.cart_barcode_display = False
        self.cart_sort_section = None
        self.cart_sort_order = Qt.SortOrder.AscendingOrder
        self.closing_after_closeout = False
        self.pos_closed_for_main = False

        self._init_sales_db()
        if prefetched_payment_history_rows is None:
            self._prefetch_payment_history_rows()
        self._build_ui()
        self._apply_style()
        self._refresh_cart()
        self._refresh_totals()
        payment_history_text = (
            f" / 결제 내역 {len(self.prefetched_payment_history_rows):,}행"
            if self.prefetched_payment_history_rows
            else ""
        )
        self.product_status_label.setText(
            f"제품 정보 준비 완료: {len(self.product_index):,}개{payment_history_text}"
        )
        self.scan_input.setFocus()

    def closeEvent(self, event):
        if self.closing_after_closeout:
            event.accept()
            return
        if self.cart_items:
            QMessageBox.warning(
                self,
                "POS 종료 불가",
                "장바구니에 남은 내역이 있어 POS를 종료할 수 없습니다.\n"
                "결제, 취소 또는 보관 후 종료해 주세요.",
            )
            event.ignore()
            return

        answer = QMessageBox.question(
            self,
            "POS 종료",
            "GROW POS 창을 닫을까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            event.accept()
        else:
            event.ignore()

    def _prefetch_payment_history_rows(self) -> None:
        self.prefetched_payment_history_rows = fetch_payment_history_for_session(self.session)

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(18, 10, 18, 18)
        outer.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(12)

        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title = QLabel("GROW POS")
        title.setObjectName("pageTitle")
        subtitle = QLabel("상품 스캔, 장바구니 확인, 결제 요약까지 한 흐름으로 처리합니다.")
        subtitle.setObjectName("pageSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)

        self.store_label = QLabel(f"{self.session.store_name}  |  {self.session.pos_label}")
        self.store_label.setObjectName("storeBadge")
        refresh_button = QPushButton("새로고침")
        refresh_button.setObjectName("topRefreshButton")
        refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_button.clicked.connect(self._manual_refresh_pos_data)
        self.refresh_data_button = refresh_button

        header.addLayout(title_box)
        header.addStretch(1)
        header.addWidget(refresh_button)
        header.addWidget(self.store_label)
        outer.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(18)
        outer.addLayout(body, 1)

        left_panel = QFrame()
        left_panel.setObjectName("panel")
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(18, 18, 18, 18)
        left_layout.setSpacing(14)

        scan_row = QHBoxLayout()
        scan_row.setSpacing(10)
        self.scan_input = QLineEdit()
        self.scan_input.setObjectName("scanInput")
        self.scan_input.setPlaceholderText("바코드 입력")
        scan_button = QPushButton("상품 조회")
        scan_button.setObjectName("primarySmallButton")
        scan_button.setCursor(Qt.CursorShape.PointingHandCursor)
        scan_button.clicked.connect(self._lookup_scanned_product)
        self.scan_input.returnPressed.connect(self._lookup_scanned_product)
        scan_row.addWidget(self.scan_input, 1)
        scan_row.addWidget(scan_button)
        left_layout.addLayout(scan_row)

        self.product_status_label = QLabel("제품 정보 불러오는 중...")
        self.product_status_label.setObjectName("mutedText")
        left_layout.addWidget(self.product_status_label)

        cart_title_row = QHBoxLayout()
        cart_title = QLabel("장바구니")
        cart_title.setObjectName("sectionTitle")
        self.cart_count_label = QLabel()
        self.cart_count_label.setObjectName("mutedText")
        cart_title_row.addWidget(cart_title)
        cart_title_row.addWidget(self.cart_count_label)
        cart_title_row.addStretch(1)
        left_layout.addLayout(cart_title_row)

        self.cart_table = QTableWidget(0, 11)
        self.cart_table.setObjectName("cartTable")
        self.cart_table.setHorizontalHeaderLabels(
            ["☐", "구분", "품번", "상품명/컬러", "사이즈", "수량", "정상가", "할인율", "할인금액", "판매가", "비고"]
        )
        self.cart_table.verticalHeader().setVisible(False)
        self.cart_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cart_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.cart_table.setWordWrap(False)
        self.cart_table.horizontalHeader().setStretchLastSection(False)
        self.cart_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.cart_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(9, QHeaderView.ResizeMode.Fixed)
        self.cart_table.horizontalHeader().setSectionResizeMode(10, QHeaderView.ResizeMode.Stretch)
        self.cart_table.setColumnWidth(0, 50)
        self.cart_table.setColumnWidth(1, 68)
        self.cart_table.setColumnWidth(2, 104)
        self.cart_table.setColumnWidth(3, 198)
        self.cart_table.setColumnWidth(4, 96)
        self.cart_table.setColumnWidth(5, 54)
        self.cart_table.setColumnWidth(6, 104)
        self.cart_table.setColumnWidth(7, 66)
        self.cart_table.setColumnWidth(8, 82)
        self.cart_table.setColumnWidth(9, 104)
        self.cart_table.setColumnWidth(10, 96)
        self.cart_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cart_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.cart_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.cart_table.itemSelectionChanged.connect(self._update_cart_action_buttons)
        self.cart_table.itemClicked.connect(self._on_cart_item_clicked)
        self.cart_table.itemChanged.connect(self._on_cart_item_changed)
        self.cart_table.horizontalHeader().sectionClicked.connect(
            self._on_cart_header_clicked
        )
        self.cart_table.horizontalHeader().sectionDoubleClicked.connect(
            self._on_cart_header_double_clicked
        )
        self.cart_table.horizontalHeader().setSortIndicatorShown(False)
        copy_shortcut = QShortcut(QKeySequence.StandardKey.Copy, self.cart_table)
        copy_shortcut.activated.connect(self._copy_cart_selection)
        left_layout.addWidget(self.cart_table, 5)

        payment_box = QFrame()
        payment_box.setObjectName("paymentStrip")
        payment_layout = QHBoxLayout(payment_box)
        payment_layout.setContentsMargins(0, 0, 0, 0)
        payment_layout.setSpacing(12)

        summary_box = QFrame()
        summary_box.setObjectName("summaryBox")
        summary_box.setMaximumWidth(320)
        summary_left = QVBoxLayout(summary_box)
        summary_left.setContentsMargins(14, 10, 14, 10)
        summary_left.setSpacing(5)
        payment_title = QLabel("결제 요약")
        payment_title.setObjectName("sectionTitle")
        summary_left.addWidget(payment_title)

        self.total_qty_card = StatCard("총 수량", "0개")
        self.total_sales_card = StatCard("총 매출액", "0원")
        self.discount_card = StatCard("할인 금액", "0원", "#DC2626")
        self.amount_due_card = StatCard("남은 금액", "0원", "#0F766E")
        self.received_amount_card = StatCard("받은 금액", "0원", "#111827")
        self.change_amount_card = StatCard("거스름/환불", "0원", "#0F766E")
        summary_left.addWidget(self.total_qty_card, 0, Qt.AlignmentFlag.AlignLeft)
        summary_left.addWidget(self.total_sales_card, 0, Qt.AlignmentFlag.AlignLeft)
        summary_left.addWidget(self.discount_card, 0, Qt.AlignmentFlag.AlignLeft)
        summary_left.addWidget(self.amount_due_card, 0, Qt.AlignmentFlag.AlignLeft)
        summary_left.addWidget(self.received_amount_card, 0, Qt.AlignmentFlag.AlignLeft)
        summary_left.addWidget(self.change_amount_card, 0, Qt.AlignmentFlag.AlignLeft)
        payment_layout.addWidget(summary_box)

        keypad_box = QFrame()
        keypad_box.setObjectName("keypadBox")
        keypad_layout = QVBoxLayout(keypad_box)
        keypad_layout.setContentsMargins(10, 8, 10, 8)
        keypad_layout.setSpacing(6)
        keypad_title = QLabel("숫자 키보드")
        keypad_title.setObjectName("subSectionTitle")
        keypad_layout.addWidget(keypad_title)
        self.received_input = QLineEdit()
        self.received_input.setObjectName("amountInput")
        self.received_input.setPlaceholderText("받은 금액")
        self.received_input.textChanged.connect(self._refresh_totals)
        keypad_layout.addWidget(self.received_input)
        keypad = QGridLayout()
        keypad.setSpacing(8)
        keys = ["7", "8", "9", "4", "5", "6", "1", "2", "3", "C", "0", "←"]
        for idx, key in enumerate(keys):
            btn = QPushButton(key)
            btn.setObjectName("keyButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, value=key: self._handle_amount_key(value))
            keypad.addWidget(btn, idx // 3, idx % 3)
        keypad_layout.addLayout(keypad)
        keypad_layout.addStretch(1)
        payment_layout.addWidget(keypad_box, 1)

        method_box = QFrame()
        method_box.setObjectName("methodBox")
        method_box.setMinimumWidth(360)
        summary_right = QVBoxLayout(method_box)
        summary_right.setContentsMargins(16, 12, 16, 12)
        summary_right.setSpacing(12)
        method_title = QLabel("결제 수단")
        method_title.setObjectName("sectionTitle")
        summary_right.addWidget(method_title)

        method_grid = QGridLayout()
        method_grid.setSpacing(10)
        self.method_group = QButtonGroup(self)
        self.method_buttons = {}
        methods = PAYMENT_METHODS
        for idx, method in enumerate(methods):
            btn = QPushButton(method)
            btn.setCheckable(True)
            btn.setObjectName("methodButton")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if method == self.payment_method:
                btn.setChecked(True)
            self.method_group.addButton(btn)
            self.method_buttons[method] = btn
            btn.clicked.connect(lambda checked=False, value=method: self._confirm_payment_method(value))
            method_grid.addWidget(btn, idx // 2, idx % 2)
        summary_right.addLayout(method_grid)

        cart_action_row = QHBoxLayout()
        cart_action_row.setSpacing(10)
        self.cancel_selected_button = QPushButton("지정취소")
        self.cancel_selected_button.setObjectName("methodButton")
        self.cancel_selected_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_selected_button.clicked.connect(self._cancel_selected_cart_items)
        self.cancel_selected_button.setEnabled(False)
        cart_action_row.addWidget(self.cancel_selected_button)

        self.cancel_all_button = QPushButton("일괄취소")
        self.cancel_all_button.setObjectName("methodButton")
        self.cancel_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_all_button.clicked.connect(self._clear_cart)
        self.cancel_all_button.setEnabled(False)
        cart_action_row.addWidget(self.cancel_all_button)
        summary_right.addLayout(cart_action_row)
        summary_right.addStretch(1)
        payment_layout.addWidget(method_box)

        left_layout.addWidget(payment_box, 1)
        body.addWidget(left_panel, 2)

        right_panel = QFrame()
        right_panel.setObjectName("futurePanel")
        right_panel.setMinimumWidth(310)
        right_panel.setMaximumWidth(340)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(24, 24, 24, 24)
        right_layout.setSpacing(14)

        future_title = QLabel("내역 확인")
        future_title.setObjectName("futureTitle")
        future_desc = QLabel("완료된 결제 내역은 별도 창에서 확인합니다.")
        future_desc.setObjectName("futureDesc")
        future_desc.setWordWrap(True)

        return_button = QPushButton("반품")
        return_button.setObjectName("historyOpenButton")
        return_button.setCursor(Qt.CursorShape.PointingHandCursor)
        return_button.clicked.connect(self._mark_all_cart_items_as_return)

        exchange_button = QPushButton("교환")
        exchange_button.setObjectName("historyOpenButton")
        exchange_button.setCursor(Qt.CursorShape.PointingHandCursor)
        exchange_button.clicked.connect(self._mark_selected_cart_items_as_exchange)

        price_edit_button = QPushButton("판매가")
        price_edit_button.setObjectName("historyOpenButton")
        price_edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        price_edit_button.clicked.connect(self._edit_selected_cart_price)
        self.price_edit_button = price_edit_button

        rate_discount_button = QPushButton("할인율")
        rate_discount_button.setObjectName("historyOpenButton")
        rate_discount_button.setCursor(Qt.CursorShape.PointingHandCursor)
        rate_discount_button.clicked.connect(self._edit_selected_cart_discount_rate)
        self.rate_discount_button = rate_discount_button

        amount_discount_button = QPushButton("금액 할인")
        amount_discount_button.setObjectName("historyOpenButton")
        amount_discount_button.setCursor(Qt.CursorShape.PointingHandCursor)
        amount_discount_button.clicked.connect(self._apply_selected_cart_amount_discount)
        self.amount_discount_button = amount_discount_button

        five_percent_button = QPushButton("5% 적용")
        five_percent_button.setObjectName("historyOpenButton")
        five_percent_button.setCursor(Qt.CursorShape.PointingHandCursor)
        five_percent_button.clicked.connect(self._toggle_checked_cart_five_percent_discount)
        self.five_percent_button = five_percent_button

        qty_edit_button = QPushButton("수량")
        qty_edit_button.setObjectName("historyOpenButton")
        qty_edit_button.setCursor(Qt.CursorShape.PointingHandCursor)
        qty_edit_button.clicked.connect(self._edit_selected_cart_qty)
        self.qty_edit_button = qty_edit_button

        history_button = QPushButton("결제 내역")
        history_button.setObjectName("historyOpenButton")
        history_button.setCursor(Qt.CursorShape.PointingHandCursor)
        history_button.clicked.connect(self._open_sales_history_window)

        unpunched_button = QPushButton("미펀칭")
        unpunched_button.setObjectName("historyOpenButton")
        unpunched_button.setCursor(Qt.CursorShape.PointingHandCursor)
        unpunched_button.clicked.connect(self._import_unpunched_rows_to_cart)

        shipment_history_button = QPushButton("출고 내역")
        shipment_history_button.setObjectName("historyOpenButton")
        shipment_history_button.setCursor(Qt.CursorShape.PointingHandCursor)
        shipment_history_button.clicked.connect(self._open_shipment_history_window)

        hold_button = QPushButton("보관")
        hold_button.setObjectName("historyOpenButton")
        hold_button.setCursor(Qt.CursorShape.PointingHandCursor)
        hold_button.clicked.connect(self._hold_current_cart)

        hold_history_button = QPushButton("보관 내역")
        hold_history_button.setObjectName("historyOpenButton")
        hold_history_button.setCursor(Qt.CursorShape.PointingHandCursor)
        hold_history_button.clicked.connect(self._open_held_cart_window)

        upload_history_button = QPushButton("전송")
        upload_history_button.setObjectName("historyOpenButton")
        upload_history_button.setCursor(Qt.CursorShape.PointingHandCursor)
        upload_history_button.clicked.connect(self._upload_all_payment_history)

        product_lookup_button = QPushButton("제품 조회")
        product_lookup_button.setObjectName("historyOpenButton")
        product_lookup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        product_lookup_button.clicked.connect(self._open_product_lookup_window)

        self.barcode_toggle_button = QPushButton("바코드")
        self.barcode_toggle_button.setObjectName("historyOpenButton")
        self.barcode_toggle_button.setCheckable(True)
        self.barcode_toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.barcode_toggle_button.clicked.connect(self._toggle_cart_barcode_display)

        pos_close_button = QPushButton("POS 마감")
        pos_close_button.setObjectName("historyOpenButton")
        pos_close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        pos_close_button.clicked.connect(self._close_pos_register)
        self.pos_close_button = pos_close_button

        main_close_button = QPushButton("마감")
        main_close_button.setObjectName("historyOpenButton")
        main_close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        main_close_button.clicked.connect(self._close_main_day)
        main_close_button.setVisible(self.session.is_main_closer)
        self.main_close_button = main_close_button

        action_grid = QGridLayout()
        action_grid.setHorizontalSpacing(10)
        action_grid.setVerticalSpacing(10)
        action_rows = [
            (return_button, exchange_button),
            (price_edit_button, qty_edit_button),
            (rate_discount_button, amount_discount_button),
            (five_percent_button, self.barcode_toggle_button),
            (product_lookup_button, history_button),
            (unpunched_button, shipment_history_button),
            (hold_button, hold_history_button),
            (
                (upload_history_button, pos_close_button)
                if self.session.is_main_closer
                else (upload_history_button, pos_close_button)
            ),
            (main_close_button,) if self.session.is_main_closer else (),
        ]
        for row, buttons in enumerate(action_rows):
            if not buttons:
                continue
            if len(buttons) == 1:
                action_grid.addWidget(buttons[0], row, 0)
            else:
                action_grid.addWidget(buttons[0], row, 0)
                action_grid.addWidget(buttons[1], row, 1)

        right_layout.addWidget(future_title)
        right_layout.addWidget(future_desc)
        right_layout.addStretch(1)
        right_layout.addLayout(action_grid)
        right_layout.addStretch(3)
        body.addWidget(right_panel, 1)

    def _init_sales_db(self):
        with sqlite3.connect(SALES_DB_PATH) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sales (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sold_at TEXT NOT NULL,
                    store_name TEXT NOT NULL,
                    register_name TEXT NOT NULL,
                    staff_name TEXT NOT NULL,
                    subtotal INTEGER NOT NULL,
                    discount INTEGER NOT NULL,
                    total INTEGER NOT NULL,
                    paid_total INTEGER NOT NULL,
                    change_amount INTEGER NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sale_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sale_id INTEGER NOT NULL,
                    category TEXT NOT NULL DEFAULT '',
                    item_no TEXT NOT NULL,
                    name TEXT NOT NULL,
                    color TEXT NOT NULL,
                    size TEXT NOT NULL,
                    qty INTEGER NOT NULL,
                    normal_price INTEGER NOT NULL DEFAULT 0,
                    price INTEGER NOT NULL,
                    discount_rate REAL NOT NULL DEFAULT 0,
                    total INTEGER NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    transaction_type TEXT NOT NULL DEFAULT '판매',
                    FOREIGN KEY (sale_id) REFERENCES sales(id)
                )
                """
            )
            columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(sale_items)").fetchall()
            }
            if "normal_price" not in columns:
                conn.execute("ALTER TABLE sale_items ADD COLUMN normal_price INTEGER NOT NULL DEFAULT 0")
            if "discount_rate" not in columns:
                conn.execute("ALTER TABLE sale_items ADD COLUMN discount_rate REAL NOT NULL DEFAULT 0")
            if "note" not in columns:
                conn.execute("ALTER TABLE sale_items ADD COLUMN note TEXT NOT NULL DEFAULT ''")
            if "category" not in columns:
                conn.execute("ALTER TABLE sale_items ADD COLUMN category TEXT NOT NULL DEFAULT ''")
            if "transaction_type" not in columns:
                conn.execute("ALTER TABLE sale_items ADD COLUMN transaction_type TEXT NOT NULL DEFAULT '판매'")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sale_payments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sale_id INTEGER NOT NULL,
                    method TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    paid_at TEXT NOT NULL,
                    FOREIGN KEY (sale_id) REFERENCES sales(id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS stock_adjustments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sale_id INTEGER NOT NULL,
                    item_no TEXT NOT NULL,
                    color TEXT NOT NULL,
                    size TEXT NOT NULL,
                    qty INTEGER NOT NULL,
                    adjusted_at TEXT NOT NULL,
                    FOREIGN KEY (sale_id) REFERENCES sales(id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS shipment_punch_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shipment_key TEXT NOT NULL UNIQUE,
                    sale_id INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    item_no TEXT NOT NULL,
                    color TEXT NOT NULL,
                    size TEXT NOT NULL,
                    qty INTEGER NOT NULL,
                    punched_at TEXT NOT NULL,
                    FOREIGN KEY (sale_id) REFERENCES sales(id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS held_carts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    held_at TEXT NOT NULL,
                    item_count INTEGER NOT NULL,
                    total_qty INTEGER NOT NULL,
                    total_amount INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS held_cart_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    hold_id INTEGER NOT NULL,
                    category TEXT NOT NULL,
                    item_no TEXT NOT NULL,
                    name TEXT NOT NULL,
                    color TEXT NOT NULL,
                    size TEXT NOT NULL,
                    qty INTEGER NOT NULL,
                    normal_price INTEGER NOT NULL DEFAULT 0,
                    price INTEGER NOT NULL,
                    discount_rate REAL NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    transaction_type TEXT NOT NULL DEFAULT '판매',
                    checked INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY (hold_id) REFERENCES held_carts(id)
                )
                """
            )
            held_columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(held_cart_items)").fetchall()
            }
            if "transaction_type" not in held_columns:
                conn.execute("ALTER TABLE held_cart_items ADD COLUMN transaction_type TEXT NOT NULL DEFAULT '판매'")

    def _save_completed_sale(self) -> int:
        sold_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        checked_items = self._checked_cart_items()
        subtotal = self._cart_subtotal()
        total = self._cart_total()
        paid_total = self._paid_amount()
        change_amount = max(paid_total - total, 0)

        with sqlite3.connect(SALES_DB_PATH) as conn:
            cursor = conn.execute(
                """
                INSERT INTO sales (
                    sold_at, store_name, register_name, staff_name,
                    subtotal, discount, total, paid_total, change_amount, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sold_at,
                    self.session.store_name,
                    self.session.register_name,
                    self.session.staff_name,
                    subtotal,
                    self.discount,
                    total,
                    paid_total,
                    change_amount,
                    "완료",
                ),
            )
            sale_id = cursor.lastrowid

            conn.executemany(
                """
                INSERT INTO sale_items (
                    sale_id, category, transaction_type, item_no, name, color, size, qty, normal_price, price, discount_rate, total, note
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        sale_id,
                        item.category,
                        item.transaction_type,
                        item.code,
                        item.name,
                        item.color,
                        item.size,
                        item.qty,
                        item.normal_price,
                        item.price,
                        item.discount_rate,
                        item.total,
                        item.note,
                    )
                    for item in checked_items
                ],
            )

            conn.executemany(
                """
                INSERT INTO sale_payments (sale_id, method, amount, paid_at)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (sale_id, method, amount, sold_at)
                    for method, amount in self.payment_amounts.items()
                    if amount != 0
                ],
            )
            conn.executemany(
                """
                INSERT INTO stock_adjustments (sale_id, item_no, color, size, qty, adjusted_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (sale_id, item.code, item.color, item.size, item.qty, sold_at)
                    for item in checked_items
                ],
            )
            punch_rows = []
            for item in checked_items:
                shipment_key = shipment_key_from_note(item.note)
                if not shipment_key:
                    continue
                punch_rows.append(
                    (
                        shipment_key,
                        sale_id,
                        item.category,
                        item.code,
                        item.color,
                        item.size,
                        item.qty,
                        sold_at,
                    )
                )
            if punch_rows:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO shipment_punch_log (
                        shipment_key, sale_id, category, item_no, color, size, qty, punched_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    punch_rows,
                )

        return sale_id

    def _display_sale_no(self, sale_id: int) -> int:
        with sqlite3.connect(SALES_DB_PATH) as conn:
            row = conn.execute(
                """
                SELECT COUNT(*)
                FROM sales s2
                WHERE DATE(s2.sold_at) = (
                    SELECT DATE(s.sold_at)
                    FROM sales s
                    WHERE s.id = ?
                )
                  AND s2.id <= ?
                """,
                (sale_id, sale_id),
            ).fetchone()
        return int(row[0]) if row else sale_id

    def _open_sales_history_window(self):
        try:
            if self.sales_history_window is None:
                self.sales_history_window = SalesHistoryWindow(
                    SALES_DB_PATH,
                    import_callback=self._add_history_items_to_cart,
                    parent=self,
                    store_name=self.session.store_name,
                    payment_lookup_sheet_name=self.session.payment_lookup_sheet_name,
                    prefetched_remote_rows=self.prefetched_payment_history_rows,
                )
                self.sales_history_window.finished.connect(self._clear_sales_history_window)
            else:
                self.sales_history_window.refresh()

            self.sales_history_window.show()
            self.sales_history_window.raise_()
            self.sales_history_window.activateWindow()
        except Exception as exc:
            self.sales_history_window = None
            QMessageBox.warning(self, "결제 내역 오류", f"결제 내역 창을 열지 못했습니다.\n\n{exc}")
            self.product_status_label.setText(f"결제 내역 열기 실패: {exc}")

    def _selected_cart_lookup_item(self):
        selected_rows = sorted(
            {index.row() for index in self.cart_table.selectionModel().selectedRows()}
        )
        if not selected_rows:
            selected_rows = self._checked_cart_row_indexes()
        if not selected_rows:
            return None
        row = selected_rows[0]
        if 0 <= row < len(self.cart_items):
            return self.cart_items[row]
        return None

    def _open_shipment_history_window(self):
        if self.shipment_history_window is None:
            self.shipment_history_window = ShipmentHistoryWindow(
                SHIPPING_SCAN_DB_PATH,
                import_callback=self._add_shipment_items_to_cart,
                parent=self,
            )
            self.shipment_history_window.finished.connect(
                self._clear_shipment_history_window
            )
        else:
            self.shipment_history_window.refresh()

        self.shipment_history_window.show()
        self.shipment_history_window.raise_()
        self.shipment_history_window.activateWindow()

    def _open_held_cart_window(self):
        if self.held_cart_window is None:
            self.held_cart_window = HeldCartWindow(
                SALES_DB_PATH,
                import_callback=self._restore_held_cart_items,
                parent=self,
            )
            self.held_cart_window.finished.connect(self._clear_held_cart_window)
        else:
            self.held_cart_window.refresh()

        self.held_cart_window.show()
        self.held_cart_window.raise_()
        self.held_cart_window.activateWindow()

    def _block_closeout_if_cart_has_items(self, title: str = "마감 불가") -> bool:
        if not self.cart_items:
            return False
        QMessageBox.warning(
            self,
            title,
            "장바구니에 남은 내역이 있어 마감을 진행할 수 없습니다.\n"
            "결제, 취소 또는 보관 후 다시 진행해 주세요.",
        )
        return True

    def _close_pos_register(self):
        if self._block_closeout_if_cart_has_items("POS 마감 불가"):
            return

        close_date = datetime.now().strftime("%Y-%m-%d")
        columns, rows = self._closing_rows_for_date(close_date)
        target_sheet = self._closing_sheet_name()
        answer = QMessageBox.question(
            self,
            "POS 마감",
            f"{self.session.store_name} {self.session.pos_label} POS 마감을 진행할까요?\n\n"
            f"업로드 대상: {target_sheet}\n"
            f"업로드 행 수: {len(rows):,}행",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if rows:
            progress = self._show_closing_progress("POS 마감 업로드 중...")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                progress.setLabelText(f"{target_sheet} 시트에 POS 마감 데이터를 업로드 중입니다...")
                QApplication.processEvents()
                response_text = self._upload_closing_rows(columns, rows)
                progress.setLabelText(f"{target_sheet} 시트 업로드 결과를 확인 중입니다...")
                QApplication.processEvents()
                uploaded_rows = self._fetch_sheet_rows_with_retry(
                    self.session.upload_spreadsheet_id,
                    target_sheet,
                )
                if rows and not uploaded_rows:
                    raise RuntimeError(
                        f"{target_sheet} 시트에 업로드 후 읽히는 행이 없습니다. "
                        "시트 반영 지연, 공유/CSV 읽기 권한 또는 웹앱 업로드 대상을 확인해 주세요."
                    )
            except Exception as exc:
                progress.close()
                QMessageBox.warning(self, "POS 마감 실패", f"POS 마감 업로드에 실패했습니다.\n\n{exc}")
                self.product_status_label.setText(f"POS 마감 업로드 실패: {exc}")
                return
            finally:
                QApplication.restoreOverrideCursor()
            progress.close()
        else:
            response_text = ""

        if self.session.is_main_closer:
            self.pos_closed_for_main = True
            self.pos_close_button.setEnabled(False)
            self.pos_close_button.setText("POS 마감 완료")
            self.product_status_label.setText(
                f"{self.session.pos_label} POS 마감 완료: {len(rows):,}행 업로드. 전체 마감을 진행할 수 있습니다."
            )
            QMessageBox.information(
                self,
                "POS 마감 완료",
                f"Main POS의 POS 마감이 완료되었습니다.\n"
                f"{target_sheet} 시트에 {len(rows):,}행을 업로드했습니다.\n"
                "이제 오른쪽의 '마감' 버튼으로 전체 마감을 진행할 수 있습니다.",
            )
            return

        self.closing_after_closeout = True
        cleared_sales = self._clear_sales_for_date(close_date)
        cleared_adjustments = self._clear_stock_adjustments()
        self._clear_runtime_cart_state()
        self._request_shipping_scan_close()
        QMessageBox.information(
            self,
            "POS 마감 완료",
            f"{self.session.store_name} {self.session.pos_label} POS 마감이 완료되었습니다.\n"
            f"{target_sheet} 시트에 {len(rows):,}행을 업로드했습니다.\n"
            f"로컬 결제 {cleared_sales:,}건, 재고 차감 {cleared_adjustments:,}건을 정리했습니다.\n"
            "POS 창을 종료합니다.",
        )
        self.close()

    def _close_main_day(self):
        if not self.session.is_main_closer:
            QMessageBox.warning(
                self,
                "마감 권한 없음",
                "Main 마감 권한이 있는 계정만 전체 마감을 진행할 수 있습니다.",
            )
            return
        if not self.pos_closed_for_main:
            QMessageBox.warning(
                self,
                "마감 불가",
                "Main POS의 POS 마감이 아직 완료되지 않았습니다.\n"
                "먼저 'POS 마감'을 클릭한 뒤 전체 마감을 진행해 주세요.",
            )
            return
        if self._block_closeout_if_cart_has_items("마감 불가"):
            return
        self._close_aggregated_main_day()

    def _close_aggregated_main_day(self):
        held_count = self._held_cart_count()
        if held_count > 0:
            QMessageBox.warning(
                self,
                "마감 불가",
                f"보관 내역 {held_count:,}건이 남아 있어 마감을 진행할 수 없습니다.\n"
                "보관 내역을 장바구니로 반영하거나 삭제한 뒤 마감해 주세요.",
            )
            return

        close_date = datetime.now().strftime("%Y-%m-%d")
        columns, _local_rows = self._closing_rows_for_date(close_date)
        try:
            rows, source_count = self._aggregate_store_closing_rows(close_date)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "마감 취합 실패",
                f"매장 POS/SCAN 마감 시트를 취합하지 못했습니다.\n\n{exc}",
            )
            return

        if not rows:
            detail = getattr(self, "_last_aggregate_summary", "")
            QMessageBox.information(
                self,
                "마감 내역 없음",
                "취합할 매장 마감 내역이 없습니다."
                + (f"\n\n확인 내역:\n{detail}" if detail else ""),
            )
            return

        target_sheet = self._final_closing_sheet_name()
        detail = getattr(self, "_last_aggregate_summary", "")
        answer = QMessageBox.question(
            self,
            "마감 취합 업로드",
            f"매장 POS/SCAN 마감 시트 {source_count:,}개에서 {len(rows):,}행을 취합했습니다.\n"
            f"'{target_sheet}' 시트에 이어서 업로드할까요?"
            + (f"\n\n취합 확인:\n{detail}" if detail else ""),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        progress = self._show_closing_progress("매장 마감 내역 취합 업로드 중...")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            progress.setLabelText(f"{target_sheet} 시트의 기존 마감 내역을 확인 중입니다...")
            QApplication.processEvents()
            upload_rows, skipped_existing = self._closing_rows_missing_from_target(
                target_sheet,
                close_date,
                rows,
            )
            progress.setLabelText(
                f"{target_sheet} 시트에 신규 마감 {len(upload_rows):,}행을 업로드 중입니다..."
            )
            QApplication.processEvents()
            response_text = self._upload_closing_rows_in_chunks(
                columns,
                upload_rows,
                sheet_name=target_sheet,
                progress=progress,
            )
            progress.setLabelText(f"{target_sheet} 시트 업로드 반영을 확인 중입니다...")
            QApplication.processEvents()
            fallback_response = self._upload_missing_closing_rows_with_fallback(
                columns,
                rows,
                sheet_name=target_sheet,
                close_date=close_date,
                progress=progress,
            )
            if fallback_response:
                response_text = (
                    f"{response_text} / {fallback_response}"
                    if response_text
                    else fallback_response
                )
            self._verify_closing_upload(
                target_sheet,
                close_date,
                len(rows),
                Counter(str(row[4]).strip() for row in rows if len(row) > 4),
            )
            progress.setLabelText("미펀칭 시트를 정리해서 다시 업로드 중입니다...")
            QApplication.processEvents()
            unpunched_count, _unpunched_response = self._refresh_unpunched_sheet_for_close(
                close_date,
                closing_rows=rows,
            )
            progress.setLabelText("업로드 완료. 제품/노스페이스 할인율/현재고를 새로고침 중입니다...")
            QApplication.processEvents()
            prepunched_rows = self._prepunched_rows_from_closing_rows(columns, rows)
            progress.setLabelText(
                f"{PREPUNCH_SHEET_NAME} 시트에 선펀칭 결제 {len(prepunched_rows):,}행을 이어서 업로드 중입니다..."
            )
            QApplication.processEvents()
            prepunched_response = ""
            if prepunched_rows:
                prepunched_response = self._upload_prepunched_rows(columns, prepunched_rows)
            product_count, stock_count = self._refresh_pos_data_for_closing(progress)
            progress.setLabelText("POS 기록과 출고 스캔 기록을 초기화하는 중입니다...")
            QApplication.processEvents()
            cleared_sales = self._clear_all_sales()
            cleared_adjustments = self._clear_stock_adjustments()
            cleared_held = self._clear_held_carts()
            cleared_shipments, cleared_scan_products = self._clear_shipping_scan_data()
            progress.close()
            QMessageBox.information(
                self,
                "마감 완료",
                f"매장 POS/SCAN 마감 내역 {len(rows):,}행을 취합했습니다.\n"
                f"신규 업로드 {len(upload_rows):,}행"
                + (f", 이미 반영됨 {skipped_existing:,}행" if skipped_existing else "")
                + "\n"
                f"미펀칭 시트는 {unpunched_count:,}행으로 정리했습니다.",
            )
            status = (
                f"{close_date} 전체 마감 완료: POS/SCAN 마감 시트 {source_count:,}개 / "
                f"취합 {len(rows):,}행, 신규 업로드 {len(upload_rows):,}행 / "
                f"미펀칭 {unpunched_count:,}행 정리 / "
                f"POS 결제 {cleared_sales:,}건, 재고 차감 {cleared_adjustments:,}건, 보관 {cleared_held:,}건 비움 / "
                f"출고 스캔 {cleared_shipments:,}건/{cleared_scan_products:,}개 비움 / "
                f"제품 {product_count:,}개, 현재고 품번 {stock_count:,}개 새로고침"
            )
            status += f" / {PREPUNCH_SHEET_NAME} {len(prepunched_rows):,}행 업로드"
            if prepunched_response:
                status += f" / {PREPUNCH_SHEET_NAME}: {prepunched_response[:80]}"
            if response_text:
                status += f" / 응답: {response_text[:80]}"
            self.product_status_label.setText(status)
            self._clear_runtime_cart_state()
            self._request_shipping_scan_close()
            self.closing_after_closeout = True
            self.close()
        except Exception as exc:
            progress.close()
            QMessageBox.warning(self, "마감 실패", f"마감 취합 업로드에 실패했습니다.\n\n{exc}")
            self.product_status_label.setText(f"{close_date} 마감 취합 업로드 실패: {exc}")
        finally:
            QApplication.restoreOverrideCursor()

    def _aggregate_store_closing_rows(self, close_date: str) -> tuple[list[list[str]], int]:
        store_name = self.session.store_name.strip()
        target_key = (
            (self.session.upload_spreadsheet_id or "").strip(),
            self._final_closing_sheet_name().strip(),
        )
        same_store_accounts = [
            account
            for account in self.store_accounts.values()
            if getattr(account, "store_name", "").strip() == store_name
        ]
        default_spreadsheet_id = (
            (self.session.upload_spreadsheet_id or "").strip()
            or next(
                (
                    getattr(account, "upload_spreadsheet_id", "").strip()
                    for account in same_store_accounts
                    if getattr(account, "upload_spreadsheet_id", "").strip()
                ),
                "",
            )
        )
        sources = {}
        skipped_sources = []
        for account in same_store_accounts:
            launch_type = str(getattr(account, "launch_type", "pos") or "pos").strip().lower()
            if launch_type not in {"pos", "scan"}:
                continue
            spreadsheet_id = (
                getattr(account, "upload_spreadsheet_id", "").strip()
                or default_spreadsheet_id
            )
            sheet_name = (
                getattr(account, "closing_sheet_name", "").strip()
                or self._closing_sheet_name_for_account(account)
            )
            if not spreadsheet_id or not sheet_name:
                skipped_sources.append(
                    f"- {getattr(account, 'store_name', '')} {getattr(account, 'pos_no', '')}: "
                    "시트 ID 또는 마감 시트명이 없어 제외"
                )
                continue
            key = (spreadsheet_id, sheet_name)
            if key == target_key:
                continue
            label = (
                f"{getattr(account, 'store_name', '')} "
                f"{getattr(account, 'pos_no', '')} "
                f"[{launch_type.upper()}]"
            ).strip()
            current_label, register_names = sources.get(key, ("", set()))
            register_names.add(self._register_name_for_account(account))
            sources[key] = (current_label or label, register_names)

        values = []
        failures = []
        summaries = []
        for (spreadsheet_id, sheet_name), (label, register_names) in sources.items():
            try:
                sheet_rows = fetch_sheet_values(spreadsheet_id, sheet_name)
                normalized_rows = normalize_uploaded_rows(sheet_rows)
                matched_rows = [
                    row
                    for row in normalized_rows
                    if len(row) > 1 and str(row[1]).strip() == close_date
                ]
                filtered_rows = [
                    row
                    for row in matched_rows
                    if len(row) > 4 and str(row[4]).strip() in register_names
                ]
                ignored_rows = len(matched_rows) - len(filtered_rows)
                summaries.append(
                    f"- {label or sheet_name} / {sheet_name}: 전체 {len(normalized_rows):,}행, "
                    f"{close_date} {len(filtered_rows):,}행"
                    + (f" / 다른 POS 행 {ignored_rows:,}행 제외" if ignored_rows else "")
                )
                values.extend(
                    filtered_rows
                )
            except Exception as exc:
                failures.append(f"- {label or sheet_name}: {sheet_name} / {exc}")

        summary_lines = summaries + skipped_sources
        self._last_aggregate_summary = (
            "\n".join(summary_lines)
            if summary_lines
            else "취합 대상 POS/SCAN 시트가 없습니다."
        )
        if failures:
            raise RuntimeError("\n".join(failures))
        return values, len(sources)

    def _closing_sheet_name_for_account(self, account) -> str:
        pos_no = str(getattr(account, "pos_no", "") or "").strip()
        digits = "".join(ch for ch in pos_no if ch.isdigit())
        if digits:
            return f"POS{int(digits)}"
        return pos_no if pos_no.upper().startswith("POS") else f"POS{pos_no}" if pos_no else ""

    def _register_name_for_account(self, account) -> str:
        pos_no = str(getattr(account, "pos_no", "") or "").strip()
        digits = "".join(ch for ch in pos_no if ch.isdigit())
        return f"POS {int(digits)}" if digits else pos_no

    def _close_today_sales(self, upload_closing: bool = True):
        if self._block_closeout_if_cart_has_items("마감 불가"):
            return
        held_count = self._held_cart_count()
        if held_count > 0:
            QMessageBox.warning(
                self,
                "마감 불가",
                f"보관 내역 {held_count:,}건이 남아 있어 마감을 진행할 수 없습니다.\n"
                "보관 내역을 장바구니로 반영하거나 삭제한 뒤 마감해 주세요.",
            )
            return
        close_date = datetime.now().strftime("%Y-%m-%d")
        columns, rows = self._closing_rows_for_date(close_date)
        if rows and not upload_closing:
            progress = self._show_closing_progress("마감 처리 중...")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                progress.setLabelText("제품/노스페이스 할인율/현재고를 새로고침 중입니다...")
                QApplication.processEvents()
                product_count, stock_count = self._refresh_pos_data_for_closing(progress)
                progress.setLabelText("POS 기록과 출고 스캔 기록을 초기화하는 중입니다...")
                QApplication.processEvents()
                cleared_sales = self._clear_all_sales()
                cleared_adjustments = self._clear_stock_adjustments()
                cleared_held = self._clear_held_carts()
                cleared_shipments, cleared_scan_products = self._clear_shipping_scan_data()
                progress.close()
                QMessageBox.information(self, "마감 완료", "완료되었습니다.")
                self.product_status_label.setText(
                    f"{close_date} 마감 완료 / POS 결제 {cleared_sales:,}건, 재고 차감 {cleared_adjustments:,}건, "
                    f"보관 {cleared_held:,}건 비움 / 출고 스캔 {cleared_shipments:,}건/{cleared_scan_products:,}개 비움 / "
                    f"제품 {product_count:,}개, 현재고 품번 {stock_count:,}개 새로고침"
                )
                self._clear_runtime_cart_state()
                self._request_shipping_scan_close()
                self.closing_after_closeout = True
                self.close()
            finally:
                QApplication.restoreOverrideCursor()
            return
        if not rows:
            answer = QMessageBox.question(
                self,
                "마감",
                f"{close_date} 당일 결제 내역이 없습니다.\n그래도 마감을 진행할까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            progress = self._show_closing_progress("마감 처리 중...")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                product_count, stock_count = self._refresh_pos_data_for_closing(progress)
            except Exception as exc:
                progress.close()
                QMessageBox.warning(self, "마감 새로고침 실패", f"마감은 처리했지만 데이터를 새로고침하지 못했습니다.\n\n{exc}")
                self.product_status_label.setText(f"{close_date} 마감 완료 / 데이터 새로고침 실패")
            else:
                cleared_sales = self._clear_all_sales()
                cleared_adjustments = self._clear_stock_adjustments()
                cleared_held = self._clear_held_carts()
                cleared_shipments, cleared_scan_products = self._clear_shipping_scan_data()
                progress.close()
                QMessageBox.information(
                    self,
                    "마감 및 초기화 완료",
                    f"{close_date} 마감 처리와 초기화가 완료되었습니다.",
                )
                self.product_status_label.setText(
                    f"{close_date} 마감 완료 / POS 결제 {cleared_sales:,}건, 재고 차감 {cleared_adjustments:,}건, "
                    f"보관 {cleared_held:,}건, 출고 스캔 {cleared_shipments:,}건/{cleared_scan_products:,}개 비움 / "
                    f"제품 {product_count:,}개, 현재고 품번 {stock_count:,}개 새로고침"
                )
                self._clear_runtime_cart_state()
                self._request_shipping_scan_close()
                self.closing_after_closeout = True
                self.close()
            finally:
                QApplication.restoreOverrideCursor()
            return

        answer = QMessageBox.question(
            self,
            "마감 업로드",
            f"{close_date} 당일 결제 내역 {len(rows):,}행을 '{self._closing_sheet_name()}' 시트에 이어 붙일까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        progress = self._show_closing_progress("마감 업로드 준비 중...")

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self.product_status_label.setText(f"{close_date} 마감 업로드 중...")
        try:
            progress.setLabelText(f"{close_date} 마감 데이터를 시트에 업로드 중입니다...")
            QApplication.processEvents()
            response_text = self._upload_closing_rows(columns, rows)
        except Exception as exc:
            progress.close()
            QMessageBox.warning(self, "마감 실패", f"마감 업로드에 실패했습니다.\n\n{exc}")
            self.product_status_label.setText(f"{close_date} 마감 업로드 실패: {exc}")
        else:
            progress.setLabelText("업로드 완료. 제품/노스페이스 할인율/현재고를 새로고침 중입니다...")
            QApplication.processEvents()
            product_count, stock_count = self._refresh_pos_data_for_closing(progress)
            progress.setLabelText("POS 기록과 출고 스캔 기록을 초기화하는 중입니다...")
            QApplication.processEvents()
            cleared_sales = self._clear_all_sales()
            cleared_adjustments = self._clear_stock_adjustments()
            cleared_held = self._clear_held_carts()
            cleared_shipments, cleared_scan_products = self._clear_shipping_scan_data()
            if self.sales_history_window is not None:
                self.sales_history_window.refresh()
            progress.close()
            QMessageBox.information(
                self,
                "마감 완료",
                "완료되었습니다.",
            )
            status = (
                f"{close_date} 마감 완료: {len(rows):,}행 업로드 / "
                f"POS 결제 {cleared_sales:,}건, 재고 차감 {cleared_adjustments:,}건, 보관 {cleared_held:,}건 비움 / "
                f"출고 스캔 {cleared_shipments:,}건/{cleared_scan_products:,}개 비움 / "
                f"제품 {product_count:,}개, 현재고 품번 {stock_count:,}개 새로고침"
            )
            if response_text:
                status += f" / 응답: {response_text[:80]}"
            self.product_status_label.setText(status)
            self._clear_runtime_cart_state()
            self._request_shipping_scan_close()
            self.closing_after_closeout = True
            self.close()
        finally:
            QApplication.restoreOverrideCursor()

    def _show_closing_progress(self, text: str):
        progress = QProgressDialog(text, None, 0, 0, self)
        progress.setWindowTitle("마감 진행 중")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()
        QApplication.processEvents()
        return progress

    def _show_refresh_progress(self, text: str):
        progress = QProgressDialog(text, None, 0, 0, self)
        progress.setWindowTitle("새로고침 진행 중")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()
        progress.raise_()
        progress.activateWindow()
        QApplication.processEvents()
        return progress

    def _refresh_pos_data_for_closing(self, progress=None):
        mark_refresh_on_next_start()
        if progress is not None:
            progress.setLabelText("제품/노스페이스 할인율/현재고 정보를 새로고침 중입니다...")
            QApplication.processEvents()
        product_index, stock_index, _payment_history_rows = load_startup_pos_resources(
            self.session
        )
        self.product_index = product_index
        self.stock_index = stock_index
        return len(product_index), len(stock_index)

    def _manual_refresh_pos_data(self):
        self.refresh_data_button.setEnabled(False)
        self.product_status_label.setText("새로고침을 시작했습니다...")
        progress = self._show_refresh_progress(
            "제품/할인율/현재고 정보를 새로고침 중입니다..."
        )
        QTimer.singleShot(0, lambda: self._run_manual_refresh_pos_data(progress))

    def _run_manual_refresh_pos_data(self, progress):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            product_count, stock_count = self._refresh_pos_data_for_closing(progress)
            progress.setLabelText("결제 내역 시트를 새로고침 중입니다...")
            QApplication.processEvents()
            self._prefetch_payment_history_rows()
            payment_history_count = len(self.prefetched_payment_history_rows)
            self._refresh_cart()
            QMessageBox.information(
                self,
                "새로고침 완료",
                "제품 정보, 할인율, 현재고, 결제 내역을 다시 가져왔습니다.\n\n"
                f"제품 정보: {product_count:,}개\n"
                f"현재고 품번: {stock_count:,}개\n"
                f"결제 내역: {payment_history_count:,}행",
            )
            self.product_status_label.setText(
                f"제품 정보 {product_count:,}개 / 현재고 품번 {stock_count:,}개 / "
                f"결제 내역 {payment_history_count:,}행 새로고침 완료"
            )
        except Exception as exc:
            QMessageBox.warning(
                self,
                "새로고침 실패",
                f"제품 정보, 할인율, 현재고를 다시 가져오지 못했습니다.\n\n{exc}",
            )
            self.product_status_label.setText(f"새로고침 실패: {exc}")
        finally:
            progress.close()
            QApplication.restoreOverrideCursor()
            self.refresh_data_button.setEnabled(True)
            self._focus_scan_input()

    def _closing_rows_for_date(self, close_date: str):
        return closing_rows_for_date(close_date)

    def _upload_closing_rows(
        self,
        columns: list[str],
        rows: list[list],
        *,
        sheet_name: str = "",
        web_app_url: str = "",
        spreadsheet_id: str = "",
    ) -> str:
        return upload_closing_rows(
            columns,
            rows,
            web_app_url=web_app_url or self.session.upload_web_app_url,
            spreadsheet_id=spreadsheet_id or self.session.upload_spreadsheet_id,
            sheet_name=sheet_name or self._closing_sheet_name(),
        )

    def _upload_closing_rows_in_chunks(
        self,
        columns: list[str],
        rows: list[list],
        *,
        sheet_name: str = "",
        chunk_size: int = 20,
        web_app_url: str = "",
        spreadsheet_id: str = "",
        progress=None,
    ) -> str:
        if not rows:
            return "신규 업로드할 행 없음"
        responses = []
        total = len(rows)
        for start in range(0, total, max(chunk_size, 1)):
            chunk = rows[start : start + chunk_size]
            if progress is not None:
                progress.setLabelText(
                    f"{sheet_name or self._closing_sheet_name()} 시트에 "
                    f"{start + 1:,}-{start + len(chunk):,}/{total:,}행 업로드 중입니다..."
                )
                QApplication.processEvents()
            responses.append(
                self._upload_closing_rows(
                    columns,
                    chunk,
                    sheet_name=sheet_name,
                    web_app_url=web_app_url,
                    spreadsheet_id=spreadsheet_id,
                )
            )
            QApplication.processEvents()
        return " / ".join(
            response for response in responses if str(response).strip()
        )

    def _upload_missing_closing_rows_with_fallback(
        self,
        columns: list[str],
        rows: list[list],
        *,
        sheet_name: str,
        close_date: str,
        progress=None,
    ) -> str:
        missing_rows = []
        for attempt in range(4):
            missing_rows, _skipped_existing = self._closing_rows_missing_from_target(
                sheet_name,
                close_date,
                rows,
            )
            if not missing_rows:
                return ""
            if attempt < 3:
                if progress is not None:
                    progress.setLabelText(
                        f"{sheet_name} 시트 반영 확인 중입니다... "
                        f"아직 {len(missing_rows):,}행 확인 대기"
                    )
                    QApplication.processEvents()
                time.sleep(1.5)
        if not missing_rows:
            return ""

        primary_url = (self.session.upload_web_app_url or "").strip()
        if not primary_url:
            return ""

        if progress is not None:
            progress.setLabelText(
                f"{sheet_name} 시트에 아직 없는 {len(missing_rows):,}행을 "
                "현재 매장 업로드로 다시 전송 중입니다..."
            )
            QApplication.processEvents()

        return self._upload_closing_rows_in_chunks(
            columns,
            missing_rows,
            sheet_name=sheet_name,
            web_app_url=primary_url,
            spreadsheet_id=self._closing_spreadsheet_id(),
            progress=progress,
        )

    def _closing_rows_missing_from_target(
        self,
        sheet_name: str,
        close_date: str,
        rows: list[list],
    ) -> tuple[list[list], int]:
        existing_rows = normalize_uploaded_rows(
            fetch_sheet_values(self._closing_spreadsheet_id(), sheet_name)
        )
        existing_today = Counter(
            self._closing_row_key(row)
            for row in existing_rows
            if len(row) > 1 and str(row[1]).strip() == close_date
        )
        missing_rows = []
        skipped_existing = 0
        for row in rows:
            key = self._closing_row_key(row)
            if existing_today.get(key, 0) > 0:
                existing_today[key] -= 1
                skipped_existing += 1
                continue
            missing_rows.append(row)
        return missing_rows, skipped_existing

    def _closing_row_key(self, row: list) -> tuple[str, ...]:
        return tuple(str(cell).strip() for cell in row[: len(PAYMENT_COLUMNS)])

    def _verify_closing_upload(
        self,
        sheet_name: str,
        close_date: str,
        expected_rows: int,
        expected_register_counts: Counter | None = None,
    ) -> None:
        matched_count = 0
        uploaded_register_counts = Counter()
        missing_registers = []
        for attempt in range(10):
            uploaded_rows = normalize_uploaded_rows(
                fetch_sheet_values(self._closing_spreadsheet_id(), sheet_name)
            )
            matched_count = sum(
                1
                for row in uploaded_rows
                if len(row) > 1 and str(row[1]).strip() == close_date
            )
            uploaded_register_counts = Counter(
                str(row[4]).strip()
                for row in uploaded_rows
                if len(row) > 4 and len(row) > 1 and str(row[1]).strip() == close_date
            )
            missing_registers = [
                f"{register_name}: 예상 {expected_count:,}행 / 확인 "
                f"{uploaded_register_counts.get(register_name, 0):,}행"
                for register_name, expected_count in (expected_register_counts or {}).items()
                if uploaded_register_counts.get(register_name, 0) < expected_count
            ]
            if matched_count >= expected_rows and not missing_registers:
                return
            if attempt < 9:
                QApplication.processEvents()
                time.sleep(1.5)

        if matched_count <= 0:
            raise RuntimeError(
                f"{sheet_name} 시트에 {close_date} 마감 행이 확인되지 않습니다. "
                "웹앱 업로드 대상, 시트명, 공유/CSV 읽기 권한을 확인해 주세요."
            )
        if missing_registers:
            raise RuntimeError(
                f"{sheet_name} 시트에 일부 POS/SCAN 마감 행이 부족합니다.\n"
                + "\n".join(missing_registers)
            )
        if expected_rows and matched_count < expected_rows:
            raise RuntimeError(
                f"{sheet_name} 시트에서 {close_date} 마감 행이 {matched_count:,}행만 확인됩니다. "
                f"업로드 예정 {expected_rows:,}행보다 적습니다."
            )

    def _closing_spreadsheet_id(self) -> str:
        return self.session.upload_spreadsheet_id or CLOSING_SPREADSHEET_ID

    def _payment_history_rows(self, sale_id: int | None = None) -> tuple[list[str], list[list]]:
        return payment_history_rows(sale_id)

    def _upload_payment_history_sale(self, sale_id: int) -> str:
        columns, rows = self._payment_history_rows(sale_id)
        if not rows:
            raise ValueError("전송할 결제 상세 내역이 없습니다.")
        return self._upload_payment_history_rows(columns, rows)

    def _upload_all_payment_history(self):
        columns, rows = self._payment_history_rows()
        if not rows:
            QMessageBox.information(self, "결제 내역 전송", "전송할 결제 내역이 없습니다.")
            return

        answer = QMessageBox.question(
            self,
            "결제 내역 전송",
            f"전체 결제 상세 내역 {len(rows):,}행을 '{self._payment_history_sheet_name()}' 시트에 전송할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        progress = QProgressDialog("전체 결제 내역을 전송 중입니다...", None, 0, 0, self)
        progress.setWindowTitle("전송 중")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.show()
        QApplication.processEvents()

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            response_text = self._upload_payment_history_rows(columns, rows)
        except Exception as exc:
            progress.close()
            QMessageBox.warning(self, "전송 실패", f"전체 결제 내역 전송에 실패했습니다.\n\n{exc}")
            self.product_status_label.setText(f"전체 결제 내역 전송 실패: {exc}")
        else:
            progress.close()
            QMessageBox.information(self, "전송 완료", f"전체 결제 내역 {len(rows):,}행을 전송했습니다.")
            status = f"전체 결제 내역 {len(rows):,}행 전송 완료"
            if response_text:
                status += f" / 응답: {response_text[:80]}"
            self.product_status_label.setText(status)
        finally:
            QApplication.restoreOverrideCursor()

    def _upload_payment_history_rows(self, columns: list[str], rows: list[list]) -> str:
        return upload_payment_history_rows(
            columns,
            rows,
            web_app_url=self.session.upload_web_app_url,
            spreadsheet_id=self.session.upload_spreadsheet_id,
            sheet_name=self._payment_history_sheet_name(),
        )

    def _fetch_sheet_rows_with_retry(
        self,
        spreadsheet_id: str,
        sheet_name: str,
        *,
        attempts: int = 3,
        delay_seconds: float = 0.8,
    ) -> list[list[str]]:
        last_rows: list[list[str]] = []
        for attempt in range(max(attempts, 1)):
            last_rows = normalize_uploaded_rows(fetch_sheet_values(spreadsheet_id, sheet_name))
            if last_rows or attempt == attempts - 1:
                return last_rows
            QApplication.processEvents()
            time.sleep(delay_seconds)
        return last_rows

    def _upload_unpunched_rows(
        self,
        columns: list[str],
        rows: list[list],
        *,
        append: bool,
        clear: bool,
    ) -> str:
        return upload_unpunched_rows(
            columns,
            rows,
            web_app_url=self.session.upload_web_app_url,
            spreadsheet_id=self.session.upload_spreadsheet_id,
            append=append,
            clear=clear,
        )

    def _prepunched_rows_from_closing_rows(
        self,
        columns: list[str],
        rows: list[list],
    ) -> list[list]:
        try:
            prepunched_index = columns.index("선펀칭")
        except ValueError:
            return []
        return [
            row
            for row in rows
            if len(row) > prepunched_index
            and self._parse_int_input(str(row[prepunched_index])) != 0
        ]

    def _upload_prepunched_rows(self, columns: list[str], rows: list[list]) -> str:
        return upload_prepunched_rows(
            columns,
            rows,
            web_app_url=self.session.upload_web_app_url,
            spreadsheet_id=PREPUNCH_SPREADSHEET_ID,
            append=True,
            clear=False,
        )

    def _closing_sheet_name(self) -> str:
        return self.session.closing_sheet_name or CLOSING_SHEET_NAME

    def _final_closing_sheet_name(self) -> str:
        return CLOSING_SHEET_NAME

    def _payment_history_sheet_name(self) -> str:
        return self.session.payment_history_sheet_name or PAYMENT_HISTORY_SHEET_NAME

    def _blank_if_zero(self, value: int):
        return blank_if_zero(value)

    def _clear_sales_for_date(self, close_date: str) -> int:
        with sqlite3.connect(SALES_DB_PATH) as conn:
            sale_ids = [
                row[0]
                for row in conn.execute(
                    "SELECT id FROM sales WHERE sold_at LIKE ?",
                    (f"{close_date}%",),
                ).fetchall()
            ]
            if not sale_ids:
                return 0

            placeholders = ",".join("?" for _ in sale_ids)
            conn.execute(f"DELETE FROM sale_payments WHERE sale_id IN ({placeholders})", sale_ids)
            conn.execute(f"DELETE FROM sale_items WHERE sale_id IN ({placeholders})", sale_ids)
            conn.execute(f"DELETE FROM sales WHERE id IN ({placeholders})", sale_ids)
            return len(sale_ids)

    def _clear_all_sales(self) -> int:
        with sqlite3.connect(SALES_DB_PATH) as conn:
            row = conn.execute("SELECT COUNT(*) FROM sales").fetchone()
            count = int(row[0]) if row else 0
            conn.execute("DELETE FROM sale_payments")
            conn.execute("DELETE FROM sale_items")
            conn.execute("DELETE FROM sales")
            return count

    def _clear_stock_adjustments(self) -> int:
        with sqlite3.connect(SALES_DB_PATH) as conn:
            row = conn.execute("SELECT COUNT(*) FROM stock_adjustments").fetchone()
            count = int(row[0]) if row else 0
            conn.execute("DELETE FROM stock_adjustments")
            return count

    def _clear_held_carts(self) -> int:
        with sqlite3.connect(SALES_DB_PATH) as conn:
            row = conn.execute("SELECT COUNT(*) FROM held_carts").fetchone()
            count = int(row[0]) if row else 0
            conn.execute("DELETE FROM held_cart_items")
            conn.execute("DELETE FROM held_carts")
            return count

    def _clear_shipping_scan_data(self) -> tuple[int, int]:
        if not SHIPPING_SCAN_DB_PATH.exists():
            return 0, 0
        with sqlite3.connect(SHIPPING_SCAN_DB_PATH) as conn:
            shipment_row = conn.execute("SELECT COUNT(*) FROM shipments").fetchone()
            product_row = conn.execute("SELECT COUNT(*) FROM shipment_products").fetchone()
            shipment_count = int(shipment_row[0]) if shipment_row else 0
            product_count = int(product_row[0]) if product_row else 0
            conn.execute("DELETE FROM shipment_products")
            conn.execute("DELETE FROM shipments")
            return shipment_count, product_count

    def _clear_runtime_cart_state(self) -> None:
        self.cart_items.clear()
        self.checked_cart_rows.clear()
        self.imported_payment_amounts = None
        self._reset_payment_inputs()
        self._refresh_cart()

    def _request_shipping_scan_close(self) -> None:
        try:
            SHIPPING_SCAN_CLOSE_FLAG.write_text(
                datetime.now().isoformat(timespec="seconds"),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _split_sold_at(self, sold_at: str) -> tuple[str, str]:
        date_text, _, time_text = sold_at.partition(" ")
        return date_text, time_text[:8] if time_text else ""

    def _format_payment_summary(self, raw_summary: str) -> str:
        if not raw_summary:
            return "-"

        parts = []
        for method, amount in self._payment_amounts_from_summary(raw_summary).items():
            if amount != 0:
                parts.append(f"{method} {money(amount)}")
        return " / ".join(parts) if parts else "-"

    def _payment_amounts_from_summary(self, raw_summary: str) -> dict[str, int]:
        return payment_amounts_from_summary(raw_summary)

    def _clear_sales_history_window(self):
        self.sales_history_window = None

    def _clear_shipment_history_window(self):
        self.shipment_history_window = None

    def _clear_held_cart_window(self):
        self.held_cart_window = None

    def _open_product_lookup_window(self):
        if self.product_lookup_window is None:
            self.product_lookup_window = ProductLookupWindow(self._lookup_stock_rows, self)
            self.product_lookup_window.finished.connect(self._clear_product_lookup_window)

        self.product_lookup_window.show()
        self.product_lookup_window.raise_()
        self.product_lookup_window.activateWindow()
        search_item = self._selected_cart_lookup_item()
        if search_item is not None:
            self.product_lookup_window.search_item_no(search_item.code)
            self.product_status_label.setText(f"{search_item.code} 현재고를 제품 조회에서 검색했습니다.")

    def _clear_product_lookup_window(self):
        self.product_lookup_window = None

    def _lookup_stock_rows(self, item_no: str) -> list[StockInfo]:
        item_no = item_no.strip()
        base_rows = self.stock_index.get(item_no, [])
        if not base_rows:
            return []

        adjustments = self._stock_adjustments_for_item(item_no)
        rows = []
        for stock in base_rows:
            sold_qty = adjustments.get((stock.color, stock.size), 0)
            rows.append(
                StockInfo(
                    item_no=stock.item_no,
                    name=stock.name,
                    color=stock.color,
                    size=stock.size,
                    stock=stock.stock - sold_qty,
                )
            )
        return rows

    def _stock_adjustments_for_item(self, item_no: str) -> dict[tuple[str, str], int]:
        with sqlite3.connect(SALES_DB_PATH) as conn:
            rows = conn.execute(
                """
                SELECT color, size, COALESCE(SUM(qty), 0)
                FROM stock_adjustments
                WHERE item_no = ?
                GROUP BY color, size
                """,
                (item_no,),
            ).fetchall()
        return {(color, size): int(qty) for color, size, qty in rows}

    def _add_history_items_to_cart(self, sale_items, sale_payments=None):
        imported_qty = 0
        self.cart_items.clear()
        self.imported_payment_amounts = self._payment_amounts_from_history(sale_payments or [])
        for sale_item in sale_items:
            if len(sale_item) >= 10:
                (
                    category,
                    name,
                    item_no,
                    color,
                    size,
                    qty,
                    normal_price,
                    saved_discount_rate,
                    price,
                    transaction_type,
                ) = sale_item[:10]
            else:
                (
                    name,
                    item_no,
                    color,
                    size,
                    qty,
                    normal_price,
                    saved_discount_rate,
                    price,
                    transaction_type,
                ) = sale_item[:9]
                category = "결제내역"
            saved_qty = int(qty)
            if saved_qty == 0:
                continue
            self.cart_items.append(
                CartItem(
                    category=str(category or "결제내역").strip() or "결제내역",
                    name=name,
                    code=item_no,
                    color=color,
                    size=size,
                    qty=saved_qty,
                    normal_price=int(normal_price),
                    price=int(price),
                    discount_rate=float(saved_discount_rate),
                    transaction_type=transaction_type or "판매",
                )
            )
            imported_qty += abs(saved_qty)

        self._set_all_cart_checked(True)
        self._reset_payment_inputs()
        self._refresh_cart(scroll_to_last=True)
        payment_summary = self._payment_summary_text(self.imported_payment_amounts)
        self.product_status_label.setText(
            f"기존 장바구니를 비우고 결제 내역 상품 {imported_qty:,}개를 그대로 가져왔습니다. 원 결제수단: {payment_summary}"
        )

    def _add_shipment_items_to_cart(self, shipment_items):
        imported_qty = 0
        unmatched_count = 0
        skipped_punched = 0
        skipped_in_cart = 0
        punched_keys = self._punched_shipment_keys()
        self.cart_items.clear()
        cart_keys: set[str] = set()
        self.imported_payment_amounts = None

        for category, tracking_number, order_number, item_no, name, color, size, qty in shipment_items:
            quantity = int(qty)
            if quantity <= 0:
                continue
            shipment_key = shipment_key_for(
                category,
                tracking_number,
                order_number,
                item_no,
                color,
                size,
            )
            if shipment_key in punched_keys:
                skipped_punched += quantity
                continue
            if shipment_key in cart_keys:
                skipped_in_cart += quantity
                continue

            product = self._find_product_for_shipment_item(
                item_no,
                color,
                size,
            )
            if product is None:
                unmatched_count += 1
                cart_item = CartItem(
                    category=category,
                    name=name or "",
                    code=item_no or "",
                    color=color or "",
                    size=size or "",
                    qty=quantity,
                    normal_price=0,
                    price=0,
                    discount_rate=0.0,
                    note=shipment_note_for(shipment_key),
                )
            else:
                cart_item = CartItem(
                    category=category,
                    name=product.name,
                    code=product.item_no,
                    color=product.color,
                    size=product.size,
                    qty=quantity,
                    normal_price=product.price,
                    price=product.sale_price,
                    discount_rate=product.discount_rate,
                    note=shipment_note_for(shipment_key),
                )

            self.cart_items.append(cart_item)
            cart_keys.add(shipment_key)
            imported_qty += quantity

        self._set_all_cart_checked(True)
        self._reset_payment_inputs()
        self._refresh_cart(scroll_to_last=True)
        if imported_qty <= 0 and (skipped_punched or skipped_in_cart):
            QMessageBox.information(
                self,
                "가져올 내역 없음",
                "가져올 수 있는 출고 내역이 없습니다.\n\n"
                f"이미 펀칭된 수량 {skipped_punched:,}개"
                + (f"\n장바구니 중복 수량 {skipped_in_cart:,}개" if skipped_in_cart else ""),
            )
        status = (
            f"기존 장바구니를 비우고 출고 상품 "
            f"{imported_qty:,}개를 POS에 반영했습니다."
        )
        if unmatched_count:
            status += f" 제품 정보 미매칭 {unmatched_count:,}건은 금액 수정 후 펀칭해 주세요."
        if skipped_punched:
            status += f" 이미 펀칭된 출고 수량 {skipped_punched:,}개 제외."
        if skipped_in_cart:
            status += f" 장바구니 중복 수량 {skipped_in_cart:,}개 제외."
        self.product_status_label.setText(status)

    def _punched_shipment_keys(self) -> set[str]:
        with sqlite3.connect(SALES_DB_PATH) as conn:
            rows = conn.execute("SELECT shipment_key FROM shipment_punch_log").fetchall()
        return {str(row[0]) for row in rows if row and row[0]}

    def _cart_shipment_keys(self) -> set[str]:
        return {
            shipment_key
            for shipment_key in (
                shipment_key_from_note(item.note)
                for item in self.cart_items
            )
            if shipment_key
        }

    def _checked_shipment_keys(self) -> set[str]:
        self._normalize_checked_cart_rows()
        keys = set()
        for row, item in enumerate(self.cart_items):
            if row not in self.checked_cart_rows:
                continue
            shipment_key = shipment_key_from_note(item.note)
            if shipment_key:
                keys.add(shipment_key)
        return keys

    def _checked_punched_shipment_keys(self) -> set[str]:
        checked_keys = self._checked_shipment_keys()
        if not checked_keys:
            return set()
        return checked_keys & self._punched_shipment_keys()

    def _find_product_for_shipment_item(self, item_no, color, size):
        item_no = str(item_no or "").strip()
        color = str(color or "").strip()
        size = str(size or "").strip()
        for product in self.product_index.values():
            if product.item_no != item_no:
                continue
            if product.size != size:
                continue
            if color and product.color != color:
                continue
            return product
        for product in self.product_index.values():
            if product.item_no == item_no and product.size == size:
                return product
        return None

    def _payment_amounts_from_history(self, sale_payments):
        amounts = {"카드": 0, "현금": 0, "미펀칭": 0, "계좌이체": 0}
        for method, amount in sale_payments:
            if method == "간편결제":
                method = "미펀칭"
            if method in amounts:
                amounts[method] += int(amount)
        return amounts

    def _empty_payment_amounts(self) -> dict[str, int]:
        return {method: 0 for method in PAYMENT_METHODS}

    def _payment_amounts_from_history(self, sale_payments):
        amounts = self._empty_payment_amounts()
        for method, amount in sale_payments:
            if method == "간편결제":
                method = "미펀칭"
            if method in amounts:
                amounts[method] += int(amount)
        return amounts

    def _payment_summary_text(self, payment_amounts: dict[str, int]) -> str:
        parts = [f"{method} {money(amount)}" for method, amount in payment_amounts.items() if amount != 0]
        return " / ".join(parts) if parts else "없음"

    def _settled_unpunched_keys(self) -> set[str]:
        return settled_unpunched_keys(SALES_DB_PATH)

    def _current_unpunched_sheet_rows(self) -> list[list[str]]:
        rows = fetch_sheet_values(self.session.upload_spreadsheet_id, "미펀칭")
        return normalize_uploaded_rows(rows)

    def _refresh_unpunched_sheet_for_close(
        self,
        close_date: str,
        *,
        closing_rows: list[list] | None = None,
    ) -> tuple[int, str]:
        existing_rows = self._current_unpunched_sheet_rows()
        columns = PAYMENT_COLUMNS
        local_rows = []
        closing_rows = closing_rows or []
        settled_keys_value = self._settled_unpunched_keys() | settled_unpunched_keys_from_closing_rows(
            closing_rows,
            self._parse_int_input,
        )
        combined_rows = combine_unpunched_rows(
            existing_rows,
            closing_rows,
            local_rows,
            settled_keys_value,
            self._parse_int_input,
        )

        response_text = self._upload_unpunched_rows(
            columns,
            combined_rows,
            append=False,
            clear=True,
        )
        return len(combined_rows), response_text

    def _import_unpunched_rows_to_cart(self):
        if self.cart_items:
            QMessageBox.warning(
                self,
                "미펀칭 반영 불가",
                "장바구니에 내역이 남아 있습니다.\n"
                "결제, 취소 또는 보관 후 미펀칭 내역을 가져와 주세요.",
            )
            return

        progress = QProgressDialog("미펀칭 시트에서 내역을 가져오는 중입니다...", None, 0, 0, self)
        progress.setWindowTitle("미펀칭 가져오기")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.show()
        QApplication.processEvents()

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            sheet_rows = self._current_unpunched_sheet_rows()
        except Exception as exc:
            progress.close()
            QMessageBox.warning(self, "미펀칭 가져오기 실패", f"미펀칭 시트를 가져오지 못했습니다.\n\n{exc}")
            self.product_status_label.setText(f"미펀칭 가져오기 실패: {exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        progress.close()

        settled_keys = self._settled_unpunched_keys()
        imported_count = 0
        skipped_count = 0
        self.cart_items.clear()
        for row in sheet_rows:
            padded = list(row) + [""] * 23
            if str(padded[0]).strip() != self.session.store_name:
                continue
            row_key = unpunched_row_key(padded)
            if row_key in settled_keys:
                skipped_count += 1
                continue
            qty = self._parse_int_input(str(padded[11]))
            normal_price = self._parse_int_input(str(padded[12]))
            price = self._parse_int_input(str(padded[14]))
            discount_rate = self._parse_discount_rate_input(str(padded[13])) or 0.0
            if qty == 0:
                skipped_count += 1
                continue
            self.cart_items.append(
                CartItem(
                    category=str(padded[2]).strip() or "미펀칭",
                    name=str(padded[8]).strip(),
                    code=str(padded[7]).strip(),
                    color=str(padded[9]).strip(),
                    size=str(padded[10]).strip(),
                    qty=qty,
                    normal_price=normal_price,
                    price=price,
                    discount_rate=discount_rate,
                    note=merge_visible_note(
                        unpunched_note_for(row_key),
                        unpunched_display_note(padded),
                    ),
                    transaction_type=str(padded[3]).strip() or "판매",
                )
            )
            imported_count += abs(qty)

        if not self.cart_items:
            QMessageBox.information(
                self,
                "미펀칭 내역 없음",
                "장바구니로 반영할 미펀칭 내역이 없습니다.",
            )
            self.product_status_label.setText("미펀칭 반영 내역 없음")
            return

        self._set_all_cart_checked(True)
        self._reset_payment_inputs()
        self.imported_payment_amounts = None
        self._refresh_cart(scroll_to_last=True)
        status = f"{self.session.store_name} 미펀칭 내역 {imported_count:,}개를 장바구니에 반영했습니다."
        if skipped_count:
            status += f" 처리 완료 또는 제외 {skipped_count:,}건."
        self.product_status_label.setText(status)

    def _hold_current_cart(self):
        if not self.cart_items:
            self.product_status_label.setText("보관할 장바구니 내역이 없습니다.")
            return
        held_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        item_count = len(self.cart_items)
        total_qty = sum(item.qty for item in self.cart_items)
        total_amount = sum(item.total for item in self.cart_items)
        with sqlite3.connect(SALES_DB_PATH) as conn:
            cursor = conn.execute(
                """
                INSERT INTO held_carts (held_at, item_count, total_qty, total_amount)
                VALUES (?, ?, ?, ?)
                """,
                (held_at, item_count, total_qty, total_amount),
            )
            hold_id = int(cursor.lastrowid)
            conn.executemany(
                """
                INSERT INTO held_cart_items (
                    hold_id, category, transaction_type, item_no, name, color, size, qty,
                    normal_price, price, discount_rate, note, checked
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        hold_id,
                        item.category,
                        item.transaction_type,
                        item.code,
                        item.name,
                        item.color,
                        item.size,
                        item.qty,
                        item.normal_price,
                        item.price,
                        item.discount_rate,
                        item.note,
                        1 if row in self.checked_cart_rows else 0,
                    )
                    for row, item in enumerate(self.cart_items)
                ],
            )
        self.cart_items.clear()
        self.checked_cart_rows.clear()
        self._reset_payment_inputs()
        self.imported_payment_amounts = None
        self._refresh_cart()
        if self.held_cart_window is not None:
            self.held_cart_window.refresh()
        self.product_status_label.setText(
            f"장바구니 {item_count:,}행을 보관했습니다."
        )

    def _restore_held_cart_items(self, held_items):
        self.cart_items.clear()
        self.checked_cart_rows.clear()
        for row_idx, row in enumerate(held_items):
            category, transaction_type, item_no, name, color, size, qty, normal_price, price, discount_rate, note, checked = row
            self.cart_items.append(
                CartItem(
                    category=category,
                    name=name,
                    code=item_no,
                    color=color,
                    size=size,
                    qty=int(qty),
                    normal_price=int(normal_price),
                    price=int(price),
                    discount_rate=float(discount_rate),
                    note=note,
                    transaction_type=transaction_type or "판매",
                )
            )
            if int(checked):
                self.checked_cart_rows.add(row_idx)
        self.imported_payment_amounts = None
        self._reset_payment_inputs()
        self._refresh_cart()
        self.product_status_label.setText(
            f"보관 내역 {len(self.cart_items):,}행을 장바구니에 반영했습니다."
        )

    def _held_cart_count(self) -> int:
        with sqlite3.connect(SALES_DB_PATH) as conn:
            row = conn.execute("SELECT COUNT(*) FROM held_carts").fetchone()
        return int(row[0] or 0)

    def _mark_all_cart_items_as_return(self):
        selected_rows = sorted(
            {index.row() for index in self.cart_table.selectionModel().selectedRows()},
        )
        if not selected_rows:
            self.product_status_label.setText("반품 처리할 상품을 장바구니에서 선택해주세요.")
            return

        cancel_return = all(
            0 <= row < len(self.cart_items) and self.cart_items[row].qty < 0
            for row in selected_rows
        )
        for row in selected_rows:
            if 0 <= row < len(self.cart_items):
                item = self.cart_items[row]
                self.cart_items[row] = CartItem(
                    category=item.category,
                    name=item.name,
                    code=item.code,
                    color=item.color,
                    size=item.size,
                    qty=abs(item.qty) if cancel_return else -abs(item.qty),
                    normal_price=item.normal_price,
                    price=item.price,
                    discount_rate=item.discount_rate,
                    note=item.note,
                    transaction_type="판매" if cancel_return else "반품",
                )

        self._reset_payment_inputs()
        self._refresh_cart()
        if cancel_return:
            self.product_status_label.setText(f"선택 상품 {len(selected_rows)}건의 반품 처리를 취소했습니다.")
            return
        refund_amounts = self._refund_payment_amounts(abs(self._cart_total()), self.payment_method)
        self.product_status_label.setText(
            f"선택 상품 {len(selected_rows)}건을 반품(-) 처리했습니다. 원 결제 환불 예정: {self._payment_summary_text(refund_amounts)}"
        )

    def _mark_selected_cart_items_as_exchange(self):
        selected_rows = sorted(
            {index.row() for index in self.cart_table.selectionModel().selectedRows()},
        )
        if not selected_rows:
            self.product_status_label.setText("교환 처리할 상품을 장바구니에서 선택해주세요.")
            return

        cancel_exchange = all(
            0 <= row < len(self.cart_items) and self.cart_items[row].qty < 0
            for row in selected_rows
        )
        for row in selected_rows:
            if 0 <= row < len(self.cart_items):
                item = self.cart_items[row]
                self.cart_items[row] = CartItem(
                    category=item.category,
                    name=item.name,
                    code=item.code,
                    color=item.color,
                    size=item.size,
                    qty=abs(item.qty) if cancel_exchange else -abs(item.qty),
                    normal_price=item.normal_price,
                    price=item.price,
                    discount_rate=item.discount_rate,
                    note=item.note,
                    transaction_type="판매" if cancel_exchange else "교환",
                )

        self._reset_payment_inputs()
        self._refresh_cart()
        if cancel_exchange:
            self.product_status_label.setText(f"선택 상품 {len(selected_rows)}건의 교환 처리를 취소했습니다.")
            return
        if self._cart_total() < 0:
            refund_amounts = self._refund_payment_amounts(abs(self._cart_total()), self.payment_method)
            self.product_status_label.setText(
                f"선택 상품 {len(selected_rows)}건을 교환(-) 처리했습니다. 환불 예정: {self._payment_summary_text(refund_amounts)}"
            )
        else:
            self.product_status_label.setText(f"선택 상품 {len(selected_rows)}건을 교환(-) 처리했습니다.")

    def _refresh_cart(self, scroll_to_last: bool = False):
        self._normalize_checked_cart_rows()
        self._updating_cart_table = True
        self.cart_table.setRowCount(len(self.cart_items))
        self._refresh_cart_header_checkbox()
        for row, item in enumerate(self.cart_items):
            check_item = QTableWidgetItem(
                "☑" if row in self.checked_cart_rows else "☐"
            )
            check_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            check_item.setToolTip("클릭해서 결제 대상 선택/해제")
            check_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.cart_table.setItem(row, 0, check_item)

            barcode = self._barcode_for_cart_item(item)
            display_name = (
                barcode
                if self.cart_barcode_display and barcode
                else self._cart_product_display_text(item)
            )
            values = [
                item.category,
                item.code,
                display_name,
                item.size,
                str(item.qty),
                number(item.normal_price),
                discount_rate_text(item.discount_rate),
                number(item.discount_amount) if item.discount_amount else "",
                number(item.total),
                visible_note(item.note),
            ]
            for col, value in enumerate(values):
                table_item = QTableWidgetItem(value)
                if col in {2, 9}:
                    table_item.setTextAlignment(
                        Qt.AlignmentFlag.AlignVCenter
                        | Qt.AlignmentFlag.AlignLeft
                    )
                else:
                    table_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                table_item.setFlags(table_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                tooltip_values = [
                    item.category,
                    item.code,
                    (
                        f"바코드: {barcode}\n상품명: {item.name}\n컬러: {item.color}"
                        if barcode
                        else f"상품명: {item.name}\n컬러: {item.color}"
                    ),
                    f"사이즈: {item.size}",
                    f"수량: {item.qty}",
                    f"정상가: {number(item.normal_price)}",
                    f"할인율: {discount_rate_text(item.discount_rate)}",
                    f"할인금액: {number(item.discount_amount) if item.discount_amount else ''}",
                    f"판매가: {number(item.total)}",
                    visible_note(item.note),
                ]
                table_item.setToolTip(str(tooltip_values[col] or ""))
                self.cart_table.setItem(row, col + 1, table_item)
        self._updating_cart_table = False
        if scroll_to_last and self.cart_items:
            last_row = len(self.cart_items) - 1
            self.cart_table.scrollToBottom()
            self.cart_table.scrollToItem(
                self.cart_table.item(last_row, 0),
                QTableWidget.ScrollHint.PositionAtBottom,
            )
        self._refresh_totals()
        self._update_cart_action_buttons()
        self._sync_payment_method_buttons(self.payment_method)

    def _barcode_for_cart_item(self, item: CartItem) -> str:
        for barcode, product in self.product_index.items():
            if product.item_no != item.code:
                continue
            if product.size != item.size:
                continue
            if item.color and product.color != item.color:
                continue
            return barcode
        for barcode, product in self.product_index.items():
            if product.item_no == item.code and product.size == item.size:
                return barcode
        return ""

    def _cart_product_display_text(self, item: CartItem) -> str:
        if item.name and item.color:
            return f"{item.name} / {item.color}"
        return item.name or item.color

    def _toggle_cart_barcode_display(self):
        self.cart_barcode_display = self.barcode_toggle_button.isChecked()
        self._refresh_cart()
        self.product_status_label.setText(
            "장바구니 상품명/컬러 칸을 바코드로 표시합니다."
            if self.cart_barcode_display
            else "장바구니 상품명/컬러 표시를 원래대로 되돌렸습니다."
        )

    def _copy_cart_selection(self):
        selected_rows = sorted(
            {index.row() for index in self.cart_table.selectionModel().selectedRows()}
        )
        if self.cart_barcode_display and selected_rows:
            barcodes = [
                self._barcode_for_cart_item(self.cart_items[row])
                for row in selected_rows
                if 0 <= row < len(self.cart_items)
            ]
            text = "\n".join(barcode for barcode in barcodes if barcode)
        else:
            selected_indexes = sorted(
                self.cart_table.selectedIndexes(),
                key=lambda index: (index.row(), index.column()),
            )
            rows: dict[int, list[str]] = {}
            for index in selected_indexes:
                item = self.cart_table.item(index.row(), index.column())
                rows.setdefault(index.row(), []).append(item.text() if item else "")
            text = "\n".join("\t".join(values) for values in rows.values())

        if not text:
            self.product_status_label.setText("복사할 장바구니 정보를 선택해 주세요.")
            return
        QApplication.clipboard().setText(text)
        self.product_status_label.setText("선택한 장바구니 정보를 복사했습니다.")

    def _refresh_totals(self):
        checked_items = self._checked_cart_items()
        total_qty = sum(item.qty for item in checked_items)
        total_cart_qty = sum(item.qty for item in self.cart_items)
        self.cart_count_label.setText(
            f"결제 {total_qty:,}개 / 전체 {total_cart_qty:,}개"
        )
        subtotal = self._cart_subtotal()
        discount_total = sum(item.discount_total for item in checked_items)
        total = self._cart_total()
        received_amount = self._received_amount()
        paid_amount = self._paid_amount()
        effective_received_amount = paid_amount + received_amount
        if total < 0:
            refund_amounts = self.payment_amounts
            if not any(amount != 0 for amount in refund_amounts.values()):
                refund_amounts = self._refund_payment_amounts(abs(total), self.payment_method)
            card_refund_amount, cash_refund_amount = self._refund_summary_amounts(refund_amounts)
            effective_received_amount = card_refund_amount
            remaining_amount = max(abs(total) - card_refund_amount - cash_refund_amount, 0)
            change_amount = cash_refund_amount
        else:
            remaining_amount = max(total - effective_received_amount, 0)
            change_amount = max(effective_received_amount - total, 0)
        self.total_qty_card.findChild(QLabel, "statValue").setText(f"{total_qty:,}개")
        self.total_sales_card.findChild(QLabel, "statValue").setText(money(subtotal))
        self.discount_card.findChild(QLabel, "statValue").setText(f"-{money(discount_total)}")
        self.amount_due_card.findChild(QLabel, "statValue").setText(money(remaining_amount))
        self.received_amount_card.findChild(QLabel, "statValue").setText(money(effective_received_amount))
        self.change_amount_card.findChild(QLabel, "statValue").setText(money(change_amount))

    def _confirm_payment_method(self, method: str):
        previous_method = self.payment_method
        received_amount = self._received_amount()
        total = self._cart_total()
        remaining_amount = self._remaining_amount()
        if not self.cart_items:
            self.product_status_label.setText("결제할 상품이 없습니다.")
            self._sync_payment_method_buttons(previous_method)
            return
        checked_items = self._checked_cart_items()
        if not checked_items:
            self.product_status_label.setText("결제할 상품을 체크해 주세요.")
            self._sync_payment_method_buttons(previous_method)
            return
        if (
            any(self._is_shipment_cart_item(item) for item in checked_items)
            and method not in SHIPMENT_PAYMENT_METHODS
        ):
            allowed = ", ".join(sorted(SHIPMENT_PAYMENT_METHODS))
            QMessageBox.warning(
                self,
                "출고 내역 결제 제한",
                f"출고 내역에서 가져온 상품은 {allowed} 결제만 가능합니다.",
            )
            self.product_status_label.setText(
                f"출고 내역 상품은 {allowed} 결제만 가능합니다."
            )
            self._sync_payment_method_buttons(previous_method)
            return

        if total < 0:
            refund_amounts = self._refund_payment_amounts(abs(total), method)
            return_note = self._return_confirm_dialog(
                refund_amounts,
                total,
                checked_items,
            )
            if return_note is None:
                self._sync_payment_method_buttons(previous_method)
                return
            self._apply_return_reason_to_checked_items(return_note)
            self._set_payment_amounts(refund_amounts, method)
            return
        elif total == 0:
            payment_amount = 0
            message = "차액 0원 교환 내역으로 저장하시겠습니까?"
        elif remaining_amount <= 0:
            self.product_status_label.setText("이미 결제가 완료되었습니다.")
            self.received_input.clear()
            self._sync_payment_method_buttons(previous_method)
            return
        else:
            payment_amount = received_amount if received_amount > 0 else remaining_amount
            next_remaining_amount = max(remaining_amount - payment_amount, 0)
            change_amount = max(payment_amount - remaining_amount, 0)
            if received_amount > 0:
                message = (
                    f"{method} 결제로 {money(payment_amount)}을(를) 등록하시겠습니까?\n\n"
                    f"현재 남은 금액: {money(remaining_amount)}\n"
                    f"결제 후 남은 금액: {money(next_remaining_amount)}"
                )
                if change_amount > 0:
                    message += f"\n거스름돈: {money(change_amount)}"
            else:
                message = (
                    f"입력한 받은 금액이 없어 남은 금액 전체를 결제합니다.\n\n"
                    f"{method} 결제 금액: {money(payment_amount)}"
                )

        answer = QMessageBox.question(
            self,
            "결제 수단 확인",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self._sync_payment_method_buttons(previous_method)
            return

        self._set_payment_method(method, payment_amount)

    def _return_confirm_dialog(
        self,
        refund_amounts: dict[str, int],
        total: int,
        checked_items: list[CartItem],
    ) -> str | None:
        dialog = QDialog(self)
        dialog.setWindowTitle("반품 환불 확인")
        dialog.setModal(True)
        dialog.resize(520, 430)
        dialog.setMinimumSize(500, 400)
        dialog.setStyleSheet(
            """
            QDialog {
                background: #FFFFFF;
            }
            QLabel#returnTitle {
                color: #101828;
                font-size: 18px;
                font-weight: 900;
            }
            QLabel#returnMeta {
                color: #344054;
                font-size: 13px;
                font-weight: 750;
            }
            QLabel#returnError {
                color: #B42318;
                font-size: 12px;
                font-weight: 800;
            }
            QPushButton#reasonButton {
                background: #FFFFFF;
                color: #344054;
                border: 1px solid #D0D5DD;
                border-radius: 10px;
                min-height: 42px;
                padding: 8px 12px;
                font-weight: 850;
            }
            QPushButton#reasonButton:checked {
                background: #2563EB;
                color: #FFFFFF;
                border-color: #2563EB;
            }
            QTextEdit#reasonInput {
                background: #FFFFFF;
                border: 1px solid #D0D5DD;
                border-radius: 10px;
                padding: 9px 10px;
                color: #101828;
                font-size: 13px;
                font-weight: 700;
            }
            QTextEdit#reasonInput:disabled {
                background: #F9FAFB;
                color: #98A2B3;
            }
            QPushButton#dialogPrimary {
                background: #2563EB;
                color: #FFFFFF;
                border: 1px solid #2563EB;
                border-radius: 10px;
                min-width: 82px;
                min-height: 40px;
                font-weight: 850;
            }
            QPushButton#dialogSecondary {
                background: #FFFFFF;
                color: #344054;
                border: 1px solid #D0D5DD;
                border-radius: 10px;
                min-width: 82px;
                min-height: 40px;
                font-weight: 800;
            }
            """
        )

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)

        title_label = QLabel("반품 환불을 저장할까요?")
        title_label.setObjectName("returnTitle")
        layout.addWidget(title_label)

        product_codes = []
        for item in checked_items:
            code = str(item.code or "").strip()
            if code and code not in product_codes:
                product_codes.append(code)
        product_text = ", ".join(product_codes[:6])
        if len(product_codes) > 6:
            product_text += f" 외 {len(product_codes) - 6:,}건"
        meta_label = QLabel(
            f"선택 품번: {product_text or '-'}\n"
            f"환불 수단: {self._payment_summary_text(refund_amounts)}\n"
            f"반품/교환 차액: {money(total)}"
        )
        meta_label.setObjectName("returnMeta")
        meta_label.setWordWrap(True)
        layout.addWidget(meta_label)

        reason_group = QButtonGroup(dialog)
        reason_group.setExclusive(True)
        selected_reason = {"value": ""}
        reason_row = QHBoxLayout()
        reason_row.setSpacing(8)
        note_input = QTextEdit()
        note_input.setObjectName("reasonInput")
        note_input.setPlaceholderText("기타 선택 시 반품 사유를 직접 입력하세요.")
        note_input.setFixedHeight(76)
        note_input.setEnabled(False)

        def select_reason(reason: str) -> None:
            selected_reason["value"] = reason
            error_label.setText("")
            if reason == "기타":
                note_input.setEnabled(True)
                note_input.clear()
                note_input.setFocus()
            else:
                note_input.setEnabled(False)
                note_input.clear()

        for reason in ["단순 변심", "제품 불량", "기타"]:
            button = QPushButton(reason)
            button.setObjectName("reasonButton")
            button.setCheckable(True)
            button.clicked.connect(
                lambda _checked=False, value=reason: select_reason(value)
            )
            reason_group.addButton(button)
            reason_row.addWidget(button)
        layout.addLayout(reason_row)

        note_input.textChanged.connect(lambda: error_label.setText(""))
        layout.addWidget(note_input)

        error_label = QLabel("")
        error_label.setObjectName("returnError")
        error_label.setFixedHeight(18)
        layout.addWidget(error_label)

        action_row = QHBoxLayout()
        action_row.addStretch(1)
        cancel_button = QPushButton("취소")
        cancel_button.setObjectName("dialogSecondary")
        save_button = QPushButton("환불 저장")
        save_button.setObjectName("dialogPrimary")
        cancel_button.clicked.connect(dialog.reject)

        def accept_if_valid() -> None:
            reason = selected_reason["value"]
            if not reason:
                error_label.setText("반품 사유를 선택해 주세요.")
                return
            if reason == "기타" and not note_input.toPlainText().strip():
                error_label.setText("기타 사유를 직접 입력해 주세요.")
                note_input.setFocus()
                return
            dialog.accept()

        save_button.clicked.connect(accept_if_valid)
        action_row.addWidget(cancel_button)
        action_row.addWidget(save_button)
        layout.addLayout(action_row)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        if selected_reason["value"] == "기타":
            return note_input.toPlainText().strip()
        return selected_reason["value"]

    def _apply_return_reason_to_checked_items(self, reason: str) -> None:
        note = f"반품 사유: {reason}"
        for row in self._checked_cart_row_indexes():
            item = self.cart_items[row]
            if item.qty >= 0 and item.transaction_type != "반품":
                continue
            self.cart_items[row] = CartItem(
                category=item.category,
                name=item.name,
                code=item.code,
                color=item.color,
                size=item.size,
                qty=item.qty,
                normal_price=item.normal_price,
                price=item.price,
                discount_rate=item.discount_rate,
                note=merge_visible_note(item.note, note),
                transaction_type=item.transaction_type,
                quick_discount_original_price=item.quick_discount_original_price,
                quick_discount_original_rate=item.quick_discount_original_rate,
            )

    def _set_payment_method(self, method: str, payment_amount: int):
        self._set_payment_amounts({method: payment_amount}, method)

    def _set_payment_amounts(self, payment_amounts: dict[str, int], selected_method: str):
        previous_payment_amounts = dict(self.payment_amounts)
        previous_method = self.payment_method
        self.payment_method = selected_method
        for method, amount in payment_amounts.items():
            if method in self.payment_amounts and amount != 0:
                self.payment_amounts[method] += amount
        if any(amount != 0 for amount in payment_amounts.values()):
            self.received_input.clear()
        self._sync_payment_method_buttons(selected_method)
        self._refresh_totals()
        remaining_amount = self._remaining_amount()
        if remaining_amount > 0:
            self.product_status_label.setText(
                f"{self._payment_summary_text(payment_amounts)} 처리 완료. 남은 금액: {money(remaining_amount)}"
            )
        else:
            change_amount = max(self._paid_amount() - self._cart_total(), 0)
            duplicate_keys = self._checked_punched_shipment_keys()
            if duplicate_keys:
                self.payment_amounts = previous_payment_amounts
                self.payment_method = previous_method
                self._sync_payment_method_buttons(previous_method)
                self._refresh_totals()
                QMessageBox.warning(
                    self,
                    "중복 펀칭 방지",
                    "이미 펀칭된 출고 내역이 포함되어 결제를 저장할 수 없습니다.\n\n"
                    f"중복 {len(duplicate_keys):,}건을 확인해 주세요.",
                )
                self.product_status_label.setText(
                    f"중복 펀칭 방지: 이미 처리된 출고 내역 {len(duplicate_keys):,}건 포함"
                )
                return
            sale_id = self._save_completed_sale()
            unpunched_upload_status = (
                " 미펀칭 내역은 Main 마감 때 시트에 반영됩니다."
                if payment_amounts.get("미펀칭", 0) != 0
                else ""
            )
            self.last_saved_sale_id = sale_id
            display_no = self._display_sale_no(sale_id)
            if self._cart_total() < 0:
                status = f"영수증 #{display_no} 저장 완료. {self._payment_summary_text(payment_amounts)} 환불 처리가 완료되었습니다."
            elif self._cart_total() == 0:
                status = f"영수증 #{display_no} 저장 완료. 차액 없는 교환 처리가 완료되었습니다."
            else:
                status = f"영수증 #{display_no} 저장 완료. {self._payment_summary_text(payment_amounts)} 결제로 전체 결제가 완료되었습니다."
            status += unpunched_upload_status
            if change_amount > 0:
                status += f" 거스름돈: {money(change_amount)}"
            self.product_status_label.setText(status)
            self.cart_items = [
                item
                for row, item in enumerate(self.cart_items)
                if row not in self.checked_cart_rows
            ]
            self.checked_cart_rows.clear()
            self._reset_payment_inputs()
            self.imported_payment_amounts = None
            self._refresh_cart()
            if self.sales_history_window is not None:
                self.sales_history_window.refresh()
            self._focus_scan_input()

    def _refund_payment_amounts(self, refund_total: int, fallback_method: str) -> dict[str, int]:
        refund_amounts = self._empty_payment_amounts()
        remaining = refund_total
        source_amounts = self.imported_payment_amounts or {}

        for method in refund_amounts:
            source_amount = abs(source_amounts.get(method, 0))
            if source_amount <= 0 or remaining <= 0:
                continue
            amount = min(source_amount, remaining)
            refund_amounts[method] = -amount
            remaining -= amount

        if remaining > 0 and fallback_method in refund_amounts:
            refund_amounts[fallback_method] -= remaining

        return refund_amounts

    def _refund_summary_amounts(self, refund_amounts: dict[str, int]) -> tuple[int, int]:
        cash_refund_amount = abs(refund_amounts.get("현금", 0))
        card_refund_amount = sum(
            abs(amount)
            for method, amount in refund_amounts.items()
            if method != "현금" and amount < 0
        )
        return card_refund_amount, cash_refund_amount

    def _checked_has_shipment_items(self) -> bool:
        return any(
            self._is_shipment_cart_item(item)
            for item in self._checked_cart_items()
        )

    def _sync_payment_method_buttons(self, method: str):
        if not hasattr(self, "method_buttons"):
            return
        shipment_payment_only = self._checked_has_shipment_items()
        if shipment_payment_only and method not in SHIPMENT_PAYMENT_METHODS:
            method = "GROW"
        for value, button in self.method_buttons.items():
            button.setEnabled(
                not shipment_payment_only or value in SHIPMENT_PAYMENT_METHODS
            )
            button.setChecked(value == method)

    def _focus_scan_input(self):
        self.scan_input.clear()
        self.scan_input.setFocus()

    def _cart_subtotal(self) -> int:
        return sum(item.total for item in self._checked_cart_items())

    def _cart_total(self) -> int:
        return self._cart_subtotal() - self.discount

    def _checked_cart_items(self) -> list[CartItem]:
        self._normalize_checked_cart_rows()
        return [
            item
            for row, item in enumerate(self.cart_items)
            if row in self.checked_cart_rows
        ]

    def _normalize_checked_cart_rows(self) -> None:
        self.checked_cart_rows = {
            row
            for row in self.checked_cart_rows
            if 0 <= row < len(self.cart_items)
        }

    def _set_all_cart_checked(self, checked: bool) -> None:
        self.checked_cart_rows = (
            set(range(len(self.cart_items)))
            if checked
            else set()
        )

    def _on_cart_header_clicked(self, section: int) -> None:
        if section != 0 or not self.cart_items:
            return
        should_check_all = len(self.checked_cart_rows) != len(self.cart_items)
        self._set_all_cart_checked(should_check_all)
        self._reset_payment_inputs()
        self._refresh_cart()

    def _on_cart_header_double_clicked(self, section: int) -> None:
        if section == 0 or not self.cart_items:
            return

        if self.cart_sort_section == section:
            self.cart_sort_order = (
                Qt.SortOrder.DescendingOrder
                if self.cart_sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self.cart_sort_section = section
            self.cart_sort_order = Qt.SortOrder.AscendingOrder

        checked_items = {
            row
            for row in self.checked_cart_rows
            if 0 <= row < len(self.cart_items)
        }
        rows = [
            (row, item, row in checked_items)
            for row, item in enumerate(self.cart_items)
        ]
        rows.sort(
            key=lambda row_state: self._cart_sort_key(row_state[1], section),
            reverse=self.cart_sort_order == Qt.SortOrder.DescendingOrder,
        )
        self.cart_items = [item for _row, item, _checked in rows]
        self.checked_cart_rows = {
            row
            for row, (_old_row, _item, checked) in enumerate(rows)
            if checked
        }
        self.cart_table.horizontalHeader().setSortIndicatorShown(True)
        self.cart_table.horizontalHeader().setSortIndicator(section, self.cart_sort_order)
        self._reset_payment_inputs()
        self._refresh_cart()

    def _cart_sort_key(self, item: CartItem, section: int):
        text_key = lambda value: str(value or "").casefold()
        if section == 1:
            return text_key(item.category)
        if section == 2:
            return text_key(item.code)
        if section == 3:
            barcode = self._barcode_for_cart_item(item)
            display_name = (
                barcode
                if self.cart_barcode_display and barcode
                else self._cart_product_display_text(item)
            )
            return text_key(display_name)
        if section == 4:
            return text_key(item.size)
        if section == 5:
            return item.qty
        if section == 6:
            return item.normal_price
        if section == 7:
            return item.discount_rate
        if section == 8:
            return item.discount_amount
        if section == 9:
            return item.total
        if section == 10:
            return text_key(visible_note(item.note))
        return text_key("")

    def _on_cart_item_changed(self, item: QTableWidgetItem) -> None:
        if self._updating_cart_table or item.column() != 0:
            return
        if item.text() in {"☑", "☐"}:
            return
        row = item.row()
        if item.checkState() == Qt.CheckState.Checked:
            self.checked_cart_rows.add(row)
        else:
            self.checked_cart_rows.discard(row)
        self._reset_payment_inputs()
        self._refresh_cart_header_checkbox()
        self._refresh_totals()
        self._update_cart_action_buttons()
        self._sync_payment_method_buttons(self.payment_method)

    def _on_cart_item_clicked(self, item: QTableWidgetItem) -> None:
        if self._updating_cart_table or item.column() != 0:
            return
        row = item.row()
        if row in self.checked_cart_rows:
            self.checked_cart_rows.discard(row)
        else:
            self.checked_cart_rows.add(row)
        self._reset_payment_inputs()
        self._refresh_cart()

    def _refresh_cart_header_checkbox(self) -> None:
        header_item = self.cart_table.horizontalHeaderItem(0)
        if not header_item:
            return
        header_item.setText(
            "☑"
            if self.cart_items
            and len(self.checked_cart_rows) == len(self.cart_items)
            else "☐"
        )

    def _paid_amount(self) -> int:
        return sum(self.payment_amounts.values())

    def _remaining_amount(self) -> int:
        total = self._cart_total()
        if total < 0:
            return max(abs(total) - abs(self._paid_amount()), 0)
        return max(total - self._paid_amount(), 0)

    def _parse_int_input(self, text: str) -> int:
        cleaned = text.replace(",", "").replace("원", "").strip()
        if not cleaned:
            return 0
        try:
            return int(cleaned)
        except ValueError:
            return 0

    def _received_amount(self) -> int:
        return self._parse_int_input(self.received_input.text())

    def _handle_amount_key(self, value: str):
        current = self.received_input.text().replace(",", "").strip()
        if value == "C":
            self.received_input.clear()
            self._refresh_totals()
            return
        if value == "←":
            current = current[:-1]
        else:
            current += value

        number = int(current) if current else 0
        self.received_input.setText(f"{number:,}" if number else "")

    def _lookup_scanned_product(self):
        barcode = self.scan_input.text().replace(" ", "").strip()
        if not barcode:
            QMessageBox.information(self, "바코드 입력", "바코드를 입력하거나 스캔해주세요.")
            self.scan_input.setFocus()
            return
        if not self.product_index:
            QMessageBox.information(self, "제품 정보 로딩 중", "제품 정보를 아직 불러오는 중입니다. 잠시 후 다시 스캔해주세요.")
            self.scan_input.selectAll()
            return

        product = self.product_index.get(barcode)
        if product is None:
            item_products = self._products_for_item_no(barcode)
            if item_products:
                dialog = ProductSelectionDialog(barcode, item_products, self.stock_index, self)
                if dialog.exec() == QDialog.DialogCode.Accepted and dialog.selected_products:
                    for product in dialog.selected_products:
                        self._add_product_to_cart(product)
                    self.product_status_label.setText(
                        f"{barcode} 선택 상품 {len(dialog.selected_products):,}개를 장바구니에 반영했습니다."
                    )
                    self.scan_input.clear()
                    self.scan_input.setFocus()
                else:
                    self.scan_input.selectAll()
                    self.scan_input.setFocus()
                return
            QMessageBox.warning(self, "등록되지 않은 바코드", f"등록되지 않은 바코드입니다.\n\n{barcode}")
            self.scan_input.selectAll()
            self.scan_input.setFocus()
            return

        self._add_product_to_cart(product)
        self.product_status_label.setText(
            f"추가됨: {product.item_no} / {product.name} / {product.color} / {product.size} / 판매가 {money(product.sale_price)}"
        )
        self.scan_input.clear()
        self.scan_input.setFocus()

    def _products_for_item_no(self, item_no: str) -> list[ProductInfo]:
        target = item_no.strip().upper()
        products: list[ProductInfo] = []
        seen_keys: set[tuple[str, str, str]] = set()
        for product in self.product_index.values():
            if product.item_no.strip().upper() != target:
                continue
            key = (product.item_no, product.color, product.size)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            products.append(product)
        products.sort(key=lambda product: (product.color, product.size))
        return products

    def _add_product_to_cart(self, product: ProductInfo):
        if not self.cart_items:
            self.imported_payment_amounts = None

        for idx, item in enumerate(self.cart_items):
            if item.code == product.item_no and item.color == product.color and item.size == product.size:
                self.checked_cart_rows.add(idx)
                self.cart_items[idx] = CartItem(
                    category=item.category,
                    name=item.name,
                    code=item.code,
                    color=item.color,
                    size=item.size,
                    qty=item.qty + 1,
                    normal_price=item.normal_price,
                    price=item.price,
                    discount_rate=item.discount_rate,
                    note=item.note,
                    transaction_type=item.transaction_type,
                )
                self._refresh_cart()
                self.cart_table.scrollToItem(
                    self.cart_table.item(idx, 0),
                    QTableWidget.ScrollHint.PositionAtCenter,
                )
                return

        self.cart_items.append(
            CartItem(
                category="일반",
                name=product.name,
                code=product.item_no,
                color=product.color,
                size=product.size,
                qty=1,
                normal_price=product.price,
                price=product.sale_price,
                discount_rate=product.discount_rate,
            )
        )
        self.checked_cart_rows.add(len(self.cart_items) - 1)
        self._refresh_cart(scroll_to_last=True)

    def _reset_payment_inputs(self):
        self.payment_amounts = {"카드": 0, "현금": 0, "미펀칭": 0, "계좌이체": 0}
        self.received_input.clear()

    def _reset_payment_inputs(self):
        self.payment_amounts = self._empty_payment_amounts()
        self.received_input.clear()

    def _update_cart_action_buttons(self):
        has_items = bool(self.cart_items)
        selected_rows = self.cart_table.selectionModel().selectedRows() if self.cart_table.selectionModel() else []
        has_single_selection = len(selected_rows) == 1
        self.cancel_selected_button.setEnabled(bool(selected_rows))
        self.cancel_all_button.setEnabled(has_items)
        self.price_edit_button.setEnabled(has_single_selection)
        self.qty_edit_button.setEnabled(has_single_selection)
        self.rate_discount_button.setEnabled(has_single_selection)
        self.amount_discount_button.setEnabled(has_single_selection)
        self.five_percent_button.setEnabled(bool(self.checked_cart_rows))

    def _selected_single_cart_row(self, action_name: str):
        selected_rows = sorted({index.row() for index in self.cart_table.selectionModel().selectedRows()})
        if not selected_rows:
            QMessageBox.information(self, action_name, "수정할 상품을 장바구니에서 선택해주세요.")
            return None
        if len(selected_rows) > 1:
            QMessageBox.information(self, action_name, "한 번에 한 상품만 수정할 수 있습니다.")
            return None
        row = selected_rows[0]
        if not (0 <= row < len(self.cart_items)):
            QMessageBox.warning(self, action_name, "선택한 상품을 찾을 수 없습니다.")
            return None
        return row

    def _edit_selected_cart_price(self):
        row = self._selected_single_cart_row("판매가")
        if row is None:
            return

        item = self.cart_items[row]
        dialog = QDialog(self)
        dialog.setWindowTitle("판매가")
        dialog.setModal(True)
        dialog.resize(420, 300)
        dialog.setMinimumSize(400, 280)
        dialog.setStyleSheet(
            """
            QDialog {
                background: #FFFFFF;
            }
            QLabel#dialogTitle {
                color: #101828;
                font-size: 18px;
                font-weight: 900;
            }
            QLabel#dialogMeta {
                color: #475467;
                font-size: 13px;
                font-weight: 750;
            }
            QLabel#dialogFieldLabel {
                color: #344054;
                font-size: 12px;
                font-weight: 850;
            }
            QLineEdit#dialogInput {
                background: #FFFFFF;
                border: 1px solid #D0D5DD;
                border-radius: 10px;
                padding: 10px 12px;
                color: #101828;
                font-size: 14px;
                font-weight: 700;
            }
            QLineEdit#dialogInput:focus {
                border-color: #2563EB;
            }
            QPushButton#dialogPrimary {
                background: #2563EB;
                color: #FFFFFF;
                border: 1px solid #2563EB;
                border-radius: 10px;
                min-width: 76px;
                min-height: 38px;
                font-weight: 850;
            }
            QPushButton#dialogSecondary {
                background: #FFFFFF;
                color: #344054;
                border: 1px solid #D0D5DD;
                border-radius: 10px;
                min-width: 76px;
                min-height: 38px;
                font-weight: 800;
            }
            """
        )

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)

        title = QLabel("판매가 수정")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        product_label = QLabel(
            f"선택 품번: {item.code} / {item.size}"
            + (f" / {item.color}" if item.color else "")
        )
        product_label.setObjectName("dialogMeta")
        product_label.setWordWrap(True)
        layout.addWidget(product_label)

        price_label = QLabel("판매가")
        price_label.setObjectName("dialogFieldLabel")
        price_input = QLineEdit()
        price_input.setObjectName("dialogInput")
        price_input.setPlaceholderText("수정 판매가")
        price_input.setText(number(abs(item.price)))
        note_label = QLabel("수정 사유")
        note_label.setObjectName("dialogFieldLabel")
        note_input = QLineEdit()
        note_input.setObjectName("dialogInput")
        note_input.setPlaceholderText("비고 필수")
        layout.addWidget(price_label)
        layout.addWidget(price_input)
        layout.addWidget(note_label)
        layout.addWidget(note_input)

        button_row = QHBoxLayout()
        cancel_button = QPushButton("취소")
        cancel_button.setObjectName("dialogSecondary")
        save_button = QPushButton("수정")
        save_button.setObjectName("dialogPrimary")
        cancel_button.clicked.connect(dialog.reject)
        save_button.clicked.connect(dialog.accept)
        button_row.addStretch(1)
        button_row.addWidget(cancel_button)
        button_row.addWidget(save_button)
        layout.addLayout(button_row)

        while True:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return

            new_price = self._parse_int_input(price_input.text())
            note = note_input.text().strip()
            if new_price <= 0:
                QMessageBox.warning(dialog, "판매가", "수정 판매가를 입력해주세요.")
                continue
            if not note:
                QMessageBox.warning(dialog, "판매가", "수정 사유를 입력해야 변경 가능합니다.")
                continue
            break

        signed_price = -new_price if item.price < 0 else new_price
        new_discount_rate = self._discount_rate_from_price(
            item.normal_price,
            new_price,
        )
        self.cart_items[row] = CartItem(
            category=item.category,
            name=item.name,
            code=item.code,
            color=item.color,
            size=item.size,
            qty=item.qty,
            normal_price=item.normal_price,
            price=signed_price,
            discount_rate=new_discount_rate,
            note=merge_visible_note(item.note, note),
            transaction_type=item.transaction_type,
        )
        self._reset_payment_inputs()
        self._refresh_cart()
        self.cart_table.selectRow(row)
        self.product_status_label.setText(f"{item.code} 판매가를 {number(new_price)}으로 수정했습니다. 사유: {note}")
        self._focus_scan_input()

    def _edit_selected_cart_discount_rate(self):
        row = self._selected_single_cart_row("할인율")
        if row is None:
            return

        item = self.cart_items[row]
        value_text, note = self._discount_dialog_values(
            title="할인율 수정",
            value_label="할인율",
            value_placeholder="예: 20 또는 20%",
            default_value=discount_rate_text(item.discount_rate),
            item=item,
        )
        if value_text is None:
            return

        discount_rate = self._parse_discount_rate_input(value_text)
        if discount_rate is None:
            QMessageBox.warning(self, "할인율", "할인율을 숫자로 입력해 주세요.")
            return
        if discount_rate < 0 or discount_rate >= 100:
            QMessageBox.warning(self, "할인율", "할인율은 0 이상 100 미만으로 입력해 주세요.")
            return
        if item.normal_price <= 0:
            QMessageBox.warning(self, "할인율", "정상가가 없어 할인율을 적용할 수 없습니다.")
            return

        new_price = int(round(item.normal_price * (100 - discount_rate) / 100))
        signed_price = -new_price if item.price < 0 else new_price
        self.cart_items[row] = CartItem(
            category=item.category,
            name=item.name,
            code=item.code,
            color=item.color,
            size=item.size,
            qty=item.qty,
            normal_price=item.normal_price,
            price=signed_price,
            discount_rate=discount_rate,
            note=merge_visible_note(item.note, note),
            transaction_type=item.transaction_type,
        )
        self._reset_payment_inputs()
        self._refresh_cart()
        self.cart_table.selectRow(row)
        self.product_status_label.setText(
            f"{item.code} 할인율 {discount_rate_text(discount_rate)} 적용 / "
            f"판매가 {number(new_price)}. 사유: {note}"
        )
        self._focus_scan_input()

    def _apply_selected_cart_amount_discount(self):
        row = self._selected_single_cart_row("금액 할인")
        if row is None:
            return

        item = self.cart_items[row]
        value_text, note = self._discount_dialog_values(
            title="금액 할인",
            value_label="할인 금액",
            value_placeholder="추가 할인할 금액",
            default_value="",
            item=item,
        )
        if value_text is None:
            return

        discount_amount = self._parse_int_input(value_text)
        if discount_amount <= 0:
            QMessageBox.warning(self, "금액 할인", "추가 할인 금액을 입력해 주세요.")
            return

        current_price = abs(item.price)
        new_price = max(current_price - discount_amount, 0)
        if new_price <= 0:
            QMessageBox.warning(self, "금액 할인", "판매가가 0원 이하가 될 수 없습니다.")
            return

        signed_price = -new_price if item.price < 0 else new_price
        new_discount_rate = self._discount_rate_from_price(
            item.normal_price,
            new_price,
        )
        self.cart_items[row] = CartItem(
            category=item.category,
            name=item.name,
            code=item.code,
            color=item.color,
            size=item.size,
            qty=item.qty,
            normal_price=item.normal_price,
            price=signed_price,
            discount_rate=new_discount_rate,
            note=merge_visible_note(item.note, note),
            transaction_type=item.transaction_type,
        )
        self._reset_payment_inputs()
        self._refresh_cart()
        self.cart_table.selectRow(row)
        self.product_status_label.setText(
            f"{item.code} {number(discount_amount)} 추가 할인 / "
            f"판매가 {number(new_price)} / 할인율 {discount_rate_text(new_discount_rate) or '0%'}. "
            f"사유: {note}"
        )
        self._focus_scan_input()

    def _checked_cart_row_indexes(self) -> list[int]:
        self._normalize_checked_cart_rows()
        return [
            row
            for row in sorted(self.checked_cart_rows)
            if 0 <= row < len(self.cart_items)
        ]

    def _is_five_percent_discounted(self, item: CartItem) -> bool:
        if item.normal_price <= 0:
            return False
        five_percent_price = int(round(item.normal_price * 95 / 100))
        return round(item.discount_rate) == 5 and abs(item.price) == five_percent_price

    def _toggle_checked_cart_five_percent_discount(self):
        rows = self._checked_cart_row_indexes()
        if not rows:
            QMessageBox.information(
                self,
                "5% 적용",
                "5%를 적용할 상품을 장바구니 체크박스에서 선택해 주세요.",
            )
            return

        invalid_rows = [
            row
            for row in rows
            if self.cart_items[row].normal_price <= 0
        ]
        if invalid_rows:
            QMessageBox.warning(
                self,
                "5% 적용",
                "정상가가 없는 상품은 5% 할인을 적용할 수 없습니다.",
            )
            return

        should_cancel = all(
            self._is_five_percent_discounted(self.cart_items[row])
            for row in rows
        )
        changed_count = 0

        for row in rows:
            item = self.cart_items[row]
            if should_cancel:
                new_price = item.quick_discount_original_price or item.normal_price
                new_discount_rate = (
                    item.quick_discount_original_rate
                    if item.quick_discount_original_rate is not None
                    else self._discount_rate_from_price(item.normal_price, new_price)
                )
                original_price = None
                original_rate = None
            else:
                new_price = int(round(item.normal_price * 95 / 100))
                new_discount_rate = 5.0
                original_price = (
                    item.quick_discount_original_price
                    if item.quick_discount_original_price is not None
                    else abs(item.price)
                )
                original_rate = (
                    item.quick_discount_original_rate
                    if item.quick_discount_original_rate is not None
                    else item.discount_rate
                )
            signed_price = -new_price if item.price < 0 else new_price
            self.cart_items[row] = CartItem(
                category=item.category,
                name=item.name,
                code=item.code,
                color=item.color,
                size=item.size,
                qty=item.qty,
                normal_price=item.normal_price,
                price=signed_price,
                discount_rate=new_discount_rate,
                note=item.note,
                transaction_type=item.transaction_type,
                quick_discount_original_price=original_price,
                quick_discount_original_rate=original_rate,
            )
            changed_count += 1

        self._reset_payment_inputs()
        self._refresh_cart()
        if should_cancel:
            self.product_status_label.setText(
                f"체크된 상품 {changed_count:,}건의 5% 할인을 취소했습니다."
            )
        else:
            self.product_status_label.setText(
                f"체크된 상품 {changed_count:,}건에 5% 할인을 적용했습니다."
            )
        self._focus_scan_input()

    def _discount_dialog_values(
        self,
        title: str,
        value_label: str,
        value_placeholder: str,
        default_value: str = "",
        item: CartItem | None = None,
    ):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setModal(True)
        dialog.resize(420, 300)
        dialog.setMinimumSize(400, 280)
        dialog.setStyleSheet(
            """
            QDialog {
                background: #FFFFFF;
            }
            QLabel#dialogTitle {
                color: #101828;
                font-size: 18px;
                font-weight: 900;
            }
            QLabel#dialogMeta {
                color: #475467;
                font-size: 13px;
                font-weight: 750;
            }
            QLabel#dialogFieldLabel {
                color: #344054;
                font-size: 12px;
                font-weight: 850;
            }
            QLineEdit#dialogInput {
                background: #FFFFFF;
                border: 1px solid #D0D5DD;
                border-radius: 10px;
                padding: 10px 12px;
                color: #101828;
                font-size: 14px;
                font-weight: 700;
            }
            QLineEdit#dialogInput:focus {
                border-color: #2563EB;
            }
            QPushButton#dialogPrimary {
                background: #2563EB;
                color: #FFFFFF;
                border: 1px solid #2563EB;
                border-radius: 10px;
                min-width: 76px;
                min-height: 38px;
                font-weight: 850;
            }
            QPushButton#dialogSecondary {
                background: #FFFFFF;
                color: #344054;
                border: 1px solid #D0D5DD;
                border-radius: 10px;
                min-width: 76px;
                min-height: 38px;
                font-weight: 800;
            }
            """
        )

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)

        title_label = QLabel(title)
        title_label.setObjectName("dialogTitle")
        layout.addWidget(title_label)
        if item is not None:
            product_label = QLabel(
                f"선택 품번: {item.code} / {item.size}"
                + (f" / {item.color}" if item.color else "")
            )
            product_label.setObjectName("dialogMeta")
            product_label.setWordWrap(True)
            layout.addWidget(product_label)

        value_title = QLabel(value_label)
        value_title.setObjectName("dialogFieldLabel")
        value_input = QLineEdit()
        value_input.setObjectName("dialogInput")
        value_input.setPlaceholderText(value_placeholder)
        value_input.setText(default_value)
        note_title = QLabel("수정 사유")
        note_title.setObjectName("dialogFieldLabel")
        note_input = QLineEdit()
        note_input.setObjectName("dialogInput")
        note_input.setPlaceholderText("수정 사유 필수")
        layout.addWidget(value_title)
        layout.addWidget(value_input)
        layout.addWidget(note_title)
        layout.addWidget(note_input)

        button_row = QHBoxLayout()
        cancel_button = QPushButton("취소")
        cancel_button.setObjectName("dialogSecondary")
        save_button = QPushButton("적용")
        save_button.setObjectName("dialogPrimary")
        cancel_button.clicked.connect(dialog.reject)
        save_button.clicked.connect(dialog.accept)
        button_row.addStretch(1)
        button_row.addWidget(cancel_button)
        button_row.addWidget(save_button)
        layout.addLayout(button_row)

        while True:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None, None

            value = value_input.text().strip()
            note = note_input.text().strip()
            if not value:
                QMessageBox.warning(dialog, title, f"{value_label}을 입력해 주세요.")
                continue
            if not note:
                QMessageBox.warning(dialog, title, "수정 사유를 입력해야 변경 가능합니다.")
                continue
            return value, note

    def _parse_discount_rate_input(self, text: str):
        cleaned = text.replace("%", "").replace(",", "").strip()
        if not cleaned:
            return None
        try:
            rate = float(cleaned)
        except ValueError:
            return None
        if 0 < rate < 1:
            rate *= 100
        return rate

    def _discount_rate_from_price(self, normal_price: int, sale_price: int) -> float:
        if normal_price <= 0 or sale_price >= normal_price:
            return 0.0
        return round((normal_price - sale_price) / normal_price * 100, 2)

    def _edit_selected_cart_qty(self):
        row = self._selected_single_cart_row("수량")
        if row is None:
            return

        item = self.cart_items[row]
        new_qty = self._parse_int_input(self.received_input.text())
        if new_qty <= 0:
            QMessageBox.information(self, "수량", "숫자 키보드에 수정할 수량을 먼저 입력해주세요.")
            self.received_input.setFocus()
            return

        signed_qty = -new_qty if item.qty < 0 else new_qty
        answer = QMessageBox.question(
            self,
            "수량",
            f"{item.code} / {item.name}\n\n수량을 {item.qty:,}개에서 {signed_qty:,}개로 수정할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.cart_items[row] = CartItem(
            category=item.category,
            name=item.name,
            code=item.code,
            color=item.color,
            size=item.size,
            qty=signed_qty,
            normal_price=item.normal_price,
            price=item.price,
            discount_rate=item.discount_rate,
            note=item.note,
            transaction_type=item.transaction_type,
        )
        self._reset_payment_inputs()
        self._refresh_cart()
        self.cart_table.selectRow(row)
        self.product_status_label.setText(f"{item.code} 수량을 {signed_qty:,}개로 수정했습니다.")
        self._focus_scan_input()

    def _cancel_selected_cart_items(self):
        selected_rows = sorted(
            {index.row() for index in self.cart_table.selectionModel().selectedRows()},
            reverse=True,
        )
        if not selected_rows:
            self.product_status_label.setText("지정취소할 상품을 장바구니에서 선택해주세요.")
            return

        shipment_rows = [
            row
            for row in selected_rows
            if 0 <= row < len(self.cart_items)
            and self._is_shipment_cart_item(self.cart_items[row])
        ]
        if shipment_rows:
            reason = self._required_reason_dialog("출고 내역 지정취소")
            if not reason:
                return

        cancelled_qty = sum(self.cart_items[row].qty for row in selected_rows if 0 <= row < len(self.cart_items))
        checked_rows = set(self.checked_cart_rows)
        for row in selected_rows:
            if 0 <= row < len(self.cart_items):
                del self.cart_items[row]
        removed_rows = set(selected_rows)
        remaining_checked = []
        for old_row in sorted(checked_rows):
            if old_row in removed_rows:
                continue
            shift = sum(1 for removed in removed_rows if removed < old_row)
            new_row = old_row - shift
            if 0 <= new_row < len(self.cart_items):
                remaining_checked.append(new_row)
        self.checked_cart_rows = set(remaining_checked)

        if not self.cart_items:
            self._reset_payment_inputs()
            self.imported_payment_amounts = None

        self._refresh_cart()
        self.product_status_label.setText(f"선택 상품 {len(selected_rows)}건, {cancelled_qty:,}개를 취소했습니다.")
        self._focus_scan_input()

    def _clear_cart(self):
        if not self.cart_items:
            self.product_status_label.setText("취소할 상품이 없습니다.")
            return
        if any(self._is_shipment_cart_item(item) for item in self.cart_items):
            QMessageBox.warning(
                self,
                "일괄취소 불가",
                "출고 내역에서 가져온 상품은 일괄취소할 수 없습니다.\n"
                "필요한 상품을 선택한 뒤 지정취소를 사용해 주세요.",
            )
            return

        cancelled_qty = sum(item.qty for item in self.cart_items)
        self.cart_items.clear()
        self.checked_cart_rows.clear()
        self._reset_payment_inputs()
        self.imported_payment_amounts = None
        self._refresh_cart()
        self.product_status_label.setText(f"장바구니 전체 {cancelled_qty:,}개를 취소했습니다.")
        self._focus_scan_input()

    def _is_shipment_cart_item(self, item: CartItem) -> bool:
        return bool(shipment_key_from_note(item.note)) or item.category in {
            "OT",
            "KS",
            "RB",
            "WS",
            "B",
            "P",
            "KR",
            "WY",
        }

    def _required_reason_dialog(self, title: str):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setModal(True)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        label = QLabel("취소 사유")
        label.setObjectName("sectionTitle")
        reason_input = QLineEdit()
        reason_input.setPlaceholderText("사유 필수")
        layout.addWidget(label)
        layout.addWidget(reason_input)
        button_row = QHBoxLayout()
        cancel_button = QPushButton("취소")
        ok_button = QPushButton("확인")
        cancel_button.clicked.connect(dialog.reject)
        ok_button.clicked.connect(dialog.accept)
        button_row.addStretch(1)
        button_row.addWidget(cancel_button)
        button_row.addWidget(ok_button)
        layout.addLayout(button_row)
        while True:
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return None
            reason = reason_input.text().strip()
            if not reason:
                QMessageBox.warning(dialog, title, "사유를 입력해야 취소할 수 있습니다.")
                continue
            return reason

    def _apply_style(self):
        app_font = QFont("Pretendard")
        app_font.setPointSize(11)
        QApplication.instance().setFont(app_font)

        self.setStyleSheet(
            """
            QWidget#root {
                background: #F3F6FA;
            }
            QLabel#pageTitle {
                color: #111827;
                font-size: 26px;
                font-weight: 900;
                letter-spacing: -1px;
            }
            QLabel#pageSubtitle {
                color: #667085;
                font-size: 12px;
                font-weight: 600;
            }
            QLabel#storeBadge {
                background: #101828;
                color: white;
                border-radius: 14px;
                padding: 8px 14px;
                font-weight: 800;
            }
            QFrame#panel, QFrame#paymentPanel, QFrame#futurePanel {
                background: #FFFFFF;
                border: 1px solid #E4E7EC;
                border-radius: 20px;
            }
            QFrame#paymentStrip {
                background: transparent;
                border: none;
            }
            QFrame#summaryBox, QFrame#methodBox, QFrame#keypadBox {
                background: #F8FAFC;
                border: 1px solid #E4E7EC;
                border-radius: 18px;
            }
            QLabel#sectionTitle {
                color: #111827;
                font-size: 18px;
                font-weight: 900;
            }
            QLabel#subSectionTitle {
                color: #374151;
                font-size: 14px;
                font-weight: 900;
            }
            QLabel#mutedText {
                color: #667085;
                font-size: 12px;
                font-weight: 800;
            }
            QLineEdit#scanInput, QLineEdit#amountInput {
                background: #F9FAFB;
                border: 2px solid #D0D5DD;
                border-radius: 16px;
                padding: 13px 16px;
                color: #111827;
                font-size: 15px;
                font-weight: 700;
            }
            QLineEdit#scanInput:focus, QLineEdit#amountInput:focus {
                border-color: #2563EB;
                background: #FFFFFF;
            }
            QPushButton#primarySmallButton {
                background: #2563EB;
                color: white;
                border: none;
                border-radius: 16px;
                padding: 0 18px;
                font-weight: 900;
            }
            QPushButton#ghostButton {
                background: #F2F4F7;
                color: #374151;
                border: 1px solid #D0D5DD;
                border-radius: 14px;
                padding: 9px 12px;
                font-weight: 800;
            }
            QPushButton#topRefreshButton {
                background: #FFFFFF;
                color: #344054;
                border: 1px solid #D0D5DD;
                border-radius: 14px;
                padding: 8px 14px;
                font-size: 12px;
                font-weight: 850;
            }
            QPushButton#topRefreshButton:hover {
                background: #F9FAFB;
                border-color: #98A2B3;
            }
            QTableWidget#cartTable, QTableWidget#historyTable {
                background: #FFFFFF;
                border: 1px solid #E5E7EB;
                border-radius: 18px;
                gridline-color: #E5E7EB;
                selection-background-color: #EAF2FF;
                selection-color: #111827;
                font-size: 13px;
                font-weight: 650;
            }
            QTableWidget#cartTable::item, QTableWidget#historyTable::item {
                padding: 10px;
                border: none;
            }
            QTableWidget#cartTable::item:selected, QTableWidget#historyTable::item:selected {
                background: #EAF2FF;
                color: #101828;
                border: none;
            }
            QTableWidget#cartTable::item:focus, QTableWidget#historyTable::item:focus {
                border: none;
            }
            QHeaderView::section {
                background: #F2F4F7;
                color: #344054;
                border: none;
                border-right: 1px solid #E4E7EC;
                padding: 10px;
                font-weight: 900;
            }
            QFrame#statCard {
                background: #FFFFFF;
                border: 1px solid #E4E7EC;
                border-radius: 12px;
                min-height: 32px;
                max-height: 40px;
            }
            QLabel#statTitle {
                color: #667085;
                font-size: 11px;
                font-weight: 800;
            }
            QLabel#statValue {
                font-size: 16px;
                font-weight: 950;
                letter-spacing: -0.7px;
            }
            QPushButton#methodButton {
                background: #FFFFFF;
                color: #374151;
                border: 2px solid #E5E7EB;
                border-radius: 16px;
                min-height: 56px;
                font-size: 15px;
                font-weight: 950;
            }
            QPushButton#methodButton:disabled {
                background: #F2F4F7;
                color: #98A2B3;
                border-color: #E4E7EC;
            }
            QPushButton#methodButton:checked {
                background: #2563EB;
                color: white;
                border-color: #2563EB;
            }
            QPushButton#historyOpenButton {
                background: #2563EB;
                color: white;
                border: none;
                border-radius: 14px;
                min-height: 56px;
                font-size: 16px;
                font-weight: 950;
            }
            QPushButton#historyOpenButton:hover {
                background: #1D4ED8;
            }
            QPushButton#historyOpenButton:checked {
                background: #1E40AF;
            }
            QPushButton#keyButton {
                background: #101828;
                color: #FFFFFF;
                border: none;
                border-radius: 12px;
                min-width: 54px;
                min-height: 42px;
                font-size: 16px;
                font-weight: 950;
            }
            QPushButton#keyButton:hover {
                background: #344054;
            }
            QPushButton#warningButton {
                background: #F59E0B;
                color: #111827;
                border: none;
                border-radius: 14px;
                font-weight: 950;
            }
            QPushButton#dangerButton {
                background: #DC2626;
                color: white;
                border: none;
                border-radius: 14px;
                font-weight: 950;
            }
            QPushButton#ghostDarkButton {
                background: #F3F4F6;
                color: #111827;
                border: 1px solid #D1D5DB;
                border-radius: 14px;
                font-weight: 950;
            }
            QPushButton#payButton {
                background: #0F766E;
                color: white;
                border: none;
                border-radius: 14px;
                min-height: 48px;
                padding: 0 22px;
                font-size: 16px;
                font-weight: 950;
            }
            QPushButton#payButton:hover {
                background: #115E59;
            }
            QLabel#futureTitle {
                color: #111827;
                font-size: 22px;
                font-weight: 950;
            }
            QLabel#futureDesc {
                color: #667085;
                font-size: 13px;
                font-weight: 650;
                line-height: 1.45;
            }
            QLabel#futureMarker {
                background: #101828;
                color: #FFFFFF;
                border-radius: 28px;
                padding: 28px;
                font-size: 32px;
                font-weight: 950;
                letter-spacing: 4px;
            }
            QMessageBox QLabel {
                color: #111827;
                font-family: "Apple SD Gothic Neo", "Pretendard", "Helvetica Neue", sans-serif;
                font-size: 15px;
                font-weight: 500;
            }
            """
        )


def main():
    if not _register_single_instance():
        return

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    def qt_excepthook(exc_type, exc, tb):
        try:
            POS_STARTUP_ERROR_LOG.write_text(
                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] uncaught exception\n"
                f"{''.join(traceback.format_exception(exc_type, exc, tb))}",
                encoding="utf-8",
            )
        except Exception:
            pass
        QMessageBox.critical(None, "POS 오류", f"예상하지 못한 오류가 발생했습니다.\n\n{exc}")

    sys.excepthook = qt_excepthook

    try:
        accounts = load_store_accounts(force_refresh=True)
    except Exception as exc:
        QMessageBox.critical(None, "로그인 정보 로딩 실패", f"매장 정보 시트를 가져오지 못했습니다.\n\n{exc}")
        return
    if not accounts:
        QMessageBox.critical(None, "로그인 정보 없음", "매장 정보 시트에 등록된 계정이 없습니다.")
        return

    login_dialog = LoginDialog(accounts)
    if login_dialog.exec() != QDialog.DialogCode.Accepted or login_dialog.session is None:
        return
    session = login_dialog.session

    if session.launch_type == "scan":
        _launch_shipping_scan_script()
        return

    state = start_pos_app(app, session, store_accounts=accounts)
    sys.exit(app.exec())


def _launch_shipping_scan_script() -> None:
    scan_script = Path(__file__).resolve().parent.parent / "출고 스캔.py"
    if not scan_script.exists():
        QMessageBox.warning(None, "출고 스캔 실행 실패", f"출고 스캔 파일을 찾을 수 없습니다.\n{scan_script}")
        return
    subprocess.Popen(
        [sys.executable, str(scan_script)],
        cwd=str(scan_script.parent),
    )


def start_pos_app(
    app: QApplication,
    session: PosSession,
    preloaded_pos_data: tuple[dict[str, ProductInfo], dict[str, list[StockInfo]]] | None = None,
    store_accounts: dict | None = None,
) -> dict:
    loading_window = LoadingWindow()
    loading_window.show()
    loading_window.set_status(
        f"{session.store_name} {session.pos_no} 로그인 완료. "
        "제품/노스페이스 할인율/현재고/결제 내역 시트 준비 중..."
    )

    state = {
        "pos_window": None,
        "executor": None if preloaded_pos_data is not None else ThreadPoolExecutor(max_workers=1),
        "future": None,
        "timer": QTimer(),
        "loading_tick": 0,
        "next_state": None,
    }
    if preloaded_pos_data is None:
        state["future"] = state["executor"].submit(
            load_startup_pos_resources,
            session,
        )

    def check_loading_result():
        future = state["future"]
        if preloaded_pos_data is None:
            if future is None or not future.done():
                messages = [
                    "제품 정보 시트를 새로 가져오는 중입니다...",
                    "노스페이스 할인율 시트를 새로 가져오는 중입니다...",
                    "현재고 시트를 새로 가져오는 중입니다...",
                    "결제 내역 시트를 새로 가져오는 중입니다...",
                ]
                state["loading_tick"] += 1
                loading_window.set_status(
                    messages[(state["loading_tick"] // 8) % len(messages)]
                )
                return

        state["timer"].stop()
        try:
            if preloaded_pos_data is None:
                product_index, stock_index, payment_history_rows = future.result()
            else:
                product_index, stock_index = preloaded_pos_data
                payment_history_rows = fetch_payment_history_for_session(session)
        except Exception as exc:
            write_pos_startup_error("startup resource loading failed", exc)
            if state["executor"] is not None:
                state["executor"].shutdown(wait=False, cancel_futures=True)
            QMessageBox.critical(
                loading_window,
                "POS 자료 로딩 실패",
                "POS 실행에 필요한 자료를 가져오지 못했습니다.\n\n"
                f"{exc}\n\n"
                "매장 정보 시트의 현재고 링크와 네트워크 상태를 확인한 뒤 다시 로그인해 주세요.",
            )
            loading_window.close()
            if store_accounts:
                retry_dialog = LoginDialog(store_accounts)
                if retry_dialog.exec() == QDialog.DialogCode.Accepted and retry_dialog.session is not None:
                    retry_session = retry_dialog.session
                    if retry_session.launch_type == "scan":
                        _launch_shipping_scan_script()
                        app.quit()
                        return
                    state["next_state"] = start_pos_app(
                        app,
                        retry_session,
                        store_accounts=store_accounts,
                    )
                    return
            app.quit()
            return

        if state["executor"] is not None:
            state["executor"].shutdown(wait=False)
        loading_window.set_status(
            f"제품/재고/결제 내역 준비 완료: "
            f"제품 {len(product_index):,}개 / 결제 내역 {len(payment_history_rows):,}행"
        )
        try:
            state["pos_window"] = PosWindow(
                product_index,
                stock_index,
                session,
                store_accounts,
                payment_history_rows,
            )
            state["pos_window"].show()
            app.setQuitOnLastWindowClosed(True)
            loading_window.close()
        except Exception as exc:
            write_pos_startup_error("pos window creation failed", exc)
            QMessageBox.critical(
                loading_window,
                "POS 화면 생성 실패",
                "자료는 가져왔지만 POS 화면을 여는 중 오류가 발생했습니다.\n\n"
                f"{exc}\n\n"
                f"자세한 내용은 pos_startup_error.log 파일에 저장했습니다.",
            )
            loading_window.close()
            if store_accounts:
                retry_dialog = LoginDialog(store_accounts)
                if retry_dialog.exec() == QDialog.DialogCode.Accepted and retry_dialog.session is not None:
                    retry_session = retry_dialog.session
                    if retry_session.launch_type == "scan":
                        _launch_shipping_scan_script()
                        app.quit()
                        return
                    state["next_state"] = start_pos_app(
                        app,
                        retry_session,
                        store_accounts=store_accounts,
                    )
                    return
            app.quit()

    state["timer"].setInterval(120)
    state["timer"].timeout.connect(check_loading_result)
    state["timer"].start()
    if preloaded_pos_data is not None:
        QTimer.singleShot(0, check_loading_result)
    return state


if __name__ == "__main__":
    main()
