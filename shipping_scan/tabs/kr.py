from PySide6.QtWidgets import QHeaderView

from ..config import KR_OUTBOUND_URL
from ..data_sources import parse_kr_outbound
from ..scan_tab import ScanTab
from .base import TabConfig


class KRScanTab(ScanTab):
    """KR 출고 내역을 오늘 날짜/매장 기준으로 가져와 스캔한다."""

    OUTBOUND_HEADERS = [
        "순번",
        "주문번호",
        "운송장번호",
        "품번",
        "사이즈",
        "출고 수량",
        "스캔 수량",
        "상태",
    ]
    OUTBOUND_URL = KR_OUTBOUND_URL
    OUTBOUND_SOURCE_NAME = "KR"
    OUTBOUND_IMPORT_TEXT = "KR 가져오기"
    UPLOAD_INCLUDE_ORDER_NUMBER = True

    def parse_outbound_csv(self, csv_text):
        return parse_kr_outbound(
            csv_text,
            self.product_index,
            target_store=self.target_store,
        )

    def configure_outbound_header(self, header):
        header.setMinimumSectionSize(38)
        for column in range(len(self.OUTBOUND_HEADERS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self._fit_kr_outbound_columns()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "outbound_items", None) is not None and hasattr(
            self,
            "product_table",
        ):
            self.adjust_outbound_columns(force=True)

    def adjust_outbound_columns(self, force=False):
        if not force and not self._outbound_columns_need_fit:
            return
        self._fit_kr_outbound_columns()
        self._outbound_columns_need_fit = False

    def _fit_kr_outbound_columns(self):
        self._fit_outbound_columns()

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
                "운송장번호": outbound_item.tracking_number,
                "품번": outbound_item.item_no,
                "사이즈": outbound_item.size,
                "출고 수량": str(remaining_qty),
                "스캔 수량": str(scanned_qty),
                "상태": status,
            },
        )


CONFIG = TabConfig(name="KR", tab_class=KRScanTab, uses_outbound_plan=True)
