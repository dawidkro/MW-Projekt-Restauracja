from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from dotenv import load_dotenv
from time import perf_counter
from typing import Literal

load_dotenv()  

import os
import pymysql
from pymysql.cursors import DictCursor
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

OrderStatus = Literal["nieprzypisane", "w toku", "zakończone"]
HTTP_REQUESTS = Counter(
    "restaurant_http_requests",
    "Total completed HTTP requests.",
    ("method", "endpoint", "status_code"),
)
HTTP_REQUEST_DURATION = Histogram(
    "restaurant_http_request_duration_seconds",
    "HTTP request duration in seconds.",
    ("method", "endpoint"),
)


def connect():
    return pymysql.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "app"),
        password=os.getenv("DB_PASSWORD", "apppass"),
        database=os.getenv("DB_NAME", "restaurant"),
        charset="utf8mb4",
        cursorclass=DictCursor,  # wiersze jako slowniki
    )


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def migrate_orders():
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW COLUMNS FROM orders LIKE 'created_at'")
            if cur.fetchone() is None:
                cur.execute(
                    "ALTER TABLE orders "
                    "ADD COLUMN created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
                )
            cur.execute(
                "UPDATE orders SET status = %s WHERE status = %s",
                ("nieprzypisane", "nowe"),
            )
            cur.execute("SHOW COLUMNS FROM orders LIKE 'status'")
            status_column = cur.fetchone()
            if status_column["Default"] != "nieprzypisane":
                cur.execute(
                    "ALTER TABLE orders "
                    "ALTER COLUMN status SET DEFAULT 'nieprzypisane'"
                )
        conn.commit()
    finally:
        conn.close()


def read_menu(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT category, name FROM menu ORDER BY id")
        rows = cur.fetchall()

    menu = {}
    for row in rows:
        menu.setdefault(row["category"], []).append(row["name"])
    return menu


class OrderItem(BaseModel):
    name: str
    qty: int = Field(gt=0)  # qty > 0 - funkcja pydantic


class OrderIn(BaseModel):
    items: list[OrderItem] = Field(min_length=1)   # items > 1 - funkcja pydantic


class OrderOut(BaseModel):
    id: int
    items: list[OrderItem]
    status: OrderStatus
    created_at: datetime


class OrderStatusUpdate(BaseModel):
    status: OrderStatus


class OrderStatusOut(BaseModel):
    id: int
    status: OrderStatus


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    migrate_orders()
    yield


app = FastAPI(
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)


@app.middleware("http")
async def record_http_metrics(request: Request, call_next):
    if request.url.path == "/metrics":
        return await call_next(request)

    start_time = perf_counter()
    response = await call_next(request)
    duration = perf_counter() - start_time
    route = request.scope.get("route")
    endpoint = getattr(route, "path", "unmatched")

    HTTP_REQUESTS.labels(
        request.method,
        endpoint,
        str(response.status_code),
    ).inc()
    HTTP_REQUEST_DURATION.labels(request.method, endpoint).observe(duration)
    return response


@app.get("/health")
def health():
    # backend jest zdrowy gdy zdrowa jest tez baza
    try:
        conn = connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        finally:
            conn.close()
    except pymysql.MySQLError:
        raise HTTPException(status_code=503, detail="Brak połączenia z bazą danych")
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/api/orders", response_model=OrderOut, status_code=201)
def create_order(order: OrderIn, conn=Depends(get_db)):
    with conn.cursor() as cur:
        for item in order.items:
            cur.execute("SELECT 1 FROM menu WHERE name = %s LIMIT 1", (item.name,))
            if cur.fetchone() is None:
                raise HTTPException(status_code=400, detail=f"Nie ma w menu: {item.name}")

        cur.execute(
            "INSERT INTO orders (status) VALUES (%s)",
            ("nieprzypisane",),
        )
        order_id = cur.lastrowid
        cur.execute("SELECT created_at FROM orders WHERE id = %s", (order_id,))
        created_at = cur.fetchone()["created_at"]
        cur.executemany(
            "INSERT INTO order_items (order_id, name, qty) VALUES (%s, %s, %s)",
            [(order_id, i.name, i.qty) for i in order.items],
        )
    conn.commit()

    return {
        "id": order_id,
        "items": [i.model_dump() for i in order.items],
        "status": "nieprzypisane",
        "created_at": created_at,
    }


@app.get("/api/orders", response_model=list[OrderOut])
def list_orders(conn=Depends(get_db)):
    with conn.cursor() as cur:
        cur.execute("SELECT id, status, created_at FROM orders ORDER BY id")
        orders = cur.fetchall()

        cur.execute("SELECT order_id, name, qty FROM order_items ORDER BY id")
        items = cur.fetchall()

    by_order = {o["id"]: [] for o in orders}
    for it in items:
        by_order[it["order_id"]].append({"name": it["name"], "qty": it["qty"]})

    return [
        {
            "id": order["id"],
            "status": order["status"],
            "created_at": order["created_at"],
            "items": by_order[order["id"]],
        }
        for order in orders
    ]


@app.get("/api/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: int, conn=Depends(get_db)):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, status, created_at FROM orders WHERE id = %s",
            (order_id,),
        )
        order = cur.fetchone()
        if order is None:
            raise HTTPException(status_code=404, detail=f"Nie ma zamówienia nr {order_id}")

        cur.execute(
            "SELECT name, qty FROM order_items WHERE order_id = %s ORDER BY id",
            (order_id,),
        )
        items = cur.fetchall()

    return {
        "id": order["id"],
        "status": order["status"],
        "created_at": order["created_at"],
        "items": items,
    }


@app.patch("/api/orders/{order_id}/status", response_model=OrderStatusOut)
def update_order_status(
    order_id: int,
    status_update: OrderStatusUpdate,
    conn=Depends(get_db),
):
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM orders WHERE id = %s", (order_id,))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail=f"Nie ma zamówienia nr {order_id}")

        cur.execute(
            "UPDATE orders SET status = %s WHERE id = %s",
            (status_update.status, order_id),
        )
    conn.commit()
    return {"id": order_id, "status": status_update.status}


@app.delete("/api/orders/{order_id}", status_code=204)
def delete_order(order_id: int, conn=Depends(get_db)):
    with conn.cursor() as cur:
        # pozycje z order_items usuwa baza (ON DELETE CASCADE)
        usuniete = cur.execute("DELETE FROM orders WHERE id = %s", (order_id,))
    conn.commit()

    if usuniete == 0:
        raise HTTPException(status_code=404, detail=f"Nie ma zamówienia nr {order_id}")


@app.get("/api/menu")
def get_menu(conn=Depends(get_db)):
    return read_menu(conn)
