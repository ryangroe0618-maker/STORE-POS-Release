# -*- coding: utf-8 -*-

from __future__ import annotations

import importlib.util
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def _runtime_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


APP_DIR = _runtime_app_dir()
PROJECT_ROOT = APP_DIR
POS_DIR = APP_DIR / "pos"
POS_SCRIPT = POS_DIR / "pos.py"
SCAN_SCRIPT = APP_DIR / "출고 스캔.py"


def _use_project_python() -> None:
    if getattr(sys, "frozen", False):
        return

    if importlib.util.find_spec("PySide6") is not None:
        return

    candidates = [
        PROJECT_ROOT / ".venv" / "bin" / "python",
        PROJECT_ROOT / ".venv" / "Scripts" / "python.exe",
    ]
    for python_path in candidates:
        if python_path.exists():
            os.execv(
                str(python_path),
                [str(python_path), str(Path(__file__).resolve()), *sys.argv[1:]],
            )

    raise RuntimeError("PySide6가 설치된 프로젝트 가상환경(.venv)을 찾지 못했습니다.")


def _load_pos_module():
    sys.path.insert(0, str(POS_DIR))
    spec = importlib.util.spec_from_file_location("grow_pos", POS_SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f"POS 파일을 찾을 수 없습니다: {POS_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _scan_product_index_from_pos_data(pos_product_index, scan_product_cls):
    return {
        barcode: scan_product_cls(
            barcode=product.barcode,
            item_no=product.item_no,
            name=product.name,
            color=product.color,
            size=product.size,
            price=product.price,
            code=getattr(product, "code", ""),
        )
        for barcode, product in pos_product_index.items()
    }


def _load_startup_data(pos_module, scan_product_cls, session):
    if hasattr(pos_module, "load_startup_pos_resources"):
        pos_product_index, pos_stock_index, pos_purchase_stock_index, _payment_history_rows = (
            pos_module.load_startup_pos_resources(session, force_refresh=False)
        )
    else:
        loaded_pos_data = pos_module.load_pos_data(
            force_refresh=False,
            stock_url=session.current_stock_url,
            store_name=session.store_name,
        )
        if len(loaded_pos_data) >= 3:
            pos_product_index, pos_stock_index, pos_purchase_stock_index = loaded_pos_data[:3]
        else:
            pos_product_index, pos_stock_index = loaded_pos_data
            pos_purchase_stock_index = {}
    scan_product_index = _scan_product_index_from_pos_data(
        pos_product_index,
        scan_product_cls,
    )
    return (pos_product_index, pos_stock_index, pos_purchase_stock_index), scan_product_index


def _show_window(window) -> None:
    window.show()
    window.raise_()
    window.activateWindow()


def main() -> None:
    _use_project_python()

    sys.path.insert(0, str(APP_DIR))

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QProgressDialog

    from shipping_scan.config import DATABASE_PATH
    from shipping_scan.main_window import ShippingScanWindow
    from shipping_scan.models import ProductInfo as ScanProductInfo
    from shipping_scan.repository import ShipmentRepository

    app = QApplication(sys.argv)
    app.setApplicationName("GROW ERP 실행")
    app.setQuitOnLastWindowClosed(False)

    try:
        pos_module = _load_pos_module()
        accounts = pos_module.load_store_accounts(force_refresh=True)
    except Exception as exc:
        QMessageBox.critical(None, "로그인 정보 로딩 실패", f"매장 정보 시트를 가져오지 못했습니다.\n\n{exc}")
        raise SystemExit(1) from exc

    if not accounts:
        QMessageBox.critical(None, "로그인 정보 없음", "매장 정보 시트에 등록된 계정이 없습니다.")
        return

    login_dialog = pos_module.LoginDialog(accounts)
    if login_dialog.exec() != QDialog.DialogCode.Accepted or login_dialog.session is None:
        return

    session = login_dialog.session
    progress = QProgressDialog("ERP 실행에 필요한 정보를 가져오고 있습니다...", None, 0, 0)
    progress.setWindowTitle("실행 준비 중")
    progress.setCancelButton(None)
    progress.setMinimumDuration(0)
    progress.setLabelText(
        f"{session.store_name} {session.pos_label} 로그인 확인 완료. "
        "제품/할인율/매장 현재고 정보를 가져오는 중입니다..."
    )
    progress.show()
    QApplication.processEvents()

    state = {
        "executor": ThreadPoolExecutor(max_workers=1),
        "future": None,
        "timer": QTimer(),
        "loading_tick": 0,
        "scan_window": None,
        "pos_window": None,
        "pos_data": None,
    }
    state["future"] = state["executor"].submit(
        _load_startup_data,
        pos_module,
        ScanProductInfo,
        session,
    )

    def open_pos_from_scan() -> None:
        if state["pos_window"] is not None:
            _show_window(state["pos_window"])
            return
        if not pos_module._register_single_instance():
            return
        product_index, stock_index, purchase_stock_index = state["pos_data"]
        state["pos_window"] = pos_module.PosWindow(
            product_index,
            stock_index,
            purchase_stock_index,
            session,
            accounts,
        )
        _show_window(state["pos_window"])

    def finish_startup() -> None:
        future = state["future"]
        if future is None or not future.done():
            messages = [
                "제품 정보 시트를 새로 가져오는 중입니다...",
                "매장 할인율 시트를 새로 가져오는 중입니다...",
                f"{session.store_name} 현재고 시트를 새로 가져오는 중입니다...",
            ]
            state["loading_tick"] += 1
            progress.setLabelText(messages[(state["loading_tick"] // 8) % len(messages)])
            return

        state["timer"].stop()
        try:
            pos_data, scan_product_index = future.result()
        except Exception as exc:
            state["executor"].shutdown(wait=False, cancel_futures=True)
            progress.close()
            QMessageBox.critical(None, "실행 준비 실패", f"POS 제품/할인율/현재고 정보를 가져오지 못했습니다.\n\n{exc}")
            app.quit()
            return

        state["executor"].shutdown(wait=False)
        state["pos_data"] = pos_data
        progress.setLabelText("화면을 준비하는 중입니다...")
        QApplication.processEvents()
        progress.close()

        if session.launch_type == "scan":
            repository = ShipmentRepository(DATABASE_PATH)
            state["scan_window"] = ShippingScanWindow(
                scan_product_index,
                repository,
                [],
                store_name=session.store_name,
                shipment_upload_web_app_url=getattr(
                    session,
                    "shipment_upload_web_app_url",
                    "",
                ),
                shipment_upload_spreadsheet_id=getattr(
                    session,
                    "shipment_upload_spreadsheet_id",
                    "",
                ),
                open_pos_callback=open_pos_from_scan,
            )
            _show_window(state["scan_window"])
            app.setQuitOnLastWindowClosed(True)
            return

        if not pos_module._register_single_instance():
            app.quit()
            return
        pos_product_index, pos_stock_index, pos_purchase_stock_index = pos_data
        state["pos_window"] = pos_module.PosWindow(
            pos_product_index,
            pos_stock_index,
            pos_purchase_stock_index,
            session,
            accounts,
        )
        _show_window(state["pos_window"])
        app.setQuitOnLastWindowClosed(True)

    state["timer"].setInterval(120)
    state["timer"].timeout.connect(finish_startup)
    state["timer"].start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
