# -*- coding: utf-8 -*-

from __future__ import annotations

import csv
import sqlite3
import time
from urllib.parse import quote

import requests

from pos_config import (
    CLOSING_SHEET_NAME,
    CLOSING_SPREADSHEET_ID,
    CLOSING_WEB_APP_URL,
    PAYMENT_HISTORY_SHEET_NAME,
    PAYMENT_HISTORY_SPREADSHEET_ID,
    PAYMENT_HISTORY_WEB_APP_URL,
    SALES_DB_PATH,
    UPLOAD_TIMEOUT,
)
from pos_models import discount_rate_text, export_note


PAYMENT_METHODS = ["카드", "현금", "미펀칭", "계좌이체", "GROW", "선펀칭"]
PAYMENT_METHOD_ALIASES = {
    "간편결제": "미펀칭",
}

PAYMENT_COLUMNS = [
    "매장명",
    "날짜",
    "구분",
    "거래유형",
    "POS",
    "영수증 번호",
    "시간",
    "품번",
    "상품명",
    "컬러",
    "사이즈",
    "수량",
    "정상가",
    "할인율",
    "할인 금액",
    "판매가",
    "결제 금액",
    "카드",
    "현금",
    "미펀칭",
    "계좌이체",
    "GROW",
    "선펀칭",
    "거스름/환불",
    "비고",
    "상태",
]

UNPUNCHED_SHEET_NAME = "미펀칭"


def split_sold_at(sold_at: str) -> tuple[str, str]:
    date_text, _, time_text = str(sold_at or "").partition(" ")
    return date_text, time_text[:8] if time_text else ""


def blank_if_zero(value: int):
    return "" if int(value) == 0 else value


def payment_entries_from_summary(raw_summary: str) -> list[tuple[str, int]]:
    entries = []
    if not raw_summary:
        return entries

    for payment in str(raw_summary).split("|"):
        method, _, amount_text = payment.partition(":")
        method = PAYMENT_METHOD_ALIASES.get(method, method)
        if method not in PAYMENT_METHODS:
            continue
        try:
            amount = int(amount_text)
        except ValueError:
            continue
        if amount != 0:
            entries.append((method, amount))
    return entries


def payment_amounts_from_summary(raw_summary: str) -> dict[str, int]:
    amounts = {method: 0 for method in PAYMENT_METHODS}
    for method, amount in payment_entries_from_summary(raw_summary):
        amounts[method] += amount
    return amounts


def closing_rows_for_date(close_date: str) -> tuple[list[str], list[list]]:
    with sqlite3.connect(SALES_DB_PATH) as conn:
        rows = conn.execute(
            """
            SELECT
                s.id,
                (
                    SELECT COUNT(*)
                    FROM sales s2
                    WHERE DATE(s2.sold_at) = DATE(s.sold_at)
                      AND s2.id <= s.id
                ) AS display_no,
                s.sold_at,
                si.item_no,
                COALESCE(NULLIF(si.category, ''), '일반') AS category,
                COALESCE(NULLIF(si.transaction_type, ''), '판매') AS transaction_type,
                s.store_name,
                s.register_name,
                si.name,
                si.color,
                si.size,
                si.qty,
                COALESCE(NULLIF(si.normal_price, 0), si.price) AS normal_price,
                si.discount_rate,
                si.price,
                si.total,
                s.paid_total,
                s.change_amount,
                COALESCE(si.note, ''),
                s.status,
                COALESCE((
                    SELECT GROUP_CONCAT(method_amount, '|')
                    FROM (
                        SELECT p.method || ':' || p.amount AS method_amount
                        FROM sale_payments p
                        WHERE p.sale_id = s.id
                        ORDER BY p.id
                    )
                ), '')
            FROM sales s
            JOIN sale_items si ON si.sale_id = s.id
            WHERE s.sold_at LIKE ?
            GROUP BY si.id
            ORDER BY s.id, si.id
            """,
            (f"{close_date}%",),
        ).fetchall()

    return PAYMENT_COLUMNS, _format_payment_rows(rows)


def payment_history_rows(sale_id: int | None = None) -> tuple[list[str], list[list]]:
    where_clause = "WHERE s.id = ?" if sale_id is not None else ""
    params = (sale_id,) if sale_id is not None else ()

    with sqlite3.connect(SALES_DB_PATH) as conn:
        rows = conn.execute(
            f"""
            SELECT
                s.id,
                (
                    SELECT COUNT(*)
                    FROM sales s2
                    WHERE DATE(s2.sold_at) = DATE(s.sold_at)
                      AND s2.id <= s.id
                ) AS display_no,
                s.sold_at,
                si.item_no,
                COALESCE(NULLIF(si.category, ''), '일반') AS category,
                COALESCE(NULLIF(si.transaction_type, ''), '판매') AS transaction_type,
                s.store_name,
                s.register_name,
                si.name,
                si.color,
                si.size,
                si.qty,
                COALESCE(NULLIF(si.normal_price, 0), si.price) AS normal_price,
                si.discount_rate,
                si.price,
                si.total,
                s.change_amount,
                COALESCE(si.note, ''),
                s.status,
                COALESCE((
                    SELECT GROUP_CONCAT(method_amount, '|')
                    FROM (
                        SELECT p.method || ':' || p.amount AS method_amount
                        FROM sale_payments p
                        WHERE p.sale_id = s.id
                        ORDER BY p.id
                    )
                ), '')
            FROM sales s
            JOIN sale_items si ON si.sale_id = s.id
            {where_clause}
            GROUP BY si.id
            ORDER BY s.id, si.id
            """,
            params,
        ).fetchall()

    return PAYMENT_COLUMNS, _format_payment_rows(rows)


def unpunched_rows(
    *,
    sale_id: int | None = None,
    close_date: str | None = None,
) -> tuple[list[str], list[list]]:
    filters = [
        """
        EXISTS (
            SELECT 1
            FROM sale_payments up
            WHERE up.sale_id = s.id
              AND up.method IN ('미펀칭', '간편결제')
              AND up.amount != 0
        )
        """
    ]
    params = []
    if sale_id is not None:
        filters.append("s.id = ?")
        params.append(sale_id)
    if close_date is not None:
        filters.append("s.sold_at LIKE ?")
        params.append(f"{close_date}%")
    where_clause = "WHERE " + " AND ".join(filters)

    with sqlite3.connect(SALES_DB_PATH) as conn:
        rows = conn.execute(
            f"""
            SELECT
                s.id,
                (
                    SELECT COUNT(*)
                    FROM sales s2
                    WHERE DATE(s2.sold_at) = DATE(s.sold_at)
                      AND s2.id <= s.id
                ) AS display_no,
                s.sold_at,
                si.item_no,
                COALESCE(NULLIF(si.category, ''), '일반') AS category,
                COALESCE(NULLIF(si.transaction_type, ''), '판매') AS transaction_type,
                s.store_name,
                s.register_name,
                si.name,
                si.color,
                si.size,
                si.qty,
                COALESCE(NULLIF(si.normal_price, 0), si.price) AS normal_price,
                si.discount_rate,
                si.price,
                si.total,
                s.change_amount,
                COALESCE(si.note, ''),
                s.status,
                COALESCE((
                    SELECT GROUP_CONCAT(method_amount, '|')
                    FROM (
                        SELECT p.method || ':' || p.amount AS method_amount
                        FROM sale_payments p
                        WHERE p.sale_id = s.id
                        ORDER BY p.id
                    )
                ), '')
            FROM sales s
            JOIN sale_items si ON si.sale_id = s.id
            {where_clause}
            GROUP BY si.id
            ORDER BY s.id, si.id
            """,
            tuple(params),
        ).fetchall()

    return PAYMENT_COLUMNS, _format_payment_rows(rows)


def upload_closing_rows(
    columns: list[str],
    rows: list[list],
    *,
    web_app_url: str = "",
    spreadsheet_id: str = "",
    sheet_name: str = "",
) -> str:
    return _post_sheet_rows(
        web_app_url=web_app_url or CLOSING_WEB_APP_URL,
        spreadsheet_id=spreadsheet_id or CLOSING_SPREADSHEET_ID,
        sheet_name=sheet_name or CLOSING_SHEET_NAME,
        columns=columns,
        rows=rows,
    )


def upload_payment_history_rows(
    columns: list[str],
    rows: list[list],
    *,
    web_app_url: str = "",
    spreadsheet_id: str = "",
    sheet_name: str = "",
) -> str:
    return _post_sheet_rows(
        web_app_url=web_app_url or PAYMENT_HISTORY_WEB_APP_URL,
        spreadsheet_id=spreadsheet_id or PAYMENT_HISTORY_SPREADSHEET_ID,
        sheet_name=sheet_name or PAYMENT_HISTORY_SHEET_NAME,
        columns=columns,
        rows=rows,
    )


def upload_unpunched_rows(
    columns: list[str],
    rows: list[list],
    *,
    web_app_url: str = "",
    spreadsheet_id: str = "",
    append: bool = True,
    clear: bool = False,
) -> str:
    return _post_sheet_rows(
        web_app_url=web_app_url or PAYMENT_HISTORY_WEB_APP_URL,
        spreadsheet_id=spreadsheet_id or PAYMENT_HISTORY_SPREADSHEET_ID,
        sheet_name=UNPUNCHED_SHEET_NAME,
        columns=columns,
        rows=rows,
        append=append,
        clear=clear,
    )


def upload_purchase_stock_rows(
    columns: list[str],
    rows: list[list],
    *,
    web_app_url: str = "",
    spreadsheet_id: str = "",
    sheet_name: str = "사입 재고",
) -> str:
    if not web_app_url:
        raise ValueError("사입 재고 업로드 웹앱 URL이 없습니다.")
    if not spreadsheet_id:
        raise ValueError("사입 재고 업로드 대상 스프레드시트 ID를 확인할 수 없습니다.")
    return _post_sheet_rows(
        web_app_url=web_app_url,
        spreadsheet_id=spreadsheet_id,
        sheet_name=sheet_name,
        columns=columns,
        rows=rows,
        append=False,
        clear=True,
    )


def fetch_sheet_values(spreadsheet_id: str, sheet_name: str) -> list[list[str]]:
    if not spreadsheet_id or not sheet_name:
        return []

    url = (
        f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/gviz/tq"
        f"?tqx=out:csv&sheet={quote(sheet_name)}&cachebust={time.time_ns()}"
    )
    response = requests.get(url, timeout=UPLOAD_TIMEOUT)
    response.raise_for_status()
    response.encoding = "utf-8-sig"
    return [
        row
        for row in csv.reader(response.text.splitlines())
        if any(str(cell).strip() for cell in row)
    ]


def normalize_uploaded_rows(rows: list[list[str]]) -> list[list[str]]:
    values = []
    for row in rows:
        if _is_header_row(row):
            continue
        values.append(row)
    return values


def _format_payment_rows(rows) -> list[list]:
    values = []
    for sale_rows in _group_rows_by_sale(rows):
        allocated_amounts = _allocated_payment_amounts_for_rows(sale_rows)
        change_flags = _change_amount_flags_for_rows(sale_rows)
        for row, payment_amounts, show_change in zip(
            sale_rows,
            allocated_amounts,
            change_flags,
        ):
            (
                _sale_id,
                display_no,
                sold_at,
                item_no,
                category,
                transaction_type,
                store_name,
                register_name,
                name,
                color,
                size,
                qty,
                normal_price,
                discount_rate,
                price,
                total,
                *tail,
            ) = row

            if len(tail) == 5:
                _paid_total, change_amount, note, status, _methods = tail
            else:
                change_amount, note, status, _methods = tail

            date_text, time_text = split_sold_at(sold_at)
            values.append(
                [
                    store_name,
                    date_text,
                    category,
                    transaction_type,
                    register_name,
                    display_no,
                    time_text,
                    item_no,
                    name,
                    color,
                    size,
                    qty,
                    normal_price,
                    discount_rate_text(float(discount_rate)),
                    _discount_amount(normal_price, price, qty),
                    price,
                    total,
                    blank_if_zero(payment_amounts["카드"]),
                    blank_if_zero(payment_amounts["현금"]),
                    blank_if_zero(payment_amounts["미펀칭"]),
                    blank_if_zero(payment_amounts["계좌이체"]),
                    blank_if_zero(payment_amounts["GROW"]),
                    blank_if_zero(payment_amounts["선펀칭"]),
                    change_amount if show_change else "",
                    export_note(note),
                    status,
                ]
            )
    return values


def _group_rows_by_sale(rows) -> list[list]:
    groups = []
    current_sale_id = object()
    current_group = []
    for row in rows:
        sale_id = row[0]
        if current_group and sale_id != current_sale_id:
            groups.append(current_group)
            current_group = []
        current_sale_id = sale_id
        current_group.append(row)
    if current_group:
        groups.append(current_group)
    return groups


def _discount_amount(normal_price, price, qty) -> int:
    try:
        normal = int(normal_price)
        sale_price = int(price)
        quantity = int(qty)
    except (TypeError, ValueError):
        return 0
    if normal <= 0:
        return 0
    return max(normal - abs(sale_price), 0) * abs(quantity)


def _allocated_payment_amounts_for_rows(rows) -> list[dict[str, int]]:
    if not rows:
        return []

    entries = payment_entries_from_summary(_payment_summary_from_row(rows[0]))
    targets = [_payment_target_for_row(row) for row in rows]
    diff = sum(amount for _method, amount in entries) - sum(targets)
    if diff:
        targets[_last_target_index_for_diff(targets, diff)] += diff

    remaining_entries = [[method, amount] for method, amount in entries]
    allocated = [{method: 0 for method in PAYMENT_METHODS} for _row in rows]
    for row_index, target in enumerate(targets):
        remaining = target
        while remaining:
            entry_index = _next_payment_entry_index(remaining_entries, remaining)
            if entry_index is None:
                break
            method, amount = remaining_entries[entry_index]
            chunk = min(abs(remaining), abs(amount))
            signed_chunk = chunk if amount > 0 else -chunk
            allocated[row_index][method] += signed_chunk
            remaining -= signed_chunk
            amount -= signed_chunk
            remaining_entries[entry_index][1] = amount
            if amount == 0:
                remaining_entries.pop(entry_index)

    if remaining_entries and allocated:
        for method, amount in remaining_entries:
            allocated[-1][method] += amount
    return allocated


def _payment_summary_from_row(row) -> str:
    tail = row[16:]
    if len(tail) == 5:
        return tail[4]
    return tail[3] if len(tail) > 3 else ""


def _payment_target_for_row(row) -> int:
    try:
        return int(row[15])
    except (TypeError, ValueError):
        return 0


def _last_target_index_for_diff(targets: list[int], diff: int) -> int:
    if not targets:
        return 0
    for index in range(len(targets) - 1, -1, -1):
        if targets[index] == 0 or (targets[index] > 0) == (diff > 0):
            return index
    return len(targets) - 1


def _next_payment_entry_index(entries: list[list], remaining: int) -> int | None:
    if not entries:
        return None
    for index, (_method, amount) in enumerate(entries):
        if amount and (amount > 0) == (remaining > 0):
            return index
    for index, (_method, amount) in enumerate(entries):
        if amount:
            return index
    return None


def _change_amount_flags_for_rows(rows) -> list[bool]:
    flags = [False for _row in rows]
    if not rows:
        return flags
    change_amount = _change_amount_from_row(rows[0])
    if not change_amount:
        return flags
    targets = [_payment_target_for_row(row) for row in rows]
    flags[_last_target_index_for_diff(targets, change_amount)] = True
    return flags


def _change_amount_from_row(row) -> int:
    tail = row[16:]
    try:
        if len(tail) == 5:
            return int(tail[1])
        return int(tail[0])
    except (TypeError, ValueError):
        return 0


def _is_header_row(row: list[str]) -> bool:
    normalized = [str(cell).strip() for cell in row]
    legacy_columns = [
        column
        for column in PAYMENT_COLUMNS
        if column not in {"GROW", "선펀칭"}
    ]
    old_columns = [
        column
        for column in PAYMENT_COLUMNS
        if column not in {"할인 금액"}
    ]
    old_columns = ["금액" if column == "결제 금액" else column for column in old_columns]
    return (
        normalized[:2] == ["매장명", "날짜"]
        or normalized[: len(PAYMENT_COLUMNS)] == PAYMENT_COLUMNS
        or normalized[: len(legacy_columns)] == legacy_columns
        or normalized[: len(old_columns)] == old_columns
    )


def _post_sheet_rows(
    *,
    web_app_url: str,
    spreadsheet_id: str,
    sheet_name: str,
    columns: list[str],
    rows: list[list],
    append: bool = True,
    clear: bool = False,
) -> str:
    rows = [_align_row_width(row, len(columns)) for row in rows]
    payload = {
        "spreadsheetId": spreadsheet_id,
        "sheetName": sheet_name,
        "sheet": sheet_name,
        "targetSheetName": sheet_name,
        "worksheetName": sheet_name,
        "values": [columns] + rows,
        "append": append,
        "clear": clear,
    }
    response = requests.post(web_app_url, json=payload, timeout=UPLOAD_TIMEOUT)
    response.raise_for_status()
    return response.text.strip()


def _align_row_width(row: list, width: int) -> list:
    values = list(row)
    if len(values) > width:
        return values[:width]
    if len(values) < width:
        return values + [""] * (width - len(values))
    return values
