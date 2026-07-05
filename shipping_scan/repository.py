import sqlite3
from datetime import date, datetime
from pathlib import Path

from .data_sources import normalize_match_text
from .models import OutboundItem, ProductInfo, ScannedProduct, Shipment


def parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


class ShipmentRepository:
    def __init__(self, database_path: Path):
        self.database_path = database_path
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS shipments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tab_name TEXT NOT NULL,
                    tracking_number TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('draft', 'final')),
                    started_at TEXT NOT NULL,
                    saved_at TEXT NOT NULL,
                    completed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS shipment_products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shipment_id INTEGER NOT NULL,
                    sequence INTEGER NOT NULL,
                    scanned_at TEXT NOT NULL,
                    barcode TEXT NOT NULL,
                    item_no TEXT,
                    name TEXT,
                    color TEXT,
                    size TEXT,
                    price INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(shipment_id) REFERENCES shipments(id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_shipments_tab_saved
                ON shipments(tab_name, saved_at DESC);

                CREATE TABLE IF NOT EXISTS outbound_cancellations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tab_name TEXT NOT NULL,
                    order_key TEXT NOT NULL,
                    item_key TEXT NOT NULL,
                    size_key TEXT NOT NULL,
                    order_number TEXT NOT NULL DEFAULT '',
                    item_no TEXT NOT NULL DEFAULT '',
                    eu_size TEXT NOT NULL DEFAULT '',
                    size TEXT NOT NULL DEFAULT '',
                    planned_qty INTEGER NOT NULL DEFAULT 0,
                    source_date TEXT NOT NULL DEFAULT '',
                    store TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL CHECK(status IN ('pending', 'final')),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    confirmed_at TEXT,
                    UNIQUE(tab_name, order_key, item_key, size_key)
                );

                CREATE INDEX IF NOT EXISTS idx_outbound_cancellations_tab_status
                ON outbound_cancellations(tab_name, status, updated_at DESC);
                """
            )
            product_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(shipment_products)"
                ).fetchall()
            }
            if "order_number" not in product_columns:
                connection.execute(
                    "ALTER TABLE shipment_products "
                    "ADD COLUMN order_number TEXT NOT NULL DEFAULT ''"
                )
            shipment_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(shipments)"
                ).fetchall()
            }
            if "note" not in shipment_columns:
                connection.execute(
                    "ALTER TABLE shipments "
                    "ADD COLUMN note TEXT NOT NULL DEFAULT ''"
                )

    def save_outbound_cancellation(
        self,
        tab_name: str,
        key: tuple[str, str, str],
        outbound_item: OutboundItem,
        note: str,
        status: str = "pending",
    ) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        confirmed_at = now if status == "final" else None
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO outbound_cancellations (
                    tab_name, order_key, item_key, size_key,
                    order_number, item_no, eu_size, size, planned_qty,
                    source_date, store, note, status,
                    created_at, updated_at, confirmed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tab_name, order_key, item_key, size_key)
                DO UPDATE SET
                    order_number = excluded.order_number,
                    item_no = excluded.item_no,
                    eu_size = excluded.eu_size,
                    size = excluded.size,
                    planned_qty = excluded.planned_qty,
                    source_date = excluded.source_date,
                    store = excluded.store,
                    note = excluded.note,
                    status = excluded.status,
                    updated_at = excluded.updated_at,
                    confirmed_at = COALESCE(excluded.confirmed_at, outbound_cancellations.confirmed_at)
                """,
                (
                    tab_name,
                    key[0],
                    key[1],
                    key[2],
                    outbound_item.order_number,
                    outbound_item.item_no,
                    outbound_item.eu_size,
                    outbound_item.size,
                    outbound_item.planned_qty,
                    outbound_item.source_date,
                    outbound_item.store,
                    note,
                    status,
                    now,
                    now,
                    confirmed_at,
                ),
            )

    def list_outbound_cancellations(
        self,
        tab_name: str,
    ) -> list[tuple[tuple[str, str, str], OutboundItem, str, str]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM outbound_cancellations
                WHERE tab_name = ?
                ORDER BY updated_at DESC, id DESC
                """,
                (tab_name,),
            ).fetchall()

        return [
            (
                (
                    row["order_key"],
                    row["item_key"],
                    row["size_key"],
                ),
                OutboundItem(
                    item_no=row["item_no"] or "",
                    eu_size=row["eu_size"] or "",
                    size=row["size"] or "",
                    planned_qty=int(row["planned_qty"] or 0),
                    source_date=row["source_date"] or "",
                    order_number=row["order_number"] or "",
                    store=row["store"] or "",
                ),
                row["note"] or "",
                row["status"] or "pending",
            )
            for row in rows
        ]

    def finalize_outbound_cancellations(
        self,
        tab_name: str,
        keys: list[tuple[str, str, str]],
    ) -> None:
        if not keys:
            return
        now = datetime.now().isoformat(timespec="seconds")
        with self._connect() as connection:
            connection.executemany(
                """
                UPDATE outbound_cancellations
                SET status = 'final',
                    updated_at = ?,
                    confirmed_at = COALESCE(confirmed_at, ?)
                WHERE tab_name = ?
                  AND order_key = ?
                  AND item_key = ?
                  AND size_key = ?
                """,
                [
                    (now, now, tab_name, key[0], key[1], key[2])
                    for key in keys
                ],
            )

    def delete_outbound_cancellation(
        self,
        tab_name: str,
        key: tuple[str, str, str],
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                DELETE FROM outbound_cancellations
                WHERE tab_name = ?
                  AND order_key = ?
                  AND item_key = ?
                  AND size_key = ?
                """,
                (tab_name, key[0], key[1], key[2]),
            )

    def save(self, shipment: Shipment, tab_name: str, status: str) -> int:
        now = datetime.now()
        completed_at = now if status == "final" else None

        with self._connect() as connection:
            if shipment.shipment_id is None:
                cursor = connection.execute(
                    """
                    INSERT INTO shipments (
                        tab_name, tracking_number, status,
                        started_at, saved_at, completed_at, note
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tab_name,
                        shipment.tracking_number,
                        status,
                        shipment.started_at.isoformat(timespec="seconds"),
                        now.isoformat(timespec="seconds"),
                        completed_at.isoformat(timespec="seconds")
                        if completed_at
                        else None,
                        shipment.note,
                    ),
                )
                shipment_id = int(cursor.lastrowid)
            else:
                shipment_id = shipment.shipment_id
                connection.execute(
                    """
                    UPDATE shipments
                    SET tab_name = ?, tracking_number = ?, status = ?,
                        saved_at = ?, completed_at = ?, note = ?
                    WHERE id = ?
                    """,
                    (
                        tab_name,
                        shipment.tracking_number,
                        status,
                        now.isoformat(timespec="seconds"),
                        completed_at.isoformat(timespec="seconds")
                        if completed_at
                        else None,
                        shipment.note,
                        shipment_id,
                    ),
                )
                connection.execute(
                    "DELETE FROM shipment_products WHERE shipment_id = ?",
                    (shipment_id,),
                )

            connection.executemany(
                """
                INSERT INTO shipment_products (
                    shipment_id, sequence, scanned_at, barcode,
                    item_no, name, color, size, price, order_number
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        shipment_id,
                        sequence,
                        scanned.scanned_at.isoformat(timespec="seconds"),
                        scanned.product.barcode,
                        scanned.product.item_no,
                        scanned.product.name,
                        scanned.product.color,
                        scanned.product.size,
                        scanned.product.price,
                        scanned.order_number,
                    )
                    for sequence, scanned in enumerate(
                        shipment.products,
                        start=1,
                    )
                ],
            )

        shipment.shipment_id = shipment_id
        shipment.tab_name = tab_name
        shipment.status = status
        shipment.saved_at = now
        shipment.completed_at = completed_at
        return shipment_id

    def list_by_tab(self, tab_name: str, limit: int = 100) -> list[Shipment]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id
                FROM shipments
                WHERE tab_name = ?
                ORDER BY saved_at DESC, id DESC
                LIMIT ?
                """,
                (tab_name, limit),
            ).fetchall()
        return [self.load(int(row["id"])) for row in rows]

    def find_by_tracking(
        self,
        tab_name: str,
        tracking_number: str,
        status: str | None = None,
        exclude_shipment_id: int | None = None,
    ) -> Shipment | None:
        query = """
            SELECT id
            FROM shipments
            WHERE tab_name = ?
              AND tracking_number = ?
        """
        params: list[object] = [tab_name, tracking_number]
        if status is not None:
            query += " AND status = ?"
            params.append(status)
        if exclude_shipment_id is not None:
            query += " AND id != ?"
            params.append(exclude_shipment_id)
        query += " ORDER BY saved_at DESC, id DESC LIMIT 1"

        with self._connect() as connection:
            row = connection.execute(query, params).fetchone()
        return self.load(int(row["id"])) if row else None

    def load(self, shipment_id: int) -> Shipment:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM shipments WHERE id = ?",
                (shipment_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"저장된 출고 내역을 찾을 수 없습니다: {shipment_id}")

            product_rows = connection.execute(
                """
                SELECT *
                FROM shipment_products
                WHERE shipment_id = ?
                ORDER BY sequence, id
                """,
                (shipment_id,),
            ).fetchall()

        products = [
            ScannedProduct(
                product=ProductInfo(
                    barcode=product_row["barcode"],
                    item_no=product_row["item_no"] or "",
                    name=product_row["name"] or "",
                    color=product_row["color"] or "",
                    size=product_row["size"] or "",
                    price=int(product_row["price"] or 0),
                ),
                scanned_at=parse_datetime(product_row["scanned_at"])
                or datetime.now(),
                order_number=product_row["order_number"] or "",
            )
            for product_row in product_rows
        ]
        return Shipment(
            shipment_id=int(row["id"]),
            tab_name=row["tab_name"],
            tracking_number=row["tracking_number"],
            status=row["status"],
            started_at=parse_datetime(row["started_at"]) or datetime.now(),
            saved_at=parse_datetime(row["saved_at"]),
            completed_at=parse_datetime(row["completed_at"]),
            note=row["note"] or "",
            products=products,
        )

    def delete(self, shipment_id: int) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM shipments WHERE id = ?",
                (shipment_id,),
            )

    def count_final(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM shipments WHERE status = 'final'"
            ).fetchone()
        return int(row["count"])

    def count_products(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM shipment_products"
            ).fetchone()
        return int(row["count"])

    def product_counts_for_day(
        self,
        tab_name: str,
        target_date: date,
        status: str | None = None,
        exclude_shipment_id: int | None = None,
    ) -> dict[tuple[str, str], int]:
        query = """
            SELECT p.item_no, p.size, COUNT(*) AS quantity
            FROM shipment_products AS p
            JOIN shipments AS s ON s.id = p.shipment_id
            WHERE s.tab_name = ?
              AND substr(p.scanned_at, 1, 10) = ?
        """
        params: list[object] = [
            tab_name,
            target_date.isoformat(),
        ]
        if status is not None:
            query += " AND s.status = ?"
            params.append(status)
        if exclude_shipment_id is not None:
            query += " AND s.id != ?"
            params.append(exclude_shipment_id)
        query += " GROUP BY p.item_no, p.size"

        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()

        return {
            (
                normalize_match_text(row["item_no"]),
                normalize_match_text(row["size"]),
            ): int(row["quantity"])
            for row in rows
        }

    def product_order_counts_for_day(
        self,
        tab_name: str,
        target_date: date,
        exclude_shipment_id: int | None = None,
    ) -> dict[tuple[str, str, str], int]:
        query = """
            SELECT p.order_number, p.item_no, p.size, COUNT(*) AS quantity
            FROM shipment_products AS p
            JOIN shipments AS s ON s.id = p.shipment_id
            WHERE s.tab_name = ?
              AND substr(p.scanned_at, 1, 10) = ?
        """
        params: list[object] = [
            tab_name,
            target_date.isoformat(),
        ]
        if exclude_shipment_id is not None:
            query += " AND s.id != ?"
            params.append(exclude_shipment_id)
        query += " GROUP BY p.order_number, p.item_no, p.size"

        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()

        return {
            (
                normalize_match_text(row["order_number"]),
                normalize_match_text(row["item_no"]),
                normalize_match_text(row["size"]),
            ): int(row["quantity"])
            for row in rows
        }
