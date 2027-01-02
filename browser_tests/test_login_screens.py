"""Signing in, out and back in, in a real browser."""

import re

import pytest
from playwright.sync_api import expect

from access.accounts import Accounts
from browser_tests.test_screens import choose_road, enter_condition, go_next

PASSWORD = "a long made-up password"


@pytest.fixture
def site(address, tmp_path, monkeypatch):
    """The same app, now with one account."""
    import app
    accounts = Accounts(tmp_path / "accounts.db")
    accounts.add("engineer", PASSWORD)
    monkeypatch.setattr(app.login, "accounts", accounts)
    return address.replace("127.0.0.1", "localhost")  # browsers keep a secure cookie for localhost without HTTPS


@pytest.fixture
def visit(chrome, site):
    context = chrome.new_context(viewport={"width": 1500, "height": 1100})
    context.set_default_timeout(15_000)
    context.route(lambda url: not url.startswith(site), lambda route: route.abort())
    yield context
    context.close()


def sign_in(page, password=PASSWORD):
    page.get_by_label("Name").fill("engineer")
    page.get_by_label("Password").fill(password)
    page.get_by_role("button", name="Sign in").click()


def test_sign_in_work_and_sign_out(visit, site):
    page = visit.new_page()
    page.goto(site)
    expect(page).to_have_url(f"{site}/login")
    sign_in(page, "wrong")
    expect(page.get_by_role("alert")).to_contain_text("not right")
    sign_in(page)
    choose_road(page, "Unsealed test road")
    page.get_by_role("button", name="Sign out").click()
    expect(page).to_have_url(f"{site}/login")
    page.go_back()
    expect(page).to_have_url(f"{site}/login")


def test_work_is_kept_when_the_session_ends(visit, site):
    """The appraisal lives in the page, so signing in again in another tab lets it go on."""
    page = visit.new_page()
    page.goto(site)
    sign_in(page)
    choose_road(page, "Unsealed test road")
    expect(page.locator("#signed-out-bar")).to_have_count(0)
    visit.clear_cookies()
    page.click("#manual-condition-toggle")
    bar = page.locator("#signed-out-bar")
    expect(bar).to_contain_text("signed out")
    with visit.expect_page() as opened:
        bar.get_by_role("link").click()
    sign_in(opened.value)
    expect(opened.value).to_have_url(f"{site}/")
    enter_condition(page, "gravel", "poor")
    go_next(page)
    expect(bar).to_have_count(0)
    expect(page.locator("#step-panel-3")).to_be_visible()


def test_on_ones_own_machine_there_is_nothing_to_sign_out_of(chrome, address):
    page = chrome.new_page()
    page.goto(address)
    expect(page.get_by_text(re.compile("SELECT A ROAD", re.I)).first).to_be_visible()
    expect(page.get_by_role("button", name="Sign out")).to_have_count(0)
    page.close()
