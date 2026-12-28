"""Dashboard web app.

Run it with:
    uv run --env-file .env uvicorn --factory src.web.app:create_app --host 127.0.0.1 --port 8000
Set WEB_COOKIE_SECURE=1 when it is served over HTTPS (e.g. with `tailscale serve`).
"""

import os
import re
import sqlite3
import time
from collections import defaultdict, deque
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src import auth, categories, queries
from src.database import BankDatabase

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "session"

# Failed logins allowed per client address and per username within the window.
MAX_FAILED_LOGINS = 5
FAILED_LOGIN_WINDOW = 15 * 60

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
        "form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


class LoginBody(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class MovementPatch(BaseModel):
    concept: str | None = Field(default=None, max_length=200)
    is_transfer: bool | None = None
    category_id: int | None = None


class BalanceBody(BaseModel):
    balance_cents: int = Field(ge=-(10**12), le=10**12)


class SettingsBody(BaseModel):
    savings_goal_pct: int = Field(ge=0, le=100)


class LoginLimiter:
    """Blocks a client address or username after too many failed logins."""

    def __init__(self, clock):
        self._clock = clock
        self._failures = defaultdict(deque)

    def _recent(self, key):
        failures = self._failures[key]
        while failures and failures[0] < self._clock() - FAILED_LOGIN_WINDOW:
            failures.popleft()
        return failures

    def blocked(self, *keys):
        return any(len(self._recent(key)) >= MAX_FAILED_LOGINS for key in keys)

    def fail(self, *keys):
        for key in keys:
            self._recent(key).append(self._clock())

    def reset(self, *keys):
        for key in keys:
            self._failures.pop(key, None)


def create_app(db_path=None, now_ms=None, tz_name=None, cookie_secure=None):
    db_path = db_path or os.environ.get("DB_PATH", "config/openbankflow.db")
    now_ms = now_ms or (lambda: int(time.time() * 1000))
    tz = ZoneInfo(tz_name or os.environ.get("TIMEZONE", "Europe/Madrid"))
    if cookie_secure is None:
        cookie_secure = os.environ.get("WEB_COOKIE_SECURE") == "1"
    BankDatabase(db_path)  # create or migrate the schema
    limiter = LoginLimiter(time.monotonic)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        else:
            # The page and its scripts must match the API of the running version: the browser
            # may keep them but has to ask (cheap 304) before using them.
            response.headers["Cache-Control"] = "no-cache"
        return response

    def get_conn():
        # Write endpoints call conn.commit() themselves: FastAPI runs the code after `yield`
        # only once the response has been sent, so the page's next request could still read
        # the old data. The commit below is just a safety net for endpoints that forget.
        # FastAPI sets this dependency up, runs the endpoint and tears it down on different
        # worker threads. The connection belongs to a single request and is used by one
        # thread at a time, so sharing it across those threads is safe.
        conn = sqlite3.connect(db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def current_user(request: Request):
        user = auth.get_session_user(db_path, request.cookies.get(SESSION_COOKIE))
        if user is None:
            raise HTTPException(status_code=401, detail="Not logged in")
        return user

    # --- session ---------------------------------------------------------------------

    @app.post("/api/login")
    def login(body: LoginBody, request: Request, response: Response):
        client = request.client.host if request.client else "unknown"
        keys = (f"ip:{client}", f"user:{body.username.strip().lower()}")
        if limiter.blocked(*keys):
            raise HTTPException(status_code=429, detail="Demasiados intentos. Espera unos minutos.")
        user_id = auth.authenticate(db_path, body.username, body.password)
        if user_id is None:
            limiter.fail(*keys)
            raise HTTPException(status_code=401, detail="Usuario o contraseña incorrectos")
        limiter.reset(*keys)
        token = auth.create_session(db_path, user_id)
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=auth.SESSION_TTL_SECONDS,
            httponly=True,
            samesite="strict",
            secure=cookie_secure,
        )
        return {"ok": True}

    @app.post("/api/logout")
    def logout(request: Request, response: Response):
        auth.delete_session(db_path, request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE)
        return {"ok": True}

    @app.get("/api/me")
    def me(user=Depends(current_user)):
        return user

    # --- dashboard data --------------------------------------------------------------

    @app.get("/api/summary")
    def get_summary(user=Depends(current_user), conn=Depends(get_conn)):
        return queries.summary(conn, user["id"], now_ms(), tz)

    @app.get("/api/balance-history")
    def get_balance_history(
        start: date | None = None,
        end: date | None = None,
        user=Depends(current_user),
        conn=Depends(get_conn),
    ):
        try:
            return queries.balance_history(conn, user["id"], now_ms(), tz, start, end)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get("/api/savings")
    def get_savings(months: int = 12, user=Depends(current_user), conn=Depends(get_conn)):
        months = max(1, min(months, 60))
        return queries.savings_history(conn, user["id"], now_ms(), tz, months)

    @app.get("/api/categories")
    def get_categories(user=Depends(current_user), conn=Depends(get_conn)):
        return categories.list_categories(conn)

    @app.get("/api/expenses-by-category")
    def get_expenses_by_category(
        start: date | None = None,
        end: date | None = None,
        user=Depends(current_user),
        conn=Depends(get_conn),
    ):
        try:
            return queries.expenses_by_category(conn, user["id"], now_ms(), tz, start, end)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get("/api/version")
    def get_version(user=Depends(current_user), conn=Depends(get_conn)):
        return {"version": queries.data_version(conn, user["id"], now_ms(), tz)}

    @app.get("/api/banks")
    def get_banks(user=Depends(current_user), conn=Depends(get_conn)):
        return queries.list_banks(conn, user["id"])

    @app.get("/api/movements")
    def get_movements(
        bank: str | None = None,
        limit: int = 50,
        offset: int = 0,
        pending: bool = False,
        user=Depends(current_user),
        conn=Depends(get_conn),
    ):
        movements, has_more = queries.list_movements(conn, user["id"], bank, limit, offset, pending)
        return {"movements": movements, "has_more": has_more}

    # --- edits -----------------------------------------------------------------------

    @app.patch("/api/movements/{movement_id}")
    def patch_movement(
        movement_id: int,
        body: MovementPatch,
        user=Depends(current_user),
        conn=Depends(get_conn),
    ):
        changes = {}
        if "concept" in body.model_fields_set:
            changes["concept"] = body.concept
        if "is_transfer" in body.model_fields_set:
            if body.is_transfer is None:
                raise HTTPException(status_code=422, detail="is_transfer must be true or false")
            changes["is_transfer"] = body.is_transfer
        if "category_id" in body.model_fields_set:
            if body.category_id is None:
                raise HTTPException(status_code=422, detail="category_id must be a category")
            changes["category_id"] = body.category_id
        try:
            queries.update_movement(conn, user["id"], movement_id, **changes)
        except queries.NotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        conn.commit()
        return {"ok": True}

    @app.post("/api/accounts/{account_id}/balance")
    def post_balance(
        account_id: int,
        body: BalanceBody,
        user=Depends(current_user),
        conn=Depends(get_conn),
    ):
        try:
            difference = queries.set_manual_balance(
                conn, user["id"], account_id, body.balance_cents, now_ms()
            )
        except queries.NotFoundError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        conn.commit()
        return {"difference_cents": difference}

    @app.put("/api/settings")
    def put_settings(body: SettingsBody, user=Depends(current_user), conn=Depends(get_conn)):
        queries.set_goal(conn, user["id"], body.savings_goal_pct)
        conn.commit()
        return {"ok": True}

    # --- pages -----------------------------------------------------------------------

    @app.get("/")
    def index():
        # Every asset URL carries the file's modification time, so a browser holding an old
        # copy has to download the new one as soon as it changes (the page itself is revalidated).
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

        def versioned(match):
            name = match.group(1)
            return f'"/static/{name}?v={int((STATIC_DIR / name).stat().st_mtime)}"'

        html = re.sub(r'"/static/([\w.]+)"', versioned, html)
        return HTMLResponse(html)

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
