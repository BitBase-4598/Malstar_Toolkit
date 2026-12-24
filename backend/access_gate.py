import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

from flask import Response, jsonify, request

from db import get_connection
from db_engine import published_app

COOKIE_NAME = "malstar_access"
SESSION_DAYS = 30
MAX_FAILURES = 8
FAILURE_WINDOW_SEC = 15 * 60
OPEN_PATHS = {"/api/health", "/api/unlock"}
PUBLIC_ASSETS = {"/favicon.png", "/og.jpg"}

PASSWORD_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>MALSTAR Toolkit</title>
    <style>
      body { margin: 0; min-height: 100vh; display: grid; place-items: center;
             font-family: Arial, sans-serif; background: #f4f7f8; color: #102a32; }
      form { width: min(360px, calc(100vw - 32px)); background: #fff; padding: 28px;
             border-radius: 12px; box-shadow: 0 8px 24px rgba(16, 42, 50, 0.08); }
      h1 { margin: 0 0 8px; font-size: 22px; }
      p { margin: 0 0 18px; color: #4b636b; }
      label { display: block; margin-bottom: 8px; font-size: 14px; }
      input { width: 100%; box-sizing: border-box; padding: 10px 12px; font-size: 16px; }
      button { margin-top: 16px; width: 100%; padding: 10px 12px; font-size: 16px;
               background: #42b0d5; color: #fff; border: 0; border-radius: 8px; cursor: pointer; }
      .error { min-height: 20px; margin-top: 12px; color: #b42318; }
    </style>
  </head>
  <body>
    <form id="unlock-form">
      <h1>MALSTAR Toolkit</h1>
      <p>Enter the shared password to open the toolkit.</p>
      <label for="password">Password</label>
      <input id="password" name="password" type="password" autocomplete="current-password" required />
      <button type="submit">Open</button>
      <div class="error" id="error"></div>
    </form>
    <script>
      document.getElementById("unlock-form").addEventListener("submit", async (event) => {
        event.preventDefault();
        const error = document.getElementById("error");
        error.textContent = "";
        const password = document.getElementById("password").value;
        const prefix = location.pathname === "/remarks" || location.pathname.startsWith("/remarks/")
          ? "/remarks"
          : "";
        const response = await fetch(prefix + "/api/unlock", {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ password }),
        });
        if (response.ok) {
          location.reload();
          return;
        }
        const payload = await response.json().catch(() => ({}));
        error.textContent = payload.message || "That password is not correct.";
      });
    </script>
  </body>
</html>
"""

PASSWORD_UNSET_PAGE = """<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>MALSTAR Toolkit</title>
  </head>
  <body>
    <p>This app is locked until its password is set.</p>
  </body>
</html>
"""

_failures = {}


def configured_password():
    return (os.environ.get("ADMIN_PASSWORD") or "").strip()


def gate_enabled():
    return bool(configured_password()) or published_app()


def _now():
    return datetime.now(timezone.utc)


def _stamp(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def password_stamp():
    password = configured_password()
    if not password:
        return ""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def _from_local_proxy():
    return (request.remote_addr or "") in {"127.0.0.1", "::1"}


def _azure_client_ip():
    if not (os.environ.get("WEBSITE_SITE_NAME") or "").strip():
        return ""
    raw = (request.headers.get("Client-Ip") or "").strip()
    if not raw:
        return ""
    if raw.startswith("["):
        end = raw.find("]")
        return raw[1:end] if end > 1 else ""
    if raw.count(":") == 1:
        return raw.split(":", 1)[0].strip()
    return raw


def _client_key():
    azure_ip = _azure_client_ip()
    if azure_ip:
        return azure_ip
    if _from_local_proxy():
        forwarded = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return (request.remote_addr or "unknown").strip()


def cookie_path():
    if _from_local_proxy():
        prefix = (request.headers.get("X-Forwarded-Prefix") or "").strip()
        if prefix.startswith("/") and prefix != "/":
            return prefix.rstrip("/") or "/"
    return "/"


def _too_many_failures():
    now = time.time()
    key = _client_key()
    stamps = [stamp for stamp in _failures.get(key, []) if now - stamp < FAILURE_WINDOW_SEC]
    _failures[key] = stamps
    return len(stamps) >= MAX_FAILURES


def _record_failure():
    key = _client_key()
    _failures.setdefault(key, []).append(time.time())


def password_matches(candidate):
    expected = configured_password()
    if not expected:
        return False
    left = hashlib.sha256((candidate or "").encode("utf-8")).digest()
    right = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(left, right)


def create_session():
    token = secrets.token_urlsafe(32)
    expires = _now() + timedelta(days=SESSION_DAYS)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO AccessSessions (TokenHash, CreatedAt, ExpiresAt, PasswordStamp) VALUES (?, ?, ?, ?)",
            (_hash_token(token), _stamp(_now()), _stamp(expires), password_stamp()),
        )
        conn.execute("DELETE FROM AccessSessions WHERE ExpiresAt < ?", (_stamp(_now()),))
    return token, expires


def session_valid(token):
    if not token:
        return False
    try:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT ExpiresAt, PasswordStamp FROM AccessSessions WHERE TokenHash=?",
                (_hash_token(token),),
            ).fetchone()
    except Exception:
        return False
    if not row:
        return False
    if str(row["PasswordStamp"] or "") != password_stamp():
        return False
    return str(row["ExpiresAt"]) >= _stamp(_now())


def request_unlocked():
    if not gate_enabled():
        return True
    if not configured_password():
        return False
    return session_valid(request.cookies.get(COOKIE_NAME) or "")


def password_page():
    if published_app() and not configured_password():
        return Response(PASSWORD_UNSET_PAGE, mimetype="text/html")
    return Response(PASSWORD_PAGE, mimetype="text/html")


def unlock_response():
    if not gate_enabled():
        return jsonify({"success": True, "message": "Password is not required."})
    if published_app() and not configured_password():
        return jsonify({"success": False, "message": "This app is locked until its password is set."}), 503
    if _too_many_failures():
        return jsonify({"success": False, "message": "Too many attempts. Try again later."}), 429
    payload = request.get_json(silent=True) or {}
    password = str(payload.get("password") or "")
    if not password_matches(password):
        _record_failure()
        return jsonify({"success": False, "message": "That password is not correct."}), 401
    token, expires = create_session()
    response = jsonify({"success": True, "message": "Unlocked"})
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_DAYS * 24 * 60 * 60,
        expires=expires,
        httponly=True,
        secure=published_app() or request.is_secure,
        samesite="Lax",
        path=cookie_path(),
    )
    return response


def unlock_status():
    return jsonify({
        "success": True,
        "required": gate_enabled(),
        "unlocked": request_unlocked(),
        "configured": bool(configured_password()),
    })


def enforce_gate():
    if not gate_enabled():
        return None
    path = request.path or "/"
    if path in OPEN_PATHS or path in PUBLIC_ASSETS:
        return None
    if request_unlocked():
        return None
    if path.startswith("/api/"):
        if published_app() and not configured_password():
            return jsonify({
                "success": False,
                "message": "This app is locked until its password is set.",
            }), 503
        return jsonify({"success": False, "message": "Password required."}), 401
    return password_page()
