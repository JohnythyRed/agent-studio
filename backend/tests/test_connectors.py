import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlalchemy.exc import OperationalError

from app.config import get_settings
from app.connectors import database
from app.connectors.openapi import ConnectorError, operations, parse_spec

from .conftest import make_room, make_user, rule, run_message

SPEC = {
    "openapi": "3.0.0",
    "info": {"title": "Shop", "version": "1"},
    "paths": {
        "/orders/{id}": {
            "get": {
                "operationId": "getOrder",
                "summary": "Get an order",
                "parameters": [
                    {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}},
                    {"name": "expand", "in": "query", "schema": {"type": "boolean"}},
                ],
            }
        },
        "/orders": {
            "post": {
                "operationId": "createOrder",
                "summary": "Create an order",
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Order"}}},
                },
            }
        },
    },
    "components": {
        "schemas": {"Order": {"type": "object", "properties": {"item": {"type": "string"}}, "required": ["item"]}}
    },
}

SWAGGER_YAML = """
swagger: "2.0"
host: api.example.com
basePath: /v1
paths:
  /pets:
    get:
      summary: List pets
      parameters:
        - {name: limit, in: query, type: integer}
"""


@pytest.fixture(scope="module")
def api():
    got = []

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, data):
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            got.append(("GET", self.path, dict(self.headers)))
            if self.path == "/openapi.json":
                return self._send(200, {**SPEC, "servers": [{"url": "/api"}]})
            if self.path.startswith("/api/orders/42"):
                return self._send(200, {"id": 42, "state": "shipped"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append(("POST", self.path, dict(self.headers), body))
            self._send(201, {"created": json.loads(body)})

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", got
    server.shutdown()


def test_parse_specs():
    ops = {o["id"]: o for o in operations(SPEC)}
    assert set(ops) == {"getorder", "createorder"}
    assert ops["getorder"]["schema"]["required"] == ["id"] and not ops["getorder"]["write"]
    assert ops["createorder"]["schema"]["properties"]["body"]["required"] == ["item"] and ops["createorder"]["write"]
    swagger = parse_spec(SWAGGER_YAML)
    (pets,) = operations(swagger)
    assert pets["id"] == "get_pets" and pets["schema"]["properties"]["limit"]["type"] == "integer"
    with pytest.raises(ConnectorError):
        parse_spec("hello: world")


def test_openapi_connector(client, api):
    base, got = api
    body = {
        "name": "shop",
        "kind": "openapi",
        "config": {"spec_url": f"{base}/openapi.json", "auth": {"type": "bearer"}},
        "secret": {"value": "tajny-token-123"},
    }
    r = client.post("/api/connectors", json=body)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["config"]["base_url"] == f"{base}/api" and c["has_secret"] and c["allow_private"]
    assert "tajny-token" not in r.text
    ops = {o["id"]: o for o in c["operations"]}
    assert ops["createorder"]["approval"] and not ops["getorder"]["approval"]
    assert ops["getorder"]["tool"] == "api_shop_getorder"

    test = client.post(
        f"/api/connectors/{c['id']}/test", json={"operation": "getorder", "arguments": {"id": 42}}
    ).json()
    assert test["ok"] and '"shipped"' in test["result"]
    assert got[-1][2]["Authorization"] == "Bearer tajny-token-123"

    # A non-admin editor cannot point a connector at the local network.
    _, editor = make_user(client, [rule("connectors", "edit")])
    r = editor.post("/api/connectors", json={**body, "name": "local"})
    assert r.status_code == 400 and "private network" in r.json()["detail"]

    # An agent with the connector: GET runs at once, POST waits for approval.
    room = make_room(client, name="API room", strategy="single", lead={"name": "Obchodník"})
    lead = room["lead"]
    client.put(
        f"/api/agents/{lead['id']}",
        json={**lead, "connectors": [{"connector_id": c["id"], "tools": ["createorder"]}]},
    )
    seen = {}

    def on_event(event, run_id):
        if event["type"] == "approval_required":
            seen["tool"] = event["data"]["tool"]
            client.post(f"/api/runs/{run_id}/approvals/{event['data']['approval_id']}", json={"approved": True})
        if event["type"] == "tool_result":
            seen["result"] = event["data"]["content"]

    run_message(client, room["id"], "Objednej", on_event=on_event)
    assert seen["tool"] == "api_shop_createorder" and "HTTP 201" in seen["result"]
    assert got[-1][0] == "POST" and got[-1][1] == "/api/orders"

    # Operations can be switched off.
    r = client.put(f"/api/connectors/{c['id']}/operations", json={"operations": {"createorder": {"enabled": False}}})
    assert [o["enabled"] for o in r.json()["operations"] if o["id"] == "createorder"] == [False]
    # Deleting unlinks it from agents.
    assert client.delete(f"/api/connectors/{c['id']}").status_code == 204
    assert client.get(f"/api/agents/{lead['id']}").json()["connectors"] == []


def make_sqlite():
    path = get_settings().sync_dir / "shop.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(
        """CREATE TABLE sales (id INTEGER PRIMARY KEY, region TEXT, amount REAL);
           INSERT INTO sales (region, amount) VALUES ('Praha', 120), ('Brno', 80), ('Praha', 30);"""
    )
    conn.commit()
    conn.close()
    return path


def test_sql_checks():
    ok = database.check_sql("  SELECT region, replace(region, 'a', 'b') FROM sales; ")
    assert ok.startswith("SELECT")
    for bad in (
        "DELETE FROM sales",
        "SELECT 1; DROP TABLE sales",
        "WITH x AS (DELETE FROM sales RETURNING *) SELECT * FROM x",
        "SELECT * INTO copy FROM sales",
        "PRAGMA table_info(sales)",
        "",
    ):
        with pytest.raises(ConnectorError):
            database.check_sql(bad)
    assert database.check_sql("SELECT 'a; DROP TABLE x' AS s")  # inside a string it is just text


def test_database_connector(client):
    path = make_sqlite()
    r = client.post(
        "/api/connectors",
        json={"name": "obchod", "kind": "database", "config": {"dialect": "sqlite", "path": "shop.db"}},
    )
    assert r.status_code == 201, r.text
    c = r.json()
    outside = client.post(
        "/api/connectors",
        json={"name": "x", "kind": "database", "config": {"dialect": "sqlite", "path": "/etc/passwd"}},
    )
    assert outside.status_code == 400
    schema = client.post(f"/api/connectors/{c['id']}/test", json={}).json()
    assert schema["ok"] and "sales(id INTEGER, region TEXT, amount REAL)" in schema["result"]
    q = client.post(
        f"/api/connectors/{c['id']}/test",
        json={"sql": "SELECT region, SUM(amount) AS total FROM sales GROUP BY region ORDER BY total DESC"},
    ).json()
    assert q["ok"] and "| Praha | 150.0 |" in q["result"]
    # Even if a statement slipped through the check, the connection is read-only.
    engine = database.engine_for(c["id"], database.validate_config({"dialect": "sqlite", "path": "shop.db"}), "")
    with pytest.raises(OperationalError):
        with engine.connect() as conn:
            conn.exec_driver_sql("DELETE FROM sales")
            conn.commit()
    assert sqlite3.connect(path).execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 3
    bad = client.post(f"/api/connectors/{c['id']}/test", json={"sql": "DELETE FROM sales"}).json()
    assert not bad["ok"] and "reading" in bad["result"]


@pytest.mark.skipif(not os.environ.get("TEST_POSTGRES"), reason="set TEST_POSTGRES=host:port/db to run")
def test_postgres_read_only():
    import asyncio

    host_port, dbname = os.environ["TEST_POSTGRES"].split("/")
    host, port = host_port.split(":")
    config = database.validate_config(
        {"dialect": "postgresql", "host": host, "port": port, "database": dbname, "user": "postgres", "timeout": 2}
    )
    engine = database.engine_for("pg-test", config, "")
    cols, rows, _ = asyncio.run(database.run_query(engine, config, "SELECT region, amount FROM sales ORDER BY id"))
    assert cols == ["region", "amount"] and rows[0][0] == "Praha"
    with pytest.raises(Exception, match="read-only"):
        with engine.connect() as conn:
            conn.exec_driver_sql("DELETE FROM sales")
    with pytest.raises(ConnectorError, match="Database error"):
        asyncio.run(database.run_query(engine, config, "SELECT pg_sleep(5)"))
    assert "sales(" in asyncio.run(database.schema(engine))
    database.forget("pg-test")


def test_openapi_nested_refs_in_array_items_are_resolved():
    """A $ref inside array items of a $ref'd body (e.g. FastAPI list[Model]) must stay a real schema."""
    from app.connectors import openapi as oa

    spec = {
        "openapi": "3.1.0",
        "paths": {"/m/{mid}": {"patch": {
            "operationId": "update",
            "parameters": [{"name": "mid", "in": "path", "required": True, "schema": {"type": "string"}}],
            "requestBody": {"required": True, "content": {"application/json": {
                "schema": {"$ref": "#/components/schemas/UpdateIn"}}}},
        }}},
        "components": {"schemas": {
            "UpdateIn": {"type": "object", "properties": {
                "names": {"type": "array", "items": {"$ref": "#/components/schemas/Name"}}}},
            "Name": {"type": "object", "required": ["speaker", "name"], "properties": {
                "speaker": {"type": "string"}, "name": {"type": "string"}}},
        }},
    }
    op = oa.operations(spec)[0]
    items = op["schema"]["properties"]["body"]["properties"]["names"]["items"]
    assert items["type"] == "object"
    assert items["properties"]["speaker"] == {"type": "string"}
    assert items["required"] == ["speaker", "name"]


def test_openapi_recursive_ref_terminates():
    from app.connectors import openapi as oa

    spec = {"openapi": "3.0.0", "paths": {"/t": {"post": {"operationId": "t", "requestBody": {"content": {
        "application/json": {"schema": {"$ref": "#/components/schemas/Node"}}}}}}},
        "components": {"schemas": {"Node": {"type": "object", "properties": {
            "child": {"$ref": "#/components/schemas/Node"}}}}}}
    assert oa.operations(spec)[0]["schema"]["properties"]["body"]["type"] == "object"
