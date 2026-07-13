from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .data_sources import normalize_match_text
from .models import OutboundItem, Shipment


class StatCard(QFrame):
    def __init__(self, title: str, value: str, accent: str):
        super().__init__()
        self.setObjectName("statCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(4)

        title_label = QLabel(title)
        title_label.setObjectName("statTitle")
        self.value_label = QLabel(value)
        self.value_label.setObjectName("statValue")
        self.value_label.setStyleSheet(f"color: {accent};")
        layout.addWidget(title_label)
        layout.addWidget(self.value_label)

    def set_value(self, value: str) -> None:
        self.value_label.setText(value)


class CancelNoteDialog(QDialog):
    PRESET_REASONS = ["재고 없음(로스)", "사이즈 돌아감", "제품 불량", "기타"]

    def __init__(
        self,
        title: str,
        message: str,
        current_note: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(540, 420)
        self.setMinimumSize(520, 390)
        self._build_ui(title, message, current_note)

    def _build_ui(self, title: str, message: str, current_note: str) -> None:
        self.setStyleSheet(
            """
            QDialog {
                background: #FFFFFF;
            }
            QLabel#cancelNoteTitle {
                color: #101828;
                font-size: 16px;
                font-weight: 800;
            }
            QLabel#cancelNoteMessage {
                color: #475467;
                font-size: 12px;
            }
            QLabel#cancelNoteError {
                color: #B42318;
                font-size: 12px;
                font-weight: 700;
            }
            QTextEdit#cancelNoteInput {
                border: 1px solid #D0D5DD;
                border-radius: 8px;
                padding: 9px 10px;
                color: #101828;
                background: #FCFCFD;
                selection-background-color: #D1E9FF;
            }
            QTextEdit#cancelNoteInput:disabled {
                color: #98A2B3;
                background: #F9FAFB;
            }
            QPushButton#cancelReasonButton {
                background: #FFFFFF;
                color: #344054;
                border: 1px solid #D0D5DD;
                border-radius: 9px;
                min-height: 42px;
                padding: 7px 12px;
                font-weight: 800;
                text-align: center;
            }
            QPushButton#cancelReasonButton:hover {
                background: #EFF6FF;
                border-color: #93C5FD;
                color: #1D4ED8;
            }
            QPushButton#cancelReasonButton:checked {
                background: #2563EB;
                color: #FFFFFF;
                border-color: #2563EB;
            }
            QPushButton#cancelNotePrimary {
                background: #2563EB;
                color: white;
                border: 1px solid #2563EB;
                border-radius: 8px;
                padding: 9px 18px;
                font-weight: 800;
            }
            QPushButton#cancelNotePrimary:hover {
                background: #1D4ED8;
            }
            QPushButton#cancelNoteSecondary {
                background: #FFFFFF;
                color: #344054;
                border: 1px solid #D0D5DD;
                border-radius: 8px;
                padding: 9px 18px;
                font-weight: 700;
            }
            QPushButton#cancelNoteSecondary:hover {
                background: #F9FAFB;
            }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        title_label = QLabel(title)
        title_label.setObjectName("cancelNoteTitle")
        message_label = QLabel(message)
        message_label.setObjectName("cancelNoteMessage")
        message_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(message_label)

        self.selected_reason = ""
        self.reason_buttons: dict[str, QPushButton] = {}
        self.reason_group = QButtonGroup(self)
        self.reason_group.setExclusive(True)
        preset_frame = QFrame()
        preset_frame.setObjectName("cancelReasonFrame")
        preset_grid = QGridLayout(preset_frame)
        preset_grid.setContentsMargins(0, 0, 0, 0)
        preset_grid.setHorizontalSpacing(8)
        preset_grid.setVerticalSpacing(8)
        preset_grid.setColumnStretch(0, 1)
        preset_grid.setColumnStretch(1, 1)
        for index, reason in enumerate(self.PRESET_REASONS):
            button = QPushButton(reason)
            button.setObjectName("cancelReasonButton")
            button.setCheckable(True)
            button.clicked.connect(
                lambda _checked=False, selected=reason: self._select_reason(selected)
            )
            self.reason_group.addButton(button)
            self.reason_buttons[reason] = button
            preset_grid.addWidget(button, index // 2, index % 2)
        layout.addWidget(preset_frame)

        self.note_input = QTextEdit()
        self.note_input.setObjectName("cancelNoteInput")
        self.note_input.setPlaceholderText("기타 선택 시 사유를 직접 입력하세요.")
        self.note_input.textChanged.connect(self._clear_error)
        self.note_input.setEnabled(False)
        self.note_input.setFixedHeight(78)
        layout.addWidget(self.note_input)

        self.error_label = QLabel("")
        self.error_label.setObjectName("cancelNoteError")
        self.error_label.setFixedHeight(18)
        layout.addWidget(self.error_label)

        action_row = QHBoxLayout()
        action_row.addStretch(1)
        cancel_button = QPushButton("닫기")
        cancel_button.setObjectName("cancelNoteSecondary")
        cancel_button.clicked.connect(self.reject)
        save_button = QPushButton("취소 등록")
        save_button.setObjectName("cancelNotePrimary")
        save_button.clicked.connect(self._accept_if_valid)
        action_row.addWidget(cancel_button)
        action_row.addWidget(save_button)
        layout.addLayout(action_row)

        if current_note:
            if current_note in self.PRESET_REASONS[:-1]:
                self._select_reason(current_note)
            else:
                self._select_reason("기타")
                self.note_input.setText(current_note)

    def _select_reason(self, reason: str) -> None:
        self.selected_reason = reason
        button = self.reason_buttons.get(reason)
        if button is not None:
            button.setChecked(True)
        self._clear_error()
        if reason == "기타":
            self.note_input.setEnabled(True)
            self.note_input.clear()
            self.note_input.setFocus()
            return
        self.note_input.setEnabled(False)
        self.note_input.clear()
        self.note_input.setPlaceholderText("기타 선택 시 사유를 직접 입력하세요.")

    def _clear_error(self) -> None:
        self.error_label.setText("")

    def _accept_if_valid(self) -> None:
        if not self.selected_reason:
            self.error_label.setText("미출고 취소 사유를 선택해 주세요.")
            return
        if self.selected_reason == "기타" and not self.note():
            self.error_label.setText("기타 사유를 직접 입력해 주세요.")
            self.note_input.setFocus()
            return
        self.accept()

    def note(self) -> str:
        if self.selected_reason and self.selected_reason != "기타":
            return self.selected_reason
        return self.note_input.toPlainText().strip()

    @staticmethod
    def get_note(
        parent: QWidget,
        title: str,
        message: str,
        current_note: str = "",
    ) -> tuple[str, bool]:
        dialog = CancelNoteDialog(title, message, current_note, parent)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return dialog.note(), accepted


class ShipmentDetailDialog(QDialog):
    def __init__(
        self,
        shipment: Shipment,
        outbound_items: list[OutboundItem] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.shipment = shipment
        self.products = list(shipment.products)
        self.is_kashion = shipment.tab_name == "KS"
        self.outbound_items = outbound_items or []
        self.eu_size_by_product = {
            (
                normalize_match_text(item.item_no),
                normalize_match_text(item.size),
            ): item.eu_size
            for item in (outbound_items or [])
        }
        self.grouped_products = []
        self.changed = False

        self.setWindowTitle("출고 스캔 내역")
        self.setModal(True)
        self.resize(720, 480)
        self.setMinimumSize(620, 400)
        self.setMaximumWidth(820)
        self._build_ui()
        self._refresh_table()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(14)

        title = QLabel("출고 스캔 내역")
        title.setObjectName("sectionTitle")
        status_text = (
            "출고 확정" if self.shipment.status == "final" else "출고 등록"
        )
        note_label = "구분" if self.shipment.tab_name == "기타" else "비고"
        subtitle = QLabel(
            f"{status_text} | 운송장 {self.shipment.tracking_number}"
            + (
                f" | {note_label} {self.shipment.note}"
                if self.shipment.note
                else ""
            )
        )
        subtitle.setObjectName("mutedText")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        headers = (
            ["주문번호", "품번", "사이즈", "출고 수량", "스캔 수량", "상태"]
            if self.is_kashion
            else ["주문번호", "품번", "EU 사이즈", "사이즈", "수량"]
        )
        self.product_table = QTableWidget(0, len(headers))
        self.product_table.setObjectName("dataTable")
        self.product_table.setStyleSheet(
            "QTableWidget { outline: 0; } "
            "QTableWidget::item:focus { outline: none; border: none; }"
        )
        self.product_table.setHorizontalHeaderLabels(headers)
        self.product_table.verticalHeader().setVisible(False)
        header = self.product_table.horizontalHeader()
        if self.is_kashion:
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            for column in range(1, 6):
                header.setSectionResizeMode(
                    column, QHeaderView.ResizeMode.Fixed
                )
            self.product_table.setColumnWidth(1, 115)
            self.product_table.setColumnWidth(2, 90)
            self.product_table.setColumnWidth(3, 90)
            self.product_table.setColumnWidth(4, 90)
            self.product_table.setColumnWidth(5, 85)
        else:
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
            self.product_table.setColumnWidth(0, 170)
            self.product_table.setColumnWidth(1, 160)
            self.product_table.setColumnWidth(2, 110)
            self.product_table.setColumnWidth(4, 75)
        self.product_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.product_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self.product_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.product_table.setAlternatingRowColors(True)
        layout.addWidget(self.product_table, 1)

        self.count_label = QLabel()
        self.count_label.setObjectName("mutedText")
        layout.addWidget(self.count_label)

        action_row = QHBoxLayout()
        remove_button = QPushButton("선택 수량 1개 삭제")
        remove_button.setObjectName("dangerButton")
        remove_button.clicked.connect(self._remove_selected_product)
        close_button = QPushButton("닫기")
        close_button.setObjectName("secondaryButton")
        close_button.clicked.connect(self._close_dialog)
        action_row.addWidget(remove_button)
        action_row.addStretch(1)
        action_row.addWidget(close_button)
        layout.addLayout(action_row)

    def _remove_selected_product(self) -> None:
        row = self.product_table.currentRow()
        if row < 0 or row >= len(self.grouped_products):
            QMessageBox.information(
                self,
                "상품 선택",
                "삭제할 상품 행을 먼저 선택해 주세요.",
            )
            return
        if len(self.products) == 1:
            QMessageBox.information(
                self,
                "출고 전체 취소",
                "마지막 상품은 여기서 삭제할 수 없습니다.\n"
                "최근 출고 내역의 '선택 출고 취소'를 사용해 주세요.",
            )
            return

        answer = QMessageBox.question(
            self,
            "스캔 상품 삭제",
            "선택한 상품 수량을 1개 삭제할까요?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        selected_key = self.grouped_products[row][0]
        delete_index = next(
            (
                index
                for index in range(len(self.products) - 1, -1, -1)
                if (
                    (
                        normalize_match_text(
                            self.products[index].order_number
                        ),
                        normalize_match_text(
                            self.products[index].product.item_no
                        ),
                        normalize_match_text(
                            self.products[index].product.size
                        ),
                    )
                    if self.is_kashion
                else (
                    normalize_match_text(
                        self.products[index].order_number
                    ),
                    normalize_match_text(
                        self.products[index].product.item_no
                    ),
                        normalize_match_text(
                            self.products[index].product.size
                        ),
                    )
                )
                == selected_key
            ),
            None,
        )
        if delete_index is None:
            return
        del self.products[delete_index]
        self.changed = True
        self._refresh_table()

    def _refresh_table(self) -> None:
        if self.is_kashion:
            self._refresh_kashion_table()
            return

        grouped: dict[tuple[str, str, str], list[object]] = {}
        for scanned in self.products:
            product = scanned.product
            key = (
                normalize_match_text(scanned.order_number),
                normalize_match_text(product.item_no),
                normalize_match_text(product.size),
            )
            if key not in grouped:
                grouped[key] = [
                    scanned.order_number,
                    product.item_no,
                    self.eu_size_by_product.get((key[1], key[2]), ""),
                    product.size,
                    0,
                ]
            grouped[key][4] += 1

        self.grouped_products = [
            (
                key,
                str(values[0]),
                str(values[1]),
                str(values[2]),
                str(values[3]),
                int(values[4]),
            )
            for key, values in grouped.items()
        ]
        self.product_table.setRowCount(len(self.grouped_products))
        for row, (_, order_number, item_no, eu_size, size, quantity) in enumerate(
            self.grouped_products
        ):
            values = [
                order_number,
                item_no,
                eu_size,
                size,
                str(quantity),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.product_table.setItem(row, column, item)
        self.count_label.setText(f"스캔 상품 합계  {len(self.products):,}개")

    def _refresh_kashion_table(self) -> None:
        planned_lookup = {}
        for item in self.outbound_items:
            key = (
                normalize_match_text(item.order_number),
                normalize_match_text(item.item_no),
                normalize_match_text(item.size),
            )
            planned_lookup[key] = (
                planned_lookup.get(key, 0) + item.planned_qty
            )

        grouped = {}
        for scanned in self.products:
            product = scanned.product
            key = (
                normalize_match_text(scanned.order_number),
                normalize_match_text(product.item_no),
                normalize_match_text(product.size),
            )
            if key not in grouped:
                grouped[key] = [
                    scanned.order_number,
                    product.item_no,
                    product.size,
                    0,
                ]
            grouped[key][3] += 1

        self.grouped_products = []
        for key, values in grouped.items():
            scanned_qty = int(values[3])
            planned_qty = planned_lookup.get(key, scanned_qty)
            status = (
                "완료" if scanned_qty == planned_qty
                else "진행 중" if scanned_qty < planned_qty
                else "초과"
            )
            self.grouped_products.append(
                (
                    key,
                    str(values[0]),
                    str(values[1]),
                    str(values[2]),
                    planned_qty,
                    scanned_qty,
                    status,
                )
            )

        self.product_table.setRowCount(len(self.grouped_products))
        for row, grouped_item in enumerate(self.grouped_products):
            _, order_number, item_no, size, planned, scanned, status = (
                grouped_item
            )
            values = [
                order_number,
                item_no,
                size,
                str(planned),
                str(scanned),
                status,
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.product_table.setItem(row, column, item)
        self.count_label.setText(f"스캔 상품 합계  {len(self.products):,}개")

    def _close_dialog(self) -> None:
        if not self.changed:
            super().reject()
            return
        self.shipment.products = list(self.products)
        self.accept()

    def reject(self) -> None:
        self._close_dialog()
