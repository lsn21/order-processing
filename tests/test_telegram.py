import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from order_processing.api import create_app
from order_processing.samples import demo_catalog
from order_processing.store import MemoryStore
from order_processing.telegram_bot import clean_token, public_base, reply_to, webhook_secret


class TelegramSetupTest(unittest.TestCase):
    def test_strips_bot_prefix_from_token(self) -> None:
        self.assertEqual(clean_token("bot12345:secret"), "12345:secret")

    def test_uses_render_host_when_env_is_empty(self) -> None:
        with unittest.mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RENDER_EXTERNAL_URL", None)
            os.environ.pop("PUBLIC_URL", None)
            self.assertEqual(
                public_base("order-processing-ab12.onrender.com"),
                "https://order-processing-ab12.onrender.com",
            )
            self.assertEqual(public_base("localhost:8000"), "")


class TelegramReplyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStore(demo_catalog())

    def test_stock_lists_products(self) -> None:
        text = reply_to(self.store, "/склад")

        self.assertIn("KB-01 Клавиатура", text)
        self.assertIn("остаток 5", text)

    def test_order_and_ship(self) -> None:
        created = reply_to(self.store, "/заказ A-10 Иванов KB-01 1 MS-02 1")
        shipped = reply_to(self.store, "/отгрузить A-10")

        self.assertIn("оплачен", created)
        self.assertIn("4100.00", created)
        self.assertIn("отгружен", shipped)
        self.assertEqual(self.store.catalog.get("KB-01").stock, 4)

    def test_rejects_short_stock(self) -> None:
        text = reply_to(self.store, "/заказ A-11 Сидоров MS-02 5")

        self.assertIn("недостаточно", text)
        self.assertEqual(self.store.catalog.get("MS-02").stock, 2)

    def test_explains_bad_format(self) -> None:
        self.assertIn("Формат", reply_to(self.store, "/заказ только-номер"))


class TelegramWebhookTest(unittest.TestCase):
    def setUp(self) -> None:
        self.previous = {name: os.environ.pop(name, None) for name in ("RENDER_EXTERNAL_URL", "PUBLIC_URL")}
        self.store = MemoryStore(demo_catalog())
        self.token = "123456:test"
        self.client = TestClient(create_app(self.store, telegram_token=self.token))

    def tearDown(self) -> None:
        for name, value in self.previous.items():
            if value is not None:
                os.environ[name] = value

    def test_rejects_request_without_secret(self) -> None:
        response = self.client.post("/telegram/webhook", json={"message": {"text": "/склад"}})

        self.assertEqual(response.status_code, 403)

    def test_sends_stock_reply(self) -> None:
        with patch("order_processing.api.send_message") as send:
            response = self.client.post(
                "/telegram/webhook",
                headers={"x-telegram-bot-api-secret-token": webhook_secret(self.token)},
                json={"message": {"text": "/склад", "chat": {"id": 42}}},
            )

        self.assertEqual(response.status_code, 200)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[1], 42)
        self.assertIn("Клавиатура", send.call_args.args[2])

    def test_disabled_without_token(self) -> None:
        client = TestClient(create_app(MemoryStore(demo_catalog())))

        self.assertEqual(client.post("/telegram/webhook", json={}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
