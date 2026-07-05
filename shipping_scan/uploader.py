import time
from collections import defaultdict
from datetime import datetime

import requests

from .config import (
    OUTBOUND_SHEET_NAME,
    OUTBOUND_SPREADSHEET_ID,
    OUTBOUND_WEB_APP_URL,
    UPLOAD_RETRIES,
    UPLOAD_TIMEOUT,
)
from .data_sources import normalize_match_text
from .models import OutboundItem, Shipment


def confirmed_date_time(shipment: Shipment) -> tuple[str, str]:
    confirmed_at = shipment.completed_at or shipment.saved_at
    if not confirmed_at:
        return "", ""
    return (
        confirmed_at.strftime("%Y-%m-%d"),
        confirmed_at.strftime("%H:%M:%S"),
    )


def build_confirmed_values(
    shipments: list[Shipment],
    outbound_items: list[OutboundItem] | None,
    store_name: str = "",
) -> list[list[str]]:
    planned_lookup = {
        (
            normalize_match_text(item.order_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ): item
        for item in (outbound_items or [])
    }
    eu_size_lookup = {
        (
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ): item.eu_size
        for item in (outbound_items or [])
    }
    rows = [[
        "날짜",
        "확정 시간",
        "매장명",
        "처리",
        "구분",
        "운송장번호",
        "주문번호",
        "품번",
        "EU 사이즈",
        "사이즈",
        "수량",
        "비고",
    ]]

    for shipment in shipments:
        grouped: dict[tuple[str, str, str], int] = defaultdict(int)
        scanned_lookup = {}
        for scanned in shipment.products:
            product = scanned.product
            key = (
                normalize_match_text(scanned.order_number),
                normalize_match_text(product.item_no),
                normalize_match_text(product.size),
            )
            grouped[key] += 1
            scanned_lookup[key] = scanned

        confirmed_date, confirmed_time = confirmed_date_time(shipment)
        for key, quantity in grouped.items():
            scanned = scanned_lookup[key]
            product = scanned.product
            source = planned_lookup.get(key)
            rows.append([
                confirmed_date,
                confirmed_time,
                store_name,
                "확정",
                shipment.tab_name,
                shipment.tracking_number,
                source.order_number if source else scanned.order_number,
                source.item_no if source else product.item_no,
                (
                    source.eu_size
                    if source
                    else eu_size_lookup.get((key[1], key[2]), "")
                ),
                source.size if source else product.size,
                str(quantity),
                shipment.note,
            ])
    return rows


def build_cancelled_outbound_values(
    cancelled_items: list[tuple[OutboundItem, str]] | None,
    store_name: str = "",
    tab_name: str = "",
) -> list[list[str]]:
    if not cancelled_items:
        return []
    cancelled_at = datetime.now()
    cancelled_date = cancelled_at.strftime("%Y-%m-%d")
    cancelled_time = cancelled_at.strftime("%H:%M:%S")
    rows = []
    for item, note in cancelled_items:
        rows.append([
            cancelled_date,
            cancelled_time,
            store_name,
            "취소",
            tab_name,
            "",
            item.order_number,
            item.item_no,
            item.eu_size,
            item.size,
            "",
            note,
        ])
    return rows


def build_comparison_lookup(
    shipments: list[Shipment],
    cancelled_items: list[tuple[OutboundItem, str]] | None,
) -> tuple[dict[tuple[str, str, str], int], dict[tuple[str, str, str], str]]:
    confirmed_counts: dict[tuple[str, str, str], int] = defaultdict(int)
    for shipment in shipments:
        for scanned in shipment.products:
            product = scanned.product
            key = (
                normalize_match_text(scanned.order_number),
                normalize_match_text(product.item_no),
                normalize_match_text(product.size),
            )
            confirmed_counts[key] += 1

    cancel_notes = {
        (
            normalize_match_text(item.order_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ): note
        for item, note in (cancelled_items or [])
    }
    return confirmed_counts, cancel_notes


def comparison_columns_for_item(
    item: OutboundItem | None,
    quantity: int,
    confirmed_counts: dict[tuple[str, str, str], int],
    cancel_notes: dict[tuple[str, str, str], str],
    upload_date: str,
    store_name: str,
    tab_name: str,
) -> list[str]:
    if item is None:
        return ["", "", "", "", "", "", "", "", "", "", ""]

    key = (
        normalize_match_text(item.order_number),
        normalize_match_text(item.item_no),
        normalize_match_text(item.size),
    )
    planned_qty = item.planned_qty
    confirmed_qty = confirmed_counts.get(key, quantity)
    cancel_note = cancel_notes.get(key, "")
    missing_qty = max(planned_qty - confirmed_qty, 0)
    if cancel_note:
        result = "취소"
    elif missing_qty > 0:
        result = "미출고"
    else:
        result = ""

    return [
        upload_date,
        store_name,
        tab_name,
        item.order_number,
        item.item_no,
        item.eu_size,
        item.size,
        str(planned_qty),
        "" if confirmed_qty == 0 else str(confirmed_qty),
        "" if missing_qty == 0 else str(missing_qty),
        result if not cancel_note else f"{result} / {cancel_note}",
    ]


def upload_confirmed_shipments(
    shipments: list[Shipment],
    outbound_items: list[OutboundItem] | None,
    web_app_url: str = OUTBOUND_WEB_APP_URL,
    spreadsheet_id: str = OUTBOUND_SPREADSHEET_ID,
    sheet_name: str = OUTBOUND_SHEET_NAME,
    include_order_number: bool = False,
    append: bool = False,
    store_name: str = "",
    tab_name: str = "",
    cancelled_outbound_items: list[tuple[OutboundItem, str]] | None = None,
) -> None:
    values = build_confirmed_values(shipments, outbound_items, store_name)
    cancelled_values = build_cancelled_outbound_values(
        cancelled_outbound_items,
        store_name,
        tab_name,
    )
    values.extend(cancelled_values)

    comparison_headers = [
        "비교 날짜",
        "출고 매장",
        "구분",
        "원본 주문번호",
        "원본 품번",
        "원본 EU 사이즈",
        "원본 사이즈",
        "원본 수량",
        "확정 수량",
        "차이 수량",
        "비교 결과",
    ]
    values[0].extend([""] + comparison_headers)
    confirmed_counts, cancel_notes = build_comparison_lookup(
        shipments,
        cancelled_outbound_items,
    )
    planned_lookup = {
        (
            normalize_match_text(item.order_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ): item
        for item in (outbound_items or [])
    }
    row_index = 1
    for shipment in shipments:
        grouped: dict[tuple[str, str, str], int] = defaultdict(int)
        for scanned in shipment.products:
            product = scanned.product
            key = (
                normalize_match_text(scanned.order_number),
                normalize_match_text(product.item_no),
                normalize_match_text(product.size),
            )
            grouped[key] += 1
        for key, quantity in grouped.items():
            source = planned_lookup.get(key)
            upload_date, _upload_time = confirmed_date_time(shipment)
            values[row_index].extend(
                [""] + comparison_columns_for_item(
                    source,
                    quantity,
                    confirmed_counts,
                    cancel_notes,
                    upload_date,
                    store_name,
                    shipment.tab_name,
                )
            )
            row_index += 1

    cancelled_lookup = {
        (
            normalize_match_text(item.order_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        ): item
        for item, _note in (cancelled_outbound_items or [])
    }
    for item, _note in (cancelled_outbound_items or []):
        upload_date = datetime.now().strftime("%Y-%m-%d")
        key = (
            normalize_match_text(item.order_number),
            normalize_match_text(item.item_no),
            normalize_match_text(item.size),
        )
        values[row_index].extend(
            [""] + comparison_columns_for_item(
                cancelled_lookup.get(key, item),
                0,
                confirmed_counts,
                cancel_notes,
                upload_date,
                store_name,
                tab_name,
            )
        )
        row_index += 1

    payload = {
        "spreadsheetId": spreadsheet_id,
        "sheetName": sheet_name,
        "values": values,
        "append": append,
        "clear": not append,
    }
    last_error = None
    for attempt in range(1, UPLOAD_RETRIES + 1):
        try:
            response = requests.post(
                web_app_url,
                json=payload,
                timeout=UPLOAD_TIMEOUT,
            )
            response.raise_for_status()
            return
        except requests.RequestException as exc:
            last_error = exc
            if attempt < UPLOAD_RETRIES:
                time.sleep(2)
    raise RuntimeError(f"출고 확정 시트 업로드에 실패했습니다: {last_error}")


def build_kashion_confirmed_values(
    shipments: list[Shipment],
    outbound_items: list[OutboundItem] | None,
    store_name: str = "",
) -> list[list[str]]:
    return build_confirmed_values(shipments, outbound_items, store_name)
