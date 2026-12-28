import asyncio
import json
import logging
import sys
import time
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field
from prometheus_client import (
    Counter,
    Gauge,
    Histogram,
    CONTENT_TYPE_LATEST,
    generate_latest,
)

app = FastAPI(title="Coffee Shop Orders")

PRICES = {
    "espresso": 150,
    "cappuccino": 220,
    "tea": 120,
}

orders = {}

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
)

HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration",
    ["method", "path"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0),
)

ORDERS_CREATED = Counter(
    "orders_created_total",
    "Total created orders",
    ["drink"],
)

ORDERS_IN_PROGRESS = Gauge(
    "orders_in_progress",
    "Current orders in progress",
)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        data = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
            "order_id": getattr(record, "order_id", None),
        }
        return json.dumps(data, ensure_ascii=False)


logger = logging.getLogger("coffee")
logger.setLevel(logging.INFO)
logger.handlers.clear()

handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
logger.addHandler(handler)
logger.propagate = False


class OrderRequest(BaseModel):
    drink: str
    quantity: int = Field(ge=1, le=10)


@app.middleware("http")
async def collect_metrics(request: Request, call_next):
    if request.url.path in ("/metrics", "/health"):
        return await call_next(request)

    start = time.perf_counter()
    status = "500"

    try:
        response = await call_next(request)
        status = str(response.status_code)
        return response
    finally:
        route = request.scope.get("route")
        path = route.path if route else request.url.path

        HTTP_REQUESTS.labels(
            request.method, path, status
        ).inc()

        HTTP_DURATION.labels(
            request.method, path
        ).observe(time.perf_counter() - start)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/metrics")
async def metrics():
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )


@app.post("/orders", status_code=201)
async def create_order(data: OrderRequest):
    if data.drink not in PRICES:
        raise HTTPException(
            status_code=422,
            detail="Unknown drink",
        )

    order_id = str(uuid.uuid4())
    total = PRICES[data.drink] * data.quantity

    await asyncio.sleep(0.2)

    order = {
        "id": order_id,
        "drink": data.drink,
        "quantity": data.quantity,
        "total": total,
        "status": "in_progress",
    }

    orders[order_id] = order

    ORDERS_CREATED.labels(data.drink).inc()
    ORDERS_IN_PROGRESS.inc()

    logger.info(
        "order_created",
        extra={"order_id": order_id},
    )

    return order


@app.post("/orders/{order_id}/complete")
async def complete_order(order_id: str):
    order = orders.get(order_id)

    if order is None:
        raise HTTPException(
            status_code=404,
            detail="Order not found",
        )

    if order["status"] == "completed":
        raise HTTPException(
            status_code=409,
            detail="Order already completed",
        )

    order["status"] = "completed"
    ORDERS_IN_PROGRESS.dec()

    logger.info(
        "order_completed",
        extra={"order_id": order_id},
    )

    return order
