"""The rater: one request per section and pass, a cost cap checked before sending, one batch, and rows from results.

Nothing here calls the API unless ``execute`` (or ``--execute``) is given, and then only after the run's
cost ceiling has been reserved under a cap in ``ratings/ledger.jsonl``. Frames go to the model as the
files' own bytes, never resized, and each image block asks the API to refuse rather than resize it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

from condition import rating
from condition.ledger import Ledger
from condition.method import AnswerError, Method, Prompt, answer_schema
from config import parameters as P

MEDIA_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
CUSTOM_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")
STOP_FAILURES = {"refusal": "refusal", "max_tokens": "max_tokens"}
NEVER_RAN = ("errored", "expired", "canceled")


class RaterError(ValueError):
    """A rating request cannot be built, sent or collected as asked."""


def image_tokens(width: int, height: int) -> int:
    """Visual tokens of an image the API takes as it is: one per 28 x 28 px patch, part patches counted whole."""
    patch = P.RATING_IMAGE_PATCH_PX
    return math.ceil(width / patch) * math.ceil(height / patch)


def jobs(rows: list[dict], section_length_m: float, spacing_m: float,
         sections: list[str] | None = None) -> tuple[list[dict], list[dict]]:
    """One job per pass and section, from frames.csv rows.

    Only frames whose status is ``ok`` and that carry no flag are sent, in chainage order. Returns
    ``(jobs, empty)``: sections with no usable frame are returned apart, never dropped. ``sections``
    limits the jobs to those section ids. A job's ``custom_id`` is ``<pass>-<section_index>``, which
    the Batches API accepts; a pass id it would not accept, or more than RATING_MAX_IMAGES frames in a
    job, raises RaterError.
    """
    wanted = set(sections) if sections is not None else None
    groups: dict[tuple[str, int], list[dict]] = {}
    for r in rows:
        if wanted is None or r["section_id"] in wanted:
            groups.setdefault((r["pass_id"], int(r["section_index"])), []).append(r)
    out: list[dict] = []
    empty: list[dict] = []
    for (pass_id, index), group in sorted(groups.items()):
        custom_id = f"{pass_id}-{index}"
        if not CUSTOM_ID.fullmatch(custom_id):
            raise RaterError(f"pass id {pass_id!r} cannot name a batch request: use letters, digits, - and _ only")
        job = {"custom_id": custom_id, "pass_id": pass_id, "section_index": index,
               "section_id": group[0]["section_id"], "chainage_start_m": index * section_length_m,
               "chainage_end_m": (index + 1) * section_length_m, "spacing_m": spacing_m, "targets": len(group)}
        usable = sorted((r for r in group if r["status"] == "ok" and not r.get("flags")),
                        key=lambda r: float(r["target_chainage_m"]))
        if not usable:
            empty.append(job)
            continue
        if len(usable) > P.RATING_MAX_IMAGES:
            raise RaterError(f"{custom_id} has {len(usable)} frames; at most {P.RATING_MAX_IMAGES} go in one request")
        job["frames"] = [{"view_path": r["view_path"], "view_sha256": r["view_sha256"],
                          "width": int(r["view_width"]), "height": int(r["view_height"]),
                          "target_chainage_m": float(r["target_chainage_m"])} for r in usable]
        out.append(job)
    return out, empty


def _check_model(model: str) -> None:
    if model not in P.RATING_MODELS:
        raise RaterError(f"{model} is not a rating model; only models that take a frame without resizing it "
                         f"are listed in RATING_MODELS: {sorted(P.RATING_MODELS)}")


def build_request(method: Method, prompt: Prompt, job: dict, model: str, root: str | Path) -> dict[str, Any]:
    """The Messages API parameters for one job.

    The system text is the rendered prompt. Each frame is a ``Frame n`` text block followed by an
    image block holding the file's own bytes, marked so the API refuses rather than resizes it.
    Raises RaterError for a model outside RATING_MODELS, a frame the model would resize, an unknown
    image type, or a file whose SHA-256 differs from the one recorded in frames.csv. No ``thinking``
    or sampling parameter is set: current rating models refuse them.
    """
    _check_model(model)
    content: list[dict[str, Any]] = []
    for n, frame in enumerate(job["frames"], start=1):
        w, h = frame["width"], frame["height"]
        if max(w, h) > P.RATING_IMAGE_MAX_LONG_EDGE_PX or image_tokens(w, h) > P.RATING_IMAGE_MAX_TOKENS:
            raise RaterError(f"{frame['view_path']} is {w} x {h} px: the model would resize it, and condition is "
                             "never rated from a resized image. Send a native pixel slice instead.")
        path = Path(root) / frame["view_path"]
        media_type = MEDIA_TYPES.get(path.suffix.lower())
        if media_type is None:
            raise RaterError(f"{frame['view_path']}: {path.suffix} is not an image type the rater sends")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != frame["view_sha256"]:
            raise RaterError(f"{frame['view_path']} does not match the hash recorded for it in frames.csv")
        content.append({"type": "text", "text": f"Frame {n}"})
        content.append({"type": "image",
                        "source": {"type": "base64", "media_type": media_type,
                                   "data": base64.standard_b64encode(data).decode("ascii")},
                        "transformations": {"oversized_image": "error"}})
    content.append({"type": "text", "text": f"Frames 1 to {len(job['frames'])} above are one section, "
                                            f"in order along the road. Rate the section."})
    return {"model": model, "max_tokens": P.RATING_MAX_TOKENS, "system": prompt.text,
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": P.RATING_EFFORT,
                              "format": {"type": "json_schema", "schema": answer_schema(method)}}}


def _price(model: str) -> dict[str, float]:
    _check_model(model)
    return P.RATING_MODELS[model]


def cost_ceiling_usd(prompt: Prompt, job_list: list[dict], model: str) -> float:
    """The most a batch of these jobs can cost, in US dollars.

    Every image token is counted, text is counted high (RATING_TEXT_CHARS_PER_TOKEN plus a fixed
    allowance for the schema and labels), and every request is assumed to use all RATING_MAX_TOKENS
    of output.
    """
    price = _price(model)
    text_tokens = math.ceil(len(prompt.text) / P.RATING_TEXT_CHARS_PER_TOKEN) + P.RATING_REQUEST_OVERHEAD_TOKENS
    total = 0.0
    for job in job_list:
        tokens_in = text_tokens + sum(image_tokens(f["width"], f["height"]) for f in job["frames"])
        total += tokens_in * price["input"] + P.RATING_MAX_TOKENS * price["output"]
    return total / 1e6 * P.RATING_BATCH_PRICE_FACTOR


def actual_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """What a batch result's reported tokens cost, in US dollars."""
    price = _price(model)
    return (input_tokens * price["input"] + output_tokens * price["output"]) / 1e6 * P.RATING_BATCH_PRICE_FACTOR


def request_bytes(request: dict) -> int:
    """Size of one request's parameters as compact JSON, in bytes."""
    return len(json.dumps(request, separators=(",", ":")).encode("utf-8"))


def split_batches(sizes: list[int], budget_bytes: int | None = None,
                  max_requests: int | None = None) -> list[list[int]]:
    """Group requests, in order, into batches under a byte budget. Returns lists of indices into ``sizes``."""
    budget = P.RATING_BATCH_BUDGET_BYTES if budget_bytes is None else budget_bytes
    most = P.RATING_MAX_BATCH_REQUESTS if max_requests is None else max_requests
    out: list[list[int]] = []
    held = 0
    for i, size in enumerate(sizes):
        if size > budget:
            raise RaterError(f"request {i} is {size / 1e6:.1f} MB and does not fit in one batch "
                             f"(budget {budget / 1e6:.0f} MB)")
        if not out or held + size > budget or len(out[-1]) >= most:
            out.append([])
            held = 0
        out[-1].append(i)
        held += size
    return out


def _run_dir(out_dir: str | Path, run_id: str) -> Path:
    if not CUSTOM_ID.fullmatch(run_id):
        raise RaterError(f"run id {run_id!r}: use letters, digits, - and _ only")
    return Path(out_dir) / "ratings" / run_id


def _ledger(out_dir: str | Path) -> Ledger:
    return Ledger(Path(out_dir) / "ratings" / "ledger.jsonl")


def _write_record(run_dir: Path, record: dict) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    tmp = run_dir / "run.json.tmp"
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    tmp.replace(run_dir / "run.json")


def run(out_dir: str | Path, method: Method, prompt: Prompt, job_list: list[dict], model: str, run_id: str,
        cap_usd: float | None = None, execute: bool = False, client: Any = None) -> dict[str, Any]:
    """Plan a rating run and, only with ``execute``, send it as one or more batches. Returns the run record."""
    run_dir = _run_dir(out_dir, run_id)
    record_path = run_dir / "run.json"
    if record_path.exists() and json.loads(record_path.read_text(encoding="utf-8")).get("executed"):
        raise RaterError(f"run {run_id} was already sent; collect it, or choose another run id")
    _check_model(model)
    if not job_list:
        raise RaterError("a run needs at least one job")
    if len({j["custom_id"] for j in job_list}) != len(job_list):
        raise RaterError("a job appears twice in the run")
    if execute and cap_usd is None:
        raise RaterError("a paid run needs --cap-usd, the most all runs in this ledger may cost")
    if execute and client is None:
        raise RaterError("a paid run needs an API client")
    # First pass: every request is built and measured, then let go, so a bad frame stops the run before any spend.
    sizes = [request_bytes(build_request(method, prompt, j, model, out_dir)) for j in job_list]
    groups = split_batches(sizes)
    batches = [{"batch_id": None, "custom_ids": [job_list[i]["custom_id"] for i in g],
                "bytes": sum(sizes[i] for i in g)} for g in groups]
    ceiling = cost_ceiling_usd(prompt, job_list, model)
    record: dict[str, Any] = {
        "run_id": run_id, "model": model,
        "prompt_version": prompt.version, "prompt_sha256": prompt.sha256,
        "method_id": method.id, "method_version": method.version, "method_sha256": method.sha256,
        "requests": len(job_list), "frames": sum(len(j["frames"]) for j in job_list),
        "batch_bytes": sum(sizes), "cost_ceiling_usd": round(ceiling, 4), "cap_usd": cap_usd,
        "executed": False, "incomplete": False, "batch_id": None, "batches": batches, "jobs": job_list,
    }
    if not execute:
        _write_record(run_dir, record)
        return record
    _ledger(out_dir).reserve(run_id, ceiling, cap_usd, model=model, requests=len(job_list))
    record.update(executed=True, incomplete=True)
    _write_record(run_dir, record)
    for n, group in enumerate(groups):
        try:
            requests = [{"custom_id": job_list[i]["custom_id"],
                         "params": build_request(method, prompt, job_list[i], model, out_dir)} for i in group]
            batch = client.messages.batches.create(requests=requests)
        except Exception as e:
            raise RaterError(f"run {run_id}: {n} of {len(groups)} batches were sent, then: {e}. The run is recorded "
                             "as incomplete and is never sent again; collect what was sent") from e
        finally:
            requests = None
        batches[n]["batch_id"] = batch.id
        record["batch_id"] = batches[0]["batch_id"]
        _write_record(run_dir, record)
    record["incomplete"] = False
    _write_record(run_dir, record)
    return record


def _provenance(record: dict, job: dict, run_id: str) -> dict[str, Any]:
    return {"run_id": run_id, "custom_id": job["custom_id"], "section_id": job["section_id"],
            "pass_id": job["pass_id"], "model": record["model"],
            "prompt_version": record["prompt_version"], "prompt_sha256": record["prompt_sha256"],
            "method_id": record["method_id"], "method_version": record["method_version"],
            "method_sha256": record["method_sha256"],
            "image_sha256": [f["view_sha256"] for f in job["frames"]]}


def _failed(record: dict, job: dict, run_id: str, failure: str, detail: str,
            raw: str | None = None, billed: dict | None = None) -> dict[str, Any]:
    return {"status": "failed", "failure": failure, "detail": detail, "raw": raw,
            **_provenance(record, job, run_id), **(billed or {})}


def row_from_result(method: Method, record: dict, job: dict, run_id: str, result: Any) -> dict[str, Any]:
    """One ratings row from one batch result. Anything that cannot be used is a failed row, never a default."""
    kind = result.result.type
    if kind != "succeeded":
        detail = ""
        if kind == "errored":
            err = getattr(getattr(result.result, "error", None), "error", None)
            detail = f"{getattr(err, 'type', 'error')}: {getattr(err, 'message', '')}"
        return _failed(record, job, run_id, kind if kind in NEVER_RAN else "errored",
                       detail or f"the request ended as {kind}")
    message = result.result.message
    usage = {"input_tokens": int(message.usage.input_tokens), "output_tokens": int(message.usage.output_tokens)}
    billed = {"usage": usage, "cost_usd": actual_cost_usd(record["model"], **usage),
              "stop_reason": message.stop_reason}
    text = "".join(b.text for b in message.content if getattr(b, "type", None) == "text")
    if message.stop_reason != "end_turn":
        failure = STOP_FAILURES.get(message.stop_reason, "invalid_answer")
        return _failed(record, job, run_id, failure, f"the model stopped with {message.stop_reason}", text, billed)
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as e:
        return _failed(record, job, run_id, "invalid_json", f"not JSON: {e}", text, billed)
    if not isinstance(answer, dict):
        return _failed(record, job, run_id, "invalid_json", "the answer is not a JSON object", text, billed)
    meta = {"section_id": job["section_id"], "pass_id": job["pass_id"],
            "chainage_start_m": job["chainage_start_m"], "chainage_end_m": job["chainage_end_m"],
            "frame_chainages_m": [f["target_chainage_m"] for f in job["frames"]],
            "spacing_m": job["spacing_m"], "model": record["model"],
            "prompt_version": record["prompt_version"], "image_sha256": [f["view_sha256"] for f in job["frames"]]}
    try:
        row = rating.section_rating(method, answer, meta)
    except AnswerError as e:
        return _failed(record, job, run_id, "invalid_answer", str(e), text, billed)
    return {**row, "status": "rated", **_provenance(record, job, run_id), "answer": answer, **billed}


def collect(out_dir: str | Path, method: Method, prompt: Prompt, run_id: str, client: Any) -> dict[str, Any] | None:
    """Fetch a run whose batches have all ended, write ``ratings.jsonl`` and settle the ledger once."""
    run_dir = _run_dir(out_dir, run_id)
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    if not record.get("executed"):
        raise RaterError(f"run {run_id} was a dry run; nothing was sent, so there is nothing to collect")
    if (run_dir / "ratings.jsonl").exists():
        raise RaterError(f"run {run_id} was already collected into {run_dir / 'ratings.jsonl'}")
    if prompt.sha256 != record["prompt_sha256"] or method.sha256 != record["method_sha256"]:
        raise RaterError(f"the prompt or the method file changed since run {run_id} was sent; "
                         "collect it with the versions it was sent with")
    sent = [b for b in record["batches"] if b["batch_id"]]
    for b in sent:
        if client.messages.batches.retrieve(b["batch_id"]).processing_status != "ended":
            return None
    by_id = {j["custom_id"]: j for j in record["jobs"]}
    rows: dict[str, dict] = {}
    for b in sent:
        mine = set(b["custom_ids"])
        for result in client.messages.batches.results(b["batch_id"]):
            if result.custom_id not in mine:
                raise RaterError(f"batch {b['batch_id']} returned {result.custom_id!r}, which run {run_id} "
                                 "did not send in that batch")
            rows[result.custom_id] = row_from_result(method, record, by_id[result.custom_id], run_id, result)
    unsent = {cid for b in record["batches"] if not b["batch_id"] for cid in b["custom_ids"]}
    ordered = []
    for cid, job in by_id.items():
        if cid in unsent:
            ordered.append(_failed(record, job, run_id, "not_sent", "the run stopped before this request's batch was sent"))
        else:
            ordered.append(rows.get(cid) or _failed(record, job, run_id, "no_result",
                                                    "the batch returned nothing for this request"))
    with open(run_dir / "ratings.jsonl", "w", encoding="utf-8") as f:
        for row in ordered:
            f.write(json.dumps(row) + "\n")
    cost = sum(r.get("cost_usd", 0.0) for r in ordered)
    rated = sum(r["status"] == "rated" for r in ordered)
    failures: dict[str, int] = {}
    for r in ordered:
        if r["status"] == "failed":
            failures[r["failure"]] = failures.get(r["failure"], 0) + 1
    out_tokens = [r["usage"]["output_tokens"] for r in ordered if "usage" in r]
    out_rated = [r["usage"]["output_tokens"] for r in ordered if r["status"] == "rated"]
    _ledger(out_dir).settle(run_id, cost, rated=rated, failed=len(ordered) - rated)
    return {"run_id": run_id, "rated": rated, "failed": len(ordered) - rated, "failures": failures,
            "max_output_tokens": max(out_tokens) if out_tokens else None,
            "max_output_tokens_rated": max(out_rated) if out_rated else None, "cost_usd": round(cost, 4)}


def main(argv: list[str]) -> int:
    """``python -m condition rate MANIFEST --model M --run-id R``: a dry run unless ``--execute`` is given."""
    import argparse
    import csv
    import sys

    from condition import frames, pilot
    from condition.manifest import load_manifest
    from condition.method import load_method, render_prompt

    ap = argparse.ArgumentParser(prog="python -m condition rate",
                                 description="Rate sections with a model. Nothing is sent unless --execute is given.")
    ap.add_argument("manifest")
    ap.add_argument("--model", required=True, help=f"one of {', '.join(sorted(P.RATING_MODELS))}")
    ap.add_argument("--run-id", required=True, help="names ratings/<run id>/; letters, digits, - and _")
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--sections", help="section ids, comma separated, such as 0+100,1+200")
    which.add_argument("--pilot", type=int, metavar="N", help="N sections spread along the road, none thin")
    ap.add_argument("--cap-usd", type=float, help="the most all runs in this survey's ledger may cost; needed with --execute")
    ap.add_argument("--execute", action="store_true", help="send the batch; this spends money")
    ap.add_argument("--collect", action="store_true", help="fetch the results of a run already sent")
    a = ap.parse_args(argv)
    try:
        if a.execute and a.collect:
            raise RaterError("give --execute or --collect, not both")
        if a.execute and a.cap_usd is None:
            raise RaterError("--execute needs --cap-usd, the most all runs in this survey's ledger may cost")
        _check_model(a.model)
        m = load_manifest(a.manifest)
        method = load_method()
        prompt = render_prompt(method)
        client = None
        if a.execute or a.collect:
            import anthropic  # the key comes from the environment, never from a file
            client = anthropic.Anthropic()
        if a.collect:
            done = collect(m.out_dir, method, prompt, a.run_id, client)
            print(f"[rate] {a.run_id}: " + ("the batch is still running" if done is None else
                  f"{done['rated']} rated, {done['failed']} failed, ${done['cost_usd']:.2f}"))
            return 0
        chosen = [s.strip() for s in a.sections.split(",") if s.strip()] if a.sections else None
        if a.pilot is not None:
            with open(m.out_dir / "section_frames.csv", newline="", encoding="utf-8") as f:
                chosen = pilot.pick_sections(list(csv.DictReader(f)), a.pilot)
        job_list, empty = jobs(frames.read_frames_csv(m.out_dir / "frames.csv"),
                               m.section_length_m, m.frame_spacing_m, chosen)
        record = run(m.out_dir, method, prompt, job_list, a.model, a.run_id, a.cap_usd, a.execute, client)
        sent = f"sent, first batch {record['batch_id']}" if record["executed"] else "DRY RUN, nothing sent"
        print(f"[rate] {a.run_id}: {record['requests']} requests to {a.model}, {record['frames']} frames, "
              f"{record['batch_bytes'] / 1e6:.0f} MB in {len(record['batches'])} batch{'' if len(record['batches']) == 1 else 'es'}, at most ${record['cost_ceiling_usd']:.2f} by batch; {len(empty)} section passes have no usable "
              f"frame; {sent}")
    except (RaterError, ValueError, RuntimeError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0
