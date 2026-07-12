# -*- coding: utf-8 -*-

from __future__ import annotations

from dataclasses import dataclass


SHIPMENT_NOTE_PREFIX = "SHIPMENT_KEY="
UNPUNCHED_NOTE_PREFIX = "UNPUNCHED_KEY="
SHIPMENT_NOTE_SEPARATOR = "\nNOTE="


@dataclass(frozen=True)
class CartItem:
    category: str
    name: str
    code: str
    color: str
    size: str
    qty: int
    normal_price: int
    price: int
    discount_rate: float = 0.0
    note: str = ""
    transaction_type: str = "판매"
    quick_discount_original_price: int | None = None
    quick_discount_original_rate: float | None = None

    @property
    def total(self) -> int:
        return self.qty * self.price

    @property
    def discount_amount(self) -> int:
        if self.normal_price <= 0:
            return 0
        return max(self.normal_price - abs(self.price), 0)

    @property
    def discount_total(self) -> int:
        return abs(self.qty) * self.discount_amount


@dataclass(frozen=True)
class PosSession:
    store_name: str
    login_id: str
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

    @property
    def is_main_closer(self) -> bool:
        return self.close_role.strip().lower() == "main"

    @property
    def register_name(self) -> str:
        return self.pos_label

    @property
    def staff_name(self) -> str:
        return self.login_id

    @property
    def pos_label(self) -> str:
        digits = "".join(ch for ch in self.pos_no if ch.isdigit())
        if digits:
            return f"POS {int(digits)}"
        text = self.pos_no.strip()
        return text if text.upper().startswith("POS") else f"POS {text}"


def money(value: int) -> str:
    return f"{value:,}원"


def number(value: int) -> str:
    return f"{value:,}"


def discount_rate_text(value: float) -> str:
    if value <= 0:
        return ""
    return f"{round(value)}%"


def shipment_key_for(category, tracking_number, order_number, item_no, color, size) -> str:
    parts = [category, tracking_number, order_number, item_no, color, size]
    return "|".join(str(part or "").strip().upper() for part in parts)


def shipment_note_for(key: str) -> str:
    return f"{SHIPMENT_NOTE_PREFIX}{key}"


def unpunched_note_for(key: str) -> str:
    return f"{UNPUNCHED_NOTE_PREFIX}{key}"


def shipment_key_from_note(note: str) -> str:
    text = str(note or "").strip()
    if not text.startswith(SHIPMENT_NOTE_PREFIX):
        return ""
    key_text = text[len(SHIPMENT_NOTE_PREFIX):]
    key_text, _, _note_text = key_text.partition(SHIPMENT_NOTE_SEPARATOR)
    return key_text.strip()


def unpunched_key_from_note(note: str) -> str:
    text = str(note or "").strip()
    if not text.startswith(UNPUNCHED_NOTE_PREFIX):
        return ""
    key_text = text[len(UNPUNCHED_NOTE_PREFIX):]
    key_text, _, _note_text = key_text.partition(SHIPMENT_NOTE_SEPARATOR)
    return key_text.strip()


def visible_note(note: str) -> str:
    text = str(note or "")
    if not shipment_key_from_note(text) and not unpunched_key_from_note(text):
        return text
    _key_text, separator, note_text = text.partition(SHIPMENT_NOTE_SEPARATOR)
    return note_text.strip() if separator else ""


def export_note(note: str) -> str:
    text = str(note or "")
    return visible_note(text)


def merge_visible_note(original_note: str, visible_text: str) -> str:
    shipment_key = shipment_key_from_note(original_note)
    unpunched_key = unpunched_key_from_note(original_note)
    visible_text = str(visible_text or "").strip()
    if not shipment_key and not unpunched_key:
        return visible_text
    hidden_note = shipment_note_for(shipment_key) if shipment_key else unpunched_note_for(unpunched_key)
    if not visible_text:
        return hidden_note
    return f"{hidden_note}{SHIPMENT_NOTE_SEPARATOR}{visible_text}"
