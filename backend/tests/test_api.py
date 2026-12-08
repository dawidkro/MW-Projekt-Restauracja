from contextlib import asynccontextmanager
from datetime import datetime, timezone
import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend import main


class SQLiteCursor:
    def __init__(self, cursor):
        self.cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cursor.close()

    def execute(self, query, params=()):
        query = query.replace("%s", "?").replace(" FOR UPDATE", "")
        query = query.replace("NOW()", "CURRENT_TIMESTAMP")
        self.cursor.execute(query, params)
        return self.cursor.rowcount

    def executemany(self, query, params):
        return self.cursor.executemany(query.replace("%s", "?"), params)

    def _row(self, row):
        if row is None:
            return None
        values = dict(row)
        for field in ("created_at", "deleted_at", "changed_at"):
            if values.get(field) is not None and isinstance(values[field], str):
                values[field] = datetime.fromisoformat(values[field]).replace(tzinfo=timezone.utc)
        return values

    def fetchone(self):
        return self._row(self.cursor.fetchone())

    def fetchall(self):
        return [self._row(row) for row in self.cursor.fetchall()]

    @property
    def lastrowid(self):
        return self.cursor.lastrowid

    @property
    def rowcount(self):
        return self.cursor.rowcount


class SQLiteConnection:
    def __init__(self, path):
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")

    def cursor(self):
        return SQLiteCursor(self.connection.cursor())

    def commit(self):
        self.connection.commit()

    def close(self):
        self.connection.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    database = tmp_path / "test.sqlite"
    conn = sqlite3.connect(database)
    conn.executescript(
        """
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            status TEXT NOT NULL DEFAULT 'nieprzypisane',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            deleted_at TEXT
        );
        CREATE TABLE order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            qty INTEGER NOT NULL
        );
        CREATE TABLE menu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            name TEXT NOT NULL
        );
        CREATE TABLE order_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            action TEXT NOT NULL,
            field TEXT,
            old_value TEXT,
            new_value TEXT,
            changed_by TEXT NOT NULL,
            changed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO menu (category, name) VALUES
            ('Dania główne', 'Pizza'),
            ('Napoje', 'Cola');
        """
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(main, "connect", lambda: SQLiteConnection(database))

    @asynccontextmanager
    async def no_lifespan(_app):
        yield

    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    with TestClient(main.app) as test_client:
        yield test_client


def create_order(client, headers=None):
    return client.post(
        "/api/orders",
        json={"items": [{"name": "Pizza", "qty": 2}]},
        headers=headers,
    )


def test_health_and_database_failure(client, monkeypatch):
    assert client.get("/health").json() == {"status": "ok"}

    def fail_connect():
        raise main.pymysql.MySQLError("database unavailable")

    monkeypatch.setattr(main, "connect", fail_connect)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json()["detail"] == "Brak połączenia z bazą danych"


def test_metrics_endpoint(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "restaurant_http_requests_total" in response.text


def test_menu_and_order_list(client):
    assert client.get("/api/menu").json() == {
        "Dania główne": ["Pizza"],
        "Napoje": ["Cola"],
    }
    assert client.get("/api/orders").json() == []
    assert client.get("/api/orders?archived=true").json() == []
    assert client.get("/api/orders?archived=not-a-bool").status_code == 422


def test_create_order_and_validation(client):
    response = create_order(client, {"X-User": "Antek%20Kowalski"})
    assert response.status_code == 201
    assert response.json()["status"] == "nieprzypisane"
    assert response.json()["items"] == [{"name": "Pizza", "qty": 2}]

    assert client.post(
        "/api/orders",
        json={"items": [{"name": "Hot dog", "qty": 1}]},
    ).status_code == 400


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"items": []},
        {"items": [{"name": "Pizza", "qty": 0}]},
        {"items": [{"name": "Pizza"}]},
    ],
)
def test_create_order_rejects_invalid_payloads(client, payload):
    assert client.post("/api/orders", json=payload).status_code == 422


def test_get_order_and_not_found(client):
    order_id = create_order(client).json()["id"]
    assert client.get(f"/api/orders/{order_id}").status_code == 200
    assert client.get("/api/orders/9999").status_code == 404
    assert client.get("/api/orders/not-an-id").status_code == 422


def test_update_status_errors_and_archived_order(client):
    assert client.patch(
        "/api/orders/9999/status",
        json={"status": "w toku"},
    ).status_code == 404
    assert client.patch(
        "/api/orders/1/status",
        json={"status": "invalid"},
    ).status_code == 422
    assert client.patch(
        "/api/orders/not-an-id/status",
        json={"status": "w toku"},
    ).status_code == 422

    order_id = create_order(client).json()["id"]
    updated = client.patch(
        f"/api/orders/{order_id}/status",
        json={"status": "w toku"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "w toku"
    assert client.delete(f"/api/orders/{order_id}").status_code == 204
    assert client.patch(
        f"/api/orders/{order_id}/status",
        json={"status": "zakończone"},
    ).status_code == 409


def test_delete_moves_order_to_archive(client):
    assert client.delete("/api/orders/9999").status_code == 404
    assert client.delete("/api/orders/not-an-id").status_code == 422

    order_id = create_order(client).json()["id"]
    assert client.delete(f"/api/orders/{order_id}").status_code == 204
    assert client.get("/api/orders").json() == []
    archived = client.get("/api/orders?archived=true").json()
    assert len(archived) == 1
    assert archived[0]["id"] == order_id
    assert archived[0]["deleted_at"] is not None


def test_order_history_and_global_history(client):
    order_id = create_order(client, {"X-User": "Antek%20Kowalski"}).json()["id"]
    client.patch(
        f"/api/orders/{order_id}/status",
        json={"status": "w toku"},
        headers={"X-User": "Kuchnia"},
    )
    client.delete(f"/api/orders/{order_id}", headers={"X-User": "Kuchnia"})

    history = client.get(f"/api/orders/{order_id}/history")
    assert history.status_code == 200
    assert [entry["action"] for entry in history.json()] == [
        "dodano",
        "zmieniono",
        "usunięto",
    ]
    assert history.json()[0]["changed_by"] == "Antek Kowalski"
    assert history.json()[1]["old_value"] == "nieprzypisane"
    assert history.json()[1]["new_value"] == "w toku"
    assert len(client.get("/api/history").json()) == 3
    assert client.get("/api/orders/9999/history").status_code == 404
    assert client.get("/api/orders/not-an-id/history").status_code == 422
