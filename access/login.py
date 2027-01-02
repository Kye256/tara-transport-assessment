"""The guard in front of every page, file and callback of the app.

With ``TARA_ACCOUNTS_DB`` set, only people with an account get in. Without it the app answers nobody, except that
``python app.py`` may open it to the same machine.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from flask import Flask, Response, redirect, render_template_string, request

from access.accounts import Accounts, SESSION_S

SETTING = "TARA_ACCOUNTS_DB"
COOKIE = "__Host-tara"  # with this prefix, browsers accept it only over HTTPS and for this exact site
FORM_MAX_BYTES = 8 * 1024
THIS_MACHINE = ("localhost", "127.0.0.1", "::1")
NOT_SET_UP = f"TARA is closed: no login is set up. Set {SETTING}; see docs/HOSTING.md.\n"

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in to TARA</title><style>
body { margin: 0; font: 16px/1.5 "Source Sans 3", "Source Sans Pro", -apple-system, "Segoe UI", sans-serif;
       color: #1e2a32; background: #eceff1; }
header { background: #1a3a2a; border-bottom: 3px solid #3d8b6e; padding: 10px 24px; color: #fff; font-weight: 700;
         font-size: 1.35rem; letter-spacing: .04em; }
main { max-width: 22rem; margin: 12vh auto 0; padding: 28px; background: #fff; border-radius: 6px;
       box-shadow: 0 2px 8px rgba(0,0,0,.1); }
h1 { font-size: 1.3rem; margin: 0 0 16px; }
label { display: block; font-weight: 600; margin-top: 14px; }
input { box-sizing: border-box; width: 100%; margin-top: 4px; padding: 10px; font: inherit; border: 1px solid #607d8b;
        border-radius: 3px; }
button { width: 100%; margin-top: 22px; padding: 11px; font: inherit; font-weight: 600; color: #fff; background: #2d5f4a;
         border: 0; border-radius: 3px; cursor: pointer; }
button:hover { background: #1a3a2a; }
input:focus-visible, button:focus-visible { outline: 3px solid #d4920b; outline-offset: 1px; }
.fault { margin: 0; padding: 10px; color: #7c2a21; background: #fce4e4; border-radius: 3px; }
.help { margin: 18px 0 0; font-size: .9rem; color: #37474f; }
</style></head><body><header>TARA</header><main>
<h1>Sign in</h1>
{% if fault %}<p class="fault" role="alert">{{ fault }}</p>{% endif %}
<form method="post" action="/login">
<label for="name">Name</label>
<input id="name" name="name" autocomplete="username" autocapitalize="none" spellcheck="false" required autofocus>
<label for="password">Password</label>
<input id="password" name="password" type="password" autocomplete="current-password" required>
<button>Sign in</button></form>
<p class="help">For an account or a new password, ask the person who runs this site.</p>
</main></body></html>"""


def _page(fault: str | None = None, status: int = 200) -> Response:
    answer = Response(render_template_string(PAGE, fault=fault), status)
    answer.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    return answer


def _plain(text: str, status: int) -> Response:
    return Response(text, status, mimetype="text/plain")


def _from_another_site() -> bool:
    """True when another site's page made the browser send this."""
    site = request.headers.get("Sec-Fetch-Site")
    if site:
        return site not in ("same-origin", "none")
    origin = request.headers.get("Origin")  # browsers older than 2023
    return origin is not None and urlsplit(origin).netloc != request.host


def _from_this_machine() -> bool:
    """True when the browser is on this machine and nothing has passed the request on."""
    passed_on = any(name.lower().startswith(("x-forwarded-", "forwarded", "x-real-ip")) for name, _ in request.headers)
    try:
        host = urlsplit(f"//{request.headers.get('Host', '')}").hostname
    except ValueError:
        return False
    return not passed_on and host in THIS_MACHINE and request.remote_addr in THIS_MACHINE


class Login:
    """Decides, before the app sees a request, whether it may be answered."""

    def __init__(self) -> None:
        path = os.environ.get(SETTING, "").strip()
        self.accounts = Accounts(path, create=False) if path else None
        self._this_machine = False

    def allow_this_machine(self) -> None:
        """Without accounts, answer browsers on this machine. ``python app.py`` asks for this; a hosting server does not."""
        self._this_machine = True

    def name(self) -> str | None:
        """The name signed in with the present request, or None."""
        return self.accounts.who(request.cookies.get(COOKIE)) if self.accounts else None

    def guard(self, server: Flask) -> None:
        """Put the login in front of everything ``server`` serves, now or later."""
        server.before_request_funcs.setdefault(None, []).insert(0, self._check)
        server.after_request(self._headers)

    def _check(self) -> Response | None:
        if self.accounts is None:
            return None if self._this_machine and _from_this_machine() else _plain(NOT_SET_UP, 503)
        if request.method not in ("GET", "HEAD") and _from_another_site():
            return _plain("This came from another site and was refused.\n", 403)
        if request.path == "/login" and request.method == "POST":
            return self._sign_in()
        if request.path == "/logout" and request.method == "POST":
            self.accounts.sign_out(request.cookies.get(COOKIE))
            answer = redirect("/login", 303)
            answer.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="Lax")
            return answer
        name = self.name()
        if request.path == "/login" and request.method in ("GET", "HEAD"):
            return redirect("/", 303) if name else _page()
        if name:
            return None
        if request.method in ("GET", "HEAD") and not request.path.startswith(("/_", "/assets/")):
            return redirect("/login", 303)
        return _plain("Sign in first.\n", 401)

    def _sign_in(self) -> Response:
        request.max_content_length = FORM_MAX_BYTES
        outcome = self.accounts.sign_in(request.form.get("name", ""), request.form.get("password", ""))
        if outcome.wait_s:
            minutes = -(-outcome.wait_s // 60)
            answer = _page(f"Too many wrong passwords. Try again in {minutes} minute{'s' if minutes > 1 else ''}.", 429)
            answer.headers["Retry-After"] = str(outcome.wait_s)
            return answer
        if outcome.token is None:
            return _page("That name or password is not right.", 401)
        answer = redirect("/", 303)
        answer.set_cookie(COOKIE, outcome.token, max_age=SESSION_S, path="/", secure=True, httponly=True, samesite="Lax")
        return answer

    def _headers(self, answer: Response) -> Response:
        answer.headers["X-Content-Type-Options"] = "nosniff"
        answer.headers["X-Frame-Options"] = "DENY"
        if self.accounts is not None:
            answer.headers["Strict-Transport-Security"] = "max-age=31536000"
            if not request.path.startswith(("/_dash-component-suites/", "/assets/")):
                answer.headers["Cache-Control"] = "no-store"
        return answer
