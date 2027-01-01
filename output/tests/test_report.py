"""The report states what was appraised, and its charts show every label."""
import base64
import io
import re

import plotly.graph_objects as go
import pytest

from agent.tools import execute_tool
from engine.traffic import describe_congestion
from output import charts, report
from output.report import generate_report_markdown, generate_report_pdf

BASE = {"base_adt": 3000, "growth_rate": 0.035, "road_length_km": 10, "construction_cost_total": 8e6,
        "finished_surface": "sealed"}
VIDEO = {"source": "video_pipeline", "surface_type": "paved", "sections": [{"length_km": 1.5}]}


@pytest.fixture(scope="module")
def cba():
    return execute_tool("run_cba", BASE | {"discount_rate": 0.105})["_full_result"]


@pytest.fixture(scope="module")
def sensitivity():
    return execute_tool("run_sensitivity", BASE)["result"]


@pytest.fixture
def pdf_text(monkeypatch):
    """Everything written into the PDF, in order."""
    from fpdf import FPDF

    written = []
    for name in ("cell", "multi_cell"):
        original = getattr(FPDF, name)

        def spy(self, *args, _original=original, **kwargs):
            written.append(str(args[2] if len(args) > 2 else kwargs.get("text", kwargs.get("txt", ""))))
            return _original(self, *args, **kwargs)
        monkeypatch.setattr(FPDF, name, spy)
    monkeypatch.setattr(report, "_pdf_embed_charts", lambda *a: None)

    def make(**parts):
        written.clear()
        assert generate_report_pdf(**parts).startswith(b"%PDF")
        return "\n".join(written)
    return make


@pytest.fixture(params=["pdf", "markdown"])
def text(request, pdf_text):
    return pdf_text if request.param == "pdf" else lambda **parts: generate_report_markdown(**parts)


def test_length_comes_from_the_appraisal(text, cba):
    found = text(cba_results=cba)
    assert "10 km" in found
    assert "N/A km" not in found


def test_a_road_with_no_name_reads_as_a_sentence(text, cba):
    assert "economic appraisal of this road (10 km)" in text(cba_results=cba).replace("*", "")


def test_an_unknown_length_is_left_out(text):
    assert "N/A km" not in text()


def test_no_video_means_no_video_is_claimed(pdf_text, cba):
    found = pdf_text(cba_results=cba)
    assert "dashcam" not in found.lower()
    assert "0 sections" not in found


def test_video_runs_still_describe_the_dashcam_analysis(pdf_text, cba):
    found = pdf_text(cba_results=cba, condition_data=VIDEO,
                     video_data={"summary": {"dominant_surface": "paved", "total_frames_assessed": 12}})
    assert "dashcam analysis of 12 frames" in found


@pytest.mark.parametrize("condition", [None, VIDEO])
def test_section_numbers_have_no_gap(text, cba, condition):
    found = text(cba_results=cba, condition_data=condition)
    heading = r"^## (\d+)\. " if "## " in found else r"^(\d+)\. "
    numbers = [int(n) for n in re.findall(heading, found, re.M)]
    assert numbers == list(range(1, len(numbers) + 1))
    assert len(numbers) >= 8


def test_returns_are_compared_with_the_rate_that_was_used(text, cba):
    found = text(cba_results=cba)
    assert "> 10.5%" in found
    assert "12%" not in found


def test_no_model_version_is_named(text, cba):
    assert not re.search(r"Opus|\b4\.6\b", text(cba_results=cba))


def test_most_sensitive_variable_is_written_in_words(text, sensitivity):
    assert "_" not in re.search(r"Most sensitive variable.*", text(sensitivity_results=sensitivity))[0]


# --- Charts ---

def test_bar_labels_have_room(cba, sensitivity):
    for fig in (charts.create_waterfall_chart(cba), charts.create_scenario_chart(sensitivity)):
        low, high = fig.layout.yaxis.range
        bar = fig.data[0]
        assert bar.cliponaxis is False
        if isinstance(bar, go.Waterfall):
            running, tops = 0, [0]
            for value in bar.y[:-1]:
                running += value
                tops.append(running)
        else:
            tops = [0, *bar.y]
        margin = 0.08 * (max(tops) - min(tops))
        assert high >= max(tops) + margin
        assert low <= min(tops) - (margin if min(tops) < 0 else 0)


def test_negative_amounts_put_the_sign_before_the_dollar(cba):
    label = charts.create_waterfall_chart(cba).data[0].text[0]
    assert label.startswith("-$")


def test_cashflow_legend_is_below_the_axis_title(cba):
    fig = charts.create_cashflow_chart(cba)
    assert fig.layout.legend.y <= -0.25
    assert fig.layout.margin.b >= 100


# --- What the report says about sensitivity ---

@pytest.fixture(scope="module", params=[3000, 300], ids=["viable", "not viable"])
def tested(request):
    return execute_tool("run_sensitivity", BASE | {"base_adt": request.param})["result"]


def test_the_most_sensitive_variable_is_the_longest_bar_in_the_chart(text, tested):
    top = charts.create_tornado_chart(tested).data[0].y[-1]
    found = text(sensitivity_results=tested).replace("*", "")
    assert f"Most sensitive variable: {top}" in " ".join(found.split())


def test_a_project_that_starts_unviable_is_not_said_to_become_unviable(tested):
    unviable = tested["base_case"]["npv"] <= 0
    assert ("before any test" in tested["summary"]["risk_assessment"]) == unviable


def test_the_base_case_row_says_whether_it_is_viable(tested):
    row = next(line for line in generate_report_markdown(sensitivity_results=tested).splitlines() if "| Base Case" in line)
    assert row.endswith("| Yes |" if tested["base_case"]["npv"] > 0 else "| No |")


def test_a_change_in_growth_is_given_in_percentage_points(text, sensitivity):
    values = {"switching_values": {"traffic_growth": -0.025}}
    assert "-2.5 percentage points" in " ".join(text(sensitivity_results=sensitivity | values).split())


def test_the_next_step_names_the_ministry_that_now_runs_national_roads(text, cba):
    found = " ".join(text(cba_results=cba).split())
    assert "UNRA" not in found


@pytest.mark.parametrize("source, words", [("video_pipeline", "Dashcam survey"), ("manual", "Entered by hand")])
def test_the_report_says_where_the_condition_came_from(text, cba, source, words):
    assert words in text(cba_results=cba, condition_data=VIDEO | {"source": source})


def test_photos_are_this_surveys_own(monkeypatch):
    """Frames used to come from a shared folder that holds whichever survey was analysed last."""
    from PIL import Image
    from fpdf import FPDF
    picture = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(picture, "JPEG")
    shown = []
    monkeypatch.setattr(FPDF, "image", lambda self, name, **kwargs: shown.append(name))
    monkeypatch.setattr(report, "_pdf_embed_charts", lambda *a: None)
    sections = [{"properties": {"representative_image": base64.b64encode(picture.getvalue()).decode()}}, {"properties": {}}]
    generate_report_pdf(condition_data=VIDEO, video_data={"metadata": {"dataset_name": "x"}, "geojson": {"features": sections}})
    assert [name.getvalue() for name in shown] == [picture.getvalue()]


def test_a_road_name_with_unusual_letters_still_makes_a_pdf(cba):
    road = {"found": True, "name": "St Mary\u2019s \u2013 \u014bora road", "total_length_km": 10, "attributes": {}}
    assert generate_report_pdf(road_data=road, cba_results=cba).startswith(b"%PDF")


def test_a_full_road_is_said_up_front_and_beside_the_risk(text, sensitivity):
    busy = execute_tool("run_cba", BASE | {"base_adt": 6000})["_full_result"]
    said = describe_congestion(busy["traffic_forecast"])
    found = text(cba_results=busy, sensitivity_results=sensitivity)
    assert found.count(said) == 2
    assert found.index(said) < found.index("Traffic Analysis", found.index(said))


def test_a_quiet_road_has_no_congestion_warning(text, sensitivity):
    quiet = execute_tool("run_cba", BASE | {"base_adt": 500})["_full_result"]
    assert "Traffic passes" not in text(cba_results=quiet, sensitivity_results=sensitivity)
