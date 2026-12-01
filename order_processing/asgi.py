"""Точка входа для Render: uvicorn order_processing.asgi:app"""

import logging
import os

from order_processing.api import create_app
from order_processing.samples import demo_catalog
from order_processing.store import MemoryStore, PostgresStore

logging.basicConfig(level=logging.INFO)

if os.environ.get("STORE", "").strip().lower() == "memory":
    logging.getLogger(__name__).warning(
        "STORE=memory: заказы хранятся в памяти процесса и пропадут после перезапуска."
    )
    app = create_app(MemoryStore(demo_catalog()))
else:
    app = create_app(PostgresStore.from_env())
