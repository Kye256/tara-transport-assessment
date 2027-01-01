"""The seven screens, used in a real browser as a person would, with made-up roads, facilities and video.

Screen, PDF and CSV must give the same answer. Nothing is sent outside this machine and no paid call is made.
Run: python -m pytest browser_tests   (needs Google Chrome)
"""
import csv
import io
import json
import re
import shutil
import threading

import pytest
from playwright.sync_api import Page, expect, sync_playwright
from pypdf import PdfReader
from werkzeug.serving import make_server

CHROME = shutil.which("google-chrome") or shutil.which("google-chrome-stable")
LINE = [[32.0, 1.0], [32.0, 1.0449], [32.0, 1.0898]]  # about 10 km, in no survey


def _save(path, features):
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return str(path)


def _road(road_id, name, surface):
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": LINE},
            "properties": {"road_id": road_id, "name": name, "road_ref": "X1", "unra_class": "District Road",
                           "unra_class_raw": "C", "surface": surface, "length_km": 10.0, "unra_station": "Test",
                           "source": "made up"}}


def _saved_video(folder):
    """A survey already analysed: two sections, 10 km, roughness 9."""
    from video.video_pipeline import LENGTH_BASIS
    from video.video_pipeline import _get_cache_path

    clips, gpx = folder / "made_up_survey" / "clips", folder / "made_up_survey" / "track.gpx"
    clips.mkdir(parents=True)
    (clips / "one.mp4").write_bytes(b"not a real clip")
    gpx.write_text("<gpx/>")
    sections = [{"section_index": i, "length_km": 5.0, "surface": "gravel", "condition": "poor",
                 "intervention": {"code": "DBST", "name": "Upgrade to DBST", "cost_per_km": 800_000, "design_life": 10,
                                  "maintenance_per_km_yr": 8000, "section_cost": 4_000_000, "reasoning": "Made up.",
                                  "alternatives": []}} for i in range(2)]
    result = {
        "summary": {"total_frames_assessed": 40, "condition_distribution": {"poor": 40}, "average_iri": 9.0,
                    "dominant_surface": "gravel", "dominant_condition": "poor", "distress_types_found": ["pothole"]},
        "geojson": {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": {"type": "LineString", "coordinates": LINE[i:i + 2]},
             "properties": {"section_index": i, "condition_class": "poor", "color": "#c4652a", "weight": 6, "avg_iri": 9.0,
                            "surface_type": "gravel", "distress_types": "pothole", "notes": "", "length_km": 5.0,
                            "equity": {}}} for i in range(2)]},
        "narrative": "Made-up narrative.", "equity_narrative": "Made-up equity narrative.",
        "panel_data": {"condition_percentages": {"poor": 100}},
        "interventions": {"sections": sections,
                          "route_summary": {"total_length_km": 10.0, "total_cost": 8_000_000}},
        "metadata": {"dataset_name": "made_up_survey", "total_distance_km": 10.0, "sections_count": 2,
                     "processing_time_seconds": 1, "length_basis": LENGTH_BASIS},
    }
    saved = _get_cache_path(str(clips), str(gpx), 25)
    (folder / "made_up_survey" / "cache").mkdir()
    with open(saved, "w") as f:
        json.dump(result, f)


@pytest.fixture(scope="session")
def address(tmp_path_factory):
    """The app served on a free port with made-up data and no API key."""
    data = tmp_path_factory.mktemp("data")
    roads = _save(data / "roads.geojson", [_road("g", "Unsealed test road", "Unsealed"),
                                           _road("s", "Sealed test road", "Bituminous")])
    school = {"type": "Feature", "geometry": {"type": "Point", "coordinates": LINE[1]},
              "properties": {"osm_id": "1", "name": "Made-up place", "fclass": "school"}}
    facilities = {name: _save(data / f"{name}.geojson", [school]) for name in ("health", "education", "market", "water")}
    _saved_video(data / "videos")

    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ANTHROPIC_API_KEY", raising=False)
        patch.setattr("dotenv.load_dotenv", lambda *a, **k: False)
        patch.setattr("skills.road_database._GEOJSON_PATH", roads)
        patch.setattr("skills.osm_facilities._FACILITY_FILES", facilities)
        import video.datasets as datasets
        scan = datasets.scan_datasets
        patch.setattr(datasets, "scan_datasets", lambda *a: scan(str(data / "videos")))
        import app
        server = make_server("127.0.0.1", 0, app.server, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}"
        server.shutdown()


@pytest.fixture(scope="session")
def chrome():
    if not CHROME:
        pytest.fail("Google Chrome is not installed")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        yield browser
        browser.close()


@pytest.fixture
def page(chrome, address):
    """A fresh visit. The test fails if the app answers with an error or a script breaks."""
    context = chrome.new_context(viewport={"width": 1500, "height": 1100}, accept_downloads=True)
    context.set_default_timeout(15_000)
    context.route(lambda url: not url.startswith(address), lambda route: route.abort())
    page, faults = context.new_page(), []
    page.on("pageerror", lambda error: faults.append(str(error)))
    page.on("response", lambda r: faults.append(f"{r.status} {r.url}") if r.status >= 400 else None)
    page.goto(address)
    yield page
    context.close()
    assert not faults



def _move(page: Page, button: str, by: int) -> None:
    """Press Next or Back and wait for the other screen, as a second press before it shows is not counted."""
    shown = page.locator("[id^=step-panel-]:visible").first.get_attribute("id")
    expect(page.locator(button)).to_be_enabled()
    page.click(button)
    expect(page.locator(f"#step-panel-{int(shown[-1]) + by}")).to_be_visible()


def go_next(page: Page) -> None:
    _move(page, "#next-btn", 1)


def go_back(page: Page) -> None:
    _move(page, "#back-btn", -1)


def choose_road(page: Page, name: str) -> None:
    page.click("#road-select-dropdown")
    page.keyboard.type(name[:8])
    page.get_by_text(re.compile(f"^{name}")).first.click()
    expect(page.locator("#road-search-result")).to_contain_text("10.0 km")
    page.click("#begin-analysis-btn")
    expect(page.locator("#step-panel-2")).to_be_visible()


def enter_condition(page: Page, surface: str | None, rating: str) -> None:
    page.click("#manual-condition-toggle")
    if surface:
        page.select_option("#surface-type-select", surface)
    page.select_option("#condition-rating-select", rating)


def enter_growth(page: Page, rate: str = "3.5") -> None:
    """Step 3: the growth rate starts empty and Next waits for it."""
    assert page.input_value("#growth-rate-input") == ""
    expect(page.locator("#next-btn")).to_be_disabled()
    page.fill("#growth-rate-input", rate)


def choose_finish(page: Page, surface: str = "sealed") -> None:
    """Step 4: the finished road's surface starts empty and Next waits for it."""
    assert page.input_value("#finished-surface-select") == ""
    expect(page.locator("#next-btn")).to_be_disabled()
    page.select_option("#finished-surface-select", surface)


def figures(text: str) -> dict[str, float]:
    """NPV, EIRR and BCR as written on a screen or in a report."""
    text = " ".join(text.split())
    found = {"npv": re.search(r"NPV\b[^$]*?(-?\$-?[\d,]+|\$-?[\d,]+)", text, re.I),
             "eirr": re.search(r"EIRR\b[^%]*?(-?[\d.]+) ?%", text, re.I),
             "bcr": re.search(r"BCR\b\D*?(\d+\.\d+)", text, re.I)}
    assert all(found.values()), f"not all figures are in: {text[:600]}"
    return {name: float(re.sub(r"[$,]", "", match.group(1))) for name, match in found.items()}


def results(page: Page) -> dict[str, float]:
    page.click("#run-cba-btn")
    expect(page.locator("#cba-results-area")).to_contain_text("NPV")
    return figures(page.inner_text("#cba-results-area"))


def download(page: Page, button: str) -> bytes:
    with page.expect_download(timeout=90_000) as waiting:
        page.click(button)
    return open(waiting.value.path(), "rb").read()


def check_report_agrees(page: Page, screen: dict[str, float]) -> str:
    """Steps 6 and 7: run sensitivity, then compare the preview, PDF and CSV with the results screen."""
    go_next(page)
    page.click("#run-sensitivity-btn")
    expect(page.locator("#sensitivity-results-area")).to_contain_text("Scenario Analysis")
    go_next(page)
    expect(page.locator("#report-summary")).to_contain_text("Executive Summary")
    assert figures(page.inner_text("#report-preview")) == screen
    assert figures(page.inner_text("#report-summary")) == screen

    pdf = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(download(page, "#gen-pdf-btn"))).pages)
    assert figures(pdf) == screen
    assert "N/A" not in pdf

    rows = list(csv.DictReader(io.StringIO(download(page, "#gen-csv-btn").decode())))
    from_csv = sum(float(row["Net_Benefit"]) / 1.11 ** year for year, row in enumerate(rows))
    assert from_csv == pytest.approx(screen["npv"], abs=5)
    return pdf


def test_unsealed_road_from_start_to_report(page):
    choose_road(page, "Unsealed test road")
    page.click("#manual-condition-toggle")
    assert page.input_value("#surface-type-select") == ""  # gravel or earth: the record does not say
    expect(page.locator("#next-btn")).to_be_disabled()
    page.select_option("#surface-type-select", "gravel")
    page.select_option("#condition-rating-select", "poor")
    go_next(page)
    enter_growth(page)
    go_next(page)
    choose_finish(page)
    go_next(page)
    screen = results(page)
    assert screen["npv"] > 0 and screen["bcr"] > 1
    expect(page.locator("#right-panel-results")).to_contain_text("Within 2 km of the road")
    assert "/100" not in page.inner_text("#right-panel-results")
    pdf = check_report_agrees(page, screen)
    for kind, number in {"Hospitals": 0, "Clinics": 0, "Schools": 1, "Markets": 1}.items():  # the made-up files hold a school
        assert re.search(rf"{kind}\s+{number}\b", pdf), kind
    assert "Equity Score" not in pdf
    assert "Unsealed test road" in pdf and "Entered by hand" in pdf
    assert re.search(r"Growth Rate\s+3\.5%", pdf)


def test_sealed_road_in_good_condition_is_not_worth_rebuilding(page):
    choose_road(page, "Sealed test road")
    enter_condition(page, None, "good")
    assert page.input_value("#surface-type-select") == "asphalt"
    go_next(page)
    page.fill("#total-adt-input", "1000")
    enter_growth(page)
    go_next(page)
    page.fill("#total-cost-input", "8000000")
    choose_finish(page)
    go_next(page)
    screen = results(page)
    assert screen["npv"] < 0 and screen["bcr"] < 1
    expect(page.locator("#cba-results-area")).to_contain_text("NOT ECONOMICALLY VIABLE")
    assert "NOT ECONOMICALLY VIABLE" in check_report_agrees(page, screen)


def test_saved_video_from_start_to_report(page):
    choose_road(page, "Unsealed test road")
    page.click("#video-preset-dropdown")
    page.get_by_text(re.compile("^Made Up Survey")).last.click()
    page.click("#run-video-btn")
    expect(page.locator("#total-adt-input")).to_be_visible()  # the app moves on to traffic by itself
    enter_growth(page)
    go_next(page)
    expect(page.locator("#cost-per-km-display")).to_contain_text("800,000")
    choose_finish(page)
    go_next(page)
    pdf = check_report_agrees(page, results(page))
    assert "Dashcam survey" in pdf


def test_an_empty_field_is_asked_for(page):
    choose_road(page, "Unsealed test road")
    enter_condition(page, "gravel", "poor")
    go_next(page)
    expect(page.locator("#traffic-warnings")).to_contain_text("Enter the traffic growth rate")
    enter_growth(page, "0")
    go_next(page)
    choose_finish(page)
    page.fill("#total-cost-input", "")
    expect(page.locator("#next-btn")).to_be_disabled()
    page.fill("#total-cost-input", "8000000")
    page.fill("#discount-rate-input", "90")  # above the limit, so the browser passes nothing on
    go_next(page)
    page.click("#run-cba-btn")
    message = page.locator("#cba-results-area")
    expect(message).to_contain_text("discount rate")
    assert "NPV" not in message.inner_text()


def test_a_big_repair_of_the_old_road_is_asked_for_and_reported(page):
    choose_road(page, "Unsealed test road")
    enter_condition(page, "gravel", "poor")
    go_next(page)
    enter_growth(page)
    go_next(page)
    assert page.input_value("#old-road-repair-input") == ""
    choose_finish(page)
    go_next(page)
    before = results(page)
    expect(page.locator("#cba-results-area")).to_contain_text("no big repair")
    go_back(page)
    page.fill("#old-road-repair-input", "50000")
    go_next(page)
    page.click("#run-cba-btn")
    expect(page.locator("#cba-results-area")).to_contain_text("year of the big repair")
    go_back(page)
    page.fill("#old-road-repair-year-input", "2031")
    go_next(page)
    after = results(page)
    assert after["npv"] > before["npv"]
    assert "$50,000 per km in 2031" in " ".join(check_report_agrees(page, after).split())


def test_changing_an_input_removes_the_old_result(page):
    choose_road(page, "Unsealed test road")
    enter_condition(page, "gravel", "poor")
    go_next(page)
    enter_growth(page)
    go_next(page)
    choose_finish(page)
    go_next(page)
    before = results(page)
    go_back(page)
    page.fill("#total-cost-input", "9000000")
    go_next(page)
    expect(page.locator("#cba-results-area")).to_contain_text("Run the economic analysis")
    expect(page.locator("#next-btn")).to_be_disabled()
    assert results(page)["npv"] < before["npv"]


def test_a_gravel_finish_asks_for_its_figures_and_is_reported(page):
    choose_road(page, "Unsealed test road")
    enter_condition(page, "gravel", "poor")
    go_next(page)
    enter_growth(page)
    go_next(page)
    expect(page.locator("#gravel-iri-input")).to_be_hidden()
    choose_finish(page)
    go_next(page)
    sealed = results(page)
    go_back(page)
    page.select_option("#finished-surface-select", "gravel")
    page.fill("#gravel-iri-input", "7")
    page.fill("#gravel-routine-input", "1500")
    page.fill("#regravel-cost-input", "20000")
    go_next(page)
    page.click("#run-cba-btn")
    expect(page.locator("#cba-results-area")).to_contain_text("years between regravelling")
    go_back(page)
    page.fill("#regravel-every-input", "5")
    go_next(page)
    gravel = results(page)
    assert gravel["npv"] < sealed["npv"]
    report = " ".join(check_report_agrees(page, gravel).split())
    assert "Finished road: gravel, kept at an average IRI of 7 m/km" in report and "$20,000 per km every 5 years" in report
    assert re.search(r"Average IRI once open [67]\.\d m/km", report)
