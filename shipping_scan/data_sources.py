import csv
import re
import time
from collections import defaultdict
from datetime import date, datetime
from io import StringIO

import requests

from .config import DOWNLOAD_RETRIES, DOWNLOAD_TIMEOUT, PRODUCT_INFO_URL
from .models import OutboundItem, ProductInfo


GROW_OUTBOUND_STORE_CODES = {
    "사무실-사무실": "DW-OFC",
    "사무실-스퀘어원": "DW-SQ",
    "사무실-구월": "DW-GW",
    "사무실-부천": "DW-BC",
    "사무실-S마켓": "DW-SMKT",
    "사무실-반품": "DW-RT",
    "사무실-아디다스키즈": "DW-ADK",
    "사무실-푸마여주": "DW-YJ",
}


def clean_text(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).strip())


def normalize_barcode(value) -> str:
    text = clean_text(value).replace(" ", "")
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def parse_price(value) -> int:
    number = re.sub(r"[^0-9.-]", "", clean_text(value).replace(",", ""))
    if number in {"", "-", ".", "-."}:
        return 0
    try:
        return int(round(float(number)))
    except ValueError:
        return 0


def format_price(value: int) -> str:
    return f"{value:,}원" if value else ""


def fetch_csv_text(url: str) -> str:
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    last_error = None

    for attempt in range(1, DOWNLOAD_RETRIES + 1):
        try:
            response = session.get(url, timeout=DOWNLOAD_TIMEOUT)
            response.raise_for_status()
            response.encoding = "utf-8-sig"
            return response.text
        except Exception as exc:
            last_error = exc
            if attempt < DOWNLOAD_RETRIES:
                time.sleep(1.5)

    raise RuntimeError(f"CSV 다운로드에 실패했습니다: {last_error}")


def fetch_product_index() -> dict[str, ProductInfo]:
    return parse_product_index(fetch_csv_text(PRODUCT_INFO_URL))


def parse_product_index(csv_text: str) -> dict[str, ProductInfo]:
    rows = csv.reader(StringIO(csv_text))
    index: dict[str, ProductInfo] = {}

    for row_number, row in enumerate(rows):
        if row_number == 0:
            continue
        if len(row) < 7:
            continue

        code = clean_text(row[0]) if row else ""
        barcode, item_no, name, color, size, price = row[1:7]
        barcode = normalize_barcode(barcode)
        if not barcode or barcode in index:
            continue

        index[barcode] = ProductInfo(
            barcode=barcode,
            item_no=clean_text(item_no),
            name=clean_text(name),
            color=clean_text(color),
            size=clean_text(size),
            price=parse_price(price),
            code=code,
        )

    if not index:
        raise ValueError(
            "제품 정보 시트의 B:G 열에서 유효한 바코드를 찾지 못했습니다."
        )
    return index


def normalize_match_text(value) -> str:
    return clean_text(value).replace(" ", "").upper()


def is_grow_store(value) -> bool:
    return clean_text(value).replace(" ", "").lower() == "그로우"


def store_name_prefix(value) -> str:
    return re.split(r"\s*[-–—−]\s*", clean_text(value), maxsplit=1)[0].strip()


def normalize_store_key(value) -> str:
    return re.sub(r"\s+", "", clean_text(value).replace("–", "-").replace("—", "-").replace("−", "-"))


def outbound_store_code(store_value, target_store: str) -> str:
    store = clean_text(store_value)
    if is_grow_store(target_store):
        return GROW_OUTBOUND_STORE_CODES.get(normalize_store_key(store), store)
    return store


def matches_target_store(store_value, target_store: str) -> bool:
    store = clean_text(store_value)
    if store == clean_text(target_store):
        return True
    if is_grow_store(target_store):
        compact_store = store.replace(" ", "")
        return (
            store_name_prefix(store).replace(" ", "") == "사무실"
            or compact_store.startswith("사무실-")
            or compact_store.startswith("사무실–")
            or compact_store.startswith("사무실—")
            or compact_store.startswith("사무실−")
        )
    return False


def matches_target_date(date_value, target_date: date, target_store: str) -> bool:
    if is_grow_store(target_store):
        return True
    return parse_sheet_date(date_value, target_date) == target_date


def parse_sheet_date(value: str, reference_date: date) -> date | None:
    text = clean_text(value)
    if not text:
        return None

    for date_format in ("%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, date_format).date()
        except ValueError:
            pass

    match = re.search(r"(\d{1,2})월\s*(\d{1,2})일", text)
    if match:
        return date(
            reference_date.year,
            int(match.group(1)),
            int(match.group(2)),
        )
    return None


def parse_quantity(value) -> int:
    text = clean_text(value).replace(",", "")
    try:
        return int(round(float(text)))
    except (TypeError, ValueError):
        return 0


def build_product_variant_lookup(
    product_index: dict[str, ProductInfo],
) -> dict[tuple[str, str], ProductInfo]:
    lookup = {}
    for product in product_index.values():
        key = (
            normalize_match_text(product.item_no),
            normalize_match_text(product.size),
        )
        lookup.setdefault(key, product)
    return lookup


def parse_poizon_outbound(
    csv_text: str,
    product_index: dict[str, ProductInfo],
    target_date: date | None = None,
    target_store: str = "스퀘어원",
) -> list[OutboundItem]:
    target_date = target_date or date.today()
    product_lookup = build_product_variant_lookup(product_index)
    aggregated: dict[tuple[str, str, str, str, str], int] = defaultdict(int)

    for row_number, row in enumerate(csv.reader(StringIO(csv_text))):
        if row_number == 0 or len(row) < 11:
            continue
        if not matches_target_date(row[0], target_date, target_store):
            continue

        order_number = clean_text(row[2]) if len(row) > 2 else ""
        item_no, eu_size, size, quantity, store = row[6:11]
        if not matches_target_store(store, target_store):
            continue
        store_code = outbound_store_code(store, target_store)

        item_no = clean_text(item_no)
        eu_size = clean_text(eu_size)
        size = clean_text(size)
        quantity = parse_quantity(quantity)
        if not item_no or not size or quantity <= 0:
            continue
        aggregated[(order_number, item_no, eu_size, size, store_code)] += quantity

    items = []
    for (
        order_number,
        item_no,
        eu_size,
        size,
        store_code,
    ), planned_qty in aggregated.items():
        product = product_lookup.get(
            (
                normalize_match_text(item_no),
                normalize_match_text(size),
            )
        )
        items.append(
            OutboundItem(
                item_no=item_no,
                eu_size=eu_size,
                size=size,
                planned_qty=planned_qty,
                product=product,
                order_number=order_number,
                store=store_code,
            )
        )

    return sorted(
        items,
        key=lambda item: (
            normalize_match_text(item.order_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ),
    )


def parse_kashion_outbound(
    csv_text: str,
    product_index: dict[str, ProductInfo],
    target_date: date | None = None,
    target_store: str = "스퀘어원",
) -> list[OutboundItem]:
    target_date = target_date or date.today()
    product_lookup = build_product_variant_lookup(product_index)
    items = []

    for row_number, row in enumerate(csv.reader(StringIO(csv_text))):
        if row_number == 0 or len(row) < 11:
            continue

        sheet_date, order_number, item_no, size, quantity, store = (
            row[0],
            row[3],
            row[7],
            row[8],
            row[9],
            row[10],
        )
        if parse_sheet_date(sheet_date, target_date) != target_date:
            continue
        if not matches_target_store(store, target_store):
            continue

        item_no = clean_text(item_no)
        size = clean_text(size)
        quantity = parse_quantity(quantity)
        if not item_no or not size or quantity <= 0:
            continue
        product = product_lookup.get(
            (
                normalize_match_text(item_no),
                normalize_match_text(size),
            )
        )
        items.append(
            OutboundItem(
                item_no=item_no,
                eu_size="",
                size=size,
                planned_qty=quantity,
                product=product,
                source_date=clean_text(sheet_date),
                order_number=clean_text(order_number),
                store=outbound_store_code(store, target_store),
            )
        )

    return sorted(
        items,
        key=lambda item: (
            clean_text(item.source_date),
            clean_text(item.order_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ),
    )


def parse_buyma_outbound(
    csv_text: str,
    product_index: dict[str, ProductInfo],
    target_date: date | None = None,
    target_store: str = "스퀘어원",
) -> list[OutboundItem]:
    target_date = target_date or date.today()
    product_lookup = build_product_variant_lookup(product_index)
    items = []

    for row_number, row in enumerate(csv.reader(StringIO(csv_text))):
        if row_number == 0 or len(row) < 11:
            continue

        (
            sheet_date,
            _original_date,
            _platform,
            order_number,
            _last_four,
            _brand,
            _code,
            item_no,
            size,
            quantity,
            store,
        ) = row[:11]
        if parse_sheet_date(sheet_date, target_date) != target_date:
            continue
        if not matches_target_store(store, target_store):
            continue

        item_no = clean_text(item_no)
        size = clean_text(size)
        quantity = parse_quantity(quantity)
        if not item_no or not size or quantity <= 0:
            continue
        product = product_lookup.get(
            (
                normalize_match_text(item_no),
                normalize_match_text(size),
            )
        )
        items.append(
            OutboundItem(
                item_no=item_no,
                eu_size="",
                size=size,
                planned_qty=quantity,
                product=product,
                source_date=clean_text(sheet_date),
                order_number=clean_text(order_number),
                store=outbound_store_code(store, target_store),
            )
        )

    return sorted(
        items,
        key=lambda item: (
            clean_text(item.source_date),
            clean_text(item.order_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ),
    )


def parse_store_outbound(
    csv_text: str,
    product_index: dict[str, ProductInfo],
    target_date: date | None = None,
    target_store: str = "스퀘어원",
) -> list[OutboundItem]:
    target_date = target_date or date.today()
    product_lookup = build_product_variant_lookup(product_index)
    aggregated: dict[tuple[str, str, str, str], int] = defaultdict(int)

    for row_number, row in enumerate(csv.reader(StringIO(csv_text))):
        if row_number == 0 or len(row) < 8:
            continue

        sheet_date, _platform, _brand, _code, item_no, size, quantity, store = row[:8]
        if not matches_target_date(sheet_date, target_date, target_store):
            continue
        if not matches_target_store(store, target_store):
            continue
        store_code = outbound_store_code(store, target_store)

        item_no = clean_text(item_no)
        size = clean_text(size)
        quantity = parse_quantity(quantity)
        if not item_no or not size or quantity <= 0:
            continue
        aggregated[(clean_text(sheet_date), item_no, size, store_code)] += quantity

    items = []
    for (sheet_date, item_no, size, store_code), planned_qty in aggregated.items():
        product = product_lookup.get(
            (
                normalize_match_text(item_no),
                normalize_match_text(size),
            )
        )
        items.append(
            OutboundItem(
                item_no=item_no,
                eu_size="",
                size=size,
                planned_qty=planned_qty,
                product=product,
                source_date=sheet_date,
                store=store_code,
            )
        )

    return sorted(
        items,
        key=lambda item: (
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ),
    )


def parse_kr_outbound(
    csv_text: str,
    product_index: dict[str, ProductInfo],
    target_date: date | None = None,
    target_store: str = "스퀘어원",
) -> list[OutboundItem]:
    target_date = target_date or date.today()
    product_lookup = build_product_variant_lookup(product_index)
    aggregated: dict[tuple[str, str, str, str, str, str], int] = defaultdict(int)

    for row_number, row in enumerate(csv.reader(StringIO(csv_text))):
        if row_number == 0 or len(row) < 11:
            continue

        (
            sheet_date,
            _division,
            _platform,
            order_number,
            tracking_number,
            _brand,
            _code,
            item_no,
            size,
            quantity,
            store,
        ) = row[:11]
        if not matches_target_date(sheet_date, target_date, target_store):
            continue
        if not matches_target_store(store, target_store):
            continue
        store_code = outbound_store_code(store, target_store)

        item_no = clean_text(item_no)
        size = clean_text(size)
        quantity = parse_quantity(quantity)
        if not item_no or not size or quantity <= 0:
            continue
        aggregated[
            (
                clean_text(sheet_date),
                clean_text(order_number),
                clean_text(tracking_number),
                item_no,
                size,
                store_code,
            )
        ] += quantity

    items = []
    for (
        sheet_date,
        order_number,
        tracking_number,
        item_no,
        size,
        store_code,
    ), planned_qty in aggregated.items():
        product = product_lookup.get(
            (
                normalize_match_text(item_no),
                normalize_match_text(size),
            )
        )
        items.append(
            OutboundItem(
                item_no=item_no,
                eu_size="",
                size=size,
                planned_qty=planned_qty,
                product=product,
                source_date=sheet_date,
                order_number=order_number,
                tracking_number=tracking_number,
                store=store_code,
            )
        )

    return sorted(
        items,
        key=lambda item: (
            normalize_match_text(item.order_number),
            normalize_match_text(item.tracking_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ),
    )
