# -*- coding: utf-8 -*-

from __future__ import annotations

from pathlib import Path
import shutil
import sys


def runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def data_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return runtime_root()


APP_DIR = runtime_root() / "pos"
ROOT_DATA_DIR = data_root()
DATA_DIR = ROOT_DATA_DIR / "pos"
LEGACY_DATA_DIR = ROOT_DATA_DIR / "스퀘어원 행사 pos"
DATA_DIR.mkdir(parents=True, exist_ok=True)
POS_GOOGLE_PATH = APP_DIR / "pos_google.py"


def migrate_legacy_data_dir() -> None:
    if not LEGACY_DATA_DIR.exists() or LEGACY_DATA_DIR == DATA_DIR:
        return

    for filename in ("pos_sales.db", "pos_login_cache.json"):
        source = LEGACY_DATA_DIR / filename
        target = DATA_DIR / filename
        if source.exists() and not target.exists():
            try:
                shutil.copy2(source, target)
            except OSError:
                pass

    legacy_cache = LEGACY_DATA_DIR / "cache"
    target_cache = DATA_DIR / "cache"
    if legacy_cache.exists():
        for source in legacy_cache.rglob("*"):
            if not source.is_file():
                continue
            relative = source.relative_to(legacy_cache)
            target = target_cache / relative
            if target.exists():
                continue
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            except OSError:
                pass


migrate_legacy_data_dir()

SALES_DB_PATH = DATA_DIR / "pos_sales.db"
SHIPPING_SCAN_DB_PATH = data_root() / "출고_스캔.db"
SHIPPING_SCAN_CLOSE_FLAG = data_root() / "pos_closeout_done.flag"
POS_PID_PATH = DATA_DIR / "grow_pos.pid"
POS_LOGIN_CACHE_PATH = DATA_DIR / "pos_login_cache.json"

APP_NAME = "GROW POS"

CLOSING_WEB_APP_URL = "https://script.google.com/macros/s/AKfycbzaMn1ciTChjV6gu2Mc60BHJ_-JHh16Vno0aJgtAxTTWgKW1Gv1DsUkAvItdgPXneQ/exec"
CLOSING_SPREADSHEET_ID = "1i16Iv_8tgAf141I8UT_AvLLkTfBMEieo73Qr9FknN50"
CLOSING_SHEET_NAME = "마감"

PAYMENT_HISTORY_WEB_APP_URL = "https://script.google.com/macros/s/AKfycbzl2-g5zl2hzR1qDMZA4Zkgs5Rq7Z73cICsh_9GqyUaOLUdbofxbFAH2PextVu2Q8LA/exec"
PAYMENT_HISTORY_SPREADSHEET_ID = "1i16Iv_8tgAf141I8UT_AvLLkTfBMEieo73Qr9FknN50"
PAYMENT_HISTORY_SHEET_NAME = "결제 내역"

UPLOAD_TIMEOUT = (10, 120)
