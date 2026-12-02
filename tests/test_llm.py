import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import unquote

from fastapi.testclient import TestClient

from order_processing.api import create_app
from order_processing.assistant import answer
from order_processing.llm import Intent, LlmNotConfigured, interpret, parse_intent, provider_label
from order_processing.processor import Product
from order_processing.samples import demo_catalog
from order_processing.store import MemoryStore


class ParseIntentTest(unittest.TestCase):
    def test_reads_json_inside_text(self) -> None:
        intent = parse_intent(
            'Готово: {"action":"order","order_id":"B-20","customer":"Петрова",'
            '"items":[{"sku":"KB-01","quantity":2}],"reply":""}'
        )

        self.assertEqual(intent.action, "order")
        self.assertEqual(intent.items, [("KB-01", 2)])


class AnswerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = MemoryStore(demo_catalog())

    def test_command_does_not_call_model(self) -> None:
        def fail(_text, _products):
            raise AssertionError("модель не нужна для команды")

        text, ok = answer(self.store, "/склад", fail)

        self.assertTrue(ok)
        self.assertIn("Клавиатура", text)

    def test_phrase_becomes_order(self) -> None:
        def fake(_text, _products):
            return Intent("order", "B-20", "Петрова", [("KB-01", 2)])

        text, ok = answer(self.store, "Петрова берёт две клавиатуры", fake)

        self.assertTrue(ok)
        self.assertIn("6080.00", text)
        self.assertIn("скидка 5%", text)
        self.assertEqual(self.store.catalog.get("KB-01").stock, 3)

    def test_missing_key_is_explained(self) -> None:
        def missing(_text, _products):
            raise LlmNotConfigured()

        text, ok = answer(self.store, "какие остатки", missing)

        self.assertFalse(ok)
        self.assertIn("ключ", text)


class ClaudeCallTest(unittest.TestCase):
    def test_posts_to_anthropic_and_uses_text(self) -> None:
        captured = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {
                        "content": [
                            {"type": "text", "text": '{"action":"stock","items":[],"reply":""}'}
                        ]
                    }
                ).encode()

        def fake_urlopen(request, timeout):
            captured["url"] = request.full_url
            captured["body"] = json.loads(request.data.decode())
            captured["key"] = request.get_header("X-api-key")
            captured["timeout"] = timeout
            return Response()

        products = [Product("KB-01", "Клавиатура", 3200.0, 5)]
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}, clear=False):
            os.environ.pop("OPENAI_API_KEY", None)
            os.environ.pop("LLM_PROVIDER", None)
            with patch("order_processing.llm.urllib.request.urlopen", fake_urlopen):
                intent = interpret("что на складе", products)
            label = provider_label()

        self.assertEqual(intent.action, "stock")
        self.assertEqual(captured["url"], "https://api.anthropic.com/v1/messages")
        self.assertEqual(captured["body"]["model"], "claude-haiku-5-5")
        self.assertEqual(captured["body"]["thinking"], {"type": "disabled"})
        self.assertEqual(captured["key"], "test-key")
        self.assertEqual(label, "Claude, claude-haiku-5-5")


class AssistFormTest(unittest.TestCase):
    def test_form_uses_program_after_model(self) -> None:
        store = MemoryStore(demo_catalog())

        def fake(_text, _products):
            return Intent("order", "B-21", "Иванов", [("MS-02", 1)])

        client = TestClient(create_app(store, interpreter=fake))
        response = client.post("/assist", data={"phrase": "Иванов берёт мышь"}, follow_redirects=False)

        self.assertEqual(response.status_code, 303)
        self.assertIn("оплачен", unquote(response.headers["location"]))
        self.assertEqual(store.catalog.get("MS-02").stock, 1)
        page = client.get("/")
        self.assertIn("Своими словами", page.text)
        self.assertIn("LLM: не подключён", page.text)


if __name__ == "__main__":
    unittest.main()
