# -*- coding: utf-8 -*-

from __future__ import annotations

from pathlib import Path
import sys


def runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def data_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return runtime_root()


APP_DIR = runtime_root() / "스퀘어원 행사 pos"
DATA_DIR = data_root() / "스퀘어원 행사 pos"
DATA_DIR.mkdir(parents=True, exist_ok=True)
POS_GOOGLE_PATH = APP_DIR / "스퀘어원 행사 pos_google.py"

SALES_DB_PATH = DATA_DIR / "pos_sales.db"
SHIPPING_SCAN_DB_PATH = data_root() / "출고_스캔.db"
SHIPPING_SCAN_CLOSE_FLAG = data_root() / "pos_closeout_done.flag"
POS_PID_PATH = DATA_DIR / "squareone_pos.pid"
POS_LOGIN_CACHE_PATH = DATA_DIR / "pos_login_cache.json"

APP_NAME = "GROW 스퀘어원 행사 POS"

CLOSING_WEB_APP_URL = "https://script.google.com/macros/s/AKfycbzaMn1ciTChjV6gu2Mc60BHJ_-JHh16Vno0aJgtAxTTWgKW1Gv1DsUkAvItdgPXneQ/exec"
CLOSING_SPREADSHEET_ID = "1i16Iv_8tgAf141I8UT_AvLLkTfBMEieo73Qr9FknN50"
CLOSING_SHEET_NAME = "마감"

PAYMENT_HISTORY_WEB_APP_URL = "https://script.google.com/macros/s/AKfycbzl2-g5zl2hzR1qDMZA4Zkgs5Rq7Z73cICsh_9GqyUaOLUdbofxbFAH2PextVu2Q8LA/exec"
PAYMENT_HISTORY_SPREADSHEET_ID = "1i16Iv_8tgAf141I8UT_AvLLkTfBMEieo73Qr9FknN50"
PAYMENT_HISTORY_SHEET_NAME = "결제 내역"

PREPUNCH_SPREADSHEET_ID = "1HeXjvPv80JSzgZQ1I0PzS42loOzsb6CnLI71M4f8OOQ"
PREPUNCH_SHEET_NAME = "선펀칭"

UPLOAD_TIMEOUT = (10, 120)
