from PySide6.QtWidgets import QHeaderView, QLabel, QLineEdit

from .base import TabConfig
from .online import OnlineScanTab


class EtcScanTab(OnlineScanTab):
    """기타 전용 스캔 탭."""

    PRODUCT_HEADERS = [
        "순번",
        "구분",
        "운송장",
        "품번",
        "사이즈",
        "수량",
        "상태",
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scan_layout.setContentsMargins(18, 14, 18, 14)
        self.scan_layout.setSpacing(7)
        self.current_box.layout().setContentsMargins(14, 9, 14, 9)
        self.current_box.layout().setSpacing(2)
        self.current_box.setMinimumHeight(72)
        self.last_product_box.layout().setContentsMargins(14, 9, 14, 9)
        self.last_product_box.layout().setSpacing(2)

    def build_before_tracking_fields(self, scan_layout):
        category_label = QLabel("구분")
        category_label.setObjectName("fieldLabel")
        self.category_input = QLineEdit()
        self.category_input.setObjectName("scanInput")
        self.category_input.setPlaceholderText("구분을 입력하세요")
        self.category_input.setClearButtonEnabled(True)
        self.category_input.returnPressed.connect(self._focus_tracking_after_category)
        scan_layout.addWidget(category_label)
        scan_layout.addWidget(self.category_input)

    def _focus_tracking_after_category(self):
        if not self.category_input.text().strip():
            self._status("구분을 먼저 입력해 주세요.", True)
            self.category_input.setFocus()
            return
        self.tracking_input.setFocus()

    def prepare_shipment_start(self, shipment):
        category = self.category_input.text().strip()
        if not category:
            self._status("구분을 입력해야 운송장을 시작할 수 있습니다.", True)
            self.category_input.setFocus()
            return False
        shipment.note = category
        return True

    def focus_scan_input(self):
        if self.current_shipment:
            self.product_input.setFocus()
        elif not self.category_input.text().strip():
            self.category_input.setFocus()
        else:
            self.tracking_input.setFocus()

    def focus_after_shipment_start(self):
        self.product_input.setFocus()

    def _refresh_screen(self):
        super()._refresh_screen()
        if self.current_shipment:
            self.step_badge.setText("3단계  제품 바코드 스캔")
            return
        if self.category_input.text().strip():
            self.step_badge.setText("2단계  운송장 스캔")
            self.current_status_label.setText("운송장 번호를 스캔해 주세요.")
        else:
            self.step_badge.setText("1단계  구분 입력")
            self.current_status_label.setText("구분을 먼저 입력해 주세요.")

    def _reset_current_shipment(self):
        super()._reset_current_shipment()
        if not self.current_shipment:
            self.category_input.clear()
            self.category_input.setFocus()

    def _finish_shipment(self):
        super()._finish_shipment()
        if not self.current_shipment:
            self.category_input.clear()
            self.category_input.setFocus()

    def configure_product_header(self, header):
        header.setMinimumSectionSize(65)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.product_table.setColumnWidth(0, 62)
        self.product_table.setColumnWidth(1, 110)
        self.product_table.setColumnWidth(3, 130)
        self.product_table.setColumnWidth(4, 105)
        self.product_table.setColumnWidth(5, 70)
        self.product_table.setColumnWidth(6, 90)

    def product_row_values(self, row, scanned):
        product = scanned.product
        tracking_number = (
            self.current_shipment.tracking_number
            if self.current_shipment
            else ""
        )
        category = self.current_shipment.note if self.current_shipment else ""
        return [
            str(row + 1),
            category,
            tracking_number,
            product.item_no,
            product.size,
            "1",
            "스캔 완료",
        ]

    def history_headers(self):
        return ["상태", "구분", "운송장", "상품"]

    def configure_history_header(self, header):
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.history_table.setColumnWidth(0, 64)
        self.history_table.setColumnWidth(1, 58)
        self.history_table.setColumnWidth(3, 56)

    def history_row_values(self, shipment):
        return [
            "출고 확정" if shipment.status == "final" else "등록",
            shipment.note,
            shipment.tracking_number,
            f"{len(shipment.products)}개",
        ]

    def history_tracking_column(self):
        return 2


CONFIG = TabConfig(name="기타", tab_class=EtcScanTab)
