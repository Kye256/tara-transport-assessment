"""The review page: a person sees what waits, the frames and every rating, and decides.

A small web server for this machine only. Frames are served as the files that were rated, never
reduced. Nothing is filled in for the person, and what they decide goes to the consensus's own
decisions file (``condition.consensus.record_decisions``). The person has seen the models' answers, so these
decisions are not an independent check of the models.
"""

from __future__ import annotations

import html
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from condition import consensus
from condition.consensus import QUEUED, ConsensusError
from condition.manifest import Manifest
from condition.method import STATUSES, Method
from condition.rater import MEDIA_TYPES

HOST = "127.0.0.1"
MAX_FORM_BYTES = 200_000
NUMBERS = {"degree": int, "count": int, "affected_length_m": float, "assessed_length_m": float}
STYLE = ("<style>body{font-family:sans-serif;margin:24px;max-width:1960px}table{border-collapse:collapse;margin:8px 0}"
         "td,th{border:1px solid #ccc;padding:6px;vertical-align:top;text-align:left}"
         ".strip{max-height:80vh;overflow:auto;border:1px solid #ccc}.strip img{display:block}"
         ".wait{color:#a83a2f;font-weight:bold}.error{border:2px solid #a83a2f;padding:8px}"
         "fieldset{margin:12px 0}label{margin-right:14px}</style>")


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _page(title: str, body: str) -> str:
    return f"<!doctype html><html lang='en'><meta charset='utf-8'><title>{_e(title)}</title>{STYLE}{body}</html>"


def _section_link(section_id: str) -> str:
    return f"/section/{quote(section_id, safe='')}"


class Review:
    """What the pages are made from: one consensus, its runs' frames, and the person deciding."""

    def __init__(self, manifest: Manifest, method: Method, name: str, by: str) -> None:
        if not by.strip():
            raise ConsensusError("the review page needs the name of the person deciding")
        self.manifest, self.method, self.name, self.by = manifest, method, name, by.strip()
        self.token = secrets.token_urlsafe(24)
        self.lock = Lock()  # one decision at a time: each one rewrites the consensus files
        summary, _ = consensus.load(manifest.out_dir, name)
        self.frames: dict[str, dict[str, list[dict[str, Any]]]] = {}
        self.failures: dict[str, list[dict[str, Any]]] = {}
        for run in summary["runs"]:
            record, rows = consensus.read_run(manifest.out_dir, run["run_id"], method)
            for job in record["jobs"]:
                self.frames.setdefault(job["section_id"], {}).setdefault(job["pass_id"], job["frames"])
            for r in rows:
                if r["status"] != "rated":
                    self.failures.setdefault(r["section_id"], []).append(r)
        self.files = {f["view_path"] for passes in self.frames.values() for shown in passes.values() for f in shown}

    def index(self) -> str:
        """The list of sections with something waiting."""
        summary, records = consensus.load(self.manifest.out_dir, self.name)
        rows = "".join(
            f"<tr><td><a href='{_section_link(r['section_id'])}'>{_e(r['section_id'])}</a></td><td>{len(r['queued'])}</td>"
            f"<td>{_e(', '.join(self._why(r)))}</td></tr>" for r in records if r["queued"])
        table = (f"<table><tr><th>Section</th><th>Waiting</th><th>Why</th></tr>{rows}</table>" if rows
                 else "<p>Nothing waits.</p>")
        return _page(f"Review {self.name}",
                     f"<h1>{_e(self.manifest.road_name)}: what waits for a person</h1>"
                     f"<pre>{_e(consensus.describe(summary))}</pre><p>Deciding as {_e(self.by)}.</p>{table}")

    @staticmethod
    def _why(record: dict[str, Any]) -> list[str]:
        reasons = [r["reason"] for r in record["section_reasons"]]
        reasons += [reason for did in record["queued"] for reason in record["distresses"][did]["reasons"]]
        return list(dict.fromkeys(reasons))

    def _frames_html(self, section_id: str) -> str:
        parts = []
        for pass_id, shown in sorted(self.frames.get(section_id, {}).items()):
            parts.append(f"<h2>Frames, pass {_e(pass_id)}</h2>"
                         "<p>Native size, as rated. Scroll inside the box.</p><div class='strip'>")
            for n, f in enumerate(shown, 1):
                parts.append(f"<p>Frame {n}, {f['target_chainage_m']:.0f} m</p>"
                             f"<img loading='lazy' alt='frame {n}' width='{int(f['width'])}' height='{int(f['height'])}' "
                             f'src="/file/{quote(f["view_path"])}">')
            parts.append("</div>")
        return "".join(parts)

    @staticmethod
    def _ratings_html(ratings: list[dict[str, Any]]) -> str:
        rows = "".join(
            f"<tr><td>{_e(r['run_id'])} ({_e(r['model'])})</td><td>{_e(r['pass_id'])}</td><td>{_e(r['status'])}</td>"
            f"<td>{_e(r['degree'])}</td><td>{_e(r['extent'])}</td><td>{_e(r['affected_length_m'])}</td><td>{_e(r['count'])}</td>"
            f"<td>{_e(', '.join(f'{c:.0f}' for c in r['at_m']))}</td><td>{_e(r['reason'])}</td></tr>"
            for r in ratings)
        return ("<table><tr><th>Run</th><th>Pass</th><th>Status</th><th>Degree</th><th>Extent</th><th>Affected m</th>"
                f"<th>Count</th><th>Seen at m</th><th>Reason</th></tr>{rows}</table>")

    def _form_html(self, item: dict[str, Any], pass_id: str) -> str:
        """The empty form for one distress in one pass."""
        did, end = _e(item["id"]), "." + _e(pass_id)
        status = "".join(f"<label><input type='radio' name='{did}.status{end}' value='{s}'> {s.replace('_', ' ')}</label>"
                         for s in STATUSES)
        count = f"<label>Count <input name='{did}.count{end}' size='4'></label>" if item.get("count") else ""
        scale = "".join(f"<li>{k}: {_e(v)}</li>" for k, v in sorted(item["degrees"].items()))
        return (f"<p>{status}</p><p><label>Degree 1 to 5 <input name='{did}.degree{end}' size='4'></label>"
                f"<label>Affected length, m <input name='{did}.affected_length_m{end}' size='6'></label>{count}"
                f"<label>Length you could judge, m <input name='{did}.assessed_length_m{end}' size='6'></label></p>"
                f"<p><label>Reason, if not assessable <input name='{did}.reason{end}' size='40'></label>"
                f"<label>Note <input name='{did}.note{end}' size='40'></label></p>"
                f"<details><summary>Degrees</summary><ul>{scale}</ul></details>")

    def section(self, section_id: str, error: str | None = None) -> str | None:
        """One section's page, or None when the consensus does not have it."""
        _, records = consensus.load(self.manifest.out_dir, self.name)
        record = next((r for r in records if r["section_id"] == section_id), None)
        if record is None:
            return None
        body = [f"<p><a href='/'>What waits</a></p><h1>Section {_e(section_id)}</h1>"]
        if error:
            body.append(f"<p class='error'>Nothing was saved. {_e(error)}</p>")
        for r in record["section_reasons"]:
            body.append(f"<p class='wait'>{_e(r['reason'])}: pass {_e(r['pass_id'])}"
                        f"{', run ' + _e(r['run_id']) if r['run_id'] else ''}, {_e(r['detail'])}</p>")
        for r in self.failures.get(section_id, []):
            body.append(f"<p class='wait'>Run {_e(r['run_id'])}, pass {_e(r['pass_id'])} failed: {_e(r['failure'])}. "
                        f"{_e(r['detail'])}</p>")
        body.append(self._frames_html(section_id))
        body += [f"<p>{_e(c['run_id'])}, pass {_e(c['pass_id'])}, said: {_e(c['comment'])}</p>" for c in record["comments"]]
        body.append(f"<h2>To decide</h2><p>Deciding as {_e(self.by)}. Each drive looks at its own side of the road and gets its "
                    "own answer. What is left blank goes on waiting. Without a length you could judge, the longest that a rating of that "
                    "pass judged is used.</p>"
                    f'<form method="post" action="{_section_link(section_id)}">'
                    f'<input type="hidden" name="token" value="{_e(self.token)}">')
        rest = []
        for item in self.method.asked:
            d = record["distresses"][item["id"]]
            for pass_id, p in d["passes"].items():
                title = f"{_e(item['name'])}, pass {_e(pass_id)}"
                table = self._ratings_html(p["ratings"])
                if p["status"] == QUEUED:
                    body.append(f"<fieldset><legend>{title}</legend><p class='wait'>{_e(', '.join(p['reasons']))}</p>"
                                f"{table}{self._form_html(item, pass_id)}</fieldset>")
                else:
                    who = f", {_e(p['decision']['by'])}" if p.get("decision") else ""
                    rest.append(f"<h3>{title}: {_e(p['status'])}, degree {_e(p['degree'])} ({_e(p['confidence'])}{who})</h3>{table}")
        body.append("<p><button>Save decisions</button></p></form>" if record["queued"] else "</form><p>Nothing waits here.</p>")
        body.append(f"<details><summary>Settled ({len(rest)})</summary>{''.join(rest)}</details>")
        return _page(f"Section {section_id}", "".join(body))

    def decide(self, section_id: str, form: dict[str, str]) -> None:
        """Save a posted form: every distress and pass with a status, all or none.

        A field without a pass, ``potholes.status``, is for every pass that waits.
        """
        decisions: dict[tuple[str, str | None], dict[str, Any]] = {}
        for did, pass_id in [(i["id"], p) for i in self.method.asked for p in (None, *(p.id for p in self.manifest.passes))]:
            given: dict[str, Any] = {}
            for key in ("status", "reason", "note", *NUMBERS):
                text = form.get(f"{did}.{key}" + (f".{pass_id}" if pass_id is not None else ""), "").strip()
                if text and key in NUMBERS:
                    try:
                        given[key] = NUMBERS[key](text)
                    except ValueError as e:
                        raise ConsensusError(f"{did}: {key.replace('_', ' ')} {text!r} is not a number") from e
                elif text:
                    given[key] = text
            if given and "status" not in given:
                raise ConsensusError(f"{did}: say present, absent or not assessable")
            if given:
                decisions[did, pass_id] = given
        if not decisions:
            raise ConsensusError("no decision was filled in")
        with self.lock:
            consensus.record_decisions(self.manifest.out_dir, self.method, self.name, section_id, decisions, self.by)


class _Handler(BaseHTTPRequestHandler):
    """Routes for the review pages. ``self.server.review`` holds the state."""

    server: "ReviewServer"

    def log_message(self, *args: Any) -> None:
        """Say nothing per request."""

    def _send(self, status: int, body: str | bytes, content_type: str = "text/html; charset=utf-8") -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _error(self, status: int, message: str) -> None:
        self._send(status, _page(str(status), f"<p>{_e(message)}</p>"))

    def _own_host(self) -> bool:
        """Only this server's own address: a web site whose name resolves here must not be able to read or post."""
        port = self.server.server_address[1]
        if self.headers.get("Host") in (f"{HOST}:{port}", f"localhost:{port}"):
            return True
        self._error(403, "This page answers only to its own address.")
        return False

    def do_GET(self) -> None:  # noqa: N802 - the name http.server calls
        """The queue, a section, or a rated frame."""
        if not self._own_host():
            return
        review, path = self.server.review, urlsplit(self.path).path
        if path == "/":
            self._send(200, review.index())
        elif path.startswith("/section/"):
            page = review.section(unquote(path.removeprefix("/section/")))
            self._send(200, page) if page else self._error(404, "No such section in this consensus.")
        elif path.startswith("/file/") and unquote(path.removeprefix("/file/")) in review.files:
            file = Path(review.manifest.out_dir) / unquote(path.removeprefix("/file/"))
            if file.is_file():
                self._send(200, file.read_bytes(), MEDIA_TYPES[file.suffix.lower()])
            else:
                self._error(404, f"{file.name} is listed by the run but is not on this machine.")
        else:
            self._error(404, "Not found.")

    def do_POST(self) -> None:  # noqa: N802
        """Save the decisions of one section's form."""
        if not self._own_host():
            return
        review, path = self.server.review, urlsplit(self.path).path
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_FORM_BYTES:
            self.close_connection = True
            self._error(413, "The form is too large.")
            return
        body = self.rfile.read(int(length)).decode("utf-8", errors="replace")
        form = {key: values[-1] for key, values in parse_qs(body).items()}
        if not secrets.compare_digest(form.get("token", "").encode(), review.token.encode()):
            self._error(403, "This form did not come from this page. Reload the section and try again.")
            return
        section_id = unquote(path.removeprefix("/section/"))
        if not path.startswith("/section/") or review.section(section_id) is None:
            self._error(404, "No such section in this consensus.")
            return
        try:
            review.decide(section_id, form)
        except ConsensusError as e:
            self._send(400, review.section(section_id, str(e)) or "")
            return
        self.send_response(303)  # so that reloading the page does not save the form again
        self.send_header("Location", _section_link(section_id))
        self.send_header("Content-Length", "0")
        self.end_headers()


class ReviewServer(ThreadingHTTPServer):
    """A web server for this machine only, holding one review."""

    daemon_threads = True

    def __init__(self, review: Review, port: int) -> None:
        self.review = review
        super().__init__((HOST, port), _Handler)


def make_server(manifest: Manifest, method: Method, name: str, by: str, port: int = 0) -> ReviewServer:
    """A server for the review pages of consensus ``name``, decided by ``by``. Port 0 takes a free one."""
    return ReviewServer(Review(manifest, method, name, by), port)


def main(argv: list[str]) -> int:
    """``python -m condition review MANIFEST --name N --by "Name"``: serve the review page until stopped."""
    import argparse
    import sys

    from condition.manifest import load_manifest
    from condition.method import load_method

    ap = argparse.ArgumentParser(prog="python -m condition review",
                                 description="Open the review page of a consensus on this machine.")
    ap.add_argument("manifest")
    ap.add_argument("--name", required=True, help="the consensus to review")
    ap.add_argument("--by", required=True, help="who is deciding; recorded with every decision")
    ap.add_argument("--port", type=int, default=0, help="default: any free port")
    a = ap.parse_args(argv)
    try:
        server = make_server(load_manifest(a.manifest), load_method(), a.name, a.by, a.port)
    except (ValueError, OSError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(f"[review] {a.name}: http://{HOST}:{server.server_address[1]}/ (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[review] stopped")
    finally:
        server.server_close()
    return 0
