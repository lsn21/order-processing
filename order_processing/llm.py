"""Вызов Claude или ChatGPT по API. Модель только разбирает фразу."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from order_processing.processor import Product

CLAUDE_MODEL = "claude-haiku-5-5"
CHATGPT_MODEL = "gpt-4o-mini"


@dataclass
class Intent:
    action: str
    order_id: str = ""
    customer: str = ""
    items: list[tuple[str, int]] = field(default_factory=list)
    reply: str = ""


class LlmNotConfigured(Exception):
    pass


def provider_label() -> str:
    found = _settings()
    if found is None:
        return "не подключён"
    provider, model, _key = found
    name = "Claude" if provider == "anthropic" else "ChatGPT"
    return f"{name}, {model}"


def interpret(text: str, products: list[Product]) -> Intent:
    found = _settings()
    if found is None:
        raise LlmNotConfigured()
    provider, model, key = found
    raw = _complete(provider, model, key, _prompt(text, products))
    return parse_intent(raw)


def parse_intent(raw: str) -> Intent:
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end < start:
        raise RuntimeError("Модель вернула не JSON")
    try:
        data = json.loads(raw[start : end + 1])
    except json.JSONDecodeError as exc:
        raise RuntimeError("Модель вернула не JSON") from exc
    if not isinstance(data, dict):
        raise RuntimeError("Модель вернула не JSON")
    action = _action(str(data.get("action", "")))
    items: list[tuple[str, int]] = []
    for item in data.get("items") or []:
        if not isinstance(item, dict):
            continue
        sku = str(item.get("sku", "")).strip()
        try:
            quantity = int(item.get("quantity", 0))
        except (TypeError, ValueError):
            continue
        if sku:
            items.append((sku, quantity))
    return Intent(
        action=action,
        order_id=str(data.get("order_id", "")).strip(),
        customer=str(data.get("customer", "")).strip(),
        items=items,
        reply=str(data.get("reply", "")).strip(),
    )


def _settings() -> tuple[str, str, str] | None:
    forced = os.environ.get("LLM_PROVIDER", "").strip().lower()
    anthropic = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    openai = os.environ.get("OPENAI_API_KEY", "").strip()
    override = os.environ.get("LLM_MODEL", "").strip()
    if forced == "openai" or (not forced and openai and not anthropic):
        if not openai:
            return None
        return ("openai", override or CHATGPT_MODEL, openai)
    if anthropic or forced == "anthropic":
        if not anthropic:
            return None
        return ("anthropic", override or CLAUDE_MODEL, anthropic)
    return None


def _prompt(text: str, products: list[Product]) -> str:
    catalog = "\n".join(f"{product.sku} {product.name}" for product in products) or "товаров нет"
    return f"""Разбери фразу сотрудника склада и верни только JSON.
Каталог, другие артикулы запрещены:
{catalog}

Формат:
{{"action":"stock|orders|order|ship|reply","order_id":"","customer":"","items":[{{"sku":"KB-01","quantity":1}}],"reply":""}}

action=stock — спросить остатки.
action=orders — показать заказы.
action=order — оформить заказ. Покупатель одним словом. quantity — целое число. order_id оставь пустым, если номер не назван.
action=ship — отгрузить заказ с названным номером.
action=reply — данных не хватает, в reply короткий вопрос.
Не считай скидку и не решай, хватает ли товара.

Фраза: {text.strip()[:500]}
"""


def _complete(provider: str, model: str, key: str, prompt: str) -> str:
    if provider == "anthropic":
        payload = {
            "model": model,
            "max_tokens": 1024,
            "thinking": {"type": "disabled"},
            "messages": [{"role": "user", "content": prompt}],
        }
        body = _post(
            "https://api.anthropic.com/v1/messages",
            payload,
            {"x-api-key": key, "anthropic-version": "2023-06-01"},
        )
        parts = [
            block.get("text", "")
            for block in body.get("content") or []
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        return "\n".join(parts)
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
    }
    body = _post(
        "https://api.openai.com/v1/chat/completions",
        payload,
        {"authorization": f"Bearer {key}"},
    )
    choices = body.get("choices") or []
    if not choices:
        raise RuntimeError("ChatGPT вернул пустой ответ")
    return str((choices[0].get("message") or {}).get("content") or "")


def _post(url: str, payload: dict, headers: dict[str, str]) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"content-type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        description = exc.read().decode(errors="replace")
        try:
            parsed = json.loads(description)
            description = (parsed.get("error") or {}).get("message") or parsed.get("error") or description
        except json.JSONDecodeError:
            pass
        raise RuntimeError(f"Модель не ответила: {str(description)[:300]}") from None
    except urllib.error.URLError:
        raise RuntimeError("Модель не ответила") from None


def _action(value: str) -> str:
    actions = {
        "stock": "stock",
        "склад": "stock",
        "orders": "orders",
        "заказы": "orders",
        "order": "order",
        "заказ": "order",
        "ship": "ship",
        "отгрузить": "ship",
        "reply": "reply",
    }
    action = actions.get(value.strip().lower())
    if action is None:
        raise RuntimeError("Модель вернула неизвестное действие")
    return action
