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
from condition.method import AnswerError, Method, Prompt, answer_from_wire, answer_schema
from config import parameters as P

MEDIA_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
CUSTOM_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}")
STOP_FAILURES = {"refusal": "refusal", "max_tokens": "max_tokens"}
NEVER_RAN = ("errored", "expired", "canceled")
SCHEMA_WORDS = ("schema", "grammar", "output_config")  # one of these is in the API's message when it refuses a schema


class RaterError(ValueError):
    """A rating request cannot be built, sent or collected as asked."""


def image_tokens(width: int, height: int) -> int:
    """Visual tokens of an image the API takes as it is: one per 28 x 28 px patch, part patches counted whole."""
    patch = P.RATING_IMAGE_PATCH_PX
    return math.ceil(width / patch) * math.ceil(height / patch)


def jobs(rows: list[dict], section_length_m: float, spacing_m: float, sections: list[str] | None = None,
         road_length_m: float | None = None) -> tuple[list[dict], list[dict]]:
    """One job per pass and section, from frames.csv rows.

    Only frames whose status is ``ok`` and that carry no flag are sent, in chainage order. Returns
    ``(jobs, empty)``: sections with no usable frame are returned apart, never dropped. ``sections``
    limits the jobs to those section ids. ``road_length_m`` is where the road ends: the last section
    stops there, not a whole section length on. Frames beyond it raise RaterError. A job's ``custom_id`` is ``<pass>-<section_index>``, which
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
        start, end = index * section_length_m, (index + 1) * section_length_m
        if road_length_m is not None:
            end = min(end, road_length_m)
            if any(float(r["target_chainage_m"]) > road_length_m for r in group):
                raise RaterError(f"{custom_id} has frames beyond the end of the road at {road_length_m:.0f} m; "
                                 "the road limits changed since frames.csv was written, so run frames again")
        job = {"custom_id": custom_id, "pass_id": pass_id, "section_index": index,
               "section_id": group[0]["section_id"], "chainage_start_m": start, "chainage_end_m": end, "spacing_m": spacing_m, "targets": len(group)}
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
    """Length in bytes of a request's parameters (``build_request``'s result) as compact JSON, UTF-8."""
    return len(json.dumps(request, separators=(",", ":")).encode("utf-8"))


def split_batches(sizes: list[int], budget_bytes: int | None = None,
                  max_requests: int | None = None) -> list[list[int]]:
    """Group request indices, in order, into batches under a byte budget and a request limit.

    A new batch starts only when the next request does not fit in the current one. The defaults
    are RATING_BATCH_BUDGET_BYTES and RATING_MAX_BATCH_REQUESTS, read at call time. A single
    request larger than the budget raises RaterError.
    """
    budget = P.RATING_BATCH_BUDGET_BYTES if budget_bytes is None else budget_bytes
    limit = P.RATING_MAX_BATCH_REQUESTS if max_requests is None else max_requests
    groups: list[list[int]] = []
    current: list[int] = []
    used = 0
    for i, size in enumerate(sizes):
        if size > budget:
            raise RaterError(f"request {i} is {size / 1e6:.1f} MB and does not fit in one batch "
                             f"(budget {budget / 1e6:.0f} MB)")
        if current and (used + size > budget or len(current) >= limit):
            groups.append(current)
            current, used = [], 0
        current.append(i)
        used += size
    if current:
        groups.append(current)
    return groups


def _run_dir(out_dir: str | Path, run_id: str) -> Path:
    if not CUSTOM_ID.fullmatch(run_id):
        raise RaterError(f"run id {run_id!r}: use letters, digits, - and _ only")
    return Path(out_dir) / "ratings" / run_id


def _ledger(out_dir: str | Path) -> Ledger:
    return Ledger(Path(out_dir) / "ratings" / "ledger.jsonl")


def _write_record(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2), encoding="utf-8")
    tmp.replace(path)


def run(out_dir: str | Path, method: Method, prompt: Prompt, job_list: list[dict], model: str, run_id: str,
        cap_usd: float | None = None, execute: bool = False, client: Any = None) -> dict[str, Any]:
    """Plan a rating run and, only with ``execute``, send it as one or more batches. Returns the run record.

    Every request is first built and measured, then let go, so a frame that would be resized, a
    file that no longer matches its hash or a request too large for any batch stops the run before
    the ledger is touched, and no more than one batch's requests are ever held at once. Requests are
    split in job order under RATING_BATCH_BUDGET_BYTES. ``run.json`` records the planned
    ``batches`` (``batch_id``, ``custom_ids``, ``bytes``), ``incomplete``, and ``batch_id`` (the
    first batch's id, or None).

    Without ``execute`` nothing is sent and the ledger is not touched. With it, ``cap_usd`` is
    required and the whole run's ceiling is reserved once (CapExceeded if it does not fit) before the
    first batch. The record is written before the first batch and after each one is created. If a
    batch cannot be built or created, nothing further is sent, the reservation stays (what the API
    accepted is unknown), the run is left ``incomplete`` and RaterError says how many were sent. A
    run whose record says it was executed is never sent again.
    """
    run_dir = _run_dir(out_dir, run_id)
    record_path = run_dir / "run.json"
    if record_path.exists():
        old = json.loads(record_path.read_text(encoding="utf-8"))
        if old.get("executed") or old.get("batch_id"):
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

    def request(job: dict) -> dict:
        return {"custom_id": job["custom_id"], "params": build_request(method, prompt, job, model, out_dir)}

    # Built, measured and let go one at a time. Sizes are of the parameters; the budget's margin below
    # the API limit covers the custom ids and the JSON around them.
    sizes = [request_bytes(build_request(method, prompt, j, model, out_dir)) for j in job_list]
    groups = split_batches(sizes)
    ceiling = cost_ceiling_usd(prompt, job_list, model)
    batches = [{"batch_id": None, "custom_ids": [job_list[i]["custom_id"] for i in g],
                "bytes": sum(sizes[i] for i in g)} for g in groups]
    record: dict[str, Any] = {
        "run_id": run_id, "model": model,
        "prompt_version": prompt.version, "prompt_sha256": prompt.sha256,
        "method_id": method.id, "method_version": method.version, "method_sha256": method.sha256,
        "requests": len(job_list), "frames": sum(len(j["frames"]) for j in job_list),
        "batch_bytes": sum(b["bytes"] for b in batches), "cost_ceiling_usd": round(ceiling, 4),
        "cap_usd": cap_usd, "executed": False, "incomplete": False, "batch_id": None,
        "batches": batches, "jobs": job_list,
    }
    if not execute:
        _write_record(record_path, record)
        return record

    _ledger(out_dir).reserve(run_id, ceiling, cap_usd, model=model, requests=len(job_list), batches=len(batches))
    record.update(executed=True, incomplete=True)
    _write_record(record_path, record)
    for n, (group, batch) in enumerate(zip(groups, batches)):
        try:
            created = client.messages.batches.create(requests=[request(job_list[i]) for i in group])
        except Exception as e:  # noqa: BLE001 - any failure stops the run; what was sent is on disk
            raise RaterError(f"run {run_id}: batch {n + 1} could not be sent ({e}); {n} of {len(batches)} "
                             f"batches were sent. The run is incomplete and will not be sent again; "
                             f"collect it, then rate the rest as a new run with --sections") from e
        batch["batch_id"] = created.id
        record["batch_id"] = batches[0]["batch_id"]
        _write_record(record_path, record)
    record["incomplete"] = False
    _write_record(record_path, record)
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
        answer = answer_from_wire(method, answer)
        row = rating.section_rating(method, answer, meta)
    except AnswerError as e:
        return _failed(record, job, run_id, "invalid_answer", str(e), text, billed)
    return {**row, "status": "rated", **_provenance(record, job, run_id), "answer": answer, **billed}


def collect(out_dir: str | Path, method: Method, prompt: Prompt, run_id: str, client: Any) -> dict[str, Any] | None:
    """Fetch a run's batches once all have ended, write ``ratings/<run_id>/ratings.jsonl`` and settle the ledger.

    Returns None, writing and settling nothing, while any batch that was sent is still running.
    Otherwise one row per job, in job order: a rated row, or a failed row naming the failure. A job
    in a batch that was never sent is ``not_sent``; a sent job the batch says nothing about is
    ``no_result``. A result whose ``custom_id`` was not sent in the batch it came back from raises
    RaterError and nothing is written. Raises RaterError for a dry run, a run already collected, or a
    prompt or method that changed since the run was sent. ``ratings.jsonl`` appears only once the ledger is
    settled, so a collect that is stopped part way can be run again. The summary gives counts, failures by
    kind, cost and the largest output of any billed request and of any rated one.
    """
    run_dir = _run_dir(out_dir, run_id)
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    if not record.get("executed") and not record.get("batch_id"):
        raise RaterError(f"run {run_id} was a dry run; nothing was sent, so there is nothing to collect")
    if (run_dir / "ratings.jsonl").exists():
        raise RaterError(f"run {run_id} was already collected into {run_dir / 'ratings.jsonl'}")
    if prompt.sha256 != record["prompt_sha256"] or method.sha256 != record["method_sha256"]:
        raise RaterError(f"the prompt or the method file changed since run {run_id} was sent; "
                         "collect it with the versions it was sent with")
    by_id = {j["custom_id"]: j for j in record["jobs"]}
    batches = record.get("batches") or [{"batch_id": record["batch_id"], "custom_ids": list(by_id)}]
    sent = [b for b in batches if b.get("batch_id")]
    if any(client.messages.batches.retrieve(b["batch_id"]).processing_status != "ended" for b in sent):
        return None
    rows: dict[str, dict] = {}
    for batch in batches:
        if not batch.get("batch_id"):
            for cid in batch["custom_ids"]:
                rows[cid] = _failed(record, by_id[cid], run_id, "not_sent",
                                    "this request's batch was never sent; rate it in a new run")
            continue
        expected = set(batch["custom_ids"])
        for result in client.messages.batches.results(batch["batch_id"]):
            if result.custom_id not in expected:
                raise RaterError(f"batch {batch['batch_id']} returned {result.custom_id!r}, which run {run_id} "
                                 "did not send in that batch")
            rows[result.custom_id] = row_from_result(method, record, by_id[result.custom_id], run_id, result)
    ordered = [rows.get(cid) or _failed(record, job, run_id, "no_result", "the batch returned nothing for this request")
               for cid, job in by_id.items()]
    tmp = run_dir / "ratings.jsonl.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for row in ordered:
            f.write(json.dumps(row) + "\n")
    cost = sum(r.get("cost_usd", 0.0) for r in ordered)
    rated = sum(r["status"] == "rated" for r in ordered)
    failures: dict[str, int] = {}
    for r in ordered:
        if r["status"] == "failed":
            failures[r["failure"]] = failures.get(r["failure"], 0) + 1
    billed = [r["usage"]["output_tokens"] for r in ordered if "usage" in r]
    billed_rated = [r["usage"]["output_tokens"] for r in ordered if "usage" in r and r["status"] == "rated"]
    # Settled first: the file is what marks a run as collected, and settling twice still counts the run once.
    _ledger(out_dir).settle(run_id, cost, rated=rated, failed=len(ordered) - rated)
    tmp.replace(run_dir / "ratings.jsonl")
    return {"run_id": run_id, "rated": rated, "failed": len(ordered) - rated, "failures": failures,
            "cost_usd": round(cost, 4), "max_output_tokens": max(billed) if billed else None,
            "max_output_tokens_rated": max(billed_rated) if billed_rated else None}


SCHEMA_CHECK_TEXT = "This request only checks that the answer format is accepted. Reply with any answer."


def schema_sha256(method: Method) -> str:
    """SHA-256 of the answer schema as compact JSON with sorted keys; a check counts only for this hash."""
    text = json.dumps(answer_schema(method), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _checks_path(out_dir: str | Path) -> Path:
    return Path(out_dir) / "ratings" / "schema_checks.jsonl"


def _full_price_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price = _price(model)
    return (input_tokens * price["input"] + output_tokens * price["output"]) / 1e6


def schema_check_ceiling_usd(method: Method, model: str) -> float:
    """The most one schema check can cost at full price, counted high like ``cost_ceiling_usd``."""
    text = len(SCHEMA_CHECK_TEXT) + len(json.dumps(answer_schema(method)))
    tokens_in = math.ceil(text / P.RATING_TEXT_CHARS_PER_TOKEN) + P.RATING_REQUEST_OVERHEAD_TOKENS
    return _full_price_usd(model, tokens_in, P.RATING_SCHEMA_CHECK_MAX_TOKENS)


def check_schema(out_dir: str | Path, method: Method, model: str, run_id: str, cap_usd: float | None = None,
                 execute: bool = False, client: Any = None) -> dict[str, Any]:
    """Ask the real API, once, whether it accepts the answer schema for ``model``.

    Without ``execute`` nothing is sent or written and ``ok`` is None. With it, ``cap_usd`` is
    required; a small ceiling is reserved in the ledger under ``run_id``, and one text-only request
    with ``RATING_SCHEMA_CHECK_MAX_TOKENS`` of output and the answer schema is sent directly (not
    batched). Any answer means the schema compiled (``ok`` True, cost at full price from the
    reported tokens); an error with status 400 whose message is about the schema means it was
    refused (``ok`` False, ``error`` its text, cost 0). Any other failure, such as the 400 the API gives
    at a spend limit (https://platform.claude.com/docs/en/api/errors), raises RaterError: the check was not made, nothing is recorded
    and the reservation stays. A check that was made is settled in the ledger and appended to
    ``ratings/schema_checks.jsonl``.
    """
    _check_model(model)
    _run_dir(out_dir, run_id)  # checks the run id
    done: dict[str, Any] = {"run_id": run_id, "model": model, "schema_sha256": schema_sha256(method),
                            "executed": False, "ok": None, "error": None, "cost_usd": 0.0}
    if not execute:
        return done
    if cap_usd is None:
        raise RaterError("a schema check is a paid request and needs --cap-usd, the most all runs in this "
                         "ledger may cost")
    if client is None:
        raise RaterError("a schema check needs an API client")
    ceiling = schema_check_ceiling_usd(method, model)
    ledger = _ledger(out_dir)
    ledger.reserve(run_id, ceiling, cap_usd, model=model, purpose="schema_check")
    try:
        response = client.messages.create(
            model=model, max_tokens=P.RATING_SCHEMA_CHECK_MAX_TOKENS,
            messages=[{"role": "user", "content": SCHEMA_CHECK_TEXT}],
            output_config={"format": {"type": "json_schema", "schema": answer_schema(method)}})
    except Exception as e:  # noqa: BLE001 - sorted into refused (400, about the schema) and not made
        about_schema = any(word in str(e).lower() for word in SCHEMA_WORDS)
        if getattr(e, "status_code", None) != 400 or not about_schema:
            raise RaterError(f"the schema check for {model} could not be made: {e}") from e
        done.update(executed=True, ok=False, error=str(e), cost_usd=0.0)
    else:
        usage = response.usage
        cost = _full_price_usd(model, int(usage.input_tokens), int(usage.output_tokens))
        done.update(executed=True, ok=True, error=None, cost_usd=cost)
    ledger.settle(run_id, done["cost_usd"], schema_check=done["ok"])
    path = _checks_path(out_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(done) + "\n")
    return done


def schema_checked(out_dir: str | Path, method: Method, model: str) -> bool:
    """True when the latest recorded schema check for ``model`` passed and was made on the present schema."""
    path = _checks_path(out_dir)
    if not path.exists():
        return False
    latest = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            entry = json.loads(line)
            if entry.get("model") == model:
                latest = entry
    return bool(latest and latest.get("ok") is True and latest.get("schema_sha256") == schema_sha256(method))


def main(argv: list[str]) -> int:
    """``python -m condition rate MANIFEST --model M --run-id R``: a dry run unless ``--execute`` is given."""
    import argparse
    import csv
    import sys

    from condition import frames, pilot, reference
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
    ap.add_argument("--check-schema", action="store_true",
                    help="ask the API once, text only, whether it accepts the answer schema for --model; "
                         "a paid run needs a passed check")
    a = ap.parse_args(argv)
    try:
        if a.execute and a.collect:
            raise RaterError("give --execute or --collect, not both")
        if a.check_schema and (a.collect or a.sections or a.pilot is not None):
            raise RaterError("--check-schema takes only --model, --run-id, --cap-usd and --execute")
        if a.execute and a.cap_usd is None:
            raise RaterError("--execute needs --cap-usd, the most all runs in this survey's ledger may cost")
        _check_model(a.model)
        m = load_manifest(a.manifest)
        method = load_method()
        prompt = render_prompt(method)
        if a.check_schema:
            client = None
            if a.execute:
                import anthropic  # the key comes from the environment, never from a file
                client = anthropic.Anthropic()
            done = check_schema(m.out_dir, method, a.model, a.run_id, a.cap_usd, a.execute, client)
            if not done["executed"]:
                print(f"[rate] {a.run_id}: schema check for {a.model} (schema {done['schema_sha256'][:12]}), "
                      "DRY RUN, nothing sent")
                return 0
            if not done["ok"]:
                print(f"ERROR: the API refused the answer schema for {a.model}: {done['error']}", file=sys.stderr)
                return 1
            print(f"[rate] {a.run_id}: the answer schema was accepted by {a.model} "
                  f"(schema {done['schema_sha256'][:12]}), ${done['cost_usd']:.4f}")
            return 0
        if a.execute and not schema_checked(m.out_dir, method, a.model):
            raise RaterError(f"no passed schema check for {a.model} on the present answer schema; run "
                             f"rate --check-schema --model {a.model} --run-id <new id> --cap-usd X --execute first")
        client = None
        if a.execute or a.collect:
            import anthropic  # the key comes from the environment, never from a file
            client = anthropic.Anthropic()
        if a.collect:
            done = collect(m.out_dir, method, prompt, a.run_id, client)
            if done is None:
                print(f"[rate] {a.run_id}: still running")
            else:
                kinds = ", ".join(f"{k} {v}" for k, v in sorted(done["failures"].items())) or "none"
                print(f"[rate] {a.run_id}: {done['rated']} rated, {done['failed']} failed (by kind: {kinds}), "
                      f"${done['cost_usd']:.2f}; largest output {done['max_output_tokens']} tokens "
                      f"({done['max_output_tokens_rated']} among rated) of {P.RATING_MAX_TOKENS} allowed")
            return 0
        chosen = [s.strip() for s in a.sections.split(",") if s.strip()] if a.sections else None
        if a.pilot is not None:
            with open(m.out_dir / "section_frames.csv", newline="", encoding="utf-8") as f:
                chosen = pilot.pick_sections(list(csv.DictReader(f)), a.pilot)
        job_list, empty = jobs(frames.read_frames_csv(m.out_dir / "frames.csv"),
                               m.section_length_m, m.frame_spacing_m, chosen,
                               reference.load_centreline(m.out_dir / "centreline.json").length_m)
        record = run(m.out_dir, method, prompt, job_list, a.model, a.run_id, a.cap_usd, a.execute, client)
        n = len(record["batches"])
        plan = f"{n} batch" if n == 1 else f"{n} batches"
        sent = "sent" if record["executed"] else "DRY RUN, nothing sent"
        print(f"[rate] {a.run_id}: {record['requests']} requests to {a.model}, {record['frames']} frames, "
              f"{record['batch_bytes'] / 1e6:.0f} MB in {plan}, at most ${record['cost_ceiling_usd']:.2f} at the "
              f"batch price; {len(empty)} section passes have no usable frame; {sent}")
    except (RaterError, ValueError, RuntimeError, FileNotFoundError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0
