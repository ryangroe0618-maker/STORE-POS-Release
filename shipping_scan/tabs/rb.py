from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHeaderView, QLabel, QLineEdit

from ..data_sources import clean_text, normalize_match_text
from ..models import ScannedProduct
from ..scan_tab import ScanTab
from .base import TabConfig


class RBScanTab(ScanTab):
    """RB는 운송장 아래에서 주문번호 1건당 바코드 1개를 스캔한다."""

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
        self.scan_layout.setContentsMargins(20, 18, 20, 18)
        self.scan_layout.setSpacing(8)
        self.current_box.layout().setContentsMargins(15, 11, 15, 11)
        self.current_box.layout().setSpacing(3)
        self.current_box.setMinimumHeight(84)
        self.last_product_box.layout().setContentsMargins(15, 11, 15, 11)
        self.last_product_box.layout().setSpacing(3)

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
        if self._order_is_complete(order_number):
            self._scan_error(f"이미 스캔 완료된 주문번호입니다.\n{order_number}")
            self.order_input.setFocus()
            return

        self.current_order_number = order_number
        self._refresh_screen()
        self.product_input.setFocus()

    def _order_scanned_products(self, order_number):
        normalized = normalize_match_text(order_number)
        if not self.current_shipment:
            return []
        return [
            scanned
            for scanned in self.current_shipment.products
            if normalize_match_text(scanned.order_number) == normalized
        ]

    def _order_is_complete(self, order_number):
        return bool(self._order_scanned_products(order_number))

    def _order_already_registered(self, order_number):
        existing = normalize_match_text(order_number)
        return any(
            normalize_match_text(scanned.order_number) == existing
            for scanned in self.current_shipment.products
        ) if self.current_shipment else False

    def validate_product_for_scan(self, product):
        if not self.current_order_number:
            self._scan_error("주문번호를 먼저 스캔해 주세요.")
            self.order_input.setFocus()
            return False
        if self._order_already_registered(self.current_order_number):
            self._scan_error(
                f"주문번호 {self.current_order_number}는 이미 바코드가 등록되었습니다."
            )
            self.order_input.setFocus()
            return False
        return True

    def create_scanned_product(self, product):
        return ScannedProduct(
            product=product,
            order_number=self.current_order_number,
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
        self.step_badge.setText("3단계  제품 바코드 스캔")
        self.current_status_label.setText(
            f"주문번호 {self.current_order_number} | 바코드 1개를 스캔해 주세요."
        )

    def focus_after_product_scan(self):
        completed_order = self.current_order_number
        self.current_order_number = ""
        self.product_input.clear()
        self._refresh_screen()
        self._status(
            f"주문번호 {completed_order} 바코드 스캔 완료. "
            "다음 주문번호를 스캔하세요."
        )
        self.order_input.clear()
        self.order_input.setEnabled(True)
        self.order_input.setFocus()
        QTimer.singleShot(0, self.order_input.setFocus)

    def _finish_shipment(self):
        super()._finish_shipment()
        if not self.current_shipment:
            self.current_order_number = ""
            self.order_input.clear()
            self.tracking_input.setFocus()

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


CONFIG = TabConfig(
    name="RB",
    tab_class=RBScanTab,
)
