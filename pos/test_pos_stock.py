import sqlite3
import unittest

from pos_stock import (
    purchase_stock_transaction_qty,
    remaining_purchase_stock,
    remaining_purchase_stock_after_routes,
    use_regular_purchase_stock_route,
)


class PurchaseStockCalculationTests(unittest.TestCase):
    def test_local_unsynced_exchange_uses_signed_db_qty(self):
        connection = sqlite3.connect(":memory:")
        try:
            connection.execute("CREATE TABLE items (transaction_type TEXT, qty INTEGER)")
            connection.executemany(
                "INSERT INTO items VALUES (?, ?)",
                [("판매", 1), ("반품", -1), ("교환", -1), ("기타", -9)],
            )
            value = connection.execute(
                """
                SELECT SUM(
                    CASE
                        WHEN transaction_type = '판매' THEN qty
                        WHEN transaction_type = '반품' THEN qty
                        WHEN transaction_type = '교환' THEN qty
                        ELSE 0
                    END
                )
                FROM items
                """
            ).fetchone()[0]
            self.assertEqual(value, -1)
        finally:
            connection.close()

    def test_regular_purchase_sale(self):
        self.assertEqual(remaining_purchase_stock(10, 1), 9)

    def test_regular_purchase_return(self):
        self.assertEqual(remaining_purchase_stock(10, -1), 11)

    def test_prepunched_purchase_sale(self):
        self.assertEqual(remaining_purchase_stock(10, 1), 9)

    def test_prepunched_purchase_return(self):
        self.assertEqual(remaining_purchase_stock(10, -1), 11)

    def test_main_close_exchange_uses_signed_db_qty(self):
        qty = purchase_stock_transaction_qty("교환", -1)
        self.assertEqual(qty, -1)
        self.assertEqual(remaining_purchase_stock(-10, qty), -9)
        self.assertEqual(remaining_purchase_stock(10, qty), 11)

    def test_prepunched_exchange(self):
        self.assertEqual(remaining_purchase_stock_after_routes(-10, 0, -1), -9)

    def test_same_item_one_for_one_exchange(self):
        exchange_qty = purchase_stock_transaction_qty("교환", -1)
        sale_qty = purchase_stock_transaction_qty("판매", 1)
        self.assertEqual(exchange_qty + sale_qty, 0)
        self.assertEqual(remaining_purchase_stock(10, exchange_qty + sale_qty), 10)

    def test_different_item_exchange(self):
        returned_qty = purchase_stock_transaction_qty("교환", -1)
        outgoing_qty = purchase_stock_transaction_qty("판매", 1)
        self.assertEqual(remaining_purchase_stock(10, returned_qty), 11)
        self.assertEqual(remaining_purchase_stock(10, outgoing_qty), 9)

    def test_negative_stock_sale(self):
        self.assertEqual(remaining_purchase_stock(-10, 1), -11)

    def test_negative_stock_return(self):
        self.assertEqual(remaining_purchase_stock(-10, -1), -9)

    def test_negative_stock_exchange(self):
        qty = purchase_stock_transaction_qty("교환", -1)
        self.assertEqual(remaining_purchase_stock(-10, qty), -9)

    def test_multiple_existing_transactions_regression(self):
        self.assertEqual(remaining_purchase_stock(8, 3), 5)
        self.assertEqual(remaining_purchase_stock(8, -2), 10)

    def test_regular_purchase_row_uses_regular_route(self):
        self.assertTrue(use_regular_purchase_stock_route(True, 0))

    def test_prepunched_purchase_row_does_not_use_both_routes(self):
        self.assertFalse(use_regular_purchase_stock_route(True, 10000))
        self.assertEqual(remaining_purchase_stock_after_routes(-10, 0, -1), -9)

    def test_non_purchase_row_does_not_use_regular_route(self):
        self.assertFalse(use_regular_purchase_stock_route(False, 0))

    def test_transaction_type_filter(self):
        self.assertEqual(purchase_stock_transaction_qty("판매", 1), 1)
        self.assertEqual(purchase_stock_transaction_qty("반품", -1), -1)
        self.assertEqual(purchase_stock_transaction_qty("교환", -1), -1)
        self.assertIsNone(purchase_stock_transaction_qty("취소", -1))
        self.assertIsNone(purchase_stock_transaction_qty("기타", 1))
        self.assertIsNone(purchase_stock_transaction_qty("", 1))


if __name__ == "__main__":
    unittest.main()
