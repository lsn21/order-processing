"""Проверка заказа, резерв товара и смена статуса."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class OrderStatus(Enum):
    NEW = "новый"
    PAID = "оплачен"
    SHIPPED = "отгружен"
    REJECTED = "отклонён"


@dataclass
class Product:
    sku: str
    name: str
    price: float
    stock: int


@dataclass
class OrderItem:
    sku: str
    quantity: int


@dataclass
class Order:
    order_id: str
    customer: str
    items: list[OrderItem]
    status: OrderStatus = OrderStatus.NEW
    total: float = 0.0
    note: str = ""


@dataclass
class Catalog:
    products: dict[str, Product] = field(default_factory=dict)

    def get(self, sku: str) -> Product | None:
        return self.products.get(sku)


class OrderProcessor:
    """Считает сумму, списывает остатки и проводит заказ до отгрузки."""

    def __init__(
        self,
        catalog: Catalog,
        discount_from: float = 5000.0,
        discount: float = 0.05,
    ) -> None:
        self.catalog = catalog
        self.discount_from = discount_from
        self.discount = discount

    def process(self, order: Order) -> Order:
        if not order.customer.strip():
            return self._reject(order, "не указан покупатель")
        if not order.items:
            return self._reject(order, "в заказе нет позиций")

        needed: dict[str, int] = {}
        for item in order.items:
            if item.quantity <= 0:
                return self._reject(order, f"некорректное количество для {item.sku}")
            product = self.catalog.get(item.sku)
            if product is None:
                return self._reject(order, f"товар {item.sku} не найден")
            needed[item.sku] = needed.get(item.sku, 0) + item.quantity
            if product.stock < needed[item.sku]:
                return self._reject(
                    order,
                    f"недостаточно «{product.name}»: нужно {needed[item.sku]}, на складе {product.stock}",
                )

        total = 0.0
        for sku, quantity in needed.items():
            product = self.catalog.get(sku)
            assert product is not None
            total += product.price * quantity

        if total >= self.discount_from:
            total *= 1 - self.discount
            order.note = f"скидка {int(self.discount * 100)}%"

        for sku, quantity in needed.items():
            product = self.catalog.get(sku)
            assert product is not None
            product.stock -= quantity

        order.total = round(total, 2)
        order.status = OrderStatus.PAID
        return order

    def ship(self, order: Order) -> Order:
        if order.status is not OrderStatus.PAID:
            order.note = "отгрузить можно только оплаченный заказ"
            return order
        order.status = OrderStatus.SHIPPED
        return order

    @staticmethod
    def _reject(order: Order, reason: str) -> Order:
        order.status = OrderStatus.REJECTED
        order.total = 0.0
        order.note = reason
        return order
