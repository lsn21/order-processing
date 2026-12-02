"""Страница службы: остатки, новый заказ и список обработанных."""

from html import escape
from urllib.parse import quote

from order_processing.processor import Order, OrderStatus, Product

ITEM_ROWS = 3


def render_home(
    products: list[Product],
    orders: list[Order],
    message: str = "",
    ok: bool = True,
    bot_status: str = "",
    llm_status: str = "",
) -> str:
    bot_line = f"<p class='lead'>Telegram: {escape(bot_status)}</p>" if bot_status else ""
    llm_line = f"<p class='lead'>LLM: {escape(llm_status)}</p>" if llm_status else ""
    banner = ""
    if message:
        kind = "ok" if ok else "err"
        banner = f'<p class="banner {kind}">{escape(message)}</p>'

    product_rows = "\n".join(
        "<tr>"
        f"<td>{escape(product.sku)}</td>"
        f"<td>{escape(product.name)}</td>"
        f"<td class='num'>{product.price:.2f} ₽</td>"
        f"<td class='num'>{product.stock}</td>"
        "</tr>"
        for product in products
    ) or "<tr><td colspan='4'>Товаров пока нет</td></tr>"

    order_rows = "\n".join(_order_row(order) for order in orders) or (
        "<tr><td colspan='6'>Заказов пока нет</td></tr>"
    )

    item_fields = "\n".join(
        "<div class='pair'>"
        f"<input name='sku' placeholder='Артикул' maxlength='40' aria-label='Артикул {index}'>"
        f"<input name='quantity' placeholder='Кол-во' inputmode='numeric' "
        f"aria-label='Количество {index}'>"
        "</div>"
        for index in range(1, ITEM_ROWS + 1)
    )

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Обработка заказов</title>
  <style>
    :root {{
      color-scheme: light;
      --bg: #f3f0e8;
      --card: #fffdf9;
      --ink: #1e1a16;
      --muted: #6f675e;
      --line: #e3dcd1;
      --accent: #0d6b52;
      --accent-ink: #fff;
      --ok-bg: #e5f4ee;
      --err-bg: #f8e8e4;
      --err: #8d2b22;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Segoe UI", system-ui, sans-serif;
      background: var(--bg);
      color: var(--ink);
    }}
    main {{
      max-width: 980px;
      margin: 0 auto;
      padding: 32px 20px 64px;
    }}
    h1 {{ font-size: 1.8rem; margin: 0 0 4px; }}
    h2 {{ font-size: 1.1rem; margin: 0 0 12px; }}
    p.lead {{ margin: 0 0 24px; color: var(--muted); }}
    section {{
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 18px;
      margin-bottom: 16px;
    }}
    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th, td {{ text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--line); vertical-align: top; }}
    th {{ color: var(--muted); font-weight: 600; font-size: 0.85rem; }}
    td.num, th.num {{ text-align: right; white-space: nowrap; }}
    form.order {{ display: grid; gap: 10px; }}
    label {{ display: grid; gap: 4px; font-size: 0.92rem; }}
    input[type="text"], textarea {{
      width: 100%;
      padding: 8px 10px;
      border: 1px solid var(--line);
      border-radius: 8px;
      font: inherit;
      background: #fff;
    }}
    textarea {{ min-height: 72px; }}
    .pair {{ display: grid; grid-template-columns: 1fr 120px; gap: 8px; }}
    .check {{ display: flex; gap: 8px; align-items: center; }}
    button {{
      font: inherit;
      border: 0;
      border-radius: 8px;
      padding: 8px 14px;
      background: var(--accent);
      color: var(--accent-ink);
      cursor: pointer;
    }}
    button.ghost {{ background: transparent; color: var(--accent); padding: 4px 0; }}
    .banner {{ padding: 10px 12px; border-radius: 8px; margin: 0 0 16px; }}
    .banner.ok {{ background: var(--ok-bg); }}
    .banner.err {{ background: var(--err-bg); color: var(--err); }}
    .status {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      background: #eeeae3;
      font-size: 0.85rem;
    }}
    .status.paid {{ background: #e5f4ee; }}
    .status.shipped {{ background: #e4eef8; }}
    .status.rejected {{ background: var(--err-bg); color: var(--err); }}
    @media (max-width: 640px) {{
      .pair {{ grid-template-columns: 1fr; }}
      table {{ font-size: 0.92rem; }}
    }}
  </style>
</head>
<body>
  <main>
    <h1>Обработка заказов</h1>
    <p class="lead">Проверка покупателя, резерв товара, скидка от 5&nbsp;000&nbsp;₽ и отгрузка.</p>
    {bot_line}
    {llm_line}
    {banner}
    <section>
      <h2>Склад</h2>
      <div class="table-wrap">
      <table>
        <thead>
          <tr><th>Артикул</th><th>Товар</th><th class="num">Цена</th><th class="num">Остаток</th></tr>
        </thead>
        <tbody>
          {product_rows}
        </tbody>
      </table>
      </div>
    </section>
    <section>
      <h2>Своими словами</h2>
      <form class="order" method="post" action="/assist">
        <label>Фраза
          <textarea name="phrase" maxlength="500" placeholder="Петрова берёт две клавиатуры, номер B-20"></textarea>
        </label>
        <div><button type="submit">Понять и выполнить</button></div>
      </form>
    </section>
    <section>
      <h2>Новый заказ</h2>
      <form class="order" method="post" action="/orders/form">
        <label>Номер заказа
          <input type="text" name="order_id" maxlength="64" required>
        </label>
        <label>Покупатель
          <input type="text" name="customer" maxlength="200">
        </label>
        {item_fields}
        <label class="check">
          <input type="checkbox" name="ship" value="on" checked>
          Сразу отгрузить, если заказ оплачен
        </label>
        <div><button type="submit">Провести заказ</button></div>
      </form>
    </section>
    <section>
      <h2>Заказы</h2>
      <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Номер</th><th>Покупатель</th><th>Статус</th>
            <th class="num">Сумма</th><th>Примечание</th><th></th>
          </tr>
        </thead>
        <tbody>
          {order_rows}
        </tbody>
      </table>
      </div>
    </section>
  </main>
</body>
</html>
"""


def _order_row(order: Order) -> str:
    status = order.status.value
    css = {
        OrderStatus.PAID: "paid",
        OrderStatus.SHIPPED: "shipped",
        OrderStatus.REJECTED: "rejected",
    }.get(order.status, "")
    ship = ""
    if order.status is OrderStatus.PAID:
        ship = (
            f"<form method='post' action='/orders/{quote(order.order_id, safe='')}/ship/form'>"
            "<button class='ghost' type='submit'>Отгрузить</button></form>"
        )
    return (
        "<tr>"
        f"<td>{escape(order.order_id)}</td>"
        f"<td>{escape(order.customer)}</td>"
        f"<td><span class='status {css}'>{escape(status)}</span></td>"
        f"<td class='num'>{order.total:.2f} ₽</td>"
        f"<td>{escape(order.note)}</td>"
        f"<td>{ship}</td>"
        "</tr>"
    )
