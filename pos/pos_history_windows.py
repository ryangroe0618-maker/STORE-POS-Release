# -*- coding: utf-8 -*-

from __future__ import annotations

import sqlite3
import csv
from pathlib import Path

import requests

from PySide6.QtCore import QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from pos_config import UPLOAD_TIMEOUT
from pos_models import discount_rate_text, money, number


PAYMENT_COLUMN_INDEX = {
    "store": 0,
    "date": 1,
    "category": 2,
    "transaction_type": 3,
    "pos": 4,
    "receipt": 5,
    "time": 6,
    "item_no": 7,
    "name": 8,
    "color": 9,
    "size": 10,
    "qty": 11,
    "normal_price": 12,
    "discount_rate": 13,
    "discount_amount": 14,
    "price": 15,
    "total": 16,
    "card": 17,
    "cash": 18,
    "unpunched": 19,
    "transfer": 20,
    "grow": 21,
    "prepunched": 22,
    "change": 23,
    "note": 24,
    "status": 25,
}
PAYMENT_COLUMN_COUNT = max(PAYMENT_COLUMN_INDEX.values()) + 1
LEGACY_PAYMENT_COLUMN_COUNT = PAYMENT_COLUMN_COUNT - 1
DISCOUNT_AMOUNT_COLUMN_INDEX = PAYMENT_COLUMN_INDEX["discount_amount"]


def fetch_remote_payment_rows(url: str) -> list[list[str]]:
    if not str(url or "").strip().startswith("http"):
        return []
    response = requests.get(
        url,
        timeout=UPLOAD_TIMEOUT,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    response.raise_for_status()
    response.encoding = "utf-8-sig"
    parsed_rows = list(csv.reader(response.text.splitlines()))
    legacy_columns = False
    if parsed_rows and parsed_rows[0][:2] == ["매장명", "날짜"]:
        header = [str(cell).strip() for cell in parsed_rows[0]]
        legacy_columns = "할인 금액" not in header
        parsed_rows = parsed_rows[1:]
    return [
        _normalize_payment_row(row, legacy_columns=legacy_columns)
        for row in parsed_rows
        if any(str(cell).strip() for cell in row)
    ]


def _normalize_payment_row(row: list[str], *, legacy_columns: bool = False) -> list[str]:
    values = list(row)
    if legacy_columns or len(values) <= LEGACY_PAYMENT_COLUMN_COUNT:
        values = [
            *values[:DISCOUNT_AMOUNT_COLUMN_INDEX],
            "",
            *values[DISCOUNT_AMOUNT_COLUMN_INDEX:],
        ]
    return [*values, *[""] * max(PAYMENT_COLUMN_COUNT - len(values), 0)]


class SalesHistoryWindow(QDialog):
    def __init__(
        self,
        db_path: Path,
        import_callback=None,
        parent=None,
        store_name: str = "",
        payment_lookup_sheet_name: str = "",
        prefetched_remote_rows: list[list[str]] | None = None,
    ):
        super().__init__(parent)
        self.db_path = db_path
        self.import_callback = import_callback
        self.store_name = store_name
        self.payment_lookup_sheet_name = payment_lookup_sheet_name
        self.remote_sales: dict[str, dict] = {}
        self.remote_payment_rows = list(prefetched_remote_rows or [])
        self.local_sale_details: dict[int, tuple] = {}
        self.setWindowTitle("결제 내역")
        self.resize(1160, 680)
        self.setMinimumSize(940, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("결제 내역")
        title.setObjectName("historyTitle")
        refresh_button = QPushButton("새로고침")
        refresh_button.setObjectName("ghostButton")
        refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_button.clicked.connect(self._refresh_from_source)
        import_button = QPushButton("가져오기")
        import_button.setObjectName("primaryButton")
        import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        import_button.clicked.connect(self._import_selected_sale)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(import_button)
        header.addWidget(refresh_button)
        root.addLayout(header)

        filter_box = QFrame()
        filter_box.setObjectName("filterBox")
        filter_layout = QGridLayout(filter_box)
        filter_layout.setContentsMargins(14, 12, 14, 12)
        filter_layout.setHorizontalSpacing(8)
        filter_layout.setVerticalSpacing(6)
        self.date_filter_input = QLineEdit()
        self.date_filter_input.setObjectName("filterInput")
        self.date_filter_input.setPlaceholderText("날짜 예: 20260703")
        self.date_filter_input.setMaxLength(8)
        self.date_filter_input.setValidator(
            QRegularExpressionValidator(QRegularExpression(r"\d{0,8}"), self)
        )
        self.pos_filter_input = QLineEdit()
        self.pos_filter_input.setObjectName("filterInput")
        self.pos_filter_input.setPlaceholderText("POS 번호 예: 5")
        self.pos_filter_input.setValidator(
            QRegularExpressionValidator(QRegularExpression(r"\d{0,4}"), self)
        )
        self.receipt_filter_input = QLineEdit()
        self.receipt_filter_input.setObjectName("filterInput")
        self.receipt_filter_input.setPlaceholderText("영수증 번호 예: 1")
        self.receipt_filter_input.setValidator(
            QRegularExpressionValidator(QRegularExpression(r"\d{0,8}"), self)
        )
        search_button = QPushButton("검색")
        search_button.setObjectName("primaryButton")
        search_button.clicked.connect(self.refresh)
        reset_button = QPushButton("초기화")
        reset_button.setObjectName("ghostButton")
        reset_button.clicked.connect(self._reset_filters)
        for input_widget in [
            self.date_filter_input,
            self.pos_filter_input,
            self.receipt_filter_input,
        ]:
            input_widget.returnPressed.connect(self.refresh)
        filter_layout.addWidget(self.date_filter_input, 0, 0)
        filter_layout.addWidget(self.pos_filter_input, 0, 1)
        filter_layout.addWidget(self.receipt_filter_input, 0, 2)
        filter_layout.addWidget(search_button, 0, 3)
        filter_layout.addWidget(reset_button, 0, 4)
        filter_layout.setColumnStretch(0, 2)
        filter_layout.setColumnStretch(1, 1)
        filter_layout.setColumnStretch(2, 1)
        root.addWidget(filter_box)

        content_splitter = QSplitter(Qt.Orientation.Horizontal)
        content_splitter.setChildrenCollapsible(False)

        list_panel = QFrame()
        list_layout = QVBoxLayout(list_panel)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.setSpacing(8)
        list_layout.addWidget(self._section_label("결제 목록"))

        self.sales_history_table = QTableWidget(0, 4)
        self.sales_history_table.setObjectName("historyTable")
        self.sales_history_table.setHorizontalHeaderLabels(["날짜", "POS 번호", "시간", "결제금액"])
        self.sales_history_table.verticalHeader().setVisible(False)
        self.sales_history_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.sales_history_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.sales_history_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.sales_history_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.sales_history_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sales_history_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.sales_history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sales_history_table.itemSelectionChanged.connect(self._show_selected_sale_detail)
        list_layout.addWidget(self.sales_history_table, 1)
        content_splitter.addWidget(list_panel)

        detail_panel = QFrame()
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(8)
        detail_layout.addWidget(self._section_label("선택한 결제 상세"))
        self.sale_detail_label = QLabel("결제 내역을 선택하면 상세가 표시됩니다.")
        self.sale_detail_label.setObjectName("historyDetail")
        self.sale_detail_label.setWordWrap(True)
        self.sale_detail_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        detail_layout.addWidget(self.sale_detail_label)

        self.detail_items_table = QTableWidget(0, 8)
        self.detail_items_table.setObjectName("historyTable")
        self.detail_items_table.setHorizontalHeaderLabels(
            ["품번", "상품명/컬러", "사이즈", "수량", "정상가", "할인율", "판매가", "금액"]
        )
        self.detail_items_table.verticalHeader().setVisible(False)
        self.detail_items_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.detail_items_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.detail_items_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column in range(2, 8):
            self.detail_items_table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        detail_layout.addWidget(self.detail_items_table, 1)

        self.detail_payments_table = QTableWidget(0, 2)
        self.detail_payments_table.setObjectName("historyTable")
        self.detail_payments_table.setHorizontalHeaderLabels(["결제 수단", "금액"])
        self.detail_payments_table.verticalHeader().setVisible(False)
        self.detail_payments_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.detail_payments_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.detail_payments_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.detail_payments_table.setMaximumHeight(130)
        detail_layout.addWidget(self.detail_payments_table)
        content_splitter.addWidget(detail_panel)
        content_splitter.setSizes([430, 710])
        root.addWidget(content_splitter, 1)

        self.setStyleSheet(
            """
            QDialog {
                background: #F3F6FA;
            }
            QLabel#historyTitle {
                color: #111827;
                font-size: 24px;
                font-weight: 950;
            }
            QLabel#sectionTitle {
                color: #111827;
                font-size: 18px;
                font-weight: 900;
            }
            QLabel#historyDetail {
                background: #FFFFFF;
                color: #374151;
                border: 1px solid #E5E7EB;
                border-radius: 14px;
                padding: 12px 14px;
                font-size: 13px;
                font-weight: 750;
            }
            QFrame#filterBox {
                background: #FFFFFF;
                border: 1px solid #E5E7EB;
                border-radius: 14px;
            }
            QLineEdit#filterInput {
                background: #F9FAFB;
                border: 1px solid #D0D5DD;
                border-radius: 10px;
                padding: 9px 11px;
                color: #111827;
                font-weight: 750;
            }
            QPushButton#ghostButton {
                background: #F2F4F7;
                color: #374151;
                border: 1px solid #D0D5DD;
                border-radius: 14px;
                padding: 9px 12px;
                font-weight: 800;
            }
            QPushButton#primaryButton {
                background: #2563EB;
                color: white;
                border: none;
                border-radius: 14px;
                padding: 9px 14px;
                font-weight: 900;
            }
            QTableWidget#historyTable {
                background: #FFFFFF;
                border: 1px solid #E5E7EB;
                border-radius: 18px;
                outline: 0;
                gridline-color: #E5E7EB;
                selection-background-color: #EAF2FF;
                selection-color: #111827;
                font-size: 13px;
                font-weight: 650;
            }
            QTableWidget#historyTable::item {
                padding: 10px;
                border: none;
            }
            QTableWidget#historyTable::item:selected {
                background: #EAF2FF;
                color: #111827;
                border: none;
            }
            QTableWidget#historyTable::item:focus {
                outline: none;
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
            """
        )
        # 창을 먼저 표시한 뒤 목록을 구성한다. 원격 결제 행이 많아도 버튼을 누를 때
        # 창 자체가 늦게 열리는 현상을 막는다.
        self._show_loading_state()
        QTimer.singleShot(0, self.refresh)

    @staticmethod
    def _section_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("sectionTitle")
        return label

    def _selected_sale_id(self):
        selected_rows = self.sales_history_table.selectionModel().selectedRows()
        if not selected_rows:
            return None
        return self.sales_history_table.item(selected_rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)

    def _show_loading_state(self):
        self.sales_history_table.setRowCount(0)
        self.detail_items_table.setRowCount(0)
        self.detail_payments_table.setRowCount(0)
        self.sale_detail_label.setText("결제 내역을 준비하고 있습니다...")

    def defer_refresh(self):
        """창을 활성화한 뒤 목록을 갱신해 사용자 입력을 즉시 반영한다."""
        self._show_loading_state()
        QTimer.singleShot(0, self.refresh)

    def refresh(self):
        rows = self._recent_sales()
        self.local_sale_details.clear()
        # 목록을 채우는 동안 선택 신호가 반복 발생하지 않게 해 상세 DB 조회를 한 번으로 제한한다.
        with QSignalBlocker(self.sales_history_table):
            self.sales_history_table.clearContents()
            self.sales_history_table.setRowCount(len(rows))
            for row_idx, row in enumerate(rows):
                sale_id, pos_no, _display_no, sold_at, _total, paid_total, _methods = row
                date_text, time_text = self._split_sold_at(sold_at)
                values = [date_text, str(pos_no), time_text, money(paid_total)]
                for col_idx, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    item.setData(Qt.ItemDataRole.UserRole, sale_id)
                    self.sales_history_table.setItem(row_idx, col_idx, item)

        if rows:
            self.sales_history_table.selectRow(0)
            self._show_selected_sale_detail()
        else:
            self.sale_detail_label.setText("저장된 결제 내역이 없습니다.")
            self.detail_items_table.setRowCount(0)
            self.detail_payments_table.setRowCount(0)

    def _refresh_from_source(self):
        if self._uses_remote_payment_history():
            self.remote_payment_rows = fetch_remote_payment_rows(
                self.payment_lookup_sheet_name
            )
        self.refresh()

    def _recent_sales(self):
        rows = []
        if self._uses_remote_payment_history():
            rows.extend(self._recent_remote_sales())
        rows.extend(self._recent_local_sales())
        return sorted(rows, key=lambda row: str(row[3]), reverse=True)[:100]

    def _recent_local_sales(self):
        date_filter = self.date_filter_input.text().strip()
        pos_filter = self.pos_filter_input.text().strip()
        receipt_filter = self.receipt_filter_input.text().strip()
        where_parts = []
        params = []
        if date_filter:
            normalized_date = self._normalize_date_filter(date_filter)
            if normalized_date is None:
                return []
            where_parts.append("DATE(s.sold_at) = DATE(?)")
            params.append(normalized_date)
        else:
            where_parts.append("DATE(s.sold_at) = DATE('now', 'localtime')")
        if pos_filter:
            where_parts.append("s.register_name LIKE ?")
            params.append(f"%{pos_filter}%")
        if receipt_filter:
            where_parts.append(
                """
                (
                    SELECT COUNT(*)
                    FROM sales s2
                    WHERE DATE(s2.sold_at) = DATE(s.sold_at)
                      AND s2.id <= s.id
                ) = ?
                """
            )
            params.append(int(receipt_filter) if receipt_filter.isdigit() else -1)
        if self.store_name:
            where_parts.append("s.store_name = ?")
            params.append(self.store_name)
        where_sql = "WHERE " + " AND ".join(where_parts) if where_parts else ""
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(
                f"""
                SELECT
                    s.id,
                    s.register_name,
                    (
                        SELECT COUNT(*)
                        FROM sales s2
                        WHERE DATE(s2.sold_at) = DATE(s.sold_at)
                          AND s2.id <= s.id
                    ) AS display_no,
                    s.sold_at,
                    s.total,
                    s.paid_total,
                    COALESCE(GROUP_CONCAT(p.method || ':' || p.amount, '|'), '')
                FROM sales s
                LEFT JOIN sale_payments p ON p.sale_id = s.id
                {where_sql}
                GROUP BY s.id
                ORDER BY s.id DESC
                LIMIT 30
                """,
                params,
            ).fetchall()

    def _uses_remote_payment_history(self) -> bool:
        return str(self.payment_lookup_sheet_name or "").strip().startswith("http")

    def _recent_remote_sales(self):
        self.remote_sales = {}
        rows = self._remote_payment_rows()
        date_filter = self._normalize_date_filter(self.date_filter_input.text().strip())
        if date_filter is None:
            return []
        if not date_filter:
            date_filter = self._today_text()
        pos_filter = self.pos_filter_input.text().strip()
        receipt_filter = self.receipt_filter_input.text().strip()
        grouped = {}
        for row in rows:
            padded = _normalize_payment_row(row)
            store = padded[PAYMENT_COLUMN_INDEX["store"]].strip()
            date_text = self._normalize_date_filter(padded[PAYMENT_COLUMN_INDEX["date"]])
            pos_text = padded[PAYMENT_COLUMN_INDEX["pos"]].strip()
            receipt = padded[PAYMENT_COLUMN_INDEX["receipt"]].strip()
            time_text = padded[PAYMENT_COLUMN_INDEX["time"]].strip()
            if self.store_name and store != self.store_name:
                continue
            if date_filter and date_text != date_filter:
                continue
            if pos_filter and pos_filter not in pos_text:
                continue
            if receipt_filter and receipt != receipt_filter:
                continue
            key = f"{date_text}|{pos_text}|{receipt}|{time_text}"
            grouped.setdefault(
                key,
                {
                    "date": date_text,
                    "pos": pos_text,
                    "receipt": receipt,
                    "time": time_text,
                    "rows": [],
                },
            )["rows"].append(padded)

        result = []
        for key, sale in grouped.items():
            sale_rows = sale["rows"]
            paid_total = self._remote_payment_total(sale_rows)
            line_total = sum(
                self._parse_money(row[PAYMENT_COLUMN_INDEX["total"]])
                for row in sale_rows
            )
            methods = self._remote_payment_summary(sale_rows)
            self.remote_sales[key] = sale
            result.append(
                (
                    key,
                    sale["pos"],
                    sale["receipt"],
                    f"{sale['date']} {sale['time']}",
                    line_total,
                    paid_total,
                    methods,
                )
            )
        return sorted(result, key=lambda row: str(row[3]), reverse=True)[:100]

    def _remote_payment_rows(self):
        if not self.remote_payment_rows:
            self.remote_payment_rows = fetch_remote_payment_rows(
                self.payment_lookup_sheet_name
            )
        return self.remote_payment_rows

    def _normalize_date_filter(self, text: str) -> str | None:
        digits = "".join(ch for ch in str(text or "") if ch.isdigit())
        if not digits:
            return ""
        if len(digits) != 8:
            return None
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"

    def _today_text(self) -> str:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT DATE('now', 'localtime')").fetchone()
        return str(row[0] or "")

    def _reset_filters(self):
        self.date_filter_input.clear()
        self.pos_filter_input.clear()
        self.receipt_filter_input.clear()
        self.refresh()

    def _format_payment_summary(self, raw_summary: str) -> str:
        if not raw_summary:
            return "-"

        parts = []
        for payment in raw_summary.split("|"):
            method, _, amount_text = payment.partition(":")
            try:
                amount = int(amount_text)
            except ValueError:
                amount = 0
            parts.append(f"{method} {money(amount)}")
        return " / ".join(parts)

    def _split_sold_at(self, sold_at: str) -> tuple[str, str]:
        date_text, _, time_text = str(sold_at or "").partition(" ")
        return date_text, time_text[:8] if time_text else ""

    def _show_selected_sale_detail(self):
        sale_id = self._selected_sale_id()
        if sale_id is None:
            return
        if isinstance(sale_id, str) and sale_id in self.remote_sales:
            self._show_remote_sale_detail(sale_id)
            return

        cached_detail = self.local_sale_details.get(sale_id)
        if cached_detail is None:
            with sqlite3.connect(self.db_path) as conn:
                sale = conn.execute(
                """
                SELECT
                    s.sold_at,
                    s.subtotal,
                    s.discount,
                    s.total,
                    s.paid_total,
                    s.change_amount,
                    s.status,
                    (
                        SELECT COUNT(*)
                        FROM sales s2
                        WHERE DATE(s2.sold_at) = DATE(s.sold_at)
                          AND s2.id <= s.id
                    ) AS display_no
                FROM sales s
                WHERE s.id = ?
                """,
                (sale_id,),
                ).fetchone()
                items = conn.execute(
                """
                SELECT item_no, name, color, size, qty, COALESCE(NULLIF(normal_price, 0), price), discount_rate, price, total, note
                FROM sale_items
                WHERE sale_id = ?
                ORDER BY id
                """,
                (sale_id,),
                ).fetchall()
                payments = conn.execute(
                """
                SELECT method, amount
                FROM sale_payments
                WHERE sale_id = ?
                ORDER BY id
                """,
                (sale_id,),
                ).fetchall()
            cached_detail = (sale, items, payments)
            self.local_sale_details[sale_id] = cached_detail
        sale, items, payments = cached_detail

        if sale is None:
            self.sale_detail_label.setText("결제 내역을 찾을 수 없습니다.")
            return

        sold_at, subtotal, discount, total, paid_total, change_amount, status, display_no = sale
        self.sale_detail_label.setText(
            f"영수증 번호: {display_no}\n"
            f"상태: {status}\n"
            f"결제 일시: {sold_at}\n"
            f"소계: {money(subtotal)}\n"
            f"할인: -{money(discount)}\n"
            f"합계: {money(total)}\n"
            f"받은 금액: {money(paid_total)}\n"
            f"거스름/환불: {money(change_amount)}"
        )
        self._fill_detail_items(items)
        self._fill_detail_payments(payments)

    def _show_remote_sale_detail(self, sale_key: str):
        sale = self.remote_sales.get(sale_key)
        if not sale:
            self.sale_detail_label.setText("결제 내역을 찾을 수 없습니다.")
            self.detail_items_table.setRowCount(0)
            self.detail_payments_table.setRowCount(0)
            return
        rows = sale["rows"]
        subtotal = sum(
            self._parse_money(row[PAYMENT_COLUMN_INDEX["normal_price"]])
            * self._parse_money(row[PAYMENT_COLUMN_INDEX["qty"]])
            for row in rows
        )
        total = sum(
            self._parse_money(row[PAYMENT_COLUMN_INDEX["total"]])
            for row in rows
        )
        paid_total = self._remote_payment_total(rows)
        change_amount = sum(
            self._parse_money(row[PAYMENT_COLUMN_INDEX["change"]])
            for row in rows
        )
        self.sale_detail_label.setText(
            f"영수증 번호: {sale['receipt']}\n"
            f"POS 번호: {sale['pos']}\n"
            f"결제 일시: {sale['date']} {sale['time']}\n"
            f"소계: {money(subtotal)}\n"
            f"합계: {money(total)}\n"
            f"받은 금액: {money(paid_total)}\n"
            f"거스름/환불: {money(change_amount)}"
        )
        self._fill_detail_items(
            [
                (
                    row[PAYMENT_COLUMN_INDEX["item_no"]],
                    row[PAYMENT_COLUMN_INDEX["name"]],
                    row[PAYMENT_COLUMN_INDEX["color"]],
                    row[PAYMENT_COLUMN_INDEX["size"]],
                    row[PAYMENT_COLUMN_INDEX["qty"]],
                    self._parse_money(row[PAYMENT_COLUMN_INDEX["normal_price"]]),
                    self._parse_discount(row[PAYMENT_COLUMN_INDEX["discount_rate"]]),
                    self._parse_money(row[PAYMENT_COLUMN_INDEX["price"]]),
                    self._parse_money(row[PAYMENT_COLUMN_INDEX["total"]]),
                    row[PAYMENT_COLUMN_INDEX["note"]],
                )
                for row in rows
            ]
        )
        self._fill_detail_payments(self._remote_payments(rows))

    def _fill_detail_items(self, items):
        self.detail_items_table.setRowCount(len(items))
        for row_idx, row in enumerate(items):
            (
                item_no,
                name,
                color,
                size,
                qty,
                normal_price,
                discount_rate,
                price,
                line_total,
                note,
            ) = row
            product_text = f"{name}" + (f" / {color}" if color else "")
            values = [
                item_no,
                product_text,
                size,
                f"{qty}개",
                money(normal_price),
                discount_rate_text(float(discount_rate)) or "-",
                money(price),
                money(line_total),
            ]
            for col_idx, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(note or value))
                alignment = (
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
                    if col_idx == 1
                    else Qt.AlignmentFlag.AlignCenter
                )
                item.setTextAlignment(alignment)
                self.detail_items_table.setItem(row_idx, col_idx, item)

    def _fill_detail_payments(self, payments):
        self.detail_payments_table.setRowCount(len(payments))
        for row_idx, (method, amount) in enumerate(payments):
            method_item = QTableWidgetItem(str(method))
            amount_item = QTableWidgetItem(money(amount))
            method_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            amount_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.detail_payments_table.setItem(row_idx, 0, method_item)
            self.detail_payments_table.setItem(row_idx, 1, amount_item)

    def _import_selected_sale(self):
        sale_id = self._selected_sale_id()
        if sale_id is None:
            self.sale_detail_label.setText("가져올 결제 내역을 선택해주세요.")
            return
        if isinstance(sale_id, str) and sale_id in self.remote_sales:
            items = self._remote_sale_items(sale_id)
            payments = self._remote_payments(self.remote_sales[sale_id]["rows"])
            if self.import_callback is not None:
                self.import_callback(items, payments)
            self.accept()
            return

        items = self._sale_items(sale_id)
        if not items:
            self.sale_detail_label.setText("가져올 상품 내역이 없습니다.")
            return

        payments = self._sale_payments(sale_id)
        if self.import_callback is not None:
            self.import_callback(items, payments)
        self.accept()

    def _sale_items(self, sale_id: int):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(
                """
                SELECT category, name, item_no, color, size, qty, COALESCE(NULLIF(normal_price, 0), price), discount_rate, price,
                       COALESCE(NULLIF(transaction_type, ''), '판매')
                FROM sale_items
                WHERE sale_id = ?
                ORDER BY id
                """,
                (sale_id,),
            ).fetchall()

    def _remote_sale_items(self, sale_key: str):
        return [
            (
                row[PAYMENT_COLUMN_INDEX["category"]] or "일반",
                row[PAYMENT_COLUMN_INDEX["name"]],
                row[PAYMENT_COLUMN_INDEX["item_no"]],
                row[PAYMENT_COLUMN_INDEX["color"]],
                row[PAYMENT_COLUMN_INDEX["size"]],
                self._parse_money(row[PAYMENT_COLUMN_INDEX["qty"]]),
                self._parse_money(row[PAYMENT_COLUMN_INDEX["normal_price"]]),
                self._parse_discount(row[PAYMENT_COLUMN_INDEX["discount_rate"]]),
                self._parse_money(row[PAYMENT_COLUMN_INDEX["price"]]),
                row[PAYMENT_COLUMN_INDEX["transaction_type"]] or "판매",
            )
            for row in self.remote_sales[sale_key]["rows"]
        ]

    def _remote_payments(self, rows):
        if not rows:
            return []
        payment_columns = [
            ("카드", "card"),
            ("현금", "cash"),
            ("미펀칭", "unpunched"),
            ("계좌이체", "transfer"),
            ("GROW", "grow"),
            ("선펀칭", "prepunched"),
        ]
        payments = []
        for method, key in payment_columns:
            amount = sum(
                self._parse_money(row[PAYMENT_COLUMN_INDEX[key]])
                for row in rows
            )
            if amount:
                payments.append((method, amount))
        return payments

    def _remote_payment_total(self, rows) -> int:
        return sum(amount for _method, amount in self._remote_payments(rows))

    def _remote_payment_summary(self, rows) -> str:
        return "|".join(
            f"{method}:{amount}" for method, amount in self._remote_payments(rows)
        )

    def _parse_money(self, value) -> int:
        text = str(value or "").replace(",", "").replace("원", "").strip()
        if text in {"", "-", "."}:
            return 0
        try:
            return int(round(float(text)))
        except ValueError:
            return 0

    def _parse_discount(self, value) -> float:
        text = str(value or "").replace("%", "").strip()
        if not text:
            return 0.0
        try:
            return float(text)
        except ValueError:
            return 0.0

    def _sale_payments(self, sale_id: int):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(
                """
                SELECT method, amount
                FROM sale_payments
                WHERE sale_id = ?
                ORDER BY id
                """,
                (sale_id,),
            ).fetchall()


class ShipmentHistoryWindow(QDialog):
    TABS = ["OT", "KS", "RB", "WS", "ONLINE", "WY", "B", "P", "KR", "기타"]

    def __init__(self, db_path: Path, import_callback=None, parent=None, tabs=None):
        super().__init__(parent)
        self.db_path = db_path
        self.import_callback = import_callback
        self.tabs = list(tabs or self.TABS)
        self.current_tab = self.tabs[0] if self.tabs else "OT"
        self.product_rows = []
        self.setWindowTitle("출고 내역")
        self.resize(940, 640)
        self.setMinimumSize(780, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("출고 내역")
        title.setObjectName("historyTitle")
        import_selected_button = QPushButton("선택 POS 반영")
        import_selected_button.setObjectName("primaryButton")
        import_selected_button.setCursor(Qt.CursorShape.PointingHandCursor)
        import_selected_button.clicked.connect(self._import_selected_products)
        import_all_button = QPushButton("전체 POS 반영")
        import_all_button.setObjectName("primaryButton")
        import_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        import_all_button.clicked.connect(self._import_all_products)
        refresh_button = QPushButton("새로고침")
        refresh_button.setObjectName("ghostButton")
        refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_button.clicked.connect(self.refresh)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(import_selected_button)
        header.addWidget(import_all_button)
        header.addWidget(refresh_button)
        root.addLayout(header)

        tab_row = QHBoxLayout()
        tab_row.setSpacing(8)
        self.tab_buttons = {}
        for tab_name in self.tabs:
            button = QPushButton(tab_name)
            button.setObjectName("tabButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, name=tab_name: self.set_tab(name)
            )
            self.tab_buttons[tab_name] = button
            tab_row.addWidget(button)
        tab_row.addStretch(1)
        root.addLayout(tab_row)

        self.product_table = QTableWidget(0, 8)
        self.product_table.setObjectName("historyTable")
        self.product_table.setHorizontalHeaderLabels(
            ["확정 시간", "운송장", "주문번호", "품번", "상품명", "컬러", "사이즈", "수량"]
        )
        self.product_table.verticalHeader().setVisible(False)
        header_view = self.product_table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        self.product_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.product_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.product_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.product_table.itemSelectionChanged.connect(self._show_selection_summary)
        root.addWidget(self.product_table, 1)

        self.detail_label = QLabel("출고 상품 리스트가 바로 표시됩니다.")
        self.detail_label.setObjectName("historyDetail")
        self.detail_label.setWordWrap(True)
        self.detail_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self.detail_label)

        self.setStyleSheet(
            """
            QDialog {
                background: #F3F6FA;
            }
            QLabel#historyTitle {
                color: #111827;
                font-size: 24px;
                font-weight: 950;
            }
            QLabel#sectionTitle {
                color: #111827;
                font-size: 18px;
                font-weight: 900;
            }
            QLabel#historyDetail {
                background: #FFFFFF;
                color: #374151;
                border: 1px solid #E5E7EB;
                border-radius: 14px;
                padding: 14px;
                font-size: 13px;
                font-weight: 650;
            }
            QPushButton#ghostButton {
                background: #F2F4F7;
                color: #374151;
                border: 1px solid #D0D5DD;
                border-radius: 14px;
                padding: 9px 12px;
                font-weight: 800;
            }
            QPushButton#primaryButton {
                background: #2563EB;
                color: white;
                border: none;
                border-radius: 14px;
                padding: 9px 14px;
                font-weight: 900;
            }
            QPushButton#tabButton {
                background: #FFFFFF;
                color: #344054;
                border: 1px solid #D0D5DD;
                border-radius: 14px;
                padding: 8px 18px;
                font-weight: 900;
            }
            QPushButton#tabButton:checked {
                background: #2563EB;
                color: #FFFFFF;
                border-color: #2563EB;
            }
            QTableWidget#historyTable {
                background: #FFFFFF;
                border: 1px solid #E5E7EB;
                border-radius: 18px;
                outline: 0;
                gridline-color: #E5E7EB;
                selection-background-color: #EAF2FF;
                selection-color: #111827;
                font-size: 13px;
                font-weight: 650;
            }
            QTableWidget#historyTable::item {
                padding: 10px;
                border: none;
            }
            QTableWidget#historyTable::item:selected {
                background: #EAF2FF;
                color: #111827;
                border: none;
            }
            QTableWidget#historyTable::item:focus {
                outline: none;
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
            """
        )
        self.set_tab(self.current_tab)

    def set_tab(self, tab_name: str):
        self.current_tab = tab_name
        for name, button in self.tab_buttons.items():
            button.setChecked(name == tab_name)
        self.refresh()

    def refresh(self):
        if not self.db_path.exists():
            self.product_rows = []
            self.product_table.setRowCount(0)
            self.detail_label.setText(
                f"온라인 출고 DB를 찾을 수 없습니다.\n{self.db_path}"
            )
            return

        self.product_rows = self._confirmed_products(self.current_tab)
        self.product_table.setRowCount(len(self.product_rows))
        for row_idx, row in enumerate(self.product_rows):
            (
                completed_at,
                tracking_number,
                order_number,
                item_no,
                name,
                color,
                size,
                quantity,
            ) = row
            values = [
                self._format_datetime(completed_at),
                tracking_number,
                order_number or "-",
                item_no,
                name or "-",
                color or "-",
                size or "-",
                f"{int(quantity):,}",
            ]
            for col_idx, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setData(Qt.ItemDataRole.UserRole, row_idx)
                self.product_table.setItem(row_idx, col_idx, item)

        if self.product_rows:
            self._show_selection_summary()
        else:
            self.detail_label.setText(
                f"{self.current_tab} 출고 내역이 없습니다."
            )

    def _selected_row_indexes(self):
        return sorted(
            index.row()
            for index in self.product_table.selectionModel().selectedRows()
            if 0 <= index.row() < len(self.product_rows)
        )

    def _confirmed_products(self, tab_name: str):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(
                """
                SELECT
                    COALESCE(s.completed_at, s.saved_at) AS confirmed_at,
                    s.tracking_number,
                    COALESCE(NULLIF(p.order_number, ''), '') AS order_number,
                    p.item_no,
                    p.name,
                    p.color,
                    p.size,
                    COUNT(*) AS quantity
                FROM shipments s
                JOIN shipment_products p ON p.shipment_id = s.id
                WHERE s.tab_name = ?
                  AND s.status = 'final'
                GROUP BY
                    s.id,
                    confirmed_at,
                    s.tracking_number,
                    p.order_number,
                    p.item_no,
                    p.name,
                    p.color,
                    p.size
                ORDER BY confirmed_at DESC, s.id DESC, MIN(p.sequence), MIN(p.id)
                LIMIT 100
                """,
                (tab_name,),
            ).fetchall()

    def _show_selection_summary(self):
        selected_rows = self._selected_row_indexes()
        if selected_rows:
            total_qty = sum(int(self.product_rows[row][7]) for row in selected_rows)
            self.detail_label.setText(
                f"선택 상품 {len(selected_rows):,}행 / 수량 {total_qty:,}개"
            )
            return

        total_qty = sum(int(row[7]) for row in self.product_rows)
        self.detail_label.setText(
            f"{self.current_tab} 출고 상품 "
            f"{len(self.product_rows):,}행 / 수량 {total_qty:,}개"
        )

    def _import_selected_products(self):
        if not self.product_rows:
            self.detail_label.setText(f"POS에 반영할 {self.current_tab} 출고 내역이 없습니다.")
            return
        self._import_rows(range(len(self.product_rows)))

    def _import_all_products(self):
        all_items = []
        for tab_name in self.tabs:
            for row in self._confirmed_products(tab_name):
                all_items.append(
                    (
                        tab_name,
                        row[1],
                        row[2],
                        row[3],
                        row[4],
                        row[5],
                        row[6],
                        row[7],
                    )
                )
        if not all_items:
            self.detail_label.setText("POS에 반영할 출고 내역이 없습니다.")
            return
        if self.import_callback is not None:
            self.import_callback(all_items)
        self.accept()

    def _import_rows(self, row_indexes):
        items = [
            (
                self.current_tab,
                self.product_rows[row][1],
                self.product_rows[row][2],
                self.product_rows[row][3],
                self.product_rows[row][4],
                self.product_rows[row][5],
                self.product_rows[row][6],
                self.product_rows[row][7],
            )
            for row in row_indexes
        ]
        if self.import_callback is not None:
            self.import_callback(items)
        self.accept()

    def _format_datetime(self, value: str) -> str:
        if not value:
            return ""
        return value.replace("T", " ")[:19]


class HeldCartWindow(QDialog):
    def __init__(self, db_path: Path, import_callback=None, parent=None):
        super().__init__(parent)
        self.db_path = db_path
        self.import_callback = import_callback
        self.rows = []
        self.setWindowTitle("보관 내역")
        self.resize(820, 560)
        self.setMinimumSize(700, 480)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("보관 내역")
        title.setObjectName("historyTitle")
        import_button = QPushButton("장바구니 반영")
        import_button.setObjectName("primaryButton")
        import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        import_button.clicked.connect(self._import_selected_hold)
        delete_button = QPushButton("삭제")
        delete_button.setObjectName("ghostButton")
        delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        delete_button.clicked.connect(self._delete_selected_hold)
        refresh_button = QPushButton("새로고침")
        refresh_button.setObjectName("ghostButton")
        refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_button.clicked.connect(self.refresh)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(import_button)
        header.addWidget(delete_button)
        header.addWidget(refresh_button)
        root.addLayout(header)

        self.table = QTableWidget(0, 4)
        self.table.setObjectName("historyTable")
        self.table.setHorizontalHeaderLabels(["보관 시간", "상품", "수량", "금액"])
        self.table.verticalHeader().setVisible(False)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._show_selected_detail)
        root.addWidget(self.table, 1)

        self.detail_label = QLabel("보관 내역을 선택하면 상품 상세가 표로 표시됩니다.")
        self.detail_label.setObjectName("historyDetail")
        self.detail_label.setWordWrap(True)
        self.detail_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self.detail_label)

        self.detail_table = QTableWidget(0, 9)
        self.detail_table.setObjectName("historyTable")
        self.detail_table.setHorizontalHeaderLabels(
            ["결제", "구분", "품번", "상품명", "컬러", "사이즈", "수량", "판매가", "금액"]
        )
        self.detail_table.verticalHeader().setVisible(False)
        detail_header = self.detail_table.horizontalHeader()
        detail_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        detail_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        detail_header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        detail_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        detail_header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        detail_header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        detail_header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        detail_header.setSectionResizeMode(7, QHeaderView.ResizeMode.ResizeToContents)
        detail_header.setSectionResizeMode(8, QHeaderView.ResizeMode.ResizeToContents)
        self.detail_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.detail_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.detail_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.detail_table, 1)

        self.setStyleSheet(
            """
            QDialog { background: #F3F6FA; }
            QLabel#historyTitle {
                color: #111827;
                font-size: 24px;
                font-weight: 950;
            }
            QLabel#historyDetail {
                background: #FFFFFF;
                color: #374151;
                border: 1px solid #E5E7EB;
                border-radius: 14px;
                padding: 14px;
                font-size: 13px;
                font-weight: 650;
            }
            QPushButton#ghostButton {
                background: #F2F4F7;
                color: #374151;
                border: 1px solid #D0D5DD;
                border-radius: 14px;
                padding: 9px 12px;
                font-weight: 800;
            }
            QPushButton#primaryButton {
                background: #2563EB;
                color: white;
                border: none;
                border-radius: 14px;
                padding: 9px 14px;
                font-weight: 900;
            }
            QTableWidget#historyTable {
                background: #FFFFFF;
                border: 1px solid #E5E7EB;
                border-radius: 18px;
                outline: 0;
                gridline-color: #E5E7EB;
                selection-background-color: #EAF2FF;
                selection-color: #111827;
                font-size: 13px;
                font-weight: 650;
            }
            QTableWidget#historyTable::item {
                border: none;
            }
            QTableWidget#historyTable::item:selected {
                background: #EAF2FF;
                color: #111827;
                border: none;
            }
            QTableWidget#historyTable::item:focus {
                outline: none;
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
            """
        )
        self.refresh()

    def refresh(self):
        self.rows = self._hold_rows()
        self.table.setRowCount(len(self.rows))
        for row_idx, row in enumerate(self.rows):
            hold_id, held_at, item_count, total_qty, total_amount = row
            values = [
                held_at,
                f"{item_count:,}행",
                f"{total_qty:,}개",
                money(total_amount),
            ]
            for col_idx, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setData(Qt.ItemDataRole.UserRole, hold_id)
                self.table.setItem(row_idx, col_idx, item)
        if self.rows:
            self.table.selectRow(0)
            self._show_selected_detail()
        else:
            self.detail_label.setText("보관된 장바구니 내역이 없습니다.")
            self.detail_table.setRowCount(0)

    def _selected_hold_id(self):
        selected_rows = self.table.selectionModel().selectedRows()
        if not selected_rows:
            return None
        return self.table.item(selected_rows[0].row(), 0).data(Qt.ItemDataRole.UserRole)

    def _hold_rows(self):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(
                """
                SELECT id, held_at, item_count, total_qty, total_amount
                FROM held_carts
                ORDER BY id DESC
                LIMIT 100
                """
            ).fetchall()

    def _hold_items(self, hold_id: int):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(
                """
                SELECT category, COALESCE(NULLIF(transaction_type, ''), '판매'), item_no, name, color, size, qty, normal_price,
                       price, discount_rate, note, checked
                FROM held_cart_items
                WHERE hold_id = ?
                ORDER BY id
                """,
                (hold_id,),
            ).fetchall()

    def _show_selected_detail(self):
        hold_id = self._selected_hold_id()
        if hold_id is None:
            return
        rows = self._hold_items(hold_id)
        self.detail_table.setRowCount(len(rows))
        total_qty = 0
        total_amount = 0
        for row_idx, row in enumerate(rows):
            category, transaction_type, item_no, name, color, size, qty, normal_price, price, discount_rate, note, checked = row
            checked_text = "결제" if checked else "미선택"
            line_total = int(qty) * int(price)
            total_qty += int(qty)
            total_amount += line_total
            values = [
                checked_text,
                category or "",
                item_no or "",
                name or "",
                color or "",
                size or "",
                f"{int(qty):,}",
                money(int(price)),
                money(line_total),
            ]
            for col_idx, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.detail_table.setItem(row_idx, col_idx, item)
        if rows:
            self.detail_label.setText(
                f"선택 보관 내역: {len(rows):,}행 / 수량 {total_qty:,}개 / 금액 {money(total_amount)}"
            )
        else:
            self.detail_label.setText("상품 내역이 없습니다.")

    def _import_selected_hold(self):
        hold_id = self._selected_hold_id()
        if hold_id is None:
            self.detail_label.setText("장바구니에 반영할 보관 내역을 선택해 주세요.")
            return
        items = self._hold_items(hold_id)
        if self.import_callback is not None:
            self.import_callback(items)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM held_cart_items WHERE hold_id = ?", (hold_id,))
            conn.execute("DELETE FROM held_carts WHERE id = ?", (hold_id,))
        self.accept()

    def _delete_selected_hold(self):
        hold_id = self._selected_hold_id()
        if hold_id is None:
            return
        answer = QMessageBox.question(
            self,
            "보관 삭제",
            "선택한 보관 내역을 삭제할까요?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM held_cart_items WHERE hold_id = ?", (hold_id,))
            conn.execute("DELETE FROM held_carts WHERE id = ?", (hold_id,))
        self.refresh()
