# -*- coding: utf-8 -*-

from __future__ import annotations

import sqlite3

from pos_models import unpunched_key_from_note


OLD_NOTE_INDEX = 21
NEW_NOTE_INDEX = 23
UNPUNCHED_PAYMENT_INDEX = 18


def normalize_unpunched_key(key: str) -> str:
    parts = [part.strip() for part in str(key or "").split("|")]
    if len(parts) >= 6:
        return "|".join([parts[0], parts[1], parts[2], parts[4], parts[5]])
    return str(key or "").strip()


def unpunched_key_from_display_note(store_name: str, note: str) -> str:
    text = str(note or "").strip()
    if not text.startswith("원미펀칭:"):
        return ""
    parts = [part.strip() for part in text.split("/")]
    if len(parts) < 4:
        return ""
    date_text = parts[0].replace("원미펀칭:", "", 1).strip()
    category = parts[1]
    pos_label = parts[2]
    receipt_no = parts[3].replace("영수증", "", 1).strip()
    if not all([store_name, date_text, category, pos_label, receipt_no]):
        return ""
    return "|".join([store_name, date_text, category, pos_label, receipt_no])


def note_from_payment_row(row: list) -> str:
    padded = [str(value or "").strip() for value in list(row) + [""] * (NEW_NOTE_INDEX + 1)]
    return padded[NEW_NOTE_INDEX] or padded[OLD_NOTE_INDEX]


def unpunched_row_key(row: list) -> str:
    padded = [str(value or "").strip() for value in list(row) + [""] * (NEW_NOTE_INDEX + 1)]
    note = note_from_payment_row(row)
    note_key = unpunched_key_from_note(note)
    if note_key:
        return normalize_unpunched_key(note_key)
    display_key = unpunched_key_from_display_note(padded[0], note)
    if display_key:
        return display_key
    key_indexes = [0, 1, 2, 4, 5]
    return "|".join(padded[index] for index in key_indexes)


def unpunched_display_note(row: list) -> str:
    padded = [str(value or "").strip() for value in list(row) + [""] * (NEW_NOTE_INDEX + 1)]
    parts = [
        f"원미펀칭: {padded[1]}" if padded[1] else "원미펀칭",
        padded[2],
        padded[4],
        f"영수증 {padded[5]}" if padded[5] else "",
    ]
    return " / ".join(part for part in parts if part)


def settled_unpunched_keys(db_path) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT si.note
            FROM sale_items si
            JOIN sales s ON s.id = si.sale_id
            WHERE NOT EXISTS (
                SELECT 1
                FROM sale_payments p
                WHERE p.sale_id = s.id
                  AND p.method IN ('미펀칭', '간편결제')
                  AND p.amount != 0
            )
            """
        ).fetchall()
    return {
        key
        for key in (normalize_unpunched_key(unpunched_key_from_note(row[0])) for row in rows)
        if key
    }


def unpunched_rows_from_closing_rows(rows: list[list], parse_int) -> list[list]:
    values = []
    for row in rows:
        if len(row) <= UNPUNCHED_PAYMENT_INDEX:
            continue
        if parse_int(str(row[UNPUNCHED_PAYMENT_INDEX])) == 0:
            continue
        values.append(row)
    return values


def settled_unpunched_keys_from_closing_rows(rows: list[list], parse_int) -> set[str]:
    keys = set()
    for row in rows:
        if len(row) <= UNPUNCHED_PAYMENT_INDEX:
            continue
        if parse_int(str(row[UNPUNCHED_PAYMENT_INDEX])) != 0:
            continue
        key = unpunched_row_key(row)
        if key:
            keys.add(key)
    return keys


def combine_unpunched_rows(
    existing_rows: list[list],
    closing_rows: list[list],
    local_rows: list[list],
    settled_keys: set[str],
    parse_int,
) -> list[list]:
    combined_rows = []
    seen_keys = set()
    closing_unpunched_rows = unpunched_rows_from_closing_rows(closing_rows, parse_int)

    for row in existing_rows + closing_unpunched_rows + local_rows:
        row_key = unpunched_row_key(row)
        if not row_key or row_key in settled_keys or row_key in seen_keys:
            continue
        seen_keys.add(row_key)
        combined_rows.append(row)
    return combined_rows
