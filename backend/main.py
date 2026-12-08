from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from dotenv import load_dotenv
from time import perf_counter
from typing import Literal
from urllib.parse import unquote

load_dotenv()  

import os
import pymysql
from pymysql.cursors import DictCursor
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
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
        init_command="SET time_zone = '+00:00'",  # NOW() i daty w bazie w UTC
    )


def utc(dt):
    # baza zwraca daty bez strefy (sa w UTC) - dopisujemy strefe, zeby JSON mial "Z" na koncu
    return dt.replace(tzinfo=timezone.utc) if dt else None


def get_db():
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def get_user(x_user: str | None = Header(default=None, max_length=300)):
    # kto wprowadza zmiane: frontend wysyla naglowek X-User (zakodowany jak w URL,
    # bo naglowki HTTP nie przyjmuja polskich znakow); bez naglowka zapisujemy "anonim"
    kto = unquote(x_user or "").strip()[:100]
    return kto or "anonim"


def log_change(cur, order_id, action, user, field=None, old=None, new=None):
    # wpis do historii - w tej samej transakcji co zmiana zamowienia
    cur.execute(
        "INSERT INTO order_history (order_id, action, field, old_value, new_value, changed_by) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (order_id, action, field, old, new, user),
    )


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
            # miekkie usuwanie: NULL = aktywne, data = w archiwum
            cur.execute("SHOW COLUMNS FROM orders LIKE 'deleted_at'")
            if cur.fetchone() is None:
                cur.execute("ALTER TABLE orders ADD COLUMN deleted_at TIMESTAMP NULL DEFAULT NULL")
            # tabela historii dla bazy zalozonej starszym init.sql (bez down -v)
            cur.execute(
                "CREATE TABLE IF NOT EXISTS order_history ("
                " id INT AUTO_INCREMENT PRIMARY KEY,"
                " order_id INT NOT NULL,"
                " action VARCHAR(16) NOT NULL,"
                " field VARCHAR(32) NULL,"
                " old_value TEXT NULL,"
                " new_value TEXT NULL,"
                " changed_by VARCHAR(100) NOT NULL,"
                " changed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
                " KEY order_history_order (order_id, changed_at),"
                " FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE"
                ") ENGINE=InnoDB"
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
    deleted_at: datetime | None = None  # None = aktywne, data = przeniesione do archiwum


class OrderStatusUpdate(BaseModel):
    status: OrderStatus


class OrderStatusOut(BaseModel):
    id: int
    status: OrderStatus


class HistoryEntry(BaseModel):
    id: int
    order_id: int
    action: str             # dodano / zmieniono / usunięto
    field: str | None       # zmienione pole, np. status
    old_value: str | None
    new_value: str | None
    changed_by: str
    changed_at: datetime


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
def create_order(order: OrderIn, user=Depends(get_user), conn=Depends(get_db)):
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
        pozycje = ", ".join(f"{i.qty}× {i.name}" for i in order.items)
        log_change(cur, order_id, "dodano", user, new=pozycje)
    conn.commit()

    return {
        "id": order_id,
        "items": [i.model_dump() for i in order.items],
        "status": "nieprzypisane",
        "created_at": utc(created_at),
    }


@app.get("/api/orders", response_model=list[OrderOut])
def list_orders(archived: bool = False, conn=Depends(get_db)):
    # domyslnie aktywne zamowienia, ?archived=true zwraca archiwum (usuniete)
    warunek = "deleted_at IS NOT NULL" if archived else "deleted_at IS NULL"
    with conn.cursor() as cur:
        cur.execute(f"SELECT id, status, created_at, deleted_at FROM orders WHERE {warunek} ORDER BY id")
        orders = cur.fetchall()

        cur.execute(
            "SELECT oi.order_id, oi.name, oi.qty FROM order_items oi "
            f"JOIN orders o ON o.id = oi.order_id WHERE o.{warunek} ORDER BY oi.id"
        )
        items = cur.fetchall()

    by_order = {o["id"]: [] for o in orders}
    for it in items:
        by_order[it["order_id"]].append({"name": it["name"], "qty": it["qty"]})

    return [
        {
            "id": order["id"],
            "status": order["status"],
            "created_at": utc(order["created_at"]),
            "deleted_at": utc(order["deleted_at"]),
            "items": by_order[order["id"]],
        }
        for order in orders
    ]


def fetch_order(cur, order_id):
    # jedno zamowienie z pozycjami (takze z archiwum) albo 404
    cur.execute(
        "SELECT id, status, created_at, deleted_at FROM orders WHERE id = %s",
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
        "created_at": utc(order["created_at"]),
        "deleted_at": utc(order["deleted_at"]),
        "items": items,
    }


@app.get("/api/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: int, conn=Depends(get_db)):
    with conn.cursor() as cur:
        return fetch_order(cur, order_id)


@app.patch("/api/orders/{order_id}/status", response_model=OrderStatusOut)
def update_order_status(
    order_id: int,
    status_update: OrderStatusUpdate,
    user=Depends(get_user),
    conn=Depends(get_db),
):
    with conn.cursor() as cur:
        cur.execute("SELECT id, status, deleted_at FROM orders WHERE id = %s FOR UPDATE", (order_id,))
        order = cur.fetchone()
        if order is None:
            raise HTTPException(status_code=404, detail=f"Nie ma zamówienia nr {order_id}")
        if order["deleted_at"] is not None:
            raise HTTPException(status_code=409, detail=f"Zamówienie nr {order_id} jest w archiwum")

        if order["status"] != status_update.status:  # ten sam status = brak zmiany, brak wpisu
            cur.execute(
                "UPDATE orders SET status = %s WHERE id = %s",
                (status_update.status, order_id),
            )
            log_change(cur, order_id, "zmieniono", user, "status", order["status"], status_update.status)
    conn.commit()
    return {"id": order_id, "status": status_update.status}


@app.get("/api/orders/{order_id}/history", response_model=list[HistoryEntry])
def get_order_history(order_id: int, conn=Depends(get_db)):
    # historia jednego zamowienia od najstarszego wpisu (dziala tez dla archiwum)
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM orders WHERE id = %s", (order_id,))
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail=f"Nie ma zamówienia nr {order_id}")

        cur.execute(
            "SELECT id, order_id, action, field, old_value, new_value, changed_by, changed_at "
            "FROM order_history WHERE order_id = %s ORDER BY changed_at, id",
            (order_id,),
        )
        wpisy = cur.fetchall()

    for w in wpisy:
        w["changed_at"] = utc(w["changed_at"])
    return wpisy


@app.get("/api/history", response_model=list[HistoryEntry])
def get_history(conn=Depends(get_db)):
    # historia wszystkich zamowien (takze z archiwum), od najnowszego wpisu
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id, order_id, action, field, old_value, new_value, changed_by, changed_at "
            "FROM order_history ORDER BY changed_at DESC, id DESC"
        )
        wpisy = cur.fetchall()

    for w in wpisy:
        w["changed_at"] = utc(w["changed_at"])
    return wpisy


@app.delete("/api/orders/{order_id}", status_code=204)
def delete_order(order_id: int, user=Depends(get_user), conn=Depends(get_db)):
    # miekkie usuwanie: zamowienie zostaje w bazie (razem z pozycjami i historia),
    # dostaje tylko date deleted_at i trafia do archiwum
    with conn.cursor() as cur:
        usuniete = cur.execute(
            "UPDATE orders SET deleted_at = NOW() WHERE id = %s AND deleted_at IS NULL",
            (order_id,),
        )
        if usuniete == 0:
            raise HTTPException(status_code=404, detail=f"Nie ma zamówienia nr {order_id}")
        log_change(cur, order_id, "usunięto", user)
    conn.commit()


@app.get("/api/menu")
def get_menu(conn=Depends(get_db)):
    return read_menu(conn)
