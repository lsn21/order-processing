"""HTTP-служба обработки заказов."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from order_processing.assistant import answer
from order_processing.llm import provider_label
from order_processing.page import render_home
from order_processing.processor import Order, OrderItem, OrderStatus
from order_processing.store import DuplicateOrder, OrderNotFound, Store
from order_processing.telegram_bot import (
    clean_token,
    public_base,
    register_webhook,
    send_message,
    webhook_secret,
)


class ItemIn(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    quantity: int


class OrderIn(BaseModel):
    order_id: str = Field(min_length=1, max_length=64)
    customer: str = Field(default="", max_length=200)
    items: list[ItemIn] = Field(default_factory=list, max_length=20)


class ProductOut(BaseModel):
    sku: str
    name: str
    price: float
    stock: int


class OrderOut(BaseModel):
    order_id: str
    customer: str
    status: str
    total: float
    note: str
    items: list[ItemIn]


def create_app(
    store: Store,
    telegram_token: str | None = None,
    telegram_chat_id: str | None = None,
    interpreter=None,
) -> FastAPI:
    token = clean_token(telegram_token or "")
    allowed_chat = (telegram_chat_id or "").strip()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if token:
            try:
                status = register_webhook(token)
            except RuntimeError as exc:
                status = str(exc)
            _remember_bot(_app, status)
        yield
        store.close()

    app = FastAPI(title="Обработка заказов", lifespan=lifespan)
    app.state.store = store
    app.state.telegram_token = token
    app.state.telegram_chat_id = allowed_chat
    app.state.interpreter = interpreter

    def get_store(request: Request) -> Store:
        return request.app.state.store

    @app.get("/health")
    def health(current: Store = Depends(get_store)) -> dict[str, bool]:
        current.health()
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    def home(
        request: Request,
        msg: str = "",
        ok: str = "1",
        current: Store = Depends(get_store),
    ) -> HTMLResponse:
        page = render_home(
            current.list_products(),
            current.list_orders(),
            message=msg,
            ok=ok == "1",
            bot_status=_bot_status(request),
            llm_status=provider_label(),
        )
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    @app.get("/products", response_model=list[ProductOut])
    def products(current: Store = Depends(get_store)) -> list[ProductOut]:
        return [
            ProductOut(sku=item.sku, name=item.name, price=item.price, stock=item.stock)
            for item in current.list_products()
        ]

    @app.get("/orders", response_model=list[OrderOut])
    def orders(current: Store = Depends(get_store)) -> list[OrderOut]:
        return [dump_order(order) for order in current.list_orders()]

    @app.get("/orders/{order_id}", response_model=OrderOut)
    def order_detail(order_id: str, current: Store = Depends(get_store)) -> OrderOut:
        order = current.get_order(order_id)
        if order is None:
            raise HTTPException(status_code=404, detail=f"заказ {order_id} не найден")
        return dump_order(order)

    @app.post("/orders", response_model=OrderOut)
    def create_order(payload: OrderIn, current: Store = Depends(get_store)) -> OrderOut:
        order = Order(
            payload.order_id.strip(),
            payload.customer,
            [OrderItem(item.sku.strip(), item.quantity) for item in payload.items],
        )
        return dump_order(_run(current, order))

    @app.post("/orders/form")
    async def create_order_form(request: Request, current: Store = Depends(get_store)):
        form = await request.form()
        try:
            order = _order_from_form(form)
            saved = _run(current, order)
            if form.get("ship") and saved.status is OrderStatus.PAID:
                saved = _ship(current, saved.order_id)
        except HTTPException as exc:
            return _redirect(str(exc.detail), ok=False)
        return _redirect(_describe(saved), ok=saved.status is not OrderStatus.REJECTED)

    @app.post("/assist")
    async def assist(request: Request, current: Store = Depends(get_store)):
        form = await request.form()
        phrase = str(form.get("phrase", "")).strip()
        if not phrase:
            return _redirect("Напишите фразу", ok=False)
        text, ok = answer(current, phrase, request.app.state.interpreter)
        return _redirect(text, ok=ok)

    @app.post("/orders/{order_id}/ship", response_model=OrderOut)
    def ship_order(order_id: str, current: Store = Depends(get_store)) -> OrderOut:
        return dump_order(_ship(current, order_id))

    @app.post("/orders/{order_id}/ship/form")
    def ship_order_form(order_id: str, current: Store = Depends(get_store)):
        try:
            order = _ship(current, order_id)
        except HTTPException as exc:
            return _redirect(str(exc.detail), ok=False)
        shipped = order.status is OrderStatus.SHIPPED
        return _redirect(_describe(order), ok=shipped)

    @app.post("/telegram/webhook")
    async def telegram_webhook(request: Request) -> dict[str, bool]:
        if not token:
            raise HTTPException(status_code=404, detail="бот не подключён")
        secret = request.headers.get("x-telegram-bot-api-secret-token", "")
        if secret != webhook_secret(token):
            raise HTTPException(status_code=403, detail="чужой запрос")
        update = await request.json()
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return {"ok": True}
        if allowed_chat and str(chat_id) != allowed_chat:
            send_message(token, int(chat_id), "Этот бот отвечает только владельцу.")
            return {"ok": True}
        text = str(message.get("text") or "")
        reply, _ok = answer(request.app.state.store, text, request.app.state.interpreter)
        if text.startswith("/start"):
            reply = f"{reply}\nВаш chat id: {chat_id}"
        send_message(token, int(chat_id), reply)
        return {"ok": True}

    return app


def _remember_bot(app: FastAPI, status: str) -> None:
    app.state.telegram_status = status
    logging.getLogger(__name__).info("Telegram: %s", status)


def _bot_status(request: Request) -> str:
    token = request.app.state.telegram_token
    if not token:
        return "токен не задан"
    base = public_base(request.headers.get("host", ""))
    cached = getattr(request.app.state, "telegram_status", "")
    if cached.startswith("подключён:") and base and base in cached:
        return cached
    try:
        status = register_webhook(token, base)
    except RuntimeError as exc:
        status = str(exc)
    _remember_bot(request.app, status)
    return status


def dump_order(order: Order) -> OrderOut:
    return OrderOut(
        order_id=order.order_id,
        customer=order.customer,
        status=order.status.value,
        total=order.total,
        note=order.note,
        items=[ItemIn(sku=item.sku, quantity=item.quantity) for item in order.items],
    )


def _run(store: Store, order: Order) -> Order:
    if not order.order_id:
        raise HTTPException(status_code=400, detail="не указан номер заказа")
    try:
        return store.process(order)
    except DuplicateOrder:
        raise HTTPException(status_code=409, detail=f"заказ {order.order_id} уже есть") from None


def _ship(store: Store, order_id: str) -> Order:
    try:
        return store.ship(order_id)
    except OrderNotFound:
        raise HTTPException(status_code=404, detail=f"заказ {order_id} не найден") from None


def _order_from_form(form) -> Order:
    order_id = str(form.get("order_id", "")).strip()
    customer = str(form.get("customer", "")).strip()
    if len(order_id) > 64:
        raise HTTPException(status_code=400, detail="номер заказа длиннее 64 символов")
    if len(customer) > 200:
        raise HTTPException(status_code=400, detail="имя покупателя длиннее 200 символов")
    items: list[OrderItem] = []
    for sku, quantity in zip(form.getlist("sku"), form.getlist("quantity")):
        sku = str(sku).strip()
        raw_quantity = str(quantity).strip()
        if not sku and not raw_quantity:
            continue
        if len(sku) > 40:
            raise HTTPException(status_code=400, detail="артикул длиннее 40 символов")
        try:
            parsed = int(raw_quantity)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"некорректное количество для {sku or 'позиции'}",
            ) from None
        items.append(OrderItem(sku, parsed))
    if len(items) > 20:
        raise HTTPException(status_code=400, detail="в заказе больше 20 позиций")
    return Order(order_id, customer, items)


def _describe(order: Order) -> str:
    note = f" {order.note}" if order.note else ""
    return f"Заказ {order.order_id}: {order.status.value}, {order.total:.2f} ₽.{note}"


def _redirect(message: str, ok: bool) -> RedirectResponse:
    query = urlencode({"msg": message, "ok": "1" if ok else "0"})
    return RedirectResponse(f"/?{query}", status_code=303)
