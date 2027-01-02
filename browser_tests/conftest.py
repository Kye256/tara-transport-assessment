"""The app on a free port with made-up roads, facilities and video, and a browser to use it with."""
import json
import shutil
import threading

import pytest
from playwright.sync_api import sync_playwright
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
        app.login.allow_this_machine()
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
