# -*- coding: utf-8 -*-

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from pos_config import APP_NAME
from pos_login_store import clear_saved_login, load_saved_login, save_login
from pos_models import PosSession, number


def is_grow_store_name(value: str) -> bool:
    return str(value or "").replace(" ", "").lower() == "그로우"


class StatCard(QFrame):
    def __init__(self, title: str, value: str, accent: str = "#111827"):
        super().__init__()
        self.setObjectName("statCard")
        self.setMinimumWidth(280)
        self.setMaximumWidth(340)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 7, 12, 7)
        layout.setSpacing(10)

        title_label = QLabel(title)
        title_label.setObjectName("statTitle")

        value_label = QLabel(value)
        value_label.setObjectName("statValue")
        value_label.setStyleSheet(f"color: {accent};")
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        layout.addWidget(title_label)
        layout.addStretch(1)
        layout.addWidget(value_label)


class LoadingWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} - 제품 정보 로딩")
        self.setFixedSize(520, 240)

        root = QWidget()
        root.setObjectName("loadingRoot")
        self.setCentralWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(30, 28, 30, 28)
        layout.setSpacing(16)

        title = QLabel("제품 정보 가져오는 중")
        title.setObjectName("loadingTitle")
        desc = QLabel("구글 제품 정보, 매장 할인율, 현재고 시트를 불러오고 있습니다. 완료되면 POS 화면이 자동으로 열립니다.")
        desc.setObjectName("loadingDesc")
        desc.setWordWrap(True)

        self.status_label = QLabel("다운로드 준비 중...")
        self.status_label.setObjectName("loadingStatus")

        self.progress = QProgressBar()
        self.progress.setObjectName("loadingProgress")
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)

        layout.addWidget(title)
        layout.addWidget(desc)
        layout.addStretch(1)
        layout.addWidget(self.status_label)
        layout.addWidget(self.progress)

        self.setStyleSheet(
            """
            QWidget#loadingRoot {
                background: #F3F6FA;
            }
            QLabel#loadingTitle {
                color: #111827;
                font-size: 24px;
                font-weight: 950;
            }
            QLabel#loadingDesc {
                color: #667085;
                font-size: 13px;
                font-weight: 650;
                line-height: 1.45;
            }
            QLabel#loadingStatus {
                color: #2563EB;
                font-size: 13px;
                font-weight: 900;
            }
            QProgressBar#loadingProgress {
                background: #E4E7EC;
                border: none;
                border-radius: 8px;
                min-height: 16px;
            }
            QProgressBar#loadingProgress::chunk {
                background: #2563EB;
                border-radius: 8px;
            }
            """
        )

    def set_status(self, text: str):
        self.status_label.setText(text)


class LoginDialog(QDialog):
    def __init__(self, accounts: dict, parent=None):
        super().__init__(parent)
        self.accounts = accounts
        self.session: PosSession | None = None
        self.setWindowTitle("ERP 로그인")
        self.setFixedSize(460, 360)

        root = QVBoxLayout(self)
        root.setContentsMargins(30, 28, 30, 28)
        root.setSpacing(16)

        title = QLabel("ERP 로그인")
        title.setObjectName("loginTitle")
        desc = QLabel("매장 정보 시트에 등록된 아이디와 비밀번호를 입력해 주세요.")
        desc.setObjectName("loginDesc")
        desc.setWordWrap(True)

        self.id_input = QLineEdit()
        self.id_input.setPlaceholderText("아이디")
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("비밀번호")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.id_input.returnPressed.connect(self.password_input.setFocus)
        self.password_input.returnPressed.connect(self._login)
        self.save_login_check = QCheckBox("아이디/비밀번호 저장")
        self.save_login_check.setObjectName("saveLoginCheck")

        saved_login = load_saved_login()
        if saved_login:
            self.id_input.setText(saved_login.get("login_id", ""))
            self.password_input.setText(saved_login.get("password", ""))
            self.save_login_check.setChecked(True)

        button_row = QHBoxLayout()
        cancel_button = QPushButton("취소")
        login_button = QPushButton("로그인")
        cancel_button.setObjectName("loginCancelButton")
        login_button.setObjectName("loginButton")
        cancel_button.clicked.connect(self.reject)
        login_button.clicked.connect(self._login)
        button_row.addWidget(cancel_button)
        button_row.addWidget(login_button)

        root.addWidget(title)
        root.addWidget(desc)
        root.addSpacing(8)
        root.addWidget(self.id_input)
        root.addWidget(self.password_input)
        root.addWidget(self.save_login_check)
        root.addStretch(1)
        root.addLayout(button_row)

        self.setStyleSheet(
            """
            QDialog {
                background: #F3F6FA;
            }
            QLabel#loginTitle {
                color: #111827;
                font-size: 24px;
                font-weight: 950;
            }
            QLabel#loginDesc {
                color: #667085;
                font-size: 13px;
                font-weight: 700;
            }
            QLineEdit {
                background: #FFFFFF;
                border: 2px solid #D0D5DD;
                border-radius: 14px;
                padding: 12px 14px;
                color: #111827;
                font-size: 15px;
                font-weight: 800;
            }
            QLineEdit:focus {
                border-color: #2563EB;
            }
            QCheckBox#saveLoginCheck {
                color: #344054;
                font-size: 13px;
                font-weight: 800;
                spacing: 8px;
            }
            QPushButton {
                min-height: 46px;
                border-radius: 14px;
                font-size: 15px;
                font-weight: 900;
            }
            QPushButton#loginButton {
                background: #2563EB;
                color: white;
                border: none;
            }
            QPushButton#loginCancelButton {
                background: #F2F4F7;
                color: #374151;
                border: 1px solid #D0D5DD;
            }
            QMessageBox QLabel {
                color: #111827;
                font-family: "Apple SD Gothic Neo", "Pretendard", "Helvetica Neue", sans-serif;
                font-size: 15px;
                font-weight: 500;
            }
            """
        )

    def _login(self):
        login_id = self.id_input.text().strip()
        password = self.password_input.text().strip()
        account = self.accounts.get(login_id)
        if account is None or account.password != password:
            QMessageBox.warning(self, "로그인 실패", "아이디 또는 비밀번호가 맞지 않습니다.")
            self.password_input.clear()
            self.password_input.setFocus()
            return
        current_stock_url = getattr(account, "current_stock_url", "").strip()
        if not current_stock_url and not is_grow_store_name(account.store_name):
            QMessageBox.warning(
                self,
                "로그인 실패",
                "매장 정보 시트 N열 현재고 링크가 비어 있습니다.\n"
                "해당 매장의 현재고 CSV 링크를 입력한 뒤 다시 로그인해 주세요.",
            )
            return

        self.session = PosSession(
            store_name=account.store_name,
            login_id=account.login_id,
            pos_no=account.pos_no,
            launch_type=getattr(account, "launch_type", "pos"),
            close_role=getattr(account, "close_role", ""),
            upload_web_app_url=getattr(account, "upload_web_app_url", ""),
            upload_spreadsheet_id=getattr(account, "upload_spreadsheet_id", ""),
            closing_sheet_name=getattr(account, "closing_sheet_name", ""),
            payment_history_sheet_name=getattr(account, "payment_history_sheet_name", ""),
            shipment_upload_web_app_url=getattr(
                account,
                "shipment_upload_web_app_url",
                "",
            ),
            shipment_upload_spreadsheet_id=getattr(
                account,
                "shipment_upload_spreadsheet_id",
                "",
            ),
            payment_lookup_sheet_name=getattr(
                account,
                "payment_lookup_sheet_name",
                "",
            ),
            current_stock_url=current_stock_url,
            purchase_stock_url=getattr(account, "purchase_stock_url", ""),
        )
        if self.save_login_check.isChecked():
            save_login(login_id, password)
        else:
            clear_saved_login()
        self.accept()


class ProductLookupWindow(QDialog):
    def __init__(self, lookup_callback, add_callback=None, parent=None):
        super().__init__(parent)
        self.lookup_callback = lookup_callback
        self.add_callback = add_callback
        self.current_rows = []
        self.setWindowTitle("제품 조회")
        self.resize(760, 520)
        self.setMinimumSize(640, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        search_row = QHBoxLayout()
        search_row.setSpacing(10)
        self.item_input = QLineEdit()
        self.item_input.setPlaceholderText("품번 입력")
        search_button = QPushButton("조회")
        search_button.setObjectName("primaryButton")
        search_button.clicked.connect(self.search)
        self.item_input.returnPressed.connect(self.search)
        search_row.addWidget(self.item_input, 1)
        search_row.addWidget(search_button)
        root.addLayout(search_row)

        self.result_table = QTableWidget(0, 7)
        self.result_table.setHorizontalHeaderLabels(["선택", "품번", "상품명", "컬러", "사이즈", "현재고", "사입 재고"])
        self.result_table.verticalHeader().setVisible(False)
        self.result_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.result_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.result_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.result_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.result_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.result_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.result_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.result_table.setColumnWidth(0, 56)
        self.result_table.setColumnWidth(1, 130)
        self.result_table.setColumnWidth(3, 150)
        self.result_table.setColumnWidth(4, 90)
        self.result_table.setColumnWidth(5, 90)
        self.result_table.setColumnWidth(6, 90)
        self.result_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.result_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.result_table.itemClicked.connect(self._toggle_check_item)
        self.result_table.itemDoubleClicked.connect(self._add_double_clicked_row)
        root.addWidget(self.result_table, 1)

        button_row = QHBoxLayout()
        add_button = QPushButton("장바구니 반영")
        add_button.setObjectName("primaryButton")
        add_button.clicked.connect(self._add_selected_rows)
        button_row.addStretch(1)
        button_row.addWidget(add_button)
        root.addLayout(button_row)

        self.status_label = QLabel("품번을 입력하면 현재고를 조회합니다.")
        self.status_label.setObjectName("mutedText")
        root.addWidget(self.status_label)

        self.setStyleSheet(
            """
            QDialog {
                background: #F3F6FA;
            }
            QLineEdit {
                background: #FFFFFF;
                border: 2px solid #D0D5DD;
                border-radius: 14px;
                padding: 11px 14px;
                font-size: 15px;
                font-weight: 750;
            }
            QPushButton#primaryButton {
                background: #2563EB;
                color: white;
                border: none;
                border-radius: 14px;
                padding: 11px 18px;
                font-weight: 900;
            }
            QTableWidget {
                background: #FFFFFF;
                border: 1px solid #E5E7EB;
                border-radius: 14px;
                outline: 0;
                gridline-color: #E5E7EB;
                selection-background-color: #EAF2FF;
                selection-color: #111827;
                font-size: 13px;
                font-weight: 700;
            }
            QTableWidget::item:selected {
                background: #EAF2FF;
                color: #111827;
                border: none;
            }
            QTableView {
                outline: 0;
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
                padding: 10px;
                font-weight: 900;
            }
            QLabel#mutedText {
                color: #6B7280;
                font-size: 12px;
                font-weight: 800;
            }
            """
        )

    def search(self):
        item_no = self.item_input.text().strip()
        if not item_no:
            QMessageBox.information(self, "제품 조회", "품번을 입력해주세요.")
            self.item_input.setFocus()
            return

        rows = self.lookup_callback(item_no)
        self.current_rows = list(rows)
        self.result_table.setRowCount(len(rows))
        for row_idx, stock in enumerate(rows):
            purchase_stock = getattr(stock, "purchase_stock", 0)
            check_item = QTableWidgetItem("☐")
            check_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            check_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            check_item.setData(Qt.ItemDataRole.UserRole, False)
            self.result_table.setItem(row_idx, 0, check_item)
            values = [
                stock.item_no,
                stock.name,
                stock.color,
                stock.size,
                number(stock.stock),
                number(purchase_stock),
            ]
            for col_idx, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.result_table.setItem(row_idx, col_idx + 1, item)

        if rows:
            self.status_label.setText(f"{item_no} 재고 {len(rows):,}건을 찾았습니다.")
        else:
            self.status_label.setText(f"{item_no} 현재고를 찾을 수 없습니다.")

    def search_item_no(self, item_no: str):
        self.item_input.setText(str(item_no or "").strip())
        self.search()
        self.item_input.selectAll()
        self.item_input.setFocus()

    def _toggle_check_item(self, item):
        if item is None or item.column() != 0:
            return
        checked = not bool(item.data(Qt.ItemDataRole.UserRole))
        item.setText("☑" if checked else "☐")
        item.setData(Qt.ItemDataRole.UserRole, checked)

    def _checked_or_selected_rows(self) -> list[int]:
        checked_rows = [
            row
            for row in range(len(self.current_rows))
            if self.result_table.item(row, 0)
            and bool(self.result_table.item(row, 0).data(Qt.ItemDataRole.UserRole))
        ]
        if checked_rows:
            return checked_rows
        selected_rows = self.result_table.selectionModel().selectedRows()
        return [selected_rows[0].row()] if selected_rows else []

    def _add_rows_to_cart(self, row_indexes: list[int]):
        if not self.add_callback:
            return
        rows = [
            self.current_rows[row]
            for row in row_indexes
            if 0 <= row < len(self.current_rows)
        ]
        if not rows:
            return
        added_count = self.add_callback(rows)
        self.status_label.setText(f"선택 상품 {added_count:,}개를 장바구니에 반영했습니다.")
        if added_count > 0:
            self.accept()

    def _add_selected_rows(self):
        self._add_rows_to_cart(self._checked_or_selected_rows())

    def _add_double_clicked_row(self, item):
        if item is None:
            return
        self._add_rows_to_cart([item.row()])


class ProductSelectionDialog(QDialog):
    def __init__(
        self,
        item_no: str,
        products: list,
        stock_index: dict | None = None,
        purchase_stock_index: dict | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.products = products
        self.stock_index = stock_index or {}
        self.purchase_stock_index = purchase_stock_index or {}
        self.selected_product = None
        self.selected_products = []
        self.setWindowTitle("품번 상품 선택")
        self.resize(840, 480)
        self.setMinimumSize(700, 380)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        title = QLabel(f"{item_no} 상품 선택")
        title.setObjectName("historyTitle")
        desc = QLabel("장바구니에 반영할 상품을 체크해 주세요.")
        desc.setObjectName("mutedText")
        root.addWidget(title)
        root.addWidget(desc)

        self.table = QTableWidget(0, 7)
        self.table.setObjectName("historyTable")
        self.table.setHorizontalHeaderLabels(["선택", "품번", "상품명", "컬러", "사이즈", "현재고", "사입 재고"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        self.table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 56)
        self.table.setColumnWidth(1, 120)
        self.table.setColumnWidth(3, 150)
        self.table.setColumnWidth(4, 90)
        self.table.setColumnWidth(5, 82)
        self.table.setColumnWidth(6, 90)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemClicked.connect(self._toggle_check_item)
        self.table.itemDoubleClicked.connect(self._accept_selected)
        root.addWidget(self.table, 1)

        button_row = QHBoxLayout()
        cancel_button = QPushButton("취소")
        select_button = QPushButton("선택")
        cancel_button.setObjectName("ghostButton")
        select_button.setObjectName("primaryButton")
        cancel_button.clicked.connect(self.reject)
        select_button.clicked.connect(self._accept_selected)
        button_row.addStretch(1)
        button_row.addWidget(cancel_button)
        button_row.addWidget(select_button)
        root.addLayout(button_row)

        self._load_products()
        if products:
            self.table.selectRow(0)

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
            QLabel#mutedText {
                color: #667085;
                font-size: 13px;
                font-weight: 800;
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
            QTableView {
                outline: 0;
            }
            QTableWidget#historyTable::item {
                padding: 8px;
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
            QTableView::item:focus {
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
            QPushButton#ghostButton {
                background: #F2F4F7;
                color: #374151;
                border: 1px solid #D0D5DD;
                border-radius: 14px;
                padding: 9px 14px;
                font-weight: 900;
            }
            QPushButton#primaryButton {
                background: #2563EB;
                color: white;
                border: none;
                border-radius: 14px;
                padding: 9px 16px;
                font-weight: 950;
            }
            """
        )

    def _load_products(self):
        self.table.setRowCount(len(self.products))
        for row, product in enumerate(self.products):
            check_item = QTableWidgetItem("☐")
            check_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            check_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            check_item.setData(Qt.ItemDataRole.UserRole, False)
            self.table.setItem(row, 0, check_item)
            values = [
                product.item_no,
                product.name,
                product.color,
                product.size,
                number(self._stock_for_product(product)),
                number(self._purchase_stock_for_product(product)),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, col + 1, item)

    def _stock_for_product(self, product) -> int:
        rows = self.stock_index.get(product.item_no, [])
        product_size = self._size_key(product.size)
        product_color = str(product.color).strip().casefold()
        for stock in rows:
            if str(stock.color).strip().casefold() == product_color and self._size_key(stock.size) == product_size:
                return int(stock.stock)
        return 0

    def _purchase_stock_for_product(self, product) -> int:
        rows = self.purchase_stock_index.get(product.item_no, [])
        product_size = self._size_key(product.size)
        for stock in rows:
            if self._size_key(stock.size) == product_size:
                return int(stock.stock)
        return 0

    @staticmethod
    def _size_key(value) -> str:
        return str(value or "").replace(",", "").replace(" ", "").strip().casefold()

    def _toggle_check_item(self, item):
        if item is None or item.column() != 0:
            return
        self._set_checked(item, not bool(item.data(Qt.ItemDataRole.UserRole)))

    def _set_checked(self, item: QTableWidgetItem, checked: bool):
        item.setText("☑" if checked else "☐")
        item.setData(Qt.ItemDataRole.UserRole, checked)

    def _accept_selected(self, *args):
        checked_rows = [
            row
            for row in range(len(self.products))
            if self.table.item(row, 0)
            and bool(self.table.item(row, 0).data(Qt.ItemDataRole.UserRole))
        ]
        if not checked_rows:
            selected_rows = self.table.selectionModel().selectedRows()
            checked_rows = [selected_rows[0].row()] if selected_rows else []
        if not checked_rows:
            return
        self.selected_products = [
            self.products[row]
            for row in checked_rows
            if 0 <= row < len(self.products)
        ]
        self.selected_product = self.selected_products[0] if self.selected_products else None
        if self.selected_products:
            self.accept()
