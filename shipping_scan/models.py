from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class ProductInfo:
    barcode: str
    item_no: str
    name: str
    color: str
    size: str
    price: int
    code: str = ""


@dataclass(frozen=True)
class ScannedProduct:
    product: ProductInfo
    scanned_at: datetime = field(default_factory=datetime.now)
    order_number: str = ""


@dataclass
class Shipment:
    tracking_number: str
    shipment_id: int | None = None
    tab_name: str = ""
    status: str = "draft"
    started_at: datetime = field(default_factory=datetime.now)
    saved_at: datetime | None = None
    completed_at: datetime | None = None
    note: str = ""
    products: list[ScannedProduct] = field(default_factory=list)


@dataclass
class OutboundItem:
    item_no: str
    eu_size: str
    size: str
    planned_qty: int
    product: ProductInfo | None = None
    source_date: str = ""
    order_number: str = ""
    tracking_number: str = ""
    store: str = ""
