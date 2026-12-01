"""Демонстрационный прогон: python -m order_processing"""

from order_processing.processor import Catalog, Order, OrderItem, OrderProcessor, OrderStatus, Product


def demo_catalog() -> Catalog:
    return Catalog(
        products={
            "KB-01": Product("KB-01", "Клавиатура", 3200.0, 5),
            "MS-02": Product("MS-02", "Мышь", 900.0, 2),
            "HD-03": Product("HD-03", "Наушники", 4500.0, 1),
        }
    )


def print_order(order: Order) -> None:
    note = f" — {order.note}" if order.note else ""
    print(
        f"  {order.order_id} | {order.customer:12} | {order.status.value:10} | {order.total:8.2f} ₽{note}"
    )


def main() -> None:
    processor = OrderProcessor(demo_catalog())
    samples = [
        Order("A-1001", "Иванов", [OrderItem("KB-01", 1), OrderItem("MS-02", 1)]),
        Order("A-1002", "Петрова", [OrderItem("HD-03", 1), OrderItem("KB-01", 1)]),
        Order("A-1003", "Сидоров", [OrderItem("MS-02", 5)]),
        Order("A-1004", "", [OrderItem("KB-01", 1)]),
        Order("A-1005", "Кузнецова", [OrderItem("XX-99", 1)]),
    ]

    print("Обработка заказов:")
    for order in samples:
        processor.process(order)
        if order.status is OrderStatus.PAID:
            processor.ship(order)
        print_order(order)

    print("\nОстатки на складе:")
    for product in processor.catalog.products.values():
        print(f"  {product.sku} {product.name}: {product.stock}")


if __name__ == "__main__":
    main()
