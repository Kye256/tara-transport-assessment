"""What is typed on the form decides the result, and nothing is chosen for the person."""

import dash
import pytest

from config.parameters import VEHICLE_CLASSES, VOC_RATES

ROAD = {"found": True, "name": "Test road", "total_length_km": 10.0, "attributes": {"surface_types": ["Unsealed"]}}


@pytest.fixture(scope="module")
def app():
    """The app with a made-up road list: the real one is private and not in the repository."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("skills.road_database.list_all_roads", lambda: [{"label": "Test road", "id": "test"}])
        import app as module
        yield module


@pytest.fixture
def appraise(app):
    def run(condition):
        outputs = app.run_cba_callback(1, ROAD, None, condition, 3000, 3.5, [45, 25, 20, 10],
                                       8_000_000, 3, 12, 20, 2026, 2560, None, None, None, "sealed", None, None, None, None, None, "two_lane_paved")
        return outputs[1]
    return run


def component(tree, wanted):
    return next(c for c in tree._traverse() if getattr(c, "id", None) == wanted)


def test_a_typed_roughness_changes_the_appraisal(app, appraise):
    smooth, rough = (appraise(app.store_manual_condition("gravel", "poor", iri)) for iri in (5, 14))
    assert smooth["npv"] < rough["npv"]


@pytest.mark.parametrize("iri", [3, 5, 8, 14, 20])
def test_typed_and_surveyed_roughness_give_the_same_answer(app, appraise, iri):
    typed = app.store_manual_condition("gravel", "poor", iri)
    assert appraise(typed)["npv"] == appraise(typed | {"source": "video_pipeline"})["npv"]


@pytest.mark.parametrize("iri, share", [(2, 0), (4, 0), (9, 0.5), (14, 1), (25, 1)])
def test_operating_costs_follow_roughness(iri, share):
    from engine.inputs import voc_without_project
    for vc, cost in voc_without_project(iri).items():
        low, high = VOC_RATES["with_project"][vc], VOC_RATES["without_project"][vc]
        assert cost == pytest.approx(low + share * (high - low))


@pytest.mark.parametrize("recorded, expected", [
    (["Bituminous"], "asphalt"), (["asphalt"], "asphalt"), (["paved"], "asphalt"), (["concrete"], "concrete"),
    (["gravel"], "gravel"), (["compacted"], "compacted"), (["earth"], "earth"), (["ground"], "earth"),
    (["Unsealed"], None), (["unknown"], None), ([], None), (["Bituminous", "Unsealed"], None),
])
def test_surface_comes_from_the_road_record_or_is_asked(app, recorded, expected):
    assert app.prefill_surface(ROAD | {"attributes": {"surface_types": recorded}}) == expected


def test_surface_and_condition_start_empty_and_next_waits(app):
    step = app.build_step2()
    for name in ("surface-type-select", "condition-rating-select"):
        assert getattr(component(step, name), "value", None) is None
    assert app.store_manual_condition("gravel", None, None) is None
    assert app.gate_next_button(2, ROAD, None, None, None, None, None, None) is True


def test_only_one_rule_decides_whether_next_is_on(app):
    rules = [k for k in app.app.callback_map | dash._callback.GLOBAL_CALLBACK_MAP if "next-btn.disabled" in k]
    assert len(rules) == 1
    assert app.gate_next_button(5, ROAD, {"source": "manual"}, 3000, 3.5, 5_000_000, "sealed", None) is True
    assert app.gate_next_button(6, ROAD, None, None, None, None, None, None) is False
    assert app.gate_next_button(7, ROAD, None, None, None, None, None, {"npv": 1}) is True


def test_every_box_on_the_traffic_step_is_read_by_the_app(app):
    read = str(app.app.callback_map) + str(dash._callback.GLOBAL_CALLBACK_MAP)
    boxes = [c.id for c in app.build_step3()._traverse() if type(c).__name__ == "Input"]
    assert len(boxes) == 2 + len(VEHICLE_CLASSES)
    for box in boxes:
        assert (box["type"] if isinstance(box, dict) else box) in read


def test_vehicles_per_class_are_worked_out_from_the_shares(app):
    assert app.show_class_traffic(3000, [45, 25, 20, 10]) == ["1,350", "750", "600", "300"]
    assert app.show_class_traffic(1000, [1, 1, 1, 1]) == ["250"] * 4  # shares are scaled to 100 %, as in the appraisal
    assert app.show_class_traffic(None, [45, 25, 20, 10]) == ["–"] * 4


def test_growth_starts_empty_and_is_asked_for(app):
    assert getattr(component(app.build_step3(), "growth-rate-input"), "value", None) is None
    step = str(app.build_step3())
    assert "6.3%" in step and "worldbank.org" in step
    assert app.gate_next_button(3, ROAD, None, 3000, None, None, None, None) is True
    assert app.gate_next_button(3, ROAD, None, 3000, 0, None, None, None) is False  # no growth is an answer
    assert "growth rate" in str(app.validate_traffic(3000, None))
    assert "growth rate" not in str(app.validate_traffic(3000, 0))


def test_the_finished_surface_starts_empty_and_gravel_asks_for_more(app):
    step = app.build_step4()
    for name in ("finished-surface-select", "gravel-iri-input", "gravel-routine-input", "regravel-cost-input", "regravel-every-input"):
        assert getattr(component(step, name), "value", None) is None
    assert app.gate_next_button(4, ROAD, None, 3000, 3.5, 5_000_000, None, None) is True
    assert app.gate_next_button(4, ROAD, None, 3000, 3.5, 5_000_000, "gravel", None) is False
    assert app.show_gravel_inputs("gravel") == ({}, {"display": "none"}) and app.show_gravel_inputs("sealed") == ({"display": "none"}, {})


def test_changing_an_input_clears_the_old_results(app):
    cleared = app.clear_old_results(*[None] * 22)
    assert all(value is None for value in cleared[:5])
    assert "Run" in str(cleared[5])
    entry = next(v for k, v in (app.app.callback_map | dash._callback.GLOBAL_CALLBACK_MAP).items()
                 if "sensitivity-store.data" in k and "cba-results-area.children" in k)
    watched = str(entry["inputs"])
    for name in ("road-data-store", "facilities-data-store", "condition-store", "video-condition-store", "total-adt-input",
                 "growth-rate-input", "traffic-pct", "total-cost-input", "construction-years-input",
                 "discount-rate-input", "analysis-period-input", "base-year-input", "old-road-routine-input",
                 "old-road-repair-input", "old-road-repair-year-input", "old-road-repair-every-input",
                 "finished-surface-select", "gravel-iri-input", "gravel-routine-input", "regravel-cost-input",
                 "regravel-every-input", "road-type-select"):
        assert name in watched


def test_report_preview_shows_what_the_report_will_hold(app, appraise, monkeypatch):
    seen = {}
    monkeypatch.setattr("output.report.generate_report_markdown", lambda **parts: seen.update(parts) or "text")
    cba = appraise(None)
    app.show_report_summary(cba, 7, ROAD, {"f": 1}, None, {"s": 1}, {"e": 1}, {"c": 1})
    assert seen == {"cba_results": cba, "road_data": ROAD, "facilities_data": {"f": 1}, "population_data": None,
                    "sensitivity_results": {"s": 1}, "equity_results": {"e": 1}, "condition_data": {"c": 1}}


def test_the_page_cannot_open_a_file_outside_the_scanned_surveys(app, tmp_path):
    (tmp_path / "track.gpx").write_text("<gpx/>")
    assert app.update_video_upload_status(str(tmp_path), str(tmp_path / "track.gpx"))[1] is True  # run stays disabled
    assert app.show_cache_status(str(tmp_path), str(tmp_path / "track.gpx"))[1] == {"display": "none"}
    assert not app._is_known_dataset(str(tmp_path), str(tmp_path / "track.gpx"))


def test_a_huge_request_is_refused(app):
    assert app.server.config["MAX_CONTENT_LENGTH"] == 64 * 1024 * 1024


def _result_screen(app, traffic):
    return str(app.run_cba_callback(1, ROAD, None, None, traffic, 3.5, [45, 25, 20, 10],
                                    8_000_000, 3, 12, 20, 2026, 2560, None, None, None, "sealed", None, None, None, None, None, "two_lane_paved")[0])


def test_the_result_screen_says_when_the_road_fills_up(app):
    assert "Traffic passes the road's capacity" in _result_screen(app, 6000)
    assert "capacity" not in _result_screen(app, 500)


def test_a_chart_that_fails_is_said(app, monkeypatch):
    def fail(*_, **__):
        raise RuntimeError("no fonts")
    monkeypatch.setattr("output.charts.create_waterfall_chart", fail)
    right = app.run_cba_callback(1, ROAD, None, None, 3000, 3.5, [45, 25, 20, 10],
                                 8_000_000, 3, 12, 20, 2026, 2560, None, None, None, "sealed", None, None, None, None, None, "two_lane_paved")[2]
    assert "no fonts" in str(right)


def test_the_interpretation_is_given_the_congestion(app, appraise, monkeypatch):
    asked = []
    monkeypatch.setattr("agent.orchestrator.process_message_sync", lambda agent, prompt: asked.append(prompt) or ("Fine.", agent, []))
    busy = app.run_cba_callback(1, ROAD, None, None, 6000, 3.5, [45, 25, 20, 10],
                                8_000_000, 3, 12, 20, 2026, 2560, None, None, None, "sealed", None, None, None, None, None, "two_lane_paved")[1]
    assert app.ai_interpretation(1, busy, None, ROAD)["text"] == "Fine."
    assert "Traffic passes the road's capacity" in asked[0]


def test_a_failed_interpretation_is_said(app, appraise, monkeypatch):
    def fail(*_):
        raise RuntimeError("no network")
    monkeypatch.setattr("agent.orchestrator.process_message_sync", fail)
    assert "no network" in app.ai_interpretation(1, appraise(None), None, ROAD)["text"]
