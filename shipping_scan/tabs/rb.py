from collections import defaultdict
from datetime import date

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHeaderView, QLabel, QLineEdit

from ..config import BUYMA_OUTBOUND_URL
from ..data_sources import (
    clean_text,
    normalize_match_text,
    parse_buyma_outbound,
)
from ..models import ScannedProduct
from ..scan_tab import ScanTab
from .base import TabConfig


class RBScanTab(ScanTab):
    """RB는 BUYMA 출고 목록의 주문번호/품번/사이즈 수량을 기준으로 스캔한다."""

    OUTBOUND_HEADERS = [
        "순번",
        "주문번호",
        "품번",
        "사이즈",
        "출고 수량",
        "스캔 수량",
        "상태",
    ]
    OUTBOUND_URL = BUYMA_OUTBOUND_URL
    OUTBOUND_SOURCE_NAME = "BUYMA"
    OUTBOUND_IMPORT_TEXT = "RB 가져오기"
    UPLOAD_INCLUDE_ORDER_NUMBER = True

    PRODUCT_HEADERS = [
        "순번",
        "주문번호",
        "품번",
        "사이즈",
        "출고 수량",
        "스캔 수량",
        "상태",
    ]

    def __init__(self, *args, **kwargs):
        self.current_order_number = ""
        super().__init__(*args, **kwargs)
        self.scan_layout.setContentsMargins(18, 16, 18, 16)
        self.scan_layout.setSpacing(8)
        self.current_box.layout().setContentsMargins(14, 10, 14, 10)
        self.current_box.layout().setSpacing(4)
        self.current_box.setMinimumHeight(78)
        self.last_product_box.layout().setContentsMargins(14, 10, 14, 10)
        self.last_product_box.layout().setSpacing(4)
        self.last_product_box.setMinimumHeight(78)
        self.last_product_name.setStyleSheet("font-size: 13px; line-height: 16px;")
        self.last_product_detail.setStyleSheet("font-size: 11px; line-height: 14px;")

    def build_extra_scan_fields(self, scan_layout):
        order_label = QLabel("주문번호")
        order_label.setObjectName("fieldLabel")
        self.order_input = QLineEdit()
        self.order_input.setObjectName("scanInput")
        self.order_input.setPlaceholderText("주문번호를 스캔하세요")
        self.order_input.setClearButtonEnabled(True)
        self.order_input.returnPressed.connect(self._start_order)
        scan_layout.addWidget(order_label)
        scan_layout.addWidget(self.order_input)

    def _start_order(self):
        order_number = clean_text(self.order_input.text())
        self.order_input.clear()
        if not self.current_shipment:
            self._scan_error("먼저 운송장 번호를 스캔해 주세요.")
            self.tracking_input.setFocus()
            return
        if not order_number:
            self._scan_error("주문번호를 입력해 주세요.")
            self.order_input.setFocus()
            return

        order_items = self._order_items(order_number)
        if not order_items:
            self._scan_error(
                f"오늘 RB 출고 목록에 없는 주문번호입니다.\n{order_number}"
            )
            self.order_input.setFocus()
            return
        if self._order_is_complete(order_number):
            self._scan_error(f"이미 스캔 완료된 주문번호입니다.\n{order_number}")
            self.order_input.setFocus()
            return

        self.current_order_number = order_number
        self._refresh_screen()
        self.product_input.setFocus()

    def _order_items(self, order_number):
        normalized = normalize_match_text(order_number)
        return [
            item
            for item in self.outbound_items or []
            if normalize_match_text(item.order_number) == normalized
        ]

    def _order_scanned_products(self, order_number):
        normalized = normalize_match_text(order_number)
        if not self.current_shipment:
            return []
        return [
            scanned
            for scanned in self.current_shipment.products
            if normalize_match_text(scanned.order_number) == normalized
        ]

    def _order_scanned_count(self, order_number):
        return len(self._order_scanned_products(order_number))

    def _next_outbound_item_for_product(self, product):
        """현재 스캔 중인 주문 안에서만 같은 품번·사이즈를 찾는다."""
        product_key = self._outbound_product_key(product.item_no, product.size)
        order_key = normalize_match_text(self.current_order_number)
        finalized_counts, current_counts = self._outbound_progress_counts()
        for outbound_item in self.outbound_item_map.get(product_key, []):
            if normalize_match_text(outbound_item.order_number) != order_key:
                continue
            if self._outbound_cancel_key(outbound_item) in self.cancelled_outbound_notes:
                continue
            match_key = self._outbound_match_key(outbound_item)
            finalized_qty = finalized_counts.get(match_key, 0)
            scanned_qty = current_counts.get(match_key, 0)
            if finalized_qty < outbound_item.planned_qty and scanned_qty < (
                outbound_item.planned_qty - finalized_qty
            ):
                return outbound_item
        return None

    def _order_remaining_counts(self, order_number):
        normalized_order = normalize_match_text(order_number)
        planned_counts = defaultdict(int)
        for item in self._order_items(order_number):
            key = (
                normalize_match_text(item.item_no),
                normalize_match_text(item.size),
            )
            planned_counts[key] += item.planned_qty

        exclude_shipment_id = (
            self.current_shipment.shipment_id
            if self.current_shipment
            else None
        )
        registered_counts = self._outbound_progress_cache.get(exclude_shipment_id)
        if registered_counts is None:
            registered_counts = self.repository.product_order_counts_for_day(
                self.tab_name,
                date.today(),
                exclude_shipment_id=exclude_shipment_id,
            )
            self._outbound_progress_cache[exclude_shipment_id] = registered_counts
        return {
            key: max(
                planned_qty
                - registered_counts.get(
                    (normalized_order, key[0], key[1]),
                    0,
                ),
                0,
            )
            for key, planned_qty in planned_counts.items()
        }

    def _order_is_complete(self, order_number):
        remaining_counts = self._order_remaining_counts(order_number)
        if not remaining_counts:
            return False

        scanned_counts = defaultdict(int)
        for scanned in self._order_scanned_products(order_number):
            key = (
                normalize_match_text(scanned.product.item_no),
                normalize_match_text(scanned.product.size),
            )
            scanned_counts[key] += 1

        return all(
            scanned_counts[key] == remaining_qty
            for key, remaining_qty in remaining_counts.items()
        ) and all(key in remaining_counts for key in scanned_counts)

    def _displayed_order_is_complete(self, order_number):
        normalized_order = normalize_match_text(order_number)
        matched_rows = 0
        for row in range(self.product_table.rowCount()):
            order_item = self.product_table.item(row, 1)
            planned_item = self.product_table.item(row, 4)
            scanned_item = self.product_table.item(row, 5)
            if not order_item or not planned_item or not scanned_item:
                continue
            if normalize_match_text(order_item.text()) != normalized_order:
                continue

            matched_rows += 1
            try:
                planned_qty = int(planned_item.text().replace(",", ""))
                scanned_qty = int(scanned_item.text().replace(",", ""))
            except ValueError:
                return False
            if planned_qty <= 0 or scanned_qty != planned_qty:
                return False

        return matched_rows > 0

    def validate_product_for_scan(self, product):
        if not self.current_order_number:
            self._scan_error("주문번호를 먼저 스캔해 주세요.")
            self.order_input.setFocus()
            return False

        key = (
            normalize_match_text(product.item_no),
            normalize_match_text(product.size),
        )
        planned_qty = self._order_remaining_counts(
            self.current_order_number
        ).get(key, 0)
        if planned_qty <= 0:
            self._scan_error(
                f"주문번호 {self.current_order_number}의 상품이 아닙니다.\n"
                f"{product.item_no} / {product.size}"
            )
            self.product_input.setFocus()
            return False

        scanned_qty = sum(
            1
            for scanned in self._order_scanned_products(
                self.current_order_number
            )
            if (
                normalize_match_text(scanned.product.item_no),
                normalize_match_text(scanned.product.size),
            )
            == key
        )
        if scanned_qty >= planned_qty:
            self._scan_error(
                f"주문번호 {self.current_order_number}의 해당 상품 수량을 "
                "모두 스캔했습니다."
            )
            self.product_input.setFocus()
            return False
        return True

    def create_scanned_product(self, product):
        return ScannedProduct(
            product=product,
            order_number=self.current_order_number,
        )

    def create_scanned_product_for_outbound(self, outbound_item):
        return ScannedProduct(
            product=outbound_item.product,
            order_number=outbound_item.order_number,
        )

    def _scanned_matches_outbound(self, scanned, outbound_item):
        return (
            normalize_match_text(scanned.order_number),
            normalize_match_text(scanned.product.item_no),
            normalize_match_text(scanned.product.size),
        ) == (
            normalize_match_text(outbound_item.order_number),
            normalize_match_text(outbound_item.item_no),
            normalize_match_text(outbound_item.size),
        )

    def refresh_scan_input_state(self, has_shipment):
        self.order_input.setEnabled(has_shipment)
        self.product_input.setEnabled(
            has_shipment and bool(self.current_order_number)
        )
        if not has_shipment:
            self.current_order_number = ""
            self.order_input.clear()

    def focus_after_shipment_start(self):
        self.current_order_number = ""
        self.order_input.setFocus()

    def focus_scan_input(self):
        if not self.current_shipment:
            self.tracking_input.setFocus()
        elif not self.current_order_number:
            self.order_input.setFocus()
        else:
            self.product_input.setFocus()

    def _refresh_screen(self):
        super()._refresh_screen()
        if not self.current_shipment:
            self.step_badge.setText("1단계  운송장 스캔")
            return
        if not self.current_order_number:
            self.step_badge.setText("2단계  주문번호 스캔")
            self.current_status_label.setText(
                "운송장 확인 완료. 주문번호를 스캔해 주세요."
            )
            return
        order_items = self._order_items(self.current_order_number)
        planned_qty = sum(item.planned_qty for item in order_items)
        scanned_qty = self._order_scanned_count(self.current_order_number)
        self.step_badge.setText("3단계  제품 바코드 스캔")
        self.current_status_label.setText(
            f"주문번호 {self.current_order_number} | "
            f"스캔 {scanned_qty}/{planned_qty}개"
        )

    def focus_after_product_scan(self):
        if (
            self._displayed_order_is_complete(self.current_order_number)
            or self._order_is_complete(self.current_order_number)
        ):
            completed_order = self.current_order_number
            self.current_order_number = ""
            self.product_input.clear()
            self._refresh_screen()
            self._status(
                f"주문번호 {completed_order} 스캔 완료. "
                "다음 주문번호를 스캔하세요."
            )
            self.order_input.clear()
            self.order_input.setEnabled(True)
            self.order_input.setFocus()
            QTimer.singleShot(0, self.order_input.setFocus)
            return
        self.product_input.setFocus()

    def _finish_shipment(self):
        super()._finish_shipment()
        if not self.current_shipment:
            self.current_order_number = ""
            self.order_input.clear()
            self.tracking_input.setFocus()

    def parse_outbound_csv(self, csv_text):
        return parse_buyma_outbound(
            csv_text,
            self.product_index,
            target_store=self.target_store,
        )

    def configure_product_header(self, header):
        header.setMinimumSectionSize(38)
        for column in range(len(self.PRODUCT_HEADERS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(0, 44)
        self.product_table.setColumnWidth(1, 170)
        self.product_table.setColumnWidth(2, 144)
        self.product_table.setColumnWidth(3, 100)
        self.product_table.setColumnWidth(4, 82)
        self.product_table.setColumnWidth(5, 82)
        self.product_table.setColumnWidth(6, 74)

    def product_row_values(self, row, scanned):
        product = scanned.product
        return [
            str(row + 1),
            scanned.order_number,
            product.item_no,
            product.size,
            "1",
            "1",
            "확정 대기",
        ]

    def product_center_columns(self):
        return set(range(len(self.PRODUCT_HEADERS)))

    def outbound_row_values(
        self,
        outbound_item,
        remaining_qty,
        scanned_qty,
        status,
    ):
        return self._outbound_values_for_headers(
            outbound_item,
            {
                "순번": "",
                "주문번호": outbound_item.order_number,
                "품번": outbound_item.item_no,
                "사이즈": outbound_item.size,
                "출고 수량": str(remaining_qty),
                "스캔 수량": str(scanned_qty),
                "상태": status,
            },
        )


CONFIG = TabConfig(
    name="RB",
    tab_class=RBScanTab,
    uses_outbound_plan=True,
)
