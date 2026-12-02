"""Свободная фраза идёт в LLM, а проведение заказа остаётся в программе."""

from __future__ import annotations

from datetime import datetime

from order_processing.llm import Intent, LlmNotConfigured, interpret
from order_processing.processor import Order, OrderItem
from order_processing.store import DuplicateOrder, OrderNotFound, Store
from order_processing.telegram_bot import is_command, reply_to

MISSING_KEY = (
    "Свободная фраза требует ключ Claude или ChatGPT в переменных службы. "
    "Команды /склад и /заказ работают без него."
)


def answer(store: Store, text: str, interpreter=None) -> tuple[str, bool]:
    if is_command(text):
        result = reply_to(store, text)
        return result, _succeeded(result)
    parse = interpreter or interpret
    try:
        intent = parse(text, store.list_products())
    except LlmNotConfigured:
        return MISSING_KEY, False
    except RuntimeError as exc:
        return str(exc), False
    result = _execute(store, intent)
    return result, _succeeded(result)


def _execute(store: Store, intent: Intent) -> str:
    if intent.action == "stock":
        return reply_to(store, "/склад")
    if intent.action == "orders":
        return reply_to(store, "/заказы")
    if intent.action == "ship":
        if not intent.order_id:
            return intent.reply or "Назовите номер заказа для отгрузки."
        try:
            order = store.ship(intent.order_id)
        except OrderNotFound:
            return f"заказ {intent.order_id} не найден"
        return _describe(order)
    if intent.action == "reply" or not intent.items:
        return intent.reply or "Уточните покупателя, товар и количество."
    order_id = intent.order_id or datetime.now().strftime("L-%H%M%S")
    try:
        order = store.process(
            Order(
                order_id,
                intent.customer,
                [OrderItem(sku, quantity) for sku, quantity in intent.items],
            )
        )
    except DuplicateOrder:
        return f"заказ {order_id} уже есть"
    return _describe(order)


def _describe(order) -> str:
    note = f" {order.note}" if order.note else ""
    return f"Заказ {order.order_id}: {order.status.value}, {order.total:.2f} ₽.{note}"


def _succeeded(text: str) -> bool:
    markers = ("отклонён", "Формат", "не подключён", "Модель не", "Уточните", "не найден", "уже есть")
    return not any(marker in text for marker in markers)
