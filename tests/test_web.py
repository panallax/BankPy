import re

import pytest
from fastapi.testclient import TestClient

from src import auth
from src.web.app import MAX_FAILED_LOGINS, create_app
from tests.conftest import add_movement, ms

NOW = ms(2027, 1, 15)
PASSWORD = "a-long-enough-password"


@pytest.fixture
def app(db_path):
    return create_app(db_path=db_path, now_ms=lambda: NOW, tz_name="Europe/Madrid")


@pytest.fixture
def client(app, db_path):
    auth.create_user(db_path, "alex", PASSWORD)
    return TestClient(app)


@pytest.fixture
def logged_in(client):
    response = client.post("/api/login", json={"username": "alex", "password": PASSWORD})
    assert response.status_code == 200
    return client


PROTECTED = [
    ("get", "/api/me"),
    ("get", "/api/summary"),
    ("get", "/api/version"),
    ("get", "/api/balance-history"),
    ("get", "/api/categories"),
    ("get", "/api/expenses-by-category"),
    ("get", "/api/savings"),
    ("get", "/api/banks"),
    ("get", "/api/movements"),
    ("patch", "/api/movements/1"),
    ("post", "/api/accounts/1/balance"),
    ("put", "/api/settings"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_api_requires_login(client, method, path):
    assert getattr(client, method)(path).status_code == 401


def test_page_and_static_files_are_served_with_security_headers(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get("/static/chart.umd.min.js").status_code == 200


def test_api_responses_are_not_cached(logged_in):
    assert logged_in.get("/api/me").headers["cache-control"] == "no-store"
    assert logged_in.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert logged_in.get("/").headers["cache-control"] == "no-cache"


def test_login_sets_a_strict_http_only_cookie(client):
    response = client.post("/api/login", json={"username": "alex", "password": PASSWORD})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/me").json()["username"] == "alex"


def test_wrong_password_and_unknown_user_look_the_same(client):
    wrong = client.post("/api/login", json={"username": "alex", "password": "nope-nope-nope"})
    unknown = client.post("/api/login", json={"username": "nobody", "password": "nope-nope-nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_login_is_blocked_after_too_many_failures(client):
    for _ in range(MAX_FAILED_LOGINS):
        client.post("/api/login", json={"username": "alex", "password": "nope-nope-nope"})
    blocked = client.post("/api/login", json={"username": "alex", "password": PASSWORD})
    assert blocked.status_code == 429


def test_logout_ends_the_session(logged_in):
    assert logged_in.post("/api/logout").status_code == 200
    assert logged_in.get("/api/me").status_code == 401


def test_full_flow_balance_movements_and_savings(logged_in, db_path):
    add_movement(db_path, 200_000, "2027-01-01", ms(2027, 1, 1), subject="SALARY")
    add_movement(db_path, -4_000, "2027-01-02", ms(2027, 1, 2), subject="SHOP")

    summary = logged_in.get("/api/summary").json()
    assert summary["total_balance_cents"] is None  # no reference balance yet
    account_id = summary["accounts"][0]["id"]

    # The user types the current balance; the dashboard then follows the movements.
    response = logged_in.post(f"/api/accounts/{account_id}/balance", json={"balance_cents": 50_000})
    assert response.json() == {"difference_cents": None}
    summary = logged_in.get("/api/summary").json()
    assert summary["total_balance_cents"] == 50_000
    assert summary["current_month"]["income_cents"] == 200_000
    assert summary["current_month"]["savings_pct"] == 98.0

    movements = logged_in.get("/api/movements").json()
    assert [m["subject"] for m in movements["movements"]] == ["SHOP", "SALARY"]
    assert movements["movements"][0]["bank"] == "CaixaBank"
    assert logged_in.get("/api/movements?bank=Nope").json()["movements"] == []

    first = movements["movements"][0]["id"]
    assert logged_in.patch(f"/api/movements/{first}", json={"concept": "Comida"}).status_code == 200
    assert logged_in.get("/api/movements").json()["movements"][0]["concept"] == "Comida"
    patched = logged_in.patch(f"/api/movements/{first}", json={"concept": None})
    assert patched.status_code == 200
    assert logged_in.get("/api/movements").json()["movements"][0]["concept"] is None

    assert logged_in.put("/api/settings", json={"savings_goal_pct": 40}).status_code == 200
    assert logged_in.get("/api/savings?months=1").json()[0]["goal_pct"] == 40
    history = logged_in.get("/api/balance-history?start=2027-01-01&end=2027-01-31").json()
    assert history["points"][-1]["balance_cents"] == 50_000


def test_input_validation(logged_in, db_path):
    assert logged_in.get("/api/balance-history?start=2027-01-05&end=2027-01-01").status_code == 422
    assert logged_in.get("/api/balance-history?start=hola").status_code == 422
    assert logged_in.get("/api/balance-history?start=2000-01-01").status_code == 422
    add_movement(db_path, -100, "2027-01-02", ms(2027, 1, 2))
    assert logged_in.put("/api/settings", json={"savings_goal_pct": 101}).status_code == 422
    assert logged_in.put("/api/settings", json={"savings_goal_pct": "x"}).status_code == 422
    assert logged_in.patch("/api/movements/1", json={"is_transfer": None}).status_code == 422
    assert logged_in.patch("/api/movements/1", json={"concept": "x" * 201}).status_code == 422
    assert logged_in.patch("/api/movements/999", json={"concept": "x"}).status_code == 404
    assert logged_in.post("/api/accounts/999/balance", json={"balance_cents": 1}).status_code == 404
    huge = logged_in.post("/api/accounts/1/balance", json={"balance_cents": 10**15})
    assert huge.status_code == 422


def test_a_user_cannot_touch_another_users_data(app, db_path, logged_in):
    add_movement(db_path, -100, "2027-01-02", ms(2027, 1, 2))
    auth.create_user(db_path, "other", PASSWORD)
    other = TestClient(app)
    assert (
        other.post("/api/login", json={"username": "other", "password": PASSWORD}).status_code
        == 200
    )
    assert other.get("/api/movements").json()["movements"] == []
    assert other.patch("/api/movements/1", json={"concept": "mine now"}).status_code == 404
    assert other.post("/api/accounts/1/balance", json={"balance_cents": 1}).status_code == 404
    assert logged_in.get("/api/movements").json()["movements"][0]["concept"] is None


def test_movement_text_from_emails_is_returned_as_data(logged_in, db_path):
    add_movement(db_path, -100, "2027-01-02", ms(2027, 1, 2), subject="<script>alert(1)</script>")
    subject = logged_in.get("/api/movements").json()["movements"][0]["subject"]
    assert subject == "<script>alert(1)</script>"  # the frontend must render it as text


@pytest.fixture
def live_client(app, db_path):
    """An httpx client logged in to a real uvicorn server (TestClient runs on a single thread
    and cannot show thread or timing problems)."""
    import socket
    import threading
    import time

    import httpx
    import uvicorn

    auth.create_user(db_path, "alex", PASSWORD)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    with httpx.Client(base_url=f"http://127.0.0.1:{port}") as client:
        login = client.post("/api/login", json={"username": "alex", "password": PASSWORD})
        assert login.status_code == 200
        yield client
    server.should_exit = True
    thread.join(timeout=5)


def test_parallel_requests_on_a_real_server(live_client, db_path):
    """A browser loads the dashboard with several requests at once, on different threads."""
    from concurrent.futures import ThreadPoolExecutor

    add_movement(db_path, -100, "2027-01-02", ms(2027, 1, 2))
    paths = ["/api/summary", "/api/balance-history", "/api/savings", "/api/movements"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(lambda path: live_client.get(path).status_code, paths * 15))
    assert set(statuses) == {200}


def test_a_change_is_visible_to_the_very_next_request(live_client, db_path):
    """The page saves something and immediately reloads: it must never see the old data."""
    add_movement(db_path, -100, "2027-01-02", ms(2027, 1, 2))
    account_id = live_client.get("/api/summary").json()["accounts"][0]["id"]
    for goal in range(1, 41):
        assert live_client.put("/api/settings", json={"savings_goal_pct": goal}).status_code == 200
        assert live_client.get("/api/savings?months=1").json()[0]["goal_pct"] == goal
        patch = live_client.patch("/api/movements/1", json={"concept": f"c{goal}"})
        assert patch.status_code == 200
        assert live_client.get("/api/movements").json()["movements"][0]["concept"] == f"c{goal}"
        response = live_client.post(
            f"/api/accounts/{account_id}/balance", json={"balance_cents": goal * 100}
        )
        assert response.status_code == 200
        assert live_client.get("/api/summary").json()["total_balance_cents"] == goal * 100


def test_page_links_assets_with_a_version(client):
    html = client.get("/").text
    assert re.search(r'src="/static/app\.js\?v=\d+"', html)
    assert re.search(r'href="/static/style\.css\?v=\d+"', html)
    assert client.get("/static/app.js?v=1").status_code == 200


def test_category_endpoints(logged_in, db_path):
    add_movement(db_path, -500, "2027-01-05", ms(2027, 1, 5), subject="MERCADO DE SAN IL")
    categories = logged_in.get("/api/categories").json()
    assert "Supermercado" in [c["name"] for c in categories]
    ocio = next(c["id"] for c in categories if c["name"] == "Ocio")

    pending = logged_in.get("/api/movements?pending=true").json()["movements"]
    assert [m["category_id"] for m in pending] == [None]
    assert logged_in.patch("/api/movements/1", json={"category_id": ocio}).status_code == 200
    assert logged_in.get("/api/movements?pending=true").json()["movements"] == []
    moved = logged_in.get("/api/movements").json()["movements"][0]
    assert (moved["category_id"], moved["category_source"]) == (ocio, "manual")

    spent = logged_in.get("/api/expenses-by-category?start=2027-01-01&end=2027-01-31").json()
    assert [(c["name"], c["total_cents"]) for c in spent["categories"]] == [("Ocio", 500)]
    assert spent["pending"] == 0

    assert logged_in.patch("/api/movements/1", json={"category_id": 999}).status_code == 422
    assert logged_in.patch("/api/movements/1", json={"category_id": None}).status_code == 422
    assert logged_in.patch("/api/movements/99", json={"category_id": ocio}).status_code == 404
    assert (
        logged_in.get("/api/expenses-by-category?start=2027-02-01&end=2027-01-01").status_code
        == 422
    )
