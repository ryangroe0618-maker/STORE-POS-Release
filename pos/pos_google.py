# -*- coding: utf-8 -*-

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qs, urlparse

import requests


PRODUCT_INFO_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTw5vRa1eOkJkyOKPS-gz2rAqC4CcRqAO-qTGFh-wzQcP_p1c8SSB4V4CwqoLyOe1hZibDRsDEceomG/"
    "pub?gid=0&single=true&output=csv"
)
NORTH_FACE_DISCOUNT_RATE_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTw5vRa1eOkJkyOKPS-gz2rAqC4CcRqAO-qTGFh-wzQcP_p1c8SSB4V4CwqoLyOe1hZibDRsDEceomG/"
    "pub?gid=1991382423&single=true&output=csv"
)
PUMA_YEOJU_DISCOUNT_RATE_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTw5vRa1eOkJkyOKPS-gz2rAqC4CcRqAO-qTGFh-wzQcP_p1c8SSB4V4CwqoLyOe1hZibDRsDEceomG/"
    "pub?gid=504358853&single=true&output=csv"
)
SQUAREONE_CURRENT_STOCK_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTPSUW1W1iSIvGGrLkp1WHj6Dy_k4NQHv5xOZR4xviYMsZWUb6ZBQ4PqeI31RM_keSDaXeQsYyNLAav/"
    "pub?gid=1240644793&single=true&output=csv"
)
STORE_ACCOUNT_URL = (
    "https://docs.google.com/spreadsheets/d/e/"
    "2PACX-1vTw5vRa1eOkJkyOKPS-gz2rAqC4CcRqAO-qTGFh-wzQcP_p1c8SSB4V4CwqoLyOe1hZibDRsDEceomG/"
    "pub?gid=1414136402&single=true&output=csv"
)

DOWNLOAD_TIMEOUT = (5, 25)
DOWNLOAD_RETRIES = 3
RETRY_SLEEP_SEC = 1.2
def runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def data_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return runtime_root()


APP_DIR = data_root() / "pos"
CACHE_DIR = APP_DIR / "cache"
PRODUCT_INFO_CACHE = CACHE_DIR / "product_info.csv"
NORTH_FACE_DISCOUNT_RATE_CACHE = CACHE_DIR / "north_face_discount_rate_v2.csv"
PUMA_YEOJU_DISCOUNT_RATE_CACHE = CACHE_DIR / "puma_yeoju_discount_rate.csv"
SQUAREONE_CURRENT_STOCK_CACHE = CACHE_DIR / "squareone_current_stock.csv"
STORE_ACCOUNT_CACHE = CACHE_DIR / "store_accounts.csv"
REFRESH_ON_NEXT_START_FLAG = CACHE_DIR / "refresh_on_next_start.flag"


@dataclass(frozen=True)
class ProductInfo:
    barcode: str
    item_no: str
    name: str
    color: str
    size: str
    price: int
    sale_price: int
    discount_rate: float
    sale_type: str
    code: str = ""


@dataclass(frozen=True)
class StockInfo:
    item_no: str
    name: str
    color: str
    size: str
    stock: int


@dataclass(frozen=True)
class DiscountInfo:
    sale_price: int
    discount_rate: float


@dataclass(frozen=True)
class StoreAccount:
    store_name: str
    login_id: str
    password: str
    pos_no: str
    launch_type: str = "pos"
    close_role: str = ""
    upload_web_app_url: str = ""
    upload_spreadsheet_id: str = ""
    closing_sheet_name: str = ""
    payment_history_sheet_name: str = ""
    shipment_upload_web_app_url: str = ""
    shipment_upload_spreadsheet_id: str = ""
    payment_lookup_sheet_name: str = ""
    current_stock_url: str = ""
    purchase_stock_url: str = ""


def clean_text(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).strip())


def normalize_barcode(value) -> str:
    return clean_text(value).replace(" ", "")


def parse_price(value) -> int:
    text = clean_text(value).replace(",", "").replace("원", "")
    number = re.sub(r"[^0-9.-]", "", text)
    if number in {"", "-", ".", "-."}:
        return 0
    try:
        return int(round(float(number)))
    except ValueError:
        return 0


def parse_discount_rate(value) -> float:
    text = clean_text(value).replace("%", "")
    number = re.sub(r"[^0-9.-]", "", text)
    if number in {"", "-", ".", "-."}:
        return 0.0
    try:
        rate = float(number)
    except ValueError:
        return 0.0
    if 0 < rate < 1:
        rate *= 100
    return max(rate, 0.0)


def fetch_csv_text(url: str = PRODUCT_INFO_URL, cache_path: Path | None = None) -> str:
    text, _ = fetch_csv_text_with_source(url, cache_path)
    return text


def fetch_csv_text_with_source(url: str, cache_path: Path | None = None) -> tuple[str, bool]:
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})

    last_error = None
    for attempt in range(1, DOWNLOAD_RETRIES + 1):
        try:
            response = session.get(url, timeout=DOWNLOAD_TIMEOUT)
            response.raise_for_status()
            response.encoding = "utf-8-sig"
            if cache_path is not None:
                CACHE_DIR.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(response.text, encoding="utf-8-sig")
            return response.text, False
        except Exception as exc:
            last_error = exc
            if attempt < DOWNLOAD_RETRIES:
                time.sleep(RETRY_SLEEP_SEC)
    if cache_path is not None and cache_path.exists():
        return cache_path.read_text(encoding="utf-8-sig"), True
    raise last_error


def load_csv_text(url: str, cache_path: Path, force_refresh: bool) -> tuple[str, bool]:
    if not force_refresh and cache_path.exists():
        return cache_path.read_text(encoding="utf-8-sig"), False
    text, from_cache = fetch_csv_text_with_source(url, cache_path)
    return text, not from_cache


def parse_discount_rate_csv(csv_text: str) -> dict[str, DiscountInfo]:
    rows = csv.reader(StringIO(csv_text))
    discounts: dict[str, DiscountInfo] = {}

    for row_idx, row in enumerate(rows):
        if row_idx == 0:
            continue
        if len(row) < 5:
            continue

        item_no = clean_text(row[0])
        sale_price = parse_price(row[3])
        discount_rate = parse_discount_rate(row[4])
        if not item_no:
            continue
        if sale_price <= 0:
            continue
        discounts[item_no] = DiscountInfo(
            sale_price=sale_price,
            discount_rate=discount_rate,
        )

    return discounts


def parse_puma_yeoju_discount_rate_csv(csv_text: str) -> dict[str, DiscountInfo]:
    rows = csv.reader(StringIO(csv_text))
    discounts: dict[str, DiscountInfo] = {}

    for row_idx, row in enumerate(rows):
        if row_idx < 2:
            continue
        if len(row) < 2:
            continue

        item_no = clean_text(row[0])
        rate_text = clean_text(row[1]).replace("%", "")
        number = re.sub(r"[^0-9.-]", "", rate_text)
        if not item_no or number in {"", "-", ".", "-."}:
            continue
        try:
            rate = float(number)
        except ValueError:
            continue
        if rate <= 0:
            continue
        discounts[item_no] = DiscountInfo(
            sale_price=0,
            discount_rate=rate,
        )

    return discounts


def parse_product_csv(
    csv_text: str,
    discount_rates: dict[str, DiscountInfo] | None = None,
) -> list[ProductInfo]:
    rows = csv.reader(StringIO(csv_text))
    products: list[ProductInfo] = []
    seen_barcodes: set[str] = set()
    discount_rates = discount_rates or {}

    for row_idx, row in enumerate(rows):
        if row_idx == 0:
            continue
        if len(row) < 7:
            continue

        code = clean_text(row[0])
        barcode, item_no, name, color, size, product_price = row[1:7]
        barcode = normalize_barcode(barcode)
        item_no = clean_text(item_no)
        if not barcode or barcode in seen_barcodes:
            continue
        normal_price = parse_price(product_price)
        discount_info = discount_rates.get(item_no)
        if discount_info is not None:
            display_discount_rate = discount_info.discount_rate
            if discount_info.sale_price > 0:
                sale_price = discount_info.sale_price
            else:
                sale_price = max(
                    int(round(normal_price * (1 - display_discount_rate / 100))),
                    0,
                )
        else:
            sale_price = normal_price
            display_discount_rate = 0.0
        sale_type = "위탁"

        products.append(
            ProductInfo(
                barcode=barcode,
                item_no=item_no,
                name=clean_text(name),
                color=clean_text(color),
                size=clean_text(size),
                price=normal_price,
                sale_price=sale_price,
                discount_rate=display_discount_rate,
                sale_type=sale_type,
                code=code,
            )
        )
        seen_barcodes.add(barcode)

    return products


def parse_squareone_current_stock_csv(csv_text: str) -> dict[str, list[StockInfo]]:
    rows = csv.reader(StringIO(csv_text))
    stock_index: dict[str, list[StockInfo]] = {}

    for row_idx, row in enumerate(rows):
        if row_idx < 3:
            continue
        if len(row) < 7:
            continue

        item_no = clean_text(row[0])
        if not item_no:
            continue

        stock = StockInfo(
            item_no=item_no,
            name=clean_text(row[1]),
            color=clean_text(row[3]) if len(row) > 3 else "",
            size=clean_text(row[5]),
            stock=parse_price(row[6]),
        )
        stock_index.setdefault(item_no, []).append(stock)

    return stock_index


def is_fila_paju_store(store_name: str = "") -> bool:
    normalized = clean_text(store_name).replace(" ", "")
    return normalized in {"휠라파주", "필라파주"}


def is_puma_yeoju_store(store_name: str = "") -> bool:
    normalized = clean_text(store_name).replace(" ", "")
    return normalized in {"푸마여주"}


def parse_fila_paju_current_stock_csv(csv_text: str) -> dict[str, list[StockInfo]]:
    rows = csv.reader(StringIO(csv_text))
    stock_index: dict[str, list[StockInfo]] = {}

    for row_idx, row in enumerate(rows):
        if row_idx < 7:
            continue
        if len(row) < 14:
            continue

        style = clean_text(row[1])
        color = clean_text(row[2])
        size = clean_text(row[3])
        stock_qty = parse_price(row[13])
        if not style or not color or not size:
            continue

        item_no = f"{style}{color}"
        stock = StockInfo(
            item_no=item_no,
            name="",
            color=color,
            size=size,
            stock=stock_qty,
        )
        stock_index.setdefault(item_no, []).append(stock)

    return stock_index


def parse_puma_yeoju_current_stock_csv(csv_text: str) -> dict[str, list[StockInfo]]:
    rows = csv.reader(StringIO(csv_text))
    merged: dict[tuple[str, str], StockInfo] = {}

    for row_idx, row in enumerate(rows):
        if row_idx == 0:
            continue
        if len(row) < 4:
            continue

        item_no = clean_text(row[0])
        name = clean_text(row[1])
        size = clean_text(row[2])
        stock_qty = parse_price(row[3])
        if not item_no or not size:
            continue

        key = (item_no, size)
        current = merged.get(key)
        if current is None:
            merged[key] = StockInfo(
                item_no=item_no,
                name=name,
                color="",
                size=size,
                stock=stock_qty,
            )
        else:
            merged[key] = StockInfo(
                item_no=current.item_no,
                name=current.name or name,
                color="",
                size=current.size,
                stock=current.stock + stock_qty,
            )

    stock_index: dict[str, list[StockInfo]] = {}
    for stock in merged.values():
        stock_index.setdefault(stock.item_no, []).append(stock)
    for rows_for_item in stock_index.values():
        rows_for_item.sort(key=lambda stock: stock.size)
    return stock_index


def parse_purchase_stock_csv(csv_text: str) -> dict[str, list[StockInfo]]:
    rows = csv.reader(StringIO(csv_text))
    merged: dict[tuple[str, str], StockInfo] = {}

    for row_idx, row in enumerate(rows):
        if row_idx == 0:
            continue
        if len(row) < 4:
            continue

        item_no = clean_text(row[0])
        name = clean_text(row[1])
        size = clean_text(row[2])
        stock_qty = parse_price(row[3])
        if not item_no or not size:
            continue

        key = (item_no, size)
        current = merged.get(key)
        if current is None:
            merged[key] = StockInfo(
                item_no=item_no,
                name=name,
                color="",
                size=size,
                stock=stock_qty,
            )
        else:
            merged[key] = StockInfo(
                item_no=current.item_no,
                name=current.name or name,
                color="",
                size=current.size,
                stock=current.stock + stock_qty,
            )

    purchase_index: dict[str, list[StockInfo]] = {}
    for stock in merged.values():
        purchase_index.setdefault(stock.item_no, []).append(stock)
    for rows_for_item in purchase_index.values():
        rows_for_item.sort(key=lambda stock: stock.size)
    return purchase_index


def parse_store_account_csv(csv_text: str) -> dict[str, StoreAccount]:
    rows = csv.reader(StringIO(csv_text))
    accounts: dict[str, StoreAccount] = {}

    for row_idx, row in enumerate(rows):
        if row_idx == 0:
            continue
        if len(row) < 4:
            continue

        store_name = clean_text(row[0])
        login_id = clean_text(row[1])
        password = clean_text(row[2])
        pos_no = clean_text(row[3])
        launch_type = clean_text(row[4]).lower() if len(row) > 4 else "pos"
        close_role = clean_text(row[5]) if len(row) > 5 else ""
        upload_web_app_url = clean_text(row[6]) if len(row) > 6 else ""
        upload_spreadsheet_id = clean_text(row[7]) if len(row) > 7 else ""
        closing_sheet_name = clean_text(row[8]) if len(row) > 8 else ""
        payment_history_sheet_name = clean_text(row[9]) if len(row) > 9 else ""
        shipment_upload_web_app_url = (
            clean_text(row[10]) if len(row) > 10 else ""
        )
        shipment_upload_spreadsheet_id = (
            clean_text(row[11]) if len(row) > 11 else ""
        )
        payment_lookup_sheet_name = clean_text(row[12]) if len(row) > 12 else ""
        current_stock_url = clean_text(row[13]) if len(row) > 13 else ""
        purchase_stock_url = clean_text(row[14]) if len(row) > 14 else ""
        if launch_type not in {"pos", "scan"}:
            launch_type = "pos"
        if not store_name or not login_id or not password or not pos_no:
            continue
        accounts[login_id] = StoreAccount(
            store_name=store_name,
            login_id=login_id,
            password=password,
            pos_no=pos_no,
            launch_type=launch_type,
            close_role=close_role,
            upload_web_app_url=upload_web_app_url,
            upload_spreadsheet_id=upload_spreadsheet_id,
            closing_sheet_name=closing_sheet_name,
            payment_history_sheet_name=payment_history_sheet_name,
            shipment_upload_web_app_url=shipment_upload_web_app_url,
            shipment_upload_spreadsheet_id=shipment_upload_spreadsheet_id,
            payment_lookup_sheet_name=payment_lookup_sheet_name,
            current_stock_url=current_stock_url,
            purchase_stock_url=purchase_stock_url,
        )

    return accounts


def load_product_index(
    force_refresh: bool = True,
    store_name: str = "",
) -> tuple[dict[str, ProductInfo], bool]:
    if is_puma_yeoju_store(store_name):
        discount_url = PUMA_YEOJU_DISCOUNT_RATE_URL
        discount_cache = PUMA_YEOJU_DISCOUNT_RATE_CACHE
        discount_parser = parse_puma_yeoju_discount_rate_csv
    else:
        discount_url = NORTH_FACE_DISCOUNT_RATE_URL
        discount_cache = NORTH_FACE_DISCOUNT_RATE_CACHE
        discount_parser = parse_discount_rate_csv
    discount_rate_text, discount_rate_refreshed = load_csv_text(
        discount_url,
        discount_cache,
        force_refresh,
    )
    product_text, product_refreshed = load_csv_text(PRODUCT_INFO_URL, PRODUCT_INFO_CACHE, force_refresh)
    discount_rates = discount_parser(discount_rate_text)
    products = parse_product_csv(product_text, discount_rates)
    return (
        {product.barcode: product for product in products},
        discount_rate_refreshed and product_refreshed,
    )


def stock_cache_path_for_url(stock_url: str = "") -> Path:
    url = clean_text(stock_url)
    if not url:
        raise ValueError("매장 정보 시트 N열 현재고 링크가 필요합니다.")
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    return CACHE_DIR / f"squareone_current_stock_{digest}.csv"


def purchase_stock_cache_path_for_url(stock_url: str = "") -> Path:
    url = clean_text(stock_url)
    if not url:
        return CACHE_DIR / "purchase_stock_empty.csv"
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    return CACHE_DIR / f"purchase_stock_{digest}.csv"


def load_stock_index(
    force_refresh: bool = True,
    stock_url: str = "",
    store_name: str = "",
) -> tuple[dict[str, list[StockInfo]], bool]:
    url = clean_text(stock_url)
    if not url:
        raise ValueError("매장 정보 시트 N열 현재고 링크가 필요합니다.")
    cache_path = stock_cache_path_for_url(url)
    stock_text, stock_refreshed = load_csv_text(
        url,
        cache_path,
        force_refresh,
    )
    if is_fila_paju_store(store_name):
        return parse_fila_paju_current_stock_csv(stock_text), stock_refreshed
    if is_puma_yeoju_store(store_name):
        return parse_puma_yeoju_current_stock_csv(stock_text), stock_refreshed
    return parse_squareone_current_stock_csv(stock_text), stock_refreshed


def load_purchase_stock_index(
    force_refresh: bool = True,
    purchase_stock_url: str = "",
) -> tuple[dict[str, list[StockInfo]], bool]:
    url = clean_text(purchase_stock_url)
    if not url:
        return {}, False
    cache_path = purchase_stock_cache_path_for_url(url)
    stock_text, stock_refreshed = load_csv_text(url, cache_path, force_refresh)
    return parse_purchase_stock_csv(stock_text), stock_refreshed


def load_pos_data(
    force_refresh: bool = True,
    stock_url: str = "",
    store_name: str = "",
    purchase_stock_url: str = "",
):
    stock_cache_path = stock_cache_path_for_url(stock_url)
    discount_cache_path = (
        PUMA_YEOJU_DISCOUNT_RATE_CACHE
        if is_puma_yeoju_store(store_name)
        else NORTH_FACE_DISCOUNT_RATE_CACHE
    )
    cache_paths = [
        PRODUCT_INFO_CACHE,
        discount_cache_path,
        stock_cache_path,
    ]
    purchase_url = clean_text(purchase_stock_url)
    if purchase_url:
        cache_paths.append(purchase_stock_cache_path_for_url(purchase_url))
    force_refresh = (
        force_refresh
        or REFRESH_ON_NEXT_START_FLAG.exists()
        or not all(path.exists() for path in cache_paths)
    )

    product_index, product_refreshed = load_product_index(force_refresh, store_name)
    stock_index, stock_refreshed = load_stock_index(
        force_refresh,
        stock_url,
        store_name,
    )
    purchase_stock_index, purchase_stock_refreshed = load_purchase_stock_index(
        force_refresh,
        purchase_url,
    )

    if (
        force_refresh
        and product_refreshed
        and stock_refreshed
        and (not purchase_url or purchase_stock_refreshed)
        and REFRESH_ON_NEXT_START_FLAG.exists()
    ):
        REFRESH_ON_NEXT_START_FLAG.unlink()

    return product_index, stock_index, purchase_stock_index


def spreadsheet_id_from_url(url: str) -> str:
    match = re.search(r"/spreadsheets/d/([^/]+)/", str(url or ""))
    if not match:
        return ""
    spreadsheet_id = match.group(1)
    return "" if spreadsheet_id == "e" else spreadsheet_id


def sheet_name_from_url(url: str, fallback: str = "사입 재고") -> str:
    parsed = urlparse(str(url or ""))
    query = parse_qs(parsed.query)
    for key in ("sheet", "sheetName", "gidName"):
        values = query.get(key)
        if values and clean_text(values[0]):
            return clean_text(values[0])
    return fallback


def load_store_accounts(force_refresh: bool = True) -> dict[str, StoreAccount]:
    account_text, _ = load_csv_text(STORE_ACCOUNT_URL, STORE_ACCOUNT_CACHE, force_refresh)
    return parse_store_account_csv(account_text)


def mark_refresh_on_next_start():
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    REFRESH_ON_NEXT_START_FLAG.write_text("refresh", encoding="utf-8")
