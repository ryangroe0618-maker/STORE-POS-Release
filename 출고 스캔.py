# -*- coding: utf-8 -*-

import importlib.util
import os
import sys
from pathlib import Path


def _use_project_python() -> None:
    if getattr(sys, "frozen", False):
        return

    if importlib.util.find_spec("PySide6") is not None:
        return

    project_root = Path(__file__).resolve().parent.parent
    candidates = [
        project_root / ".venv" / "bin" / "python",
        project_root / ".venv" / "Scripts" / "python.exe",
    ]
    for python_path in candidates:
        if python_path.exists():
            os.execv(
                str(python_path),
                [str(python_path), str(Path(__file__).resolve()), *sys.argv[1:]],
            )

    raise RuntimeError(
        "PySide6가 설치된 프로젝트 가상환경(.venv)을 찾지 못했습니다."
    )


_use_project_python()

from PySide6.QtWidgets import QApplication, QMessageBox

from shipping_scan.config import DATABASE_PATH
from shipping_scan.data_sources import fetch_product_index
from shipping_scan.main_window import ShippingScanWindow
from shipping_scan.repository import ShipmentRepository


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("GROW ERP 출고 스캔")

    try:
        product_index = fetch_product_index()
    except Exception as exc:
        QMessageBox.critical(
            None,
            "출고 데이터 오류",
            f"{exc}\n\n인터넷 연결과 제품 정보 시트를 확인해 주세요.",
        )
        raise SystemExit(1) from exc

    repository = ShipmentRepository(DATABASE_PATH)
    window = ShippingScanWindow(
        product_index,
        repository,
        [],
    )
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
