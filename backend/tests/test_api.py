"""Tests for the DineMate FastAPI backend."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dinemate import agent, api


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_restaurant.db"
    monkeypatch.setattr(agent, "DB", str(db_file))
    api._sessions.clear()
    api._table_counter = 0
    agent.init_db()
    with TestClient(api.app) as test_client:
        yield test_client
    api._sessions.clear()


def test_health_and_menu(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert data["active_sessions"] == 0

    menu_res = client.get("/api/menu")
    assert menu_res.status_code == 200
    items = {item["name"]: item["stock"] for item in menu_res.json()["items"]}
    assert items == {"dosa": 10, "idli": 5, "biryani": 2}


def test_happy_order_flow(client, monkeypatch):
    class FakeLLM:
        def invoke(self, _msgs):
            return agent.Parsed(
                intent="order",
                items=[agent.Item(dish="dosa", qty=2), agent.Item(dish="idli", qty=1)],
            )

    monkeypatch.setattr(agent, "llm", FakeLLM())
    monkeypatch.setattr(agent.random, "random", lambda: 0.1)  # guaranteed serve success

    sess = client.post("/api/sessions", json={"table_label": "Table A"}).json()
    assert sess["table_label"] == "Table A"
    assert sess["status"] == "awaiting_input"
    assert sess["messages"][0]["content"] == "Welcome! What would you like?"

    step1 = client.post(
        f"/api/sessions/{sess['session_id']}/messages",
        json={"message": "2 dosa and 1 idli"},
    )
    assert step1.status_code == 200
    s1 = step1.json()["session"]
    assert s1["status"] == "awaiting_confirmation"
    assert s1["items"] == {"dosa": 2, "idli": 1}
    assert s1["messages"][-1]["content"] == "Please confirm your order:"
    assert "{" not in (s1["prompt"] or "")

    step2 = client.post(
        f"/api/sessions/{sess['session_id']}/messages",
        json={"message": "yes"},
    )
    assert step2.status_code == 200
    body2 = step2.json()
    assert body2["session"]["status"] == "completed"
    assert body2["session"]["outcome"] == "served"
    assert body2["session"]["messages"][-1]["content"] == "Served. Enjoy your meal!"

    menu = {i["name"]: i["stock"] for i in body2["menu"]["items"]}
    assert menu == {"dosa": 8, "idli": 4, "biryani": 2}

    # Sending to a completed session returns 409
    after_done = client.post(
        f"/api/sessions/{sess['session_id']}/messages",
        json={"message": "1 more dosa"},
    )
    assert after_done.status_code == 409

    # Reset menu restores stock
    reset = client.post("/api/menu/reset").json()
    assert {i["name"]: i["stock"] for i in reset["items"]} == {
        "dosa": 10,
        "idli": 5,
        "biryani": 2,
    }


def test_stock_failure_three_attempts_goodbye(client, monkeypatch):
    class OverOrderLLM:
        def invoke(self, _msgs):
            return agent.Parsed(
                intent="order",
                items=[agent.Item(dish="biryani", qty=5)],
            )

    monkeypatch.setattr(agent, "llm", OverOrderLLM())
    sess = client.post("/api/sessions").json()
    sid = sess["session_id"]

    r1 = client.post(f"/api/sessions/{sid}/messages", json={"message": "5 biryani"}).json()
    assert r1["session"]["status"] == "awaiting_input"
    assert r1["session"]["order_attempts"] == 1
    assert "only 2 left" in r1["session"]["prompt"]

    r2 = client.post(f"/api/sessions/{sid}/messages", json={"message": "5 biryani"}).json()
    assert r2["session"]["status"] == "awaiting_input"
    assert r2["session"]["order_attempts"] == 2

    r3 = client.post(f"/api/sessions/{sid}/messages", json={"message": "5 biryani"}).json()
    assert r3["session"]["status"] == "completed"
    assert r3["session"]["outcome"] == "cancelled"
    assert "Thank you for visiting" in r3["session"]["messages"][-1]["content"]


def test_recook_escalation_to_staff(client, monkeypatch):
    class BiryaniLLM:
        def invoke(self, _msgs):
            return agent.Parsed(
                intent="order",
                items=[agent.Item(dish="dosa", qty=1)],
            )

    monkeypatch.setattr(agent, "llm", BiryaniLLM())
    monkeypatch.setattr(agent.random, "random", lambda: 0.99)  # always fail serve

    sid = client.post("/api/sessions").json()["session_id"]
    client.post(f"/api/sessions/{sid}/messages", json={"message": "1 dosa"})
    res = client.post(f"/api/sessions/{sid}/messages", json={"message": "yes"}).json()

    assert res["session"]["status"] == "completed"
    assert res["session"]["outcome"] == "human_staff"
    assert res["session"]["cook_retries"] == 2
    assert "staff member" in res["session"]["messages"][-1]["content"].lower()
    # 1 initial reserve + 2 re-cooks = 3 dosa deducted
    menu = {i["name"]: i["stock"] for i in res["menu"]["items"]}
    assert menu["dosa"] == 7


def test_llm_error_recovery(client, monkeypatch):
    class FlakyLLM:
        calls = 0

        def invoke(self, _msgs):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary groq failure")
            return agent.Parsed(intent="menu")

    monkeypatch.setattr(agent, "llm", FlakyLLM())
    sid = client.post("/api/sessions").json()["session_id"]

    err = client.post(f"/api/sessions/{sid}/messages", json={"message": "menu"})
    assert err.status_code == 502

    ok = client.post(f"/api/sessions/{sid}/messages", json={"message": "show menu"})
    assert ok.status_code == 200
    assert ok.json()["session"]["status"] == "awaiting_input"
    assert "Menu: dosa, idli, biryani" in ok.json()["session"]["prompt"]


def test_not_found_session(client):
    assert client.get("/api/sessions/doesnotexist").status_code == 404
    assert (
        client.post("/api/sessions/doesnotexist/messages", json={"message": "hi"}).status_code
        == 404
    )
    assert client.delete("/api/sessions/doesnotexist").status_code == 404


def test_decline_confirmation_clears_basket(client, monkeypatch):
    class FakeLLM:
        def invoke(self, _msgs):
            return agent.Parsed(
                intent="order",
                items=[agent.Item(dish="dosa", qty=2)],
            )

    monkeypatch.setattr(agent, "llm", FakeLLM())
    sid = client.post("/api/sessions").json()["session_id"]

    r1 = client.post(f"/api/sessions/{sid}/messages", json={"message": "2 dosa"}).json()
    assert r1["session"]["status"] == "awaiting_confirmation"
    assert r1["session"]["items"] == {"dosa": 2}

    r2 = client.post(f"/api/sessions/{sid}/messages", json={"message": "no"}).json()
    assert r2["session"]["status"] == "awaiting_input"
    assert r2["session"]["items"] == {}
    assert "what would you like instead" in r2["session"]["prompt"].lower()


def test_session_pruning_and_nested_db_init(client, tmp_path, monkeypatch):
    nested_db = tmp_path / "render_data" / "sub" / "restaurant.db"
    monkeypatch.setattr(agent, "DB", str(nested_db))
    agent.init_db()
    assert nested_db.is_file()

    monkeypatch.setattr(api, "MAX_SESSIONS", 2)
    s1 = client.post("/api/sessions").json()["session_id"]
    s2 = client.post("/api/sessions").json()["session_id"]
    s3 = client.post("/api/sessions").json()["session_id"]

    assert len(api._sessions) == 2
    assert client.get(f"/api/sessions/{s1}").status_code == 404
    assert client.get(f"/api/sessions/{s2}").status_code == 200
    assert client.get(f"/api/sessions/{s3}").status_code == 200

    health = client.get("/api/health").json()
    assert "groq_configured" in health
