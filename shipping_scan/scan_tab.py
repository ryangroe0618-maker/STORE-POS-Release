from copy import deepcopy
from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .config import (
    OUTBOUND_SHEET_NAME,
    OUTBOUND_SPREADSHEET_ID,
    OUTBOUND_WEB_APP_URL,
    POIZON_OUTBOUND_URL,
)
from .data_sources import (
    clean_text,
    fetch_csv_text,
    format_price,
    normalize_barcode,
    normalize_match_text,
    parse_poizon_outbound,
)
from .dialogs import CancelNoteDialog, ShipmentDetailDialog
from .models import OutboundItem, ProductInfo, ScannedProduct, Shipment
from .repository import ShipmentRepository
from .uploader import upload_confirmed_shipments


class ScanTab(QWidget):
    stats_changed = Signal()
    status_changed = Signal(str, bool)
    OUTBOUND_URL = POIZON_OUTBOUND_URL
    OUTBOUND_SOURCE_NAME = "POIZON"
    OUTBOUND_IMPORT_TEXT = "OT 가져오기"
    UPLOAD_WEB_APP_URL = OUTBOUND_WEB_APP_URL
    UPLOAD_SPREADSHEET_ID = OUTBOUND_SPREADSHEET_ID
    UPLOAD_SHEET_NAME = OUTBOUND_SHEET_NAME
    UPLOAD_INCLUDE_ORDER_NUMBER = False

    PRODUCT_HEADERS = [
        "순번",
        "스캔 시간",
        "바코드",
        "품번",
        "상품명",
        "컬러",
        "사이즈",
        "최초가",
    ]
    OUTBOUND_HEADERS = [
        "순번",
        "주문번호",
        "품번",
        "EU 사이즈",
        "사이즈",
        "출고 수량",
        "스캔 수량",
        "상태",
    ]

    def __init__(
        self,
        tab_name: str,
        product_index: dict[str, ProductInfo],
        repository: ShipmentRepository,
        outbound_items: list[OutboundItem] | None = None,
        target_store: str = "스퀘어원",
        upload_web_app_url: str | None = None,
        upload_spreadsheet_id: str | None = None,
        upload_sheet_name: str | None = None,
        upload_append: bool = False,
        outbound_source_name: str | None = None,
        outbound_import_text: str | None = None,
    ):
        super().__init__()
        self.tab_name = tab_name
        self.product_index = product_index
        self.product_code_index = self._build_product_code_index()
        self._last_product_lookup_error = ""
        self.repository = repository
        self.target_store = target_store
        self.upload_web_app_url = upload_web_app_url or self.UPLOAD_WEB_APP_URL
        self.upload_spreadsheet_id = (
            upload_spreadsheet_id or self.UPLOAD_SPREADSHEET_ID
        )
        self.upload_sheet_name = upload_sheet_name or self.UPLOAD_SHEET_NAME
        self.upload_append = upload_append
        self.outbound_source_name = outbound_source_name or self.OUTBOUND_SOURCE_NAME
        self.outbound_import_text = outbound_import_text or self.OUTBOUND_IMPORT_TEXT
        if self._uses_outbound_store_column():
            self.OUTBOUND_HEADERS = self._headers_with_outbound_store_column()
        self.outbound_items = outbound_items
        self._apply_grow_outbound_store_codes()
        self.cancelled_outbound_notes: dict[tuple, str] = {}
        self.cancelled_outbound_items: dict[tuple, OutboundItem] = {}
        self.confirmed_cancelled_outbound_notes: dict[tuple, str] = {}
        self.confirmed_cancelled_outbound_items: dict[tuple, OutboundItem] = {}
        self.outbound_item_map: dict[tuple[str, str], list[OutboundItem]] = {}
        self._rebuild_outbound_item_map()
        self._load_persisted_outbound_cancellations()
        self._outbound_progress_cache: dict[
            int | None,
            dict[tuple[str, str, str], int],
        ] = {}
        self._outbound_columns_need_fit = True
        self.visible_outbound_items: list[OutboundItem] = []
        self.visible_outbound_rows: list[tuple[OutboundItem, int, int]] = []
        self._updating_product_table = False
        self.current_shipment: Shipment | None = None
        self.saved_shipments: list[Shipment] = []
        self.visible_history_shipments: list[Shipment] = []
        self.visible_history_entries: list[tuple[str, object]] = []
        self._skip_history_refresh_once = False

        self._build_ui()
        self._reload_saved_shipments()
        self._refresh_screen()

    def _rebuild_outbound_item_map(self) -> None:
        grouped = {}
        for item in self.outbound_items or []:
            key = (
                normalize_match_text(item.item_no),
                normalize_match_text(item.size),
            )
            grouped.setdefault(key, []).append(item)
        self.outbound_item_map = grouped

    def _build_product_code_index(self) -> dict[str, list[ProductInfo]]:
        grouped: dict[str, list[ProductInfo]] = {}
        for product in self.product_index.values():
            code = normalize_match_text(getattr(product, "code", ""))
            if not code:
                continue
            grouped.setdefault(code, []).append(product)
        return grouped

    def _load_persisted_outbound_cancellations(self) -> None:
        self.cancelled_outbound_notes.clear()
        self.cancelled_outbound_items.clear()
        self.confirmed_cancelled_outbound_notes.clear()
        self.confirmed_cancelled_outbound_items.clear()
        if self.outbound_items is None:
            return

        outbound_lookup = {
            self._outbound_cancel_key(item): item
            for item in self.outbound_items
        }
        for key, saved_item, note, status in (
            self.repository.list_outbound_cancellations(self.tab_name)
        ):
            outbound_item = outbound_lookup.get(key, saved_item)
            if status == "final":
                self.confirmed_cancelled_outbound_notes[key] = note
                self.confirmed_cancelled_outbound_items[key] = outbound_item
            else:
                self.cancelled_outbound_notes[key] = note
                self.cancelled_outbound_items[key] = outbound_item

    def _build_ui(self) -> None:
        body = QHBoxLayout(self)
        body.setContentsMargins(0, 14, 0, 0)
        body.setSpacing(14)

        scan_panel = QFrame()
        scan_panel.setObjectName("panel")
        scan_panel.setMinimumWidth(286)
        scan_panel.setMaximumWidth(326)
        scan_panel.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Expanding,
        )
        self.scan_layout = QVBoxLayout(scan_panel)
        self.scan_layout.setContentsMargins(18, 18, 18, 18)
        self.scan_layout.setSpacing(10)
        scan_layout = self.scan_layout

        scan_title = QLabel(f"{self.tab_name} 스캔 작업")
        scan_title.setObjectName("sectionTitle")
        scan_layout.addWidget(scan_title)

        self.step_badge = QLabel("1단계  운송장 스캔")
        self.step_badge.setObjectName("stepBadge")
        self.step_badge.setWordWrap(True)
        scan_layout.addWidget(self.step_badge)

        self.build_before_tracking_fields(scan_layout)

        self.tracking_label = QLabel("운송장 번호")
        self.tracking_label.setObjectName("fieldLabel")
        self.tracking_input = QLineEdit()
        self.tracking_input.setObjectName("scanInput")
        self.tracking_input.setPlaceholderText("운송장 바코드를 스캔하세요")
        self.tracking_input.setClearButtonEnabled(True)
        self.tracking_input.returnPressed.connect(self._start_shipment)
        scan_layout.addWidget(self.tracking_label)
        scan_layout.addWidget(self.tracking_input)

        self.build_extra_scan_fields(scan_layout)

        product_label = QLabel("제품 바코드")
        product_label.setObjectName("fieldLabel")
        self.product_input = QLineEdit()
        self.product_input.setObjectName("scanInput")
        self.product_input.setPlaceholderText("제품 바코드를 스캔하세요")
        self.product_input.setClearButtonEnabled(True)
        self.product_input.returnPressed.connect(self._scan_product)
        scan_layout.addWidget(product_label)
        scan_layout.addWidget(self.product_input)

        self.current_box = QFrame()
        self.current_box.setObjectName("currentBox")
        self.current_box.setMinimumHeight(82)
        current_layout = QVBoxLayout(self.current_box)
        current_layout.setContentsMargins(14, 11, 14, 11)
        current_layout.setSpacing(5)
        current_title = QLabel("현재 작업")
        current_title.setObjectName("smallLabel")
        self.current_tracking_label = QLabel("운송장 대기 중")
        self.current_tracking_label.setObjectName("trackingValue")
        self.current_tracking_label.setWordWrap(True)
        self.current_status_label = QLabel("운송장 번호를 먼저 스캔해 주세요.")
        self.current_status_label.setObjectName("mutedText")
        self.current_status_label.setWordWrap(True)
        current_layout.addWidget(current_title)
        current_layout.addWidget(self.current_tracking_label)
        current_layout.addWidget(self.current_status_label)
        scan_layout.addWidget(self.current_box)

        self.last_product_box = QFrame()
        self.last_product_box.setObjectName("productPreview")
        self.last_product_box.setMinimumHeight(82)
        last_layout = QVBoxLayout(self.last_product_box)
        last_layout.setContentsMargins(14, 11, 14, 11)
        last_layout.setSpacing(5)
        last_title = QLabel("마지막 스캔 제품")
        last_title.setObjectName("smallLabel")
        self.last_product_name = QLabel("아직 스캔된 제품이 없습니다.")
        self.last_product_name.setObjectName("productName")
        self.last_product_name.setWordWrap(True)
        self.last_product_detail = QLabel("")
        self.last_product_detail.setObjectName("mutedText")
        self.last_product_detail.setWordWrap(True)
        last_layout.addWidget(last_title)
        last_layout.addWidget(self.last_product_name)
        last_layout.addWidget(self.last_product_detail)
        scan_layout.addWidget(self.last_product_box)

        self.finish_button = QPushButton("출고 등록")
        self.finish_button.setObjectName("primaryButton")
        self.finish_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.finish_button.clicked.connect(self._finish_shipment)
        finish_button_wrap = QFrame()
        finish_button_wrap.setObjectName("finishButtonWrap")
        finish_button_layout = QVBoxLayout(finish_button_wrap)
        finish_button_layout.setContentsMargins(0, 14, 0, 0)
        finish_button_layout.setSpacing(0)
        finish_button_layout.addWidget(self.finish_button)
        scan_layout.addWidget(finish_button_wrap)

        action_row = QHBoxLayout()
        action_row.setSpacing(10)
        self.remove_button = QPushButton("선택 상품 삭제")
        self.remove_button.setObjectName("secondaryButton")
        self.remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_button.clicked.connect(self._remove_selected_product)
        reset_button = QPushButton("작업 초기화")
        reset_button.setObjectName("dangerButton")
        reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        reset_button.clicked.connect(self._reset_current_shipment)
        action_row.addWidget(self.remove_button)
        action_row.addWidget(reset_button)
        scan_layout.addLayout(action_row)
        scan_layout.addStretch(1)
        body.addWidget(scan_panel)

        detail_panel = QFrame()
        detail_panel.setObjectName("panel")
        detail_panel.setMinimumWidth(560)
        detail_panel.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(18, 18, 18, 18)
        detail_layout.setSpacing(12)

        detail_header = QHBoxLayout()
        detail_title_box = QVBoxLayout()
        detail_title_box.setSpacing(3)
        detail_title = QLabel("출고 내역")
        detail_title.setObjectName("sectionTitle")
        if self.outbound_items is not None:
            subtitle_text = (
                "" if self.outbound_items else "위 가져오기 버튼을 눌러 오늘 출고 내역을 불러오세요."
            )
        else:
            subtitle_text = "제품 바코드를 스캔하면 상세 정보가 표시됩니다."
        self.detail_subtitle = QLabel(subtitle_text)
        self.detail_subtitle.setObjectName("mutedText")
        self.detail_subtitle.setVisible(bool(subtitle_text))
        detail_title_box.addWidget(detail_title)
        detail_title_box.addWidget(self.detail_subtitle)
        detail_header.addLayout(detail_title_box)
        detail_header.addStretch(1)
        if self.outbound_items is not None:
            self.import_outbound_button = QPushButton(
                self.outbound_import_text
            )
            self.import_outbound_button.setObjectName("importButton")
            self.import_outbound_button.setCursor(
                Qt.CursorShape.PointingHandCursor
            )
            self.import_outbound_button.clicked.connect(
                self._reload_outbound
            )
            detail_header.addWidget(self.import_outbound_button)
            self.cancel_outbound_button = QPushButton("미출고 취소")
            self.cancel_outbound_button.setObjectName("cancelOutboundButton")
            self.cancel_outbound_button.setEnabled(False)
            self.cancel_outbound_button.clicked.connect(
                self._cancel_selected_outbound_item
            )
            detail_header.addWidget(self.cancel_outbound_button)
        detail_layout.addLayout(detail_header)

        table_headers = (
            self.OUTBOUND_HEADERS
            if self.outbound_items is not None
            else self.PRODUCT_HEADERS
        )
        self.product_table = QTableWidget(0, len(table_headers))
        self.product_table.setObjectName("dataTable")
        self.product_table.setStyleSheet(
            "QTableWidget { outline: 0; } "
            "QTableWidget::item:focus { outline: none; border: none; }"
        )
        self.product_table.setHorizontalHeaderLabels(table_headers)
        self.product_table.verticalHeader().setVisible(False)
        self.product_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.product_table.setWordWrap(False)
        self.product_table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.product_table.setHorizontalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        header = self.product_table.horizontalHeader()
        if self.outbound_items is not None:
            self.configure_outbound_header(header)
        else:
            self.configure_product_header(header)
        self.product_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.product_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        if self.outbound_items is not None:
            self.product_table.setEditTriggers(
                QAbstractItemView.EditTrigger.DoubleClicked
                | QAbstractItemView.EditTrigger.SelectedClicked
                | QAbstractItemView.EditTrigger.EditKeyPressed
            )
        else:
            self.product_table.setEditTriggers(
                QAbstractItemView.EditTrigger.NoEditTriggers
            )
        self.product_table.setAlternatingRowColors(True)
        self.product_table.itemSelectionChanged.connect(
            self._refresh_action_state
        )
        self.product_table.itemChanged.connect(
            self._handle_product_table_item_changed
        )
        detail_layout.addWidget(self.product_table, 1)

        if self.outbound_items is not None:
            outbound_summary = QFrame()
            outbound_summary.setObjectName("outboundSummary")
            outbound_summary_layout = QHBoxLayout(outbound_summary)
            outbound_summary_layout.setContentsMargins(18, 10, 18, 10)
            outbound_summary_layout.setSpacing(24)

            summary_title = QLabel("합계")
            summary_title.setObjectName("summaryTitle")
            outbound_summary_layout.addWidget(summary_title)
            outbound_summary_layout.addStretch(1)

            remaining_label = QLabel("출고 수량(남음)")
            remaining_label.setObjectName("summaryLabel")
            self.remaining_total_label = QLabel("0개")
            self.remaining_total_label.setObjectName("remainingTotal")
            outbound_summary_layout.addWidget(remaining_label)
            outbound_summary_layout.addWidget(self.remaining_total_label)

            scanned_label = QLabel("스캔 수량")
            scanned_label.setObjectName("summaryLabel")
            self.scanned_total_label = QLabel("0개")
            self.scanned_total_label.setObjectName("scannedTotal")
            outbound_summary_layout.addWidget(scanned_label)
            outbound_summary_layout.addWidget(self.scanned_total_label)
            detail_layout.addWidget(outbound_summary)

        body.addWidget(detail_panel, 1)

        history_panel = QFrame()
        history_panel.setObjectName("panel")
        history_panel.setMinimumWidth(346)
        history_panel.setMaximumWidth(410)
        history_panel.setSizePolicy(
            QSizePolicy.Policy.Preferred,
            QSizePolicy.Policy.Expanding,
        )
        history_layout = QVBoxLayout(history_panel)
        history_layout.setContentsMargins(18, 18, 18, 18)
        history_layout.setSpacing(12)

        history_header_layout = QHBoxLayout()
        history_title = QLabel("등록 내역")
        history_title.setObjectName("sectionTitle")
        self.confirm_history_button = QPushButton("출고 확정")
        self.confirm_history_button.setObjectName("primaryButton")
        self.confirm_history_button.setEnabled(False)
        self.confirm_history_button.clicked.connect(
            self._confirm_all_shipments
        )
        history_header_layout.addWidget(history_title)
        history_header_layout.addStretch(1)
        history_header_layout.addWidget(self.confirm_history_button)
        history_subtitle = QLabel(f"{self.tab_name} 출고 등록 및 확정 내역")
        history_subtitle.setObjectName("mutedText")
        history_layout.addLayout(history_header_layout)
        history_layout.addWidget(history_subtitle)

        history_headers = self.history_headers()
        self.history_table = QTableWidget(0, len(history_headers))
        self.history_table.setObjectName("historyTable")
        self.history_table.setStyleSheet(
            "QTableWidget { outline: 0; } "
            "QTableWidget::item:focus { outline: none; border: none; }"
        )
        self.history_table.setHorizontalHeaderLabels(history_headers)
        self.history_table.verticalHeader().setVisible(False)
        self.history_table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.history_table.setWordWrap(False)
        history_header = self.history_table.horizontalHeader()
        history_header.setMinimumSectionSize(46)
        self.configure_history_header(history_header)
        self.history_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.history_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.history_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.history_table.setAlternatingRowColors(True)
        self.history_table.cellDoubleClicked.connect(
            self._load_saved_shipment
        )
        self.history_table.itemSelectionChanged.connect(
            self._refresh_history_action_state
        )
        history_layout.addWidget(self.history_table, 1)

        self.edit_history_button = QPushButton("선택 내역 보기")
        self.edit_history_button.setObjectName("secondaryButton")
        self.edit_history_button.setEnabled(False)
        self.edit_history_button.clicked.connect(
            self._load_selected_shipment
        )
        history_layout.addWidget(self.edit_history_button)

        self.cancel_history_button = QPushButton("선택 출고 취소")
        self.cancel_history_button.setObjectName("dangerButton")
        self.cancel_history_button.setEnabled(False)
        self.cancel_history_button.clicked.connect(
            self._cancel_selected_shipment
        )
        history_layout.addWidget(self.cancel_history_button)

        history_note = QLabel(
            "행을 선택해 보기 버튼을 누르거나 더블클릭하세요.\n"
            "등록 내역을 출고 확정하면 스퀘어원 시트에 업로드됩니다."
        )
        history_note.setObjectName("historyNote")
        history_note.setWordWrap(True)
        history_layout.addWidget(history_note)
        body.addWidget(history_panel)

    def build_before_tracking_fields(self, scan_layout: QVBoxLayout) -> None:
        pass

    def build_extra_scan_fields(self, scan_layout: QVBoxLayout) -> None:
        pass

    def history_headers(self) -> list[str]:
        return ["상태", "번호", "내용"]

    def configure_history_header(self, header: QHeaderView) -> None:
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.history_table.setColumnWidth(0, 78)
        self.history_table.setColumnWidth(1, 138)

    def history_row_values(self, shipment: Shipment) -> list[str]:
        product_text = f"{len(shipment.products)}개"
        return [
            "출고 확정" if shipment.status == "final" else "등록",
            shipment.tracking_number,
            product_text,
        ]

    def cancelled_history_row_values(
        self,
        outbound_item: OutboundItem,
        note: str,
        confirmed: bool,
    ) -> list[str]:
        order_text = outbound_item.order_number or "-"
        product_text = f"{outbound_item.planned_qty:,}개"
        return [
            "취소 확정" if confirmed else "취소",
            order_text,
            product_text,
        ]

    def history_tracking_column(self) -> int:
        return 1

    def refresh_scan_input_state(self, has_shipment: bool) -> None:
        self.product_input.setEnabled(has_shipment)

    def focus_after_shipment_start(self) -> None:
        self.product_input.setFocus()

    def validate_product_for_scan(self, product: ProductInfo) -> bool:
        return True

    def create_scanned_product(self, product: ProductInfo) -> ScannedProduct:
        return ScannedProduct(product=product)

    def create_scanned_product_for_outbound(
        self,
        outbound_item: OutboundItem,
    ) -> ScannedProduct:
        return ScannedProduct(
            product=outbound_item.product,
            order_number=outbound_item.order_number,
        )

    def focus_after_product_scan(self) -> None:
        self.product_input.setFocus()

    def _set_detail_subtitle(self, text: str) -> None:
        self.detail_subtitle.setText(text)
        self.detail_subtitle.setVisible(bool(text))

    def configure_outbound_header(self, header: QHeaderView) -> None:
        header.setMinimumSectionSize(38)
        for column in range(len(self.OUTBOUND_HEADERS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self._fit_outbound_columns()

    def _uses_outbound_store_column(self) -> bool:
        return str(self.target_store or "").replace(" ", "").lower() == "그로우"

    def _headers_with_outbound_store_column(self) -> list[str]:
        headers = [
            header
            for header in self.OUTBOUND_HEADERS
            if header not in {"순번", "상태"}
        ]
        if "출고처" not in headers:
            headers.insert(0, "출고처")
        return headers

    def _grow_outbound_store_prefix(self) -> str:
        return str(self.tab_name or self.outbound_source_name or "").strip()

    def _apply_grow_outbound_store_codes(self) -> None:
        if not self._uses_outbound_store_column() or not self.outbound_items:
            return
        prefix = self._grow_outbound_store_prefix()
        if not prefix:
            return
        for item in self.outbound_items:
            store = str(item.store or "").strip()
            if store.startswith("DW-"):
                item.store = f"{prefix}-{store[3:]}"

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "outbound_items", None) is not None and hasattr(
            self,
            "product_table",
        ):
            self.adjust_outbound_columns(force=True)

    def adjust_outbound_columns(self, force: bool = False) -> None:
        if not force and not self._outbound_columns_need_fit:
            return
        self._fit_outbound_columns()
        self._outbound_columns_need_fit = False

    def _fit_outbound_columns(self) -> None:
        if self.product_table.columnCount() != len(self.OUTBOUND_HEADERS):
            return
        self.product_table.resizeColumnsToContents()
        minimum_widths = {
            "출고처": 104,
            "주문번호": 120,
            "운송장번호": 120,
            "품번": 110,
            "EU 사이즈": 72,
            "사이즈": 72,
            "출고 수량": 78,
            "스캔 수량": 78,
        }
        for column in range(len(self.OUTBOUND_HEADERS)):
            header = self.OUTBOUND_HEADERS[column]
            current_width = self.product_table.columnWidth(column)
            self.product_table.setColumnWidth(
                column,
                max(current_width + 12, minimum_widths.get(header, 64)),
            )
            self.product_table.horizontalHeader().setSectionResizeMode(
                column,
                QHeaderView.ResizeMode.Interactive,
            )

    def configure_product_header(self, header: QHeaderView) -> None:
        for column in [0, 1, 6, 7]:
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in [2, 3, 5]:
            header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.Interactive
            )
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.product_table.setColumnWidth(2, 145)
        self.product_table.setColumnWidth(3, 120)
        self.product_table.setColumnWidth(5, 105)

    def product_row_values(
        self,
        row: int,
        scanned: ScannedProduct,
    ) -> list[str]:
        product = scanned.product
        return [
            str(row + 1),
            scanned.scanned_at.strftime("%H:%M:%S"),
            product.barcode,
            product.item_no,
            product.name,
            product.color,
            product.size,
            format_price(product.price),
        ]

    def product_center_columns(self) -> set[int]:
        return {0, 1, 6, 7}

    def outbound_row_values(
        self,
        outbound_item: OutboundItem,
        remaining_qty: int,
        scanned_qty: int,
        status: str,
    ) -> list[str]:
        return self._outbound_values_for_headers(
            outbound_item,
            {
                "순번": "",
                "주문번호": outbound_item.order_number,
                "품번": outbound_item.item_no,
                "EU 사이즈": outbound_item.eu_size,
                "사이즈": outbound_item.size,
                "출고 수량": str(remaining_qty),
                "스캔 수량": str(scanned_qty),
                "상태": status,
            },
        )

    def _outbound_values_for_headers(
        self,
        outbound_item: OutboundItem,
        values_by_header: dict[str, str],
    ) -> list[str]:
        values_by_header = dict(values_by_header)
        values_by_header.setdefault("출고처", outbound_item.store or "")
        return [
            str(values_by_header.get(header, ""))
            for header in self.OUTBOUND_HEADERS
        ]

    def _outbound_match_key(
        self,
        outbound_item: OutboundItem,
    ) -> tuple[str, str, str]:
        return (
            normalize_match_text(outbound_item.order_number),
            normalize_match_text(outbound_item.item_no),
            normalize_match_text(outbound_item.size),
        )

    def _outbound_product_key(
        self,
        item_no: str,
        size: str,
    ) -> tuple[str, str]:
        return (
            normalize_match_text(item_no),
            normalize_match_text(size),
        )

    def _outbound_cancel_key(self, outbound_item: OutboundItem) -> tuple[str, str, str]:
        return (
            normalize_match_text(outbound_item.order_number),
            normalize_match_text(outbound_item.item_no),
            normalize_match_text(outbound_item.size),
        )

    def _outbound_scanned_column(self) -> int:
        return self.OUTBOUND_HEADERS.index("스캔 수량")

    def _scanned_matches_outbound(
        self,
        scanned: ScannedProduct,
        outbound_item: OutboundItem,
    ) -> bool:
        return (
            normalize_match_text(scanned.order_number),
            normalize_match_text(scanned.product.item_no),
            normalize_match_text(scanned.product.size),
        ) == self._outbound_match_key(outbound_item)

    def _handle_product_table_item_changed(
        self,
        item: QTableWidgetItem,
    ) -> None:
        if self._updating_product_table or self.outbound_items is None:
            return
        row = item.row()
        column = item.column()
        if not (0 <= row < len(self.visible_outbound_rows)):
            return

        outbound_item, remaining_qty, scanned_qty = self.visible_outbound_rows[row]
        if column != self._outbound_scanned_column():
            return
        text = item.text().replace(",", "").strip()
        try:
            target_qty = int(text)
        except ValueError:
            self._status("스캔 수량은 숫자로 입력해 주세요.", True)
            self._refresh_product_table()
            return
        self._set_outbound_scanned_qty(
            outbound_item,
            remaining_qty,
            scanned_qty,
            target_qty,
        )

    def _set_outbound_scanned_qty(
        self,
        outbound_item: OutboundItem,
        remaining_qty: int,
        scanned_qty: int,
        target_qty: int,
    ) -> None:
        if not self.current_shipment:
            self._status("운송장을 먼저 스캔한 뒤 스캔 수량을 수정해 주세요.", True)
            self._refresh_product_table()
            self.tracking_input.setFocus()
            return
        if outbound_item.product is None:
            self._status("제품 정보가 없어 스캔 수량을 수정할 수 없습니다.", True)
            self._refresh_product_table()
            return
        if target_qty < 0:
            self._status("스캔 수량은 0 이상으로 입력해 주세요.", True)
            self._refresh_product_table()
            return
        if target_qty > remaining_qty:
            self._status(
                f"스캔 수량은 남은 출고 수량 {remaining_qty:,}개를 넘을 수 없습니다.",
                True,
            )
            self._refresh_product_table()
            return

        diff = target_qty - scanned_qty
        if diff > 0:
            for _ in range(diff):
                self.current_shipment.products.append(
                    self.create_scanned_product_for_outbound(outbound_item)
                )
        elif diff < 0:
            remove_count = -diff
            for index in range(len(self.current_shipment.products) - 1, -1, -1):
                if remove_count <= 0:
                    break
                if self._scanned_matches_outbound(
                    self.current_shipment.products[index],
                    outbound_item,
                ):
                    del self.current_shipment.products[index]
                    remove_count -= 1

        self._status(
            f"{outbound_item.item_no} / {outbound_item.size} 스캔 수량을 "
            f"{target_qty:,}개로 수정했습니다."
        )
        self._refresh_screen()

    def focus_scan_input(self) -> None:
        if self.current_shipment:
            self.product_input.setFocus()
        else:
            self.tracking_input.setFocus()

    def parse_outbound_csv(self, csv_text: str) -> list[OutboundItem]:
        return parse_poizon_outbound(
            csv_text,
            self.product_index,
            target_store=self.target_store,
        )

    def _reload_outbound(self) -> None:
        self.import_outbound_button.setEnabled(False)
        self.import_outbound_button.setText("가져오는 중...")
        progress = QProgressDialog(
            f"{self.tab_name} 출고 리스트를 가져오고 있습니다.",
            "",
            0,
            3,
            self,
        )
        progress.setWindowTitle(f"{self.tab_name} 출고 리스트 가져오기")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setValue(0)
        progress.show()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()

        try:
            csv_text = fetch_csv_text(self.OUTBOUND_URL)
            progress.setLabelText(
                f"{self.tab_name} 출고 리스트를 정리하고 있습니다."
            )
            progress.setValue(1)
            QApplication.processEvents()

            outbound_items = self.parse_outbound_csv(csv_text)
            self.outbound_items = outbound_items
            self._apply_grow_outbound_store_codes()
            self._outbound_progress_cache.clear()
            self._outbound_columns_need_fit = True
            progress.setLabelText(
                f"{self.tab_name} 출고 리스트를 화면에 반영하고 있습니다."
            )
            progress.setValue(2)
            QApplication.processEvents()

            self._rebuild_outbound_item_map()
            self._load_persisted_outbound_cancellations()
            planned_qty = sum(item.planned_qty for item in outbound_items)
            self._set_detail_subtitle("")
            self._refresh_screen()
            self._status(
                f"{self.outbound_source_name} 출고 내역을 가져왔습니다: "
                f"{len(outbound_items):,}품목 / {planned_qty:,}개"
            )
        except Exception as exc:
            QMessageBox.warning(
                self,
                f"{self.outbound_source_name} 출고 가져오기 실패",
                f"{exc}\n\n인터넷 연결과 "
                f"{self.outbound_source_name} 출고 시트를 확인해 주세요.",
            )
            self._status(
                f"{self.outbound_source_name} 출고 내역을 가져오지 못했습니다.",
                True,
            )
        finally:
            progress.setValue(3)
            progress.close()
            QApplication.restoreOverrideCursor()
            self.import_outbound_button.setEnabled(True)
            self.import_outbound_button.setText(self.outbound_import_text)
            self.focus_scan_input()

    def total_product_count(self) -> int:
        saved_count = sum(
            len(shipment.products)
            for shipment in self.saved_shipments
        )
        current_count = (
            len(self.current_shipment.products)
            if self.current_shipment
            and self.current_shipment.shipment_id is None
            else 0
        )
        return saved_count + current_count

    def _start_shipment(self) -> None:
        tracking_number = clean_text(self.tracking_input.text())
        if not tracking_number:
            self._status("운송장 번호를 입력해 주세요.", True)
            self.tracking_input.setFocus()
            return

        if self.current_shipment and self.current_shipment.products:
            answer = QMessageBox.question(
                self,
                "새 운송장 시작",
                "완료하지 않은 상품 스캔 내역이 있습니다.\n"
                "새 운송장으로 변경할까요?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.tracking_input.clear()
                self.product_input.setFocus()
                return

        self.current_shipment = Shipment(
            tracking_number=tracking_number,
            tab_name=self.tab_name,
        )
        if not self.prepare_shipment_start(self.current_shipment):
            self.current_shipment = None
            return
        self.tracking_input.clear()
        self.product_input.clear()
        self._status(
            f"[{self.tab_name}] 운송장 확인 완료. 제품을 스캔하세요."
        )
        self._refresh_screen()
        self.focus_after_shipment_start()

    def _scan_product(self) -> None:
        raw_text = self.product_input.text()
        barcodes = self._extract_product_barcodes(raw_text)
        self.product_input.clear()

        if len(barcodes) > 1:
            self._scan_multiple_products(barcodes)
            return

        barcode = barcodes[0] if barcodes else ""
        self._scan_single_product(barcode)

    def _extract_product_barcodes(self, text: str) -> list[str]:
        parts = [
            normalize_barcode(part)
            for part in str(text or "").replace("\r", "\n").replace("\t", "\n").split()
        ]
        parts = [part for part in parts if part]
        if len(parts) > 1:
            return parts

        barcode = normalize_barcode(text)
        if not barcode:
            return []
        if barcode in self.product_index:
            return [barcode]

        compact_parts = self._split_compact_product_barcodes(barcode)
        if len(compact_parts) > 1:
            return compact_parts
        return [barcode]

    def _split_compact_product_barcodes(self, text: str) -> list[str]:
        if not text.isdigit():
            return []

        barcode_lengths = sorted(
            {
                len(barcode)
                for barcode in self.product_index
                if barcode and barcode.isdigit()
            },
            reverse=True,
        )
        if not barcode_lengths:
            return []

        result = []
        index = 0
        while index < len(text):
            matched = ""
            for length in barcode_lengths:
                candidate = text[index : index + length]
                if len(candidate) == length and candidate in self.product_index:
                    matched = candidate
                    break
            if not matched:
                return []
            result.append(matched)
            index += len(matched)
        return result

    def _scan_multiple_products(self, barcodes: list[str]) -> None:
        scanned_count = 0
        last_match_key = None
        for barcode in barcodes:
            ok, match_key = self._scan_single_product(
                barcode,
                refresh=False,
                announce=False,
            )
            if not ok:
                break
            scanned_count += 1
            last_match_key = match_key

        if scanned_count <= 0:
            return

        self._status(f"바코드 {scanned_count:,}개를 한번에 반영했습니다.")
        self._skip_history_refresh_once = True
        self._refresh_screen()
        if last_match_key is not None:
            self._focus_outbound_row(last_match_key)
        self.focus_after_product_scan()

    def _scan_single_product(
        self,
        barcode: str,
        refresh: bool = True,
        announce: bool = True,
    ) -> tuple[bool, tuple[str, str, str] | None]:
        if not self.current_shipment:
            self._scan_error("먼저 운송장 번호를 스캔해 주세요.")
            self.tracking_input.setFocus()
            return False, None
        if not barcode:
            self._scan_error("제품 바코드를 입력해 주세요.")
            self.product_input.setFocus()
            return False, None

        self._last_product_lookup_error = ""
        product = self._product_for_scan_input(barcode)
        if product is None:
            message = (
                self._last_product_lookup_error
                or f"제품 정보에 없는 바코드입니다.\n{barcode}"
            )
            self._scan_error(message)
            self.last_product_name.setText("미등록 바코드")
            self.last_product_detail.setText(barcode)
            self.product_input.setFocus()
            return False, None

        if not self.validate_product_for_scan(product):
            return False, None

        outbound_match_key = None
        if self.outbound_items is not None:
            outbound_item = self._next_outbound_item_for_product(product)
            if outbound_item is None:
                self._scan_error(
                    f"{self.outbound_source_name} {self.target_store} 출고 목록에 "
                    f"없는 제품입니다: "
                    f"{product.item_no} / {product.size}"
                )
                self.last_product_name.setText("출고 예정 없음")
                self.last_product_detail.setText(
                    f"{product.item_no} | {product.size} | {barcode}"
                )
                self.current_status_label.setText(
                    f"출고 예정 외 제품입니다: "
                    f"{product.item_no} / {product.size}"
                )
                self.current_status_label.setStyleSheet(
                    "color: #B42318; font-weight: 800;"
                )
                self.product_input.setFocus()
                return False, None

            finalized_counts, current_counts = self._outbound_progress_counts()
            match_key = self._outbound_match_key(outbound_item)
            outbound_match_key = match_key
            finalized_qty = finalized_counts.get(match_key, 0)
            remaining_qty = max(
                outbound_item.planned_qty - finalized_qty,
                0,
            )
            scanned_qty = current_counts.get(
                match_key,
                0,
            )
            if remaining_qty <= 0:
                self._scan_error(
                    f"이미 출고 확정된 제품입니다: "
                    f"{product.item_no} / {product.size}"
                )
                self.product_input.setFocus()
                return False, None
            if scanned_qty >= remaining_qty:
                self._scan_error(
                    f"남은 출고 수량을 모두 스캔한 제품입니다: "
                    f"{product.item_no} / {product.size}"
                )
                self.product_input.setFocus()
                return False, None

        if self.outbound_items is not None:
            self.current_shipment.products.append(
                self.create_scanned_product_for_outbound(outbound_item)
            )
        else:
            self.current_shipment.products.append(
                self.create_scanned_product(product)
            )
        if announce:
            self._status(
                f"{product.name or product.item_no} / {product.size} 스캔 완료"
            )
        if refresh:
            self._skip_history_refresh_once = True
            self._refresh_screen()
            if outbound_match_key is not None:
                self._focus_outbound_row(outbound_match_key)
            self.focus_after_product_scan()
        return True, outbound_match_key

    def _product_for_scan_input(self, value: str) -> ProductInfo | None:
        barcode = normalize_barcode(value)
        product = self.product_index.get(barcode)
        if product is not None:
            return product

        candidates = self.product_code_index.get(normalize_match_text(value), [])
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        if self.outbound_items is not None:
            for candidate in candidates:
                if self._next_outbound_item_for_product(candidate) is not None:
                    return candidate
        self._last_product_lookup_error = (
            "입력한 코드에 해당하는 상품이 여러 개입니다.\n"
            "제품 바코드로 스캔해 주세요."
        )
        return None

    def _next_outbound_item_for_product(
        self,
        product: ProductInfo,
    ) -> OutboundItem | None:
        product_key = self._outbound_product_key(product.item_no, product.size)
        candidates = self.outbound_item_map.get(product_key, [])
        if not candidates:
            return None

        finalized_counts, current_counts = self._outbound_progress_counts()
        for outbound_item in candidates:
            if (
                self._outbound_cancel_key(outbound_item)
                in self.cancelled_outbound_notes
            ):
                continue
            match_key = self._outbound_match_key(outbound_item)
            finalized_qty = finalized_counts.get(match_key, 0)
            remaining_qty = max(outbound_item.planned_qty - finalized_qty, 0)
            scanned_qty = current_counts.get(match_key, 0)
            if remaining_qty > 0 and scanned_qty < remaining_qty:
                return outbound_item
        return None

    def _outbound_progress_counts(
        self,
    ) -> tuple[
        dict[tuple[str, str, str], int],
        dict[tuple[str, str, str], int],
    ]:
        exclude_shipment_id = (
            self.current_shipment.shipment_id
            if self.current_shipment
            else None
        )
        finalized_counts = self._outbound_progress_cache.get(exclude_shipment_id)
        if finalized_counts is None:
            finalized_counts = self.repository.product_order_counts_for_day(
                self.tab_name,
                date.today(),
                exclude_shipment_id=exclude_shipment_id,
            )
            self._outbound_progress_cache[exclude_shipment_id] = finalized_counts
        current_counts: dict[tuple[str, str, str], int] = {}
        if self.current_shipment:
            for scanned in self.current_shipment.products:
                key = (
                    normalize_match_text(scanned.order_number),
                    normalize_match_text(scanned.product.item_no),
                    normalize_match_text(scanned.product.size),
                )
                current_counts[key] = current_counts.get(key, 0) + 1
        return finalized_counts, current_counts

    def _finish_shipment(self) -> None:
        if not self._validate_current_shipment():
            return

        finished = self.current_shipment
        if not self.prepare_shipment_for_finish(finished):
            return
        existing = self.repository.find_by_tracking(
            self.tab_name,
            finished.tracking_number,
            status="draft",
            exclude_shipment_id=finished.shipment_id,
        )
        added_count = len(finished.products)
        if existing:
            original_shipment_id = finished.shipment_id
            existing.products.extend(finished.products)
            finished = existing
            if (
                original_shipment_id is not None
                and original_shipment_id != existing.shipment_id
            ):
                self.repository.delete(original_shipment_id)

        shipment_id = self.repository.save(
            finished,
            self.tab_name,
            "draft",
        )
        self.current_shipment = None
        self._reload_saved_shipments()
        self._status(
            f"[{self.tab_name}] {finished.tracking_number} "
            f"{'기존 등록 내역에 합산' if existing else '출고 등록 완료'} "
            f"(추가 {added_count}개, 합계 {len(finished.products)}개)"
        )
        self._refresh_screen()
        self._select_history_shipment(shipment_id)
        self.tracking_input.setFocus()

    def prepare_shipment_start(self, shipment: Shipment) -> bool:
        return True

    def prepare_shipment_for_finish(self, shipment: Shipment) -> bool:
        return True

    def _validate_current_shipment(self) -> bool:
        if not self.current_shipment:
            self._status("저장할 운송장이 없습니다.", True)
            self.tracking_input.setFocus()
            return False
        if not self.current_shipment.products:
            self._status("제품을 한 개 이상 스캔해 주세요.", True)
            self.product_input.setFocus()
            return False
        return True

    def _reload_saved_shipments(self) -> None:
        self._outbound_progress_cache.clear()
        self.saved_shipments = self.repository.list_by_tab(self.tab_name)

    def _load_saved_shipment(self, row: int, _column: int) -> None:
        if row < 0 or row >= len(self.visible_history_entries):
            return
        entry_type, entry_value = self.visible_history_entries[row]
        if entry_type != "shipment":
            self._show_cancelled_outbound_detail(entry_type, entry_value)
            return

        selected = entry_value
        shipment = self.repository.load(
            selected.shipment_id
        )
        dialog = ShipmentDetailDialog(
            shipment,
            self.outbound_items,
            self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        self.repository.save(
            shipment,
            self.tab_name,
            shipment.status,
        )
        if (
            self.current_shipment
            and self.current_shipment.shipment_id == shipment.shipment_id
        ):
            self.current_shipment = None
        self._reload_saved_shipments()
        self._status(
            f"[{self.tab_name}] {shipment.tracking_number} 상품 삭제 반영 "
            f"({len(shipment.products)}개)"
        )
        self._refresh_screen()
        self.focus_scan_input()

    def _load_selected_shipment(self) -> None:
        self._load_saved_shipment(self.history_table.currentRow(), 0)

    def _show_cancelled_outbound_detail(self, entry_type: str, key: tuple) -> None:
        confirmed = entry_type == "cancel_final"
        notes = (
            self.confirmed_cancelled_outbound_notes
            if confirmed
            else self.cancelled_outbound_notes
        )
        items = (
            self.confirmed_cancelled_outbound_items
            if confirmed
            else self.cancelled_outbound_items
        )
        outbound_item = items.get(key)
        if outbound_item is None:
            return
        QMessageBox.information(
            self,
            "미출고 취소 내역",
            f"상태: {'취소 확정' if confirmed else '취소'}\n"
            f"주문번호: {outbound_item.order_number or '-'}\n"
            f"품번: {outbound_item.item_no}\n"
            f"EU 사이즈: {outbound_item.eu_size or '-'}\n"
            f"사이즈: {outbound_item.size}\n"
            f"비고: {notes.get(key, '')}",
        )

    def _select_history_shipment(self, shipment_id: int) -> None:
        for row, (entry_type, entry_value) in enumerate(self.visible_history_entries):
            if entry_type != "shipment":
                continue
            shipment = entry_value
            if shipment.shipment_id != shipment_id:
                continue
            self.history_table.selectRow(row)
            self.history_table.scrollToItem(
                self.history_table.item(row, self.history_tracking_column()),
                QAbstractItemView.ScrollHint.PositionAtCenter,
            )
            self._refresh_history_action_state()
            return

    def _cancel_selected_outbound_item(self) -> None:
        if self.outbound_items is None:
            return
        row = self.product_table.currentRow()
        if row < 0 or row >= len(self.visible_outbound_rows):
            return
        outbound_item, remaining_qty, scanned_qty = self.visible_outbound_rows[row]
        if scanned_qty >= remaining_qty:
            QMessageBox.information(
                self,
                "미출고 취소 불가",
                "선택한 출고 예정 품목은 이미 스캔 수량으로 처리되었습니다.",
            )
            return

        cancel_key = self._outbound_cancel_key(outbound_item)
        if cancel_key in self.confirmed_cancelled_outbound_notes:
            QMessageBox.information(
                self,
                "미출고 취소 확정",
                "선택한 품목은 이미 미출고 취소 확정된 내역입니다.",
            )
            return
        current_note = self.cancelled_outbound_notes.get(cancel_key, "")
        note, ok = CancelNoteDialog.get_note(
            self,
            "미출고 취소",
            (
                f"{outbound_item.item_no} / {outbound_item.size} 품목을 "
                "미출고 취소로 등록합니다. 사유를 남겨 주세요."
            ),
            current_note,
        )
        if not ok:
            return
        note = clean_text(note)

        self.cancelled_outbound_notes[cancel_key] = note
        self.cancelled_outbound_items[cancel_key] = outbound_item
        self.repository.save_outbound_cancellation(
            self.tab_name,
            cancel_key,
            outbound_item,
            note,
            status="pending",
        )
        self._status(
            f"{outbound_item.item_no} / {outbound_item.size} 미출고 취소 처리"
        )
        self._refresh_screen()

    def _cancelled_outbound_upload_items(self) -> list[tuple[OutboundItem, str]]:
        return [
            (self.cancelled_outbound_items[key], note)
            for key, note in self.cancelled_outbound_notes.items()
        ]

    def _finalize_cancelled_outbound_items(self) -> None:
        keys = list(self.cancelled_outbound_notes)
        self.repository.finalize_outbound_cancellations(self.tab_name, keys)
        for key, note in self.cancelled_outbound_notes.items():
            self.confirmed_cancelled_outbound_notes[key] = note
            self.confirmed_cancelled_outbound_items[key] = (
                self.cancelled_outbound_items[key]
            )
        self.cancelled_outbound_notes.clear()
        self.cancelled_outbound_items.clear()

    def _unhandled_outbound_items(self) -> list[tuple[OutboundItem, int]]:
        if self.outbound_items is None:
            return []
        finalized_counts, current_counts = self._outbound_progress_counts()
        finalized_remaining = dict(finalized_counts)
        current_remaining = dict(current_counts)
        unhandled = []
        for outbound_item in self.outbound_items:
            match_key = self._outbound_match_key(outbound_item)
            finalized_qty = min(
                finalized_remaining.get(match_key, 0),
                outbound_item.planned_qty,
            )
            finalized_remaining[match_key] = max(
                finalized_remaining.get(match_key, 0) - finalized_qty,
                0,
            )
            remaining_qty = max(outbound_item.planned_qty - finalized_qty, 0)
            current_qty = min(current_remaining.get(match_key, 0), remaining_qty)
            current_remaining[match_key] = max(
                current_remaining.get(match_key, 0) - current_qty,
                0,
            )
            cancel_key = self._outbound_cancel_key(outbound_item)
            if (
                cancel_key in self.cancelled_outbound_notes
                or cancel_key in self.confirmed_cancelled_outbound_notes
            ):
                continue
            missing_qty = remaining_qty - current_qty
            if missing_qty > 0:
                unhandled.append((outbound_item, missing_qty))
        return unhandled

    def _confirm_all_shipments(self) -> None:
        pending = [
            shipment
            for shipment in self.saved_shipments
            if shipment.status == "draft"
        ]
        cancelled_outbound_items = self._cancelled_outbound_upload_items()
        if not pending and not cancelled_outbound_items:
            self._status("출고 확정할 등록 내역이 없습니다.", True)
            return
        unhandled_items = self._unhandled_outbound_items()
        if unhandled_items:
            lines = []
            for item, missing_qty in unhandled_items[:10]:
                order_text = f"{item.order_number} / " if item.order_number else ""
                lines.append(
                    f"- {order_text}{item.item_no} / {item.size}: {missing_qty}개"
                )
            suffix = (
                f"\n외 {len(unhandled_items) - 10}건"
                if len(unhandled_items) > 10
                else ""
            )
            QMessageBox.warning(
                self,
                "출고 확정 불가",
                "출고 예정 목록에 아직 스캔 또는 미출고 취소 처리되지 않은 품목이 있습니다.\n\n"
                f"{chr(10).join(lines)}{suffix}\n\n"
                "실재고가 없어 출고하지 못한 품목은 출고 예정 행을 선택한 뒤 "
                "[미출고 취소]를 눌러 비고를 남겨 주세요.",
            )
            self._status("미처리 출고 예정 품목이 있어 출고 확정을 중단했습니다.", True)
            return
        total_products = sum(len(shipment.products) for shipment in pending)
        answer = QMessageBox.question(
            self,
            "전체 출고 확정",
            f"등록된 출고 내역 {len(pending)}건을 모두 확정할까요?\n"
            f"상품 {total_products}개와 미출고 취소 {len(cancelled_outbound_items)}건이 "
            f"{self.upload_sheet_name} 시트에 업로드됩니다.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        progress = QProgressDialog(
            "출고 확정 내역을 준비하고 있습니다.",
            "",
            0,
            3,
            self,
        )
        progress.setWindowTitle("출고 확정 진행")
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        progress.show()
        QApplication.processEvents()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            confirmed_by_tracking = {
                shipment.tracking_number: deepcopy(shipment)
                for shipment in self.saved_shipments
                if shipment.status == "final"
            }
            affected: dict[str, Shipment] = {}
            for original in pending:
                shipment = deepcopy(original)
                existing = confirmed_by_tracking.get(
                    shipment.tracking_number
                )
                if existing:
                    existing.products.extend(shipment.products)
                    affected[shipment.tracking_number] = existing
                else:
                    shipment.status = "final"
                    confirmed_by_tracking[shipment.tracking_number] = shipment
                    affected[shipment.tracking_number] = shipment

            progress.setLabelText(
                f"{self.upload_sheet_name} 시트에 업로드하고 있습니다."
            )
            progress.setValue(1)
            QApplication.processEvents()
            upload_confirmed_shipments(
                (
                    pending
                    if self.upload_append
                    else list(confirmed_by_tracking.values())
                ),
                self.outbound_items,
                web_app_url=self.upload_web_app_url,
                spreadsheet_id=self.upload_spreadsheet_id,
                sheet_name=self.upload_sheet_name,
                include_order_number=self.UPLOAD_INCLUDE_ORDER_NUMBER,
                append=self.upload_append,
                store_name=self.target_store,
                tab_name=self.tab_name,
                cancelled_outbound_items=cancelled_outbound_items,
            )

            progress.setLabelText("출고 확정 상태를 저장하고 있습니다.")
            progress.setValue(2)
            QApplication.processEvents()
            for shipment in pending:
                candidate = confirmed_by_tracking[shipment.tracking_number]
                if candidate.shipment_id != shipment.shipment_id:
                    self.repository.delete(shipment.shipment_id)
            for shipment in affected.values():
                self.repository.save(shipment, self.tab_name, "final")
        except Exception as exc:
            QMessageBox.warning(
                self,
                "출고 확정 실패",
                f"{exc}\n\n인터넷 연결과 스퀘어원 시트를 확인해 주세요.",
            )
            self._status("출고 확정 업로드에 실패했습니다.", True)
            return
        finally:
            QApplication.restoreOverrideCursor()
            progress.setValue(3)
            progress.close()

        self._reload_saved_shipments()
        self._finalize_cancelled_outbound_items()
        self._refresh_screen()
        QMessageBox.information(
            self,
            "출고 확정 완료",
            f"출고 내역 {len(pending)}건의 확정 및 업로드가 완료되었습니다.",
        )

    def _cancel_selected_shipment(self) -> None:
        row = self.history_table.currentRow()
        if row < 0 or row >= len(self.visible_history_entries):
            return
        entry_type, entry_value = self.visible_history_entries[row]
        if entry_type != "shipment":
            self._cancel_outbound_cancel_entry(entry_type, entry_value)
            return

        selected = entry_value
        was_final = selected.status == "final"
        answer = QMessageBox.question(
            self,
            "출고 취소",
            f"운송장 {selected.tracking_number}의 "
            f"{'출고 확정' if was_final else '출고 등록'}을 취소할까요?\n"
            f"상품 {len(selected.products)}개의 수량이 복구되고 "
            "해당 내역은 삭제됩니다.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        if (
            self.current_shipment
            and self.current_shipment.shipment_id == selected.shipment_id
        ):
            self.current_shipment = None

        if was_final and not self.upload_append:
            remaining_confirmed = [
                shipment
                for shipment in self.saved_shipments
                if shipment.status == "final"
                and shipment.shipment_id != selected.shipment_id
            ]
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                upload_confirmed_shipments(
                    remaining_confirmed,
                    self.outbound_items,
                    web_app_url=self.upload_web_app_url,
                    spreadsheet_id=self.upload_spreadsheet_id,
                    sheet_name=self.upload_sheet_name,
                    include_order_number=self.UPLOAD_INCLUDE_ORDER_NUMBER,
                    append=self.upload_append,
                    store_name=self.target_store,
                )
            except Exception as exc:
                QMessageBox.warning(
                    self,
                    "출고 취소 실패",
                    f"{exc}\n\n시트 동기화에 실패해 취소하지 않았습니다.",
                )
                return
            finally:
                QApplication.restoreOverrideCursor()

        self.repository.delete(selected.shipment_id)
        self._reload_saved_shipments()
        self._status(
            f"[{self.tab_name}] {selected.tracking_number} "
            f"{'출고 확정' if was_final else '출고 등록'} 취소 완료 "
            f"({len(selected.products)}개 복구)"
        )
        self._refresh_screen()
        self.tracking_input.setFocus()

    def _cancel_outbound_cancel_entry(self, entry_type: str, key: tuple) -> None:
        confirmed = entry_type == "cancel_final"
        notes = (
            self.confirmed_cancelled_outbound_notes
            if confirmed
            else self.cancelled_outbound_notes
        )
        items = (
            self.confirmed_cancelled_outbound_items
            if confirmed
            else self.cancelled_outbound_items
        )
        outbound_item = items.get(key)
        if outbound_item is None:
            return
        answer = QMessageBox.question(
            self,
            "미출고 취소 해제",
            f"{'취소 확정' if confirmed else '취소'} 내역을 해제하고 "
            "출고 예정 목록으로 되돌릴까요?\n\n"
            f"{outbound_item.item_no} / {outbound_item.size}",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.repository.delete_outbound_cancellation(self.tab_name, key)
        notes.pop(key, None)
        items.pop(key, None)
        self._status(
            f"{outbound_item.item_no} / {outbound_item.size} 미출고 취소를 해제했습니다."
        )
        self._refresh_screen()

    def _remove_selected_product(self) -> None:
        if not self.current_shipment:
            return
        row = self.product_table.currentRow()
        if row < 0:
            return

        if self.outbound_items is not None:
            if row >= len(self.visible_outbound_items):
                return
            outbound_item = self.visible_outbound_items[row]
            target_key = (
                normalize_match_text(outbound_item.item_no),
                normalize_match_text(outbound_item.size),
            )
            remove_index = next(
                (
                    index
                    for index in range(
                        len(self.current_shipment.products) - 1,
                        -1,
                        -1,
                    )
                    if (
                        normalize_match_text(
                            self.current_shipment.products[index].product.item_no
                        ),
                        normalize_match_text(
                            self.current_shipment.products[index].product.size
                        ),
                    )
                    == target_key
                ),
                None,
            )
            if remove_index is None:
                self._status(
                    "현재 운송장에서 삭제할 스캔 수량이 없습니다.",
                    True,
                )
                return
            del self.current_shipment.products[remove_index]
        else:
            if row >= len(self.current_shipment.products):
                return
            del self.current_shipment.products[row]
        self._status("선택한 상품을 삭제했습니다.")
        self._refresh_screen()
        self.product_input.setFocus()

    def _reset_current_shipment(self) -> None:
        if not self.current_shipment:
            self._status("초기화할 작업이 없습니다.")
            self.tracking_input.setFocus()
            return

        answer = QMessageBox.question(
            self,
            "작업 초기화",
            "현재 운송장과 스캔한 상품을 모두 지울까요?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.current_shipment = None
        self._status(f"[{self.tab_name}] 현재 작업을 초기화했습니다.")
        self._refresh_screen()
        self.tracking_input.setFocus()

    def _refresh_screen(self) -> None:
        current_count = (
            len(self.current_shipment.products)
            if self.current_shipment
            else 0
        )
        has_shipment = self.current_shipment is not None

        self.refresh_scan_input_state(has_shipment)
        self.finish_button.setEnabled(has_shipment and current_count > 0)

        if has_shipment:
            self.current_status_label.setStyleSheet("")
            if self.current_shipment.shipment_id is None:
                status_text = "작업 중"
            elif self.current_shipment.status == "final":
                status_text = "출고 확정 내역 불러옴"
            else:
                status_text = "출고 등록"
            self.step_badge.setText("2단계  제품 바코드 스캔")
            self.current_tracking_label.setText(
                self.current_shipment.tracking_number
            )
            self.current_status_label.setText(
                f"현재 {current_count:,}개의 제품을 스캔했습니다. "
                f"상태: {status_text}"
            )
            if self.outbound_items is not None:
                self._set_detail_subtitle(f"운송장 {self.current_shipment.tracking_number}")
            else:
                self._set_detail_subtitle(f"운송장 {self.current_shipment.tracking_number}")
        else:
            self.step_badge.setText("1단계  운송장 스캔")
            self.current_tracking_label.setText("운송장 대기 중")
            self.current_status_label.setText(
                "운송장 번호를 먼저 스캔해 주세요."
            )
            if self.outbound_items is not None:
                self._set_detail_subtitle(
                    "" if self.outbound_items else "위 가져오기 버튼을 눌러 오늘 출고 내역을 불러오세요."
                )
            else:
                self._set_detail_subtitle("제품 바코드를 스캔하면 상세 정보가 표시됩니다.")

        self._refresh_product_table()
        if self._skip_history_refresh_once:
            self._skip_history_refresh_once = False
        else:
            self._refresh_history_table()
        self._refresh_last_product()
        self._refresh_action_state()
        self.stats_changed.emit()

    def _refresh_product_table(self) -> None:
        if self.outbound_items is not None:
            self._refresh_outbound_table()
            return

        scanned_products = (
            self.current_shipment.products
            if self.current_shipment
            else []
        )
        self.product_table.setUpdatesEnabled(False)
        try:
            self.product_table.setRowCount(len(scanned_products))

            for row, scanned in enumerate(scanned_products):
                values = self.product_row_values(row, scanned)
                center_columns = self.product_center_columns()
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    if column in center_columns:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.product_table.setItem(row, column, item)
        finally:
            self.product_table.setUpdatesEnabled(True)

        if scanned_products:
            self.product_table.scrollToBottom()

    def _refresh_outbound_table(self) -> None:
        finalized_counts, current_counts = self._outbound_progress_counts()
        finalized_remaining = dict(finalized_counts)
        current_remaining = dict(current_counts)
        visible_rows = []
        for outbound_item in self.outbound_items:
            match_key = self._outbound_match_key(outbound_item)
            cancel_key = self._outbound_cancel_key(outbound_item)
            finalized_qty = min(
                finalized_remaining.get(match_key, 0),
                outbound_item.planned_qty,
            )
            finalized_remaining[match_key] = max(
                finalized_remaining.get(match_key, 0) - finalized_qty,
                0,
            )
            remaining_qty = max(
                outbound_item.planned_qty - finalized_qty,
                0,
            )
            current_qty = min(
                current_remaining.get(match_key, 0),
                remaining_qty,
            )
            current_remaining[match_key] = max(
                current_remaining.get(match_key, 0) - current_qty,
                0,
            )
            is_cancelled = cancel_key in self.cancelled_outbound_notes
            is_cancel_confirmed = (
                cancel_key in self.confirmed_cancelled_outbound_notes
            )
            if is_cancelled or is_cancel_confirmed:
                continue
            if (
                remaining_qty > 0
                or current_qty > 0
            ):
                visible_rows.append(
                    (outbound_item, remaining_qty, current_qty)
                )

        self.visible_outbound_items = [
            outbound_item
            for outbound_item, _, _ in visible_rows
        ]
        self.visible_outbound_rows = visible_rows
        self._updating_product_table = True
        self.product_table.setUpdatesEnabled(False)
        try:
            self.product_table.setRowCount(len(visible_rows))
            active_remaining_total = sum(
                0
                if (
                    self._outbound_cancel_key(outbound_item)
                    in self.cancelled_outbound_notes
                    or self._outbound_cancel_key(outbound_item)
                    in self.confirmed_cancelled_outbound_notes
                )
                else remaining
                for outbound_item, remaining, _ in visible_rows
            )
            self.remaining_total_label.setText(f"{active_remaining_total:,}개")
            self.scanned_total_label.setText(
                f"{sum(scanned for _, _, scanned in visible_rows):,}개"
            )

            for row, (
                outbound_item,
                remaining_qty,
                scanned_qty,
            ) in enumerate(visible_rows):
                cancel_key = self._outbound_cancel_key(outbound_item)
                is_cancelled = cancel_key in self.cancelled_outbound_notes
                is_cancel_confirmed = (
                    cancel_key in self.confirmed_cancelled_outbound_notes
                )
                display_remaining_qty = (
                    0 if is_cancelled or is_cancel_confirmed else remaining_qty
                )
                if is_cancel_confirmed:
                    status = "취소 확정"
                    status_color = QColor("#7A271A")
                elif is_cancelled:
                    status = "취소"
                    status_color = QColor("#B42318")
                elif scanned_qty == 0:
                    status = "대기"
                    status_color = QColor("#667085")
                elif scanned_qty < remaining_qty:
                    status = "진행 중"
                    status_color = QColor("#B54708")
                elif scanned_qty == remaining_qty:
                    status = "확정 대기"
                    status_color = QColor("#027A48")
                else:
                    status = "초과"
                    status_color = QColor("#B42318")

                values = self.outbound_row_values(
                    outbound_item,
                    display_remaining_qty,
                    scanned_qty,
                    status,
                )
                if "순번" in self.OUTBOUND_HEADERS:
                    values[self.OUTBOUND_HEADERS.index("순번")] = str(row + 1)
                status_column = (
                    self.OUTBOUND_HEADERS.index("상태")
                    if "상태" in self.OUTBOUND_HEADERS
                    else -1
                )
                scanned_column = self._outbound_scanned_column()
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if column == scanned_column:
                        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
                        item.setToolTip(
                            "더블클릭해서 스캔 수량을 직접 수정할 수 있습니다."
                        )
                    else:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if column == status_column:
                        item.setForeground(status_color)
                    if is_cancelled or is_cancel_confirmed:
                        item.setBackground(
                            QColor("#FEE4E2" if is_cancel_confirmed else "#FEF3F2")
                        )
                        note = (
                            self.confirmed_cancelled_outbound_notes.get(cancel_key)
                            if is_cancel_confirmed
                            else self.cancelled_outbound_notes.get(cancel_key)
                        )
                        item.setToolTip(note or "")
                    elif remaining_qty > 0 and scanned_qty >= remaining_qty:
                        item.setBackground(QColor("#ECFDF3"))
                    self.product_table.setItem(row, column, item)
        finally:
            self.product_table.setUpdatesEnabled(True)
            self._updating_product_table = False
        self.adjust_outbound_columns()

    def _focus_outbound_row(self, match_key: tuple[str, str, str]) -> None:
        for row, outbound_item in enumerate(self.visible_outbound_items):
            item_key = self._outbound_match_key(outbound_item)
            if item_key != match_key:
                continue
            self.product_table.selectRow(row)
            table_item = self.product_table.item(row, 0)
            if table_item:
                self.product_table.scrollToItem(
                    table_item,
                    QAbstractItemView.ScrollHint.PositionAtCenter,
                )
            return

    def _refresh_history_table(self) -> None:
        recent = self.saved_shipments[:100]
        self.visible_history_shipments = recent
        entries: list[tuple[str, object]] = [
            ("shipment", shipment) for shipment in recent
        ]
        entries.extend(
            ("cancel_pending", key)
            for key in self.cancelled_outbound_notes
        )
        entries.extend(
            ("cancel_final", key)
            for key in self.confirmed_cancelled_outbound_notes
        )
        self.visible_history_entries = entries
        self.history_table.setRowCount(len(entries))

        for row, (entry_type, entry_value) in enumerate(entries):
            if entry_type == "shipment":
                shipment = entry_value
                values = self.history_row_values(shipment)
                tracking_tooltip = shipment.tracking_number
                detail_tooltip = (
                    f"운송장: {shipment.tracking_number}\n"
                    f"수량: {len(shipment.products):,}개"
                    + (f"\n비고: {shipment.note}" if shipment.note else "")
                )
                item_role = shipment.shipment_id
            else:
                key = entry_value
                confirmed = entry_type == "cancel_final"
                notes = (
                    self.confirmed_cancelled_outbound_notes
                    if confirmed
                    else self.cancelled_outbound_notes
                )
                items = (
                    self.confirmed_cancelled_outbound_items
                    if confirmed
                    else self.cancelled_outbound_items
                )
                outbound_item = items[key]
                values = self.cancelled_history_row_values(
                    outbound_item,
                    notes[key],
                    confirmed,
                )
                tracking_tooltip = outbound_item.order_number or "-"
                detail_tooltip = (
                    f"주문번호: {outbound_item.order_number or '-'}\n"
                    f"품번: {outbound_item.item_no}\n"
                    f"EU 사이즈: {outbound_item.eu_size or '-'}\n"
                    f"사이즈: {outbound_item.size}\n"
                    f"비고: {notes[key]}"
                )
                item_role = None
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if column == 0:
                    if entry_type == "shipment":
                        color = (
                            "#027A48"
                            if shipment.status == "final"
                            else "#B54708"
                        )
                    else:
                        color = "#7A271A" if entry_type == "cancel_final" else "#B42318"
                    item.setForeground(QColor(color))
                if column == self.history_tracking_column():
                    item.setData(Qt.ItemDataRole.UserRole, item_role)
                    item.setToolTip(tracking_tooltip)
                elif column == 2:
                    item.setToolTip(detail_tooltip)
                self.history_table.setItem(row, column, item)
        self._refresh_history_action_state()

    def _refresh_last_product(self) -> None:
        if not self.current_shipment or not self.current_shipment.products:
            self.last_product_name.setText("아직 스캔된 제품이 없습니다.")
            self.last_product_detail.setText("")
            return

        product = self.current_shipment.products[-1].product
        self.last_product_name.setText(
            product.item_no or product.barcode
        )
        self.last_product_detail.setText(product.size)

    def _refresh_action_state(self) -> None:
        self.remove_button.setEnabled(
            self.current_shipment is not None
            and self.product_table.currentRow() >= 0
        )
        if hasattr(self, "cancel_outbound_button"):
            row = self.product_table.currentRow()
            self.cancel_outbound_button.setEnabled(
                self.outbound_items is not None
                and 0 <= row < len(self.visible_outbound_rows)
            )

    def _refresh_history_action_state(self) -> None:
        row = self.history_table.currentRow()
        has_selection = 0 <= row < len(self.visible_history_entries)
        is_shipment_selection = (
            has_selection
            and self.visible_history_entries[row][0] == "shipment"
        )
        self.edit_history_button.setEnabled(has_selection)
        is_final = (
            is_shipment_selection
            and self.visible_history_entries[row][1].status == "final"
        )
        self.confirm_history_button.setEnabled(
            any(
                shipment.status == "draft"
                for shipment in self.visible_history_shipments
            )
            or bool(self.cancelled_outbound_notes)
        )
        self.cancel_history_button.setEnabled(has_selection)

    def _status(self, message: str, error: bool = False) -> None:
        self.status_changed.emit(message, error)

    def _scan_error(self, message: str) -> None:
        self._status(message.replace("\n", " "), True)
        QMessageBox.warning(
            self,
            "스캔 오류",
            message,
            QMessageBox.StandardButton.Ok,
        )
