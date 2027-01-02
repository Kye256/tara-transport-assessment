"""Nothing in the app is served to someone who is not signed in."""

import flask
import pytest

from access.accounts import Accounts, TRIES_BEFORE_WAIT
from access.login import COOKIE, Login

GOOD = "a long made-up password"
HTTPS = "https://tara.example"


@pytest.fixture
def accounts(tmp_path):
    store = Accounts(tmp_path / "accounts.db")
    store.add("engineer", GOOD)
    return store


def serve(login):
    server = flask.Flask("made_up")
    server.route("/", endpoint="/")(lambda: f"appraisal for {login.name()}")
    server.route("/_dash-update-component", methods=["POST"], endpoint="/_dash-update-component")(lambda: {"npv": 1})
    server.route("/_dash-layout", endpoint="/_dash-layout")(lambda: {"roads": []})
    server.route("/assets/style.css", endpoint="/assets/style.css")(lambda: "css")
    login.guard(server)
    return server.test_client()


@pytest.fixture
def visitor(accounts, monkeypatch):
    monkeypatch.setenv("TARA_ACCOUNTS_DB", accounts.path)
    return serve(Login())


def sign_in(visitor, password=GOOD, **more):
    return visitor.post("/login", data={"name": "engineer", "password": password}, base_url=HTTPS, **more)


def test_a_stranger_is_sent_to_the_sign_in_page(visitor):
    answer = visitor.get("/", base_url=HTTPS)
    assert answer.status_code == 303 and answer.location == "/login"
    page = visitor.get("/login", base_url=HTTPS)
    assert page.status_code == 200 and 'type="password"' in page.text


@pytest.mark.parametrize("method, path", [
    ("GET", "/_dash-layout"), ("POST", "/_dash-update-component"), ("GET", "/assets/style.css"),
    ("GET", "/no-such-page"), ("POST", "/"), ("PUT", "/login"), ("GET", "/login/"), ("GET", "//login"), ("GET", "/logout"),
])
def test_a_stranger_gets_nothing_else(visitor, method, path):
    answer = visitor.open(path, method=method, base_url=HTTPS)
    assert answer.status_code in (303, 401, 405)
    assert not any(word in answer.text for word in ("npv", "roads", "css", "appraisal"))


def test_signing_in_opens_the_app(visitor):
    answer = sign_in(visitor)
    assert answer.status_code == 303 and answer.location == "/"
    assert visitor.get("/", base_url=HTTPS).text == "appraisal for engineer"
    assert visitor.post("/_dash-update-component", base_url=HTTPS).json == {"npv": 1}


def test_the_cookie_is_kept_from_scripts_plain_http_and_other_sites(visitor):
    cookie = sign_in(visitor).headers["Set-Cookie"]
    assert COOKIE.startswith("__Host-")
    for part in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/"):
        assert part in cookie
    assert "Domain" not in cookie


def test_a_wrong_password_and_a_wrong_name_read_the_same(visitor):
    wrong = sign_in(visitor, "wrong")
    nobody = visitor.post("/login", data={"name": "nobody", "password": GOOD}, base_url=HTTPS)
    assert wrong.status_code == nobody.status_code == 401
    assert wrong.text == nobody.text and "not right" in wrong.text
    assert "Set-Cookie" not in wrong.headers


def test_too_many_wrong_passwords_say_how_long_to_wait(visitor):
    for _ in range(TRIES_BEFORE_WAIT):
        sign_in(visitor, "wrong")
    answer = sign_in(visitor)
    assert answer.status_code == 429 and "1 minute" in answer.text and int(answer.headers["Retry-After"]) > 0


def test_signing_out_ends_the_session_itself(visitor):
    """A copy of the cookie is worthless afterwards."""
    sign_in(visitor)
    copy = visitor.get_cookie(COOKIE, domain="tara.example").value
    assert visitor.post("/logout", base_url=HTTPS).location == "/login"
    visitor.set_cookie(COOKIE, copy, domain="tara.example", secure=True)
    assert visitor.get("/", base_url=HTTPS).status_code == 303


@pytest.mark.parametrize("headers", [{"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                                     {"Origin": "https://elsewhere.example"}, {"Origin": "null"}])
@pytest.mark.parametrize("path", ["/login", "/logout", "/_dash-update-component"])
def test_another_site_cannot_act_for_the_person(visitor, headers, path):
    sign_in(visitor)
    answer = visitor.post(path, data={"name": "engineer", "password": GOOD}, headers=headers, base_url=HTTPS)
    assert answer.status_code == 403
    assert visitor.get("/", base_url=HTTPS).status_code == 200


@pytest.mark.parametrize("headers", [{"Sec-Fetch-Site": "same-origin", "Origin": HTTPS}, {"Origin": HTTPS}])
def test_the_apps_own_page_can(visitor, headers):
    assert sign_in(visitor, headers=headers).status_code == 303


def test_a_huge_sign_in_is_refused_unread(visitor):
    assert sign_in(visitor, "x" * 100_000).status_code == 413


def test_answers_are_not_stored_framed_or_guessed(visitor):
    for answer in (visitor.get("/login", base_url=HTTPS), sign_in(visitor), visitor.get("/", base_url=HTTPS)):
        assert answer.headers["Cache-Control"] == "no-store"
        assert answer.headers["X-Frame-Options"] == "DENY"
        assert answer.headers["X-Content-Type-Options"] == "nosniff"
        assert "max-age" in answer.headers["Strict-Transport-Security"]


def test_with_no_accounts_set_up_nobody_gets_in(monkeypatch):
    """A hosting server that loads the app without a login must not show it."""
    monkeypatch.delenv("TARA_ACCOUNTS_DB", raising=False)
    visitor = serve(Login())
    for path in ("/", "/login", "/_dash-layout"):
        answer = visitor.get(path, base_url=HTTPS)
        assert answer.status_code == 503 and "TARA_ACCOUNTS_DB" in answer.text


def test_a_wrong_accounts_setting_stops_the_start(monkeypatch, tmp_path):
    monkeypatch.setenv("TARA_ACCOUNTS_DB", str(tmp_path / "none.db"))
    with pytest.raises(Exception, match="does not exist"):
        serve(Login())


@pytest.fixture
def own_machine(monkeypatch):
    monkeypatch.delenv("TARA_ACCOUNTS_DB", raising=False)
    login = Login()
    login.allow_this_machine()
    return serve(login)


@pytest.mark.parametrize("host", ["localhost:8050", "127.0.0.1:8050", "localhost", "[::1]:8050"])
def test_on_ones_own_machine_no_login_is_needed(own_machine, host):
    assert own_machine.get("/", base_url=f"http://{host}").text == "appraisal for None"


@pytest.mark.parametrize("host, headers", [
    ("tara.example", {}), ("192.168.1.5:8050", {}), ("localhost.example", {}), ("", {}),
    ("localhost:8050", {"X-Forwarded-For": "203.0.113.9"}), ("localhost:8050", {"Forwarded": "for=203.0.113.9"}),
])
def test_without_a_login_it_answers_this_machine_only(own_machine, host, headers):
    """A tunnel or another site's name for this address must not open it."""
    assert own_machine.get("/", headers={"Host": host, **headers}).status_code == 503


def test_without_a_login_a_visitor_from_another_machine_is_refused(own_machine):
    assert own_machine.get("/", base_url="http://localhost:8050", environ_base={"REMOTE_ADDR": "192.168.1.9"}).status_code == 503


def test_accounts_win_over_the_open_local_mode(accounts, monkeypatch):
    monkeypatch.setenv("TARA_ACCOUNTS_DB", accounts.path)
    login = Login()
    login.allow_this_machine()
    assert serve(login).get("/", base_url="http://localhost:8050").status_code == 303
