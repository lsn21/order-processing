import unittest
from urllib.parse import unquote

from fastapi.testclient import TestClient

from order_processing.api import create_app
from order_processing.samples import demo_catalog
from order_processing.store import MemoryStore, normalize_database_url


class ApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStore(demo_catalog())
        self.client = TestClient(create_app(self.store))

    def test_home_lists_products(self) -> None:
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Клавиатура", response.text)
        self.assertIn("Наушники", response.text)

    def test_process_reserves_stock_and_can_ship(self) -> None:
        created = self.client.post(
            "/orders",
            json={
                "order_id": "A-1",
                "customer": "Иванов",
                "items": [
                    {"sku": "KB-01", "quantity": 1},
                    {"sku": "MS-02", "quantity": 1},
                ],
            },
        )
        shipped = self.client.post("/orders/A-1/ship")

        self.assertEqual(created.status_code, 200)
        self.assertEqual(created.json()["status"], "оплачен")
        self.assertEqual(created.json()["total"], 4100.0)
        self.assertEqual(shipped.json()["status"], "отгружен")
        self.assertEqual(self.store.catalog.get("KB-01").stock, 4)
        self.assertEqual(self.client.get("/orders/A-1").json()["status"], "отгружен")

    def test_form_rejects_short_stock_and_keeps_it(self) -> None:
        response = self.client.post(
            "/orders/form",
            data={
                "order_id": "A-2",
                "customer": "Сидоров",
                "sku": ["MS-02", ""],
                "quantity": ["5", ""],
            },
            follow_redirects=False,
        )

        self.assertEqual(response.status_code, 303)
        self.assertIn("недостаточно", unquote(response.headers["location"]))
        self.assertEqual(self.store.catalog.get("MS-02").stock, 2)
        page = self.client.get("/")
        self.assertIn("отклонён", page.text)

    def test_duplicate_order_is_conflict(self) -> None:
        payload = {
            "order_id": "A-3",
            "customer": "Иванов",
            "items": [{"sku": "KB-01", "quantity": 1}],
        }
        self.client.post("/orders", json=payload)
        again = self.client.post("/orders", json=payload)

        self.assertEqual(again.status_code, 409)
        self.assertEqual(self.store.catalog.get("KB-01").stock, 4)

    def test_ship_missing_order(self) -> None:
        response = self.client.post("/orders/missing/ship")

        self.assertEqual(response.status_code, 404)

    def test_health(self) -> None:
        self.assertEqual(self.client.get("/health").json(), {"ok": True})


class DatabaseUrlTest(unittest.TestCase):
    def test_adds_ssl_for_supabase_pooler(self) -> None:
        url = normalize_database_url(
            "postgres://postgres.ref:secret@aws-0-eu-central-1.pooler.supabase.com:6543/postgres"
        )

        self.assertTrue(url.startswith("postgresql://"))
        self.assertIn("sslmode=require", url)

    def test_leaves_socket_url_without_ssl(self) -> None:
        url = normalize_database_url("postgresql://postgres:@/orders?host=/tmp/pg")

        self.assertNotIn("sslmode", url)

    def test_leaves_local_url_without_ssl(self) -> None:
        url = normalize_database_url("postgresql://postgres:secret@localhost:5432/orders")

        self.assertNotIn("sslmode", url)


if __name__ == "__main__":
    unittest.main()
