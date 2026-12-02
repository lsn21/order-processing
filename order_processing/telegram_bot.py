"""Команды Telegram-бота. Служба принимает их через webhook."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import urllib.error
import urllib.request

from order_processing.processor import Order, OrderItem
from order_processing.store import DuplicateOrder, OrderNotFound, Store

log = logging.getLogger(__name__)

HELP = """\
Команды:
/склад — остатки
/заказы — последние заказы
/заказ номер покупатель артикул количество
/отгрузить номер

Пример:
/заказ A-10 Иванов KB-01 1
/отгрузить A-10

Покупатель — одно слово. Несколько товаров: после первого ещё пары «артикул количество».
"""


def clean_token(token: str) -> str:
    cleaned = token.strip().strip('"').strip("'")
    if cleaned.lower().startswith("bot") and ":" in cleaned[3:]:
        cleaned = cleaned[3:]
    return cleaned


def webhook_secret(token: str) -> str:
    return hashlib.sha256(clean_token(token).encode()).hexdigest()[:32]


def public_base(host: str = "") -> str:
    configured = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("PUBLIC_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    hostname = host.split(",")[0].strip().split(":")[0]
    if hostname.endswith(".onrender.com"):
        return f"https://{hostname}"
    return ""


def register_webhook(token: str, base: str = "") -> str:
    token = clean_token(token)
    if not token:
        return "токен не задан"
    base = (base or public_base()).rstrip("/")
    if not base:
        return "токен задан, но адрес службы неизвестен"
    url = f"{base}/telegram/webhook"
    _api(
        token,
        "setWebhook",
        {
            "url": url,
            "secret_token": webhook_secret(token),
            "allowed_updates": ["message"],
            "drop_pending_updates": False,
        },
    )
    info = _api(token, "getWebhookInfo", {}).get("result") or {}
    current = info.get("url") or url
    error = info.get("last_error_message") or ""
    log.info("Webhook Telegram зарегистрирован: %s", current)
    if error and current != url:
        return f"токен задан, Telegram вернул ошибку: {error}"
    if error:
        return f"подключён: {current}. Прошлая ошибка: {error}"
    return f"подключён: {current}"


def reply_to(store: Store, text: str) -> str:
    parts = text.strip().split()
    if not parts:
        return HELP
    command = parts[0].split("@", 1)[0].lower()
    args = parts[1:]
    if command in {"/start", "/help", "help"}:
        return HELP
    if command in {"/склад", "/stock", "склад"}:
        return _stock(store)
    if command in {"/заказы", "/orders", "заказы"}:
        return _orders(store)
    if command in {"/заказ", "/order", "заказ"}:
        return _order(store, args)
    if command in {"/отгрузить", "/ship", "отгрузить"}:
        return _ship(store, args)
    return HELP


def register_webhook(token: str) -> None:
    base = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("PUBLIC_URL") or ""
    base = base.strip().rstrip("/")
    if not base:
        log.warning("Нет адреса службы, webhook Telegram не зарегистрирован")
        return
    _api(
        token,
        "setWebhook",
        {
            "url": f"{base}/telegram/webhook",
            "secret_token": webhook_secret(token),
            "allowed_updates": ["message"],
            "drop_pending_updates": True,
        },
    )
    log.info("Webhook Telegram зарегистрирован")


def send_message(token: str, chat_id: int, text: str) -> None:
    _api(token, "sendMessage", {"chat_id": chat_id, "text": text})


def _stock(store: Store) -> str:
    products = store.list_products()
    if not products:
        return "Склад пуст."
    lines = [
        f"{product.sku} {product.name} — {product.price:.2f} ₽, остаток {product.stock}"
        for product in products
    ]
    return "\n".join(lines)


def _orders(store: Store) -> str:
    orders = store.list_orders()[:10]
    if not orders:
        return "Заказов пока нет."
    return "\n".join(
        f"{order.order_id} {order.customer}: {order.status.value}, {order.total:.2f} ₽"
        for order in orders
    )


def _order(store: Store, args: list[str]) -> str:
    if len(args) < 4 or len(args) % 2 != 0:
        return "Формат: /заказ номер покупатель артикул количество\n" + HELP
    order_id, customer, *rest = args
    if len(order_id) > 64:
        return "номер заказа длиннее 64 символов"
    if len(customer) > 200:
        return "имя покупателя длиннее 200 символов"
    items: list[OrderItem] = []
    for sku, raw_quantity in zip(rest[0::2], rest[1::2]):
        if len(sku) > 40:
            return "артикул длиннее 40 символов"
        try:
            quantity = int(raw_quantity)
        except ValueError:
            return f"некорректное количество для {sku}"
        items.append(OrderItem(sku, quantity))
    if len(items) > 20:
        return "в заказе больше 20 позиций"
    try:
        order = store.process(Order(order_id, customer, items))
    except DuplicateOrder:
        return f"заказ {order_id} уже есть"
    return _describe(order)


def _ship(store: Store, args: list[str]) -> str:
    if len(args) != 1:
        return "Формат: /отгрузить номер"
    try:
        order = store.ship(args[0])
    except OrderNotFound:
        return f"заказ {args[0]} не найден"
    return _describe(order)


def _describe(order) -> str:
    note = f" {order.note}" if order.note else ""
    return f"Заказ {order.order_id}: {order.status.value}, {order.total:.2f} ₽.{note}"


def _api(token: str, method: str, payload: dict) -> dict:
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{clean_token(token)}/{method}",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        description = exc.read().decode(errors="replace")
        try:
            description = json.loads(description).get("description", description)
        except json.JSONDecodeError:
            pass
        raise RuntimeError(f"Telegram {method}: {str(description)[:300]}") from None
    except urllib.error.URLError:
        raise RuntimeError(f"Telegram {method} не ответил") from None
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method}: {str(body.get('description', 'ошибка'))[:300]}")
    return body
