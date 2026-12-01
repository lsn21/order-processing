import unittest

from order_processing.processor import Catalog, Order, OrderItem, OrderProcessor, OrderStatus, Product


def catalog() -> Catalog:
    return Catalog(
        products={
            "KB-01": Product("KB-01", "Клавиатура", 3200.0, 5),
            "MS-02": Product("MS-02", "Мышь", 900.0, 2),
        }
    )


class OrderProcessorTest(unittest.TestCase):
    def test_pays_and_reserves_stock(self) -> None:
        processor = OrderProcessor(catalog())
        order = Order("A-1", "Иванов", [OrderItem("KB-01", 1), OrderItem("MS-02", 1)])

        processor.process(order)

        self.assertIs(order.status, OrderStatus.PAID)
        self.assertEqual(order.total, 4100.0)
        self.assertEqual(processor.catalog.get("KB-01").stock, 4)
        self.assertEqual(processor.catalog.get("MS-02").stock, 1)

    def test_applies_discount_from_threshold(self) -> None:
        processor = OrderProcessor(catalog())
        order = Order("A-2", "Петрова", [OrderItem("KB-01", 2)])

        processor.process(order)

        self.assertEqual(order.total, 6080.0)
        self.assertEqual(order.note, "скидка 5%")

    def test_rejects_when_stock_is_short_and_keeps_catalog(self) -> None:
        processor = OrderProcessor(catalog())
        order = Order("A-3", "Сидоров", [OrderItem("MS-02", 5)])

        processor.process(order)

        self.assertIs(order.status, OrderStatus.REJECTED)
        self.assertEqual(order.total, 0.0)
        self.assertEqual(processor.catalog.get("MS-02").stock, 2)

    def test_rejects_unknown_customer_and_sku(self) -> None:
        processor = OrderProcessor(catalog())
        empty_customer = Order("A-4", "  ", [OrderItem("KB-01", 1)])
        unknown_sku = Order("A-5", "Кузнецова", [OrderItem("XX-99", 1)])

        processor.process(empty_customer)
        processor.process(unknown_sku)

        self.assertIn("покупатель", empty_customer.note)
        self.assertIn("не найден", unknown_sku.note)
        self.assertEqual(processor.catalog.get("KB-01").stock, 5)

    def test_rejects_repeated_sku_when_total_exceeds_stock(self) -> None:
        processor = OrderProcessor(catalog())
        order = Order("A-8", "Иванов", [OrderItem("MS-02", 2), OrderItem("MS-02", 1)])

        processor.process(order)

        self.assertIs(order.status, OrderStatus.REJECTED)
        self.assertEqual(processor.catalog.get("MS-02").stock, 2)

    def test_ships_only_paid_order(self) -> None:
        processor = OrderProcessor(catalog())
        paid = Order("A-6", "Иванов", [OrderItem("MS-02", 1)])
        fresh = Order("A-7", "Иванов", [OrderItem("MS-02", 1)])

        processor.process(paid)
        processor.ship(paid)
        processor.ship(fresh)

        self.assertIs(paid.status, OrderStatus.SHIPPED)
        self.assertIs(fresh.status, OrderStatus.NEW)
        self.assertIn("оплаченный", fresh.note)


if __name__ == "__main__":
    unittest.main()
