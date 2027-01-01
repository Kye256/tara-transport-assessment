"""GPS files of either GPX version are read, in UTC, and a file with no track is an error.

All positions here are made up.
"""
from datetime import datetime, timezone

import pytest

from video.gps_utils import parse_gpx, parse_gpx_folder


def gpx(path, version="1/1", time="2030-01-01T06:00:00Z", points=True):
    point = f'<trkpt lat="0.5" lon="10.5"><ele>1200</ele><time>{time}</time></trkpt>' if points else ""
    namespace = f' xmlns="http://www.topografix.com/GPX/{version}"' if version else ""
    path.write_text(f'<?xml version="1.0"?><gpx{namespace}><trk><trkseg>{point}</trkseg></trk></gpx>')
    return str(path)


@pytest.mark.parametrize("version", ["1/0", "1/1", None])
def test_every_version_gives_its_points(tmp_path, version):
    assert parse_gpx(gpx(tmp_path / "a.gpx", version)) == [
        {"lat": 0.5, "lon": 10.5, "elevation": 1200.0, "time": datetime(2030, 1, 1, 6, tzinfo=timezone.utc)}]


def test_a_time_without_a_zone_is_utc_as_the_gpx_standard_says(tmp_path):
    point = parse_gpx(gpx(tmp_path / "a.gpx", time="2030-01-01T06:00:00"))[0]
    assert point["time"] == datetime(2030, 1, 1, 6, tzinfo=timezone.utc)


def test_a_file_with_no_track_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="empty.gpx"):
        parse_gpx(gpx(tmp_path / "empty.gpx", points=False))
    gpx(tmp_path / "full.gpx")
    with pytest.raises(ValueError, match="empty.gpx"):
        parse_gpx_folder(str(tmp_path))
