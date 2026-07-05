from ..scan_tab import ScanTab
from .base import TabConfig

from PySide6.QtWidgets import QHeaderView

from ..models import Shipment


class OnlineScanTab(ScanTab):
    """ONLINE 전용 기능을 추가하는 확장 지점."""

    DIRECT_SCAN_TABS = {"ONLINE", "WY"}

    PRODUCT_HEADERS = [
        "순번",
        "운송장",
        "품번",
        "사이즈",
        "수량",
        "상태",
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.tab_name not in self.DIRECT_SCAN_TABS:
            return
        self.tracking_label.hide()
        self.tracking_input.hide()
        self.step_badge.setText("1단계  제품 바코드 스캔")
        self.current_tracking_label.setText(self.tab_name)
        self.current_status_label.setText("제품 바코드를 바로 스캔해 주세요.")
        self.product_input.setEnabled(True)
        self.product_input.setFocus()

    def refresh_scan_input_state(self, has_shipment):
        if self.tab_name not in self.DIRECT_SCAN_TABS:
            return super().refresh_scan_input_state(has_shipment)
        self.product_input.setEnabled(True)

    def focus_scan_input(self):
        if self.tab_name not in self.DIRECT_SCAN_TABS:
            return super().focus_scan_input()
        self.product_input.setFocus()

    def _scan_product(self):
        if self.tab_name in self.DIRECT_SCAN_TABS and not self.current_shipment:
            self.current_shipment = Shipment(
                tracking_number=self.tab_name,
                tab_name=self.tab_name,
            )
        super()._scan_product()

    def _finish_shipment(self):
        super()._finish_shipment()
        if self.tab_name in self.DIRECT_SCAN_TABS:
            self.product_input.setFocus()

    def _reset_current_shipment(self):
        super()._reset_current_shipment()
        if self.tab_name in self.DIRECT_SCAN_TABS:
            self.product_input.setFocus()

    def _refresh_screen(self):
        super()._refresh_screen()
        if self.tab_name in self.DIRECT_SCAN_TABS:
            self.step_badge.setText("1단계  제품 바코드 스캔")
            self.current_tracking_label.setText(self.tab_name)
            if not self.current_shipment:
                self.current_status_label.setText(
                    "제품 바코드를 바로 스캔해 주세요."
                )

    def configure_product_header(self, header):
        header.setMinimumSectionSize(65)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(0, 62)
        self.product_table.setColumnWidth(2, 130)
        self.product_table.setColumnWidth(3, 105)
        self.product_table.setColumnWidth(4, 70)
        self.product_table.setColumnWidth(5, 90)

    def product_row_values(self, row, scanned):
        product = scanned.product
        tracking_number = (
            self.current_shipment.tracking_number
            if self.current_shipment
            else ""
        )
        return [
            str(row + 1),
            tracking_number,
            product.item_no,
            product.size,
            "1",
            "스캔 완료",
        ]

    def product_center_columns(self):
        return set(range(len(self.PRODUCT_HEADERS)))


CONFIG = TabConfig(name="ONLINE", tab_class=OnlineScanTab)
