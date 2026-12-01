"""Демонстрационные товары. Те же позиции попадают в пустую базу."""

from order_processing.processor import Catalog, Product

DEMO_PRODUCTS = (
    Product("KB-01", "Клавиатура", 3200.0, 5),
    Product("MS-02", "Мышь", 900.0, 2),
    Product("HD-03", "Наушники", 4500.0, 1),
)


def demo_catalog() -> Catalog:
    return Catalog(
        products={
            product.sku: Product(product.sku, product.name, product.price, product.stock)
            for product in DEMO_PRODUCTS
        }
    )
