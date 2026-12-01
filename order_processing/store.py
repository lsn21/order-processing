"""Хранение каталога и заказов: память для проверок и PostgreSQL для службы."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from typing import Protocol
from urllib.parse import urlparse

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from order_processing.processor import Catalog, Order, OrderItem, OrderProcessor, OrderStatus, Product
from order_processing.samples import DEMO_PRODUCTS

log = logging.getLogger(__name__)

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS products (
        sku TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        price NUMERIC(12, 2) NOT NULL CHECK (price >= 0),
        stock INTEGER NOT NULL CHECK (stock >= 0)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orders (
        order_id TEXT PRIMARY KEY,
        customer TEXT NOT NULL,
        status TEXT NOT NULL,
        total NUMERIC(12, 2) NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS order_items (
        id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        order_id TEXT NOT NULL REFERENCES orders (order_id),
        sku TEXT NOT NULL,
        quantity INTEGER NOT NULL CHECK (quantity > 0)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS orders_created_at_idx ON orders (created_at DESC)
    """,
)


class DuplicateOrder(Exception):
    def __init__(self, order_id: str) -> None:
        self.order_id = order_id
        super().__init__(order_id)


class OrderNotFound(Exception):
    def __init__(self, order_id: str) -> None:
        self.order_id = order_id
        super().__init__(order_id)


class Store(Protocol):
    def health(self) -> None: ...

    def list_products(self) -> list[Product]: ...

    def list_orders(self) -> list[Order]: ...

    def get_order(self, order_id: str) -> Order | None: ...

    def process(self, order: Order) -> Order: ...

    def ship(self, order_id: str) -> Order: ...

    def close(self) -> None: ...


def normalize_database_url(url: str) -> str:
    """Приводит строку Supabase к виду, который принимает библиотека."""
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql://" + cleaned[len("postgres://") :]
    if not cleaned.startswith("postgresql://"):
        raise RuntimeError("DATABASE_URL должен начинаться с postgresql:// или postgres://")

    host = (urlparse(cleaned).hostname or "").lower()
    local = host in {"", "localhost", "127.0.0.1", "::1"}
    if not local and "sslmode=" not in cleaned.lower():
        cleaned += "&sslmode=require" if "?" in cleaned else "?sslmode=require"
    if host.startswith("db.") and host.endswith(".supabase.co"):
        log.warning(
            "Прямой адрес Supabase с Render часто недоступен. "
            "В DATABASE_URL нужна строка Session pooler или Transaction pooler."
        )
    return cleaned


class MemoryStore:
    """Та же логика, что у базы, но без PostgreSQL. Нужна для проверок."""

    def __init__(self, catalog: Catalog) -> None:
        self.catalog = catalog
        self.orders: dict[str, Order] = {}

    def health(self) -> None:
        return None

    def list_products(self) -> list[Product]:
        return sorted(self.catalog.products.values(), key=lambda product: product.sku)

    def list_orders(self) -> list[Order]:
        return list(reversed(self.orders.values()))

    def get_order(self, order_id: str) -> Order | None:
        return self.orders.get(order_id)

    def process(self, order: Order) -> Order:
        if order.order_id in self.orders:
            raise DuplicateOrder(order.order_id)
        OrderProcessor(self.catalog).process(order)
        self.orders[order.order_id] = order
        return order

    def ship(self, order_id: str) -> Order:
        stored = self.orders.get(order_id)
        if stored is None:
            raise OrderNotFound(order_id)
        result = Order(
            stored.order_id,
            stored.customer,
            [OrderItem(item.sku, item.quantity) for item in stored.items],
            stored.status,
            stored.total,
            stored.note,
        )
        OrderProcessor(self.catalog).ship(result)
        if result.status is OrderStatus.SHIPPED:
            stored.status = result.status
        else:
            result.note, result.status = (
                "отгрузить можно только оплаченный заказ",
                stored.status,
            )
        return result

    def close(self) -> None:
        return None


class PostgresStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = normalize_database_url(database_url)
        self.pool: ConnectionPool | None = None

    @classmethod
    def from_env(cls) -> PostgresStore:
        url = os.environ.get("DATABASE_URL", "").strip()
        if not url:
            raise RuntimeError(
                "Не задана DATABASE_URL. В Render вставьте строку подключения Supabase "
                "(Session pooler или Transaction pooler)."
            )
        store = cls(url)
        store.open()
        return store

    def open(self) -> None:
        parsed = urlparse(self.database_url)
        target = parsed.hostname or parsed.query or "local"
        log.info("Подключение к базе %s/%s", target, parsed.path.lstrip("/"))
        self.pool = ConnectionPool(
            self.database_url,
            min_size=1,
            max_size=4,
            timeout=30,
            open=True,
            kwargs={
                "prepare_threshold": None,
                "connect_timeout": 10,
                "application_name": "order-processing",
                "row_factory": dict_row,
            },
        )
        try:
            with self.pool.connection() as conn:
                with conn.transaction():
                    for statement in SCHEMA:
                        conn.execute(statement)
                    for product in DEMO_PRODUCTS:
                        conn.execute(
                            """
                            INSERT INTO products (sku, name, price, stock)
                            VALUES (%s, %s, %s, %s)
                            ON CONFLICT (sku) DO NOTHING
                            """,
                            (product.sku, product.name, product.price, product.stock),
                        )
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self.pool is not None:
            self.pool.close()
            self.pool = None

    def health(self) -> None:
        with self._pool().connection() as conn:
            conn.execute("SELECT 1")

    def list_products(self) -> list[Product]:
        with self._pool().connection() as conn:
            rows = conn.execute(
                "SELECT sku, name, price, stock FROM products ORDER BY sku"
            ).fetchall()
        return [_product(row) for row in rows]

    def list_orders(self) -> list[Order]:
        with self._pool().connection() as conn:
            rows = conn.execute(
                """
                SELECT order_id, customer, status, total, note
                FROM orders
                ORDER BY created_at DESC
                LIMIT 50
                """
            ).fetchall()
            return self._with_items(conn, rows)

    def get_order(self, order_id: str) -> Order | None:
        with self._pool().connection() as conn:
            row = conn.execute(
                """
                SELECT order_id, customer, status, total, note
                FROM orders
                WHERE order_id = %s
                """,
                (order_id,),
            ).fetchone()
            if row is None:
                return None
            return self._with_items(conn, [row])[0]

    def process(self, order: Order) -> Order:
        from psycopg.errors import UniqueViolation

        try:
            with self._pool().connection() as conn:
                with conn.transaction():
                    self._process(conn, order)
        except UniqueViolation as exc:
            raise DuplicateOrder(order.order_id) from exc
        return order

    def ship(self, order_id: str) -> Order:
        with self._pool().connection() as conn:
            with conn.transaction():
                row = conn.execute(
                    """
                    SELECT order_id, customer, status, total, note
                    FROM orders
                    WHERE order_id = %s
                    FOR UPDATE
                    """,
                    (order_id,),
                ).fetchone()
                if row is None:
                    raise OrderNotFound(order_id)
                order = self._with_items(conn, [row])[0]
                OrderProcessor(Catalog()).ship(order)
                if order.status is OrderStatus.SHIPPED:
                    conn.execute(
                        "UPDATE orders SET status = %s WHERE order_id = %s",
                        (order.status.value, order_id),
                    )
                else:
                    order.note = "отгрузить можно только оплаченный заказ"
                return order

    def _pool(self) -> ConnectionPool:
        if self.pool is None:
            raise RuntimeError("Подключение к базе не открыто")
        return self.pool

    def _process(self, conn, order: Order) -> None:
        if conn.execute(
            "SELECT 1 FROM orders WHERE order_id = %s",
            (order.order_id,),
        ).fetchone():
            raise DuplicateOrder(order.order_id)

        skus = sorted({item.sku for item in order.items if item.quantity > 0})
        rows = []
        if skus:
            rows = conn.execute(
                """
                SELECT sku, name, price, stock
                FROM products
                WHERE sku = ANY(%s)
                ORDER BY sku
                FOR UPDATE
                """,
                (skus,),
            ).fetchall()
        catalog = Catalog(products={row["sku"]: _product(row) for row in rows})
        OrderProcessor(catalog).process(order)

        conn.execute(
            """
            INSERT INTO orders (order_id, customer, status, total, note)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (order.order_id, order.customer, order.status.value, order.total, order.note),
        )
        for item in order.items:
            if item.quantity <= 0:
                continue
            conn.execute(
                """
                INSERT INTO order_items (order_id, sku, quantity)
                VALUES (%s, %s, %s)
                """,
                (order.order_id, item.sku, item.quantity),
            )
        if order.status is OrderStatus.PAID:
            for sku, product in catalog.products.items():
                conn.execute(
                    "UPDATE products SET stock = %s WHERE sku = %s",
                    (product.stock, sku),
                )

    def _with_items(self, conn, rows: Sequence[dict]) -> list[Order]:
        if not rows:
            return []
        ids = [row["order_id"] for row in rows]
        item_rows = conn.execute(
            """
            SELECT order_id, sku, quantity
            FROM order_items
            WHERE order_id = ANY(%s)
            ORDER BY id
            """,
            (ids,),
        ).fetchall()
        grouped: dict[str, list[OrderItem]] = {}
        for item in item_rows:
            grouped.setdefault(item["order_id"], []).append(
                OrderItem(item["sku"], item["quantity"])
            )
        return [
            Order(
                order_id=row["order_id"],
                customer=row["customer"],
                items=grouped.get(row["order_id"], []),
                status=OrderStatus(row["status"]),
                total=float(row["total"]),
                note=row["note"],
            )
            for row in rows
        ]


def _product(row: dict) -> Product:
    return Product(row["sku"], row["name"], float(row["price"]), int(row["stock"]))
