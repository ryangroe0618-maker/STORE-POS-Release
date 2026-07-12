"""Pure purchase-stock calculations shared by the POS UI and tests."""


PURCHASE_STOCK_TRANSACTION_TYPES = {"판매", "반품", "교환"}


def purchase_stock_transaction_qty(transaction_type: str, qty: int) -> int | None:
    """Return the signed DB quantity only for stock-affecting transactions."""
    if str(transaction_type or "").strip() not in PURCHASE_STOCK_TRANSACTION_TYPES:
        return None
    return int(qty)


def remaining_purchase_stock(current_stock: int, transaction_qty: int) -> int:
    """Apply the DB quantity convention: sale +qty, return -qty."""
    return int(current_stock) - int(transaction_qty)


def remaining_purchase_stock_after_routes(
    current_stock: int,
    regular_transaction_qty: int,
    prepunched_transaction_qty: int,
) -> int:
    """Apply mutually exclusive regular and pre-punched closing totals."""
    return remaining_purchase_stock(
        remaining_purchase_stock(current_stock, regular_transaction_qty),
        prepunched_transaction_qty,
    )


def use_regular_purchase_stock_route(is_purchase_stock: bool, prepunched_amount: int) -> bool:
    """Keep a closing row in exactly one purchase-stock aggregation route."""
    return bool(is_purchase_stock) and int(prepunched_amount) == 0
