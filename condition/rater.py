"""Ask a model to rate sections: requests, the cost ceiling, the batch, and rows from the results."""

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

MEDIA = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


class RaterError(ValueError):
    """A rating request cannot be built or run as asked."""


def image_tokens(width: int, height: int) -> int:
    """Visual tokens of an image sent as it is: one per 28 x 28 px patch."""
    return math.ceil(width / P.RATING_IMAGE_PATCH_PX) * math.ceil(height / P.RATING_IMAGE_PATCH_PX)


def jobs(rows: list[dict], section_length_m: float, spacing_m: float, sections: list[str] | None = None) -> tuple[list[dict], list[dict]]:
    """Group frames.csv rows into one job per pass and section. Returns (jobs, sections with no usable frame)."""
    groups: dict[tuple[str, int], list[dict]] = {}
    for r in rows:
        if sections is None or r["section_id"] in sections:
            groups.setdefault((r["pass_id"], int(r["section_index"])), []).append(r)
    out, empty = [], []
    for (pass_id, index), rs in sorted(groups.items()):
        usable = sorted((r for r in rs if r["status"] == "ok" and not r.get("flags")), key=lambda r: float(r["target_chainage_m"]))
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", pass_id):
            raise RaterError(f"pass id {pass_id!r} cannot be used in a batch: letters, digits, - and _ only")
        base = {"custom_id": f"{pass_id}-{index}", "pass_id": pass_id, "section_id": rs[0]["section_id"],
                "chainage_start_m": index * section_length_m, "chainage_end_m": (index + 1) * section_length_m,
                "spacing_m": spacing_m, "targets": len(rs)}
        if not usable:
            empty.append(base)
            continue
        if len(usable) > P.RATING_MAX_IMAGES:
            raise RaterError(f"{base['custom_id']}: {len(usable)} frames; at most {P.RATING_MAX_IMAGES} go in one request")
        base["frames"] = [{"view_path": r["view_path"], "view_sha256": r["view_sha256"], "width": int(r["view_width"]),
                           "height": int(r["view_height"]), "target_chainage_m": float(r["target_chainage_m"])} for r in usable]
        out.append(base)
    return out, empty


def build_request(method: Method, prompt: Prompt, job: dict, model: str, root: str | Path) -> dict[str, Any]:
    """The Messages parameters for one job. Image files are sent byte for byte, never resized."""
    if model not in P.RATING_MODELS:
        raise RaterError(f"{model} is not a rating model: only models that take a frame without resizing it are listed")
    content: list[dict] = []
    for n, f in enumerate(job["frames"], start=1):
        if max(f["width"], f["height"]) > P.RATING_IMAGE_MAX_LONG_EDGE_PX or image_tokens(f["width"], f["height"]) > P.RATING_IMAGE_MAX_TOKENS:
            raise RaterError(f"{f['view_path']} is {f['width']}x{f['height']}: the model would resize it. Send a pixel slice instead.")
        path = Path(root) / f["view_path"]
        if path.suffix.lower() not in MEDIA:
            raise RaterError(f"{path.name}: unknown image type")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != f["view_sha256"]:
            raise RaterError(f"{f['view_path']} does not match the hash recorded for it")
        content.append({"type": "text", "text": f"Frame {n}"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": MEDIA[path.suffix.lower()],
                                                    "data": base64.standard_b64encode(data).decode("ascii")},
                        "transformations": {"oversized_image": "error"}})
    content.append({"type": "text", "text": f"These are frames 1 to {len(job['frames'])} of one section. Rate the section."})
    return {"model": model, "max_tokens": P.RATING_MAX_TOKENS, "system": prompt.text,
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": P.RATING_EFFORT, "format": {"type": "json_schema", "schema": answer_schema(method)}}}


def cost_ceiling_usd(prompt: Prompt, job_list: list[dict], model: str, batch: bool = True) -> float:
    """The most the jobs can cost: every input token counted high and every output token used."""
    price = P.RATING_MODELS[model]
    factor = P.RATING_BATCH_PRICE_FACTOR if batch else 1.0
    text = math.ceil(len(prompt.text) / P.RATING_TEXT_CHARS_PER_TOKEN) + P.RATING_SCHEMA_OVERHEAD_TOKENS
    total = 0.0
    for job in job_list:
        tokens_in = text + sum(image_tokens(f["width"], f["height"]) + 20 for f in job["frames"])
        total += (tokens_in * price["input"] + P.RATING_MAX_TOKENS * price["output"]) / 1e6
    return total * factor


def actual_cost_usd(model: str, input_tokens: int, output_tokens: int, batch: bool = True) -> float:
    """Cost of the tokens a result reports."""
    price = P.RATING_MODELS[model]
    return (input_tokens * price["input"] + output_tokens * price["output"]) / 1e6 * (P.RATING_BATCH_PRICE_FACTOR if batch else 1.0)


def _meta(job: dict, model: str, prompt: Prompt) -> dict:
    return {"section_id": job["section_id"], "pass_id": job["pass_id"], "chainage_start_m": job["chainage_start_m"],
            "chainage_end_m": job["chainage_end_m"], "frame_chainages_m": [f["target_chainage_m"] for f in job["frames"]],
            "spacing_m": job["spacing_m"], "model": model, "prompt_version": prompt.version,
            "image_sha256": [f["view_sha256"] for f in job["frames"]]}


def _failed(job: dict, model: str, prompt: Prompt, method: Method, run_id: str, failure: str, detail: str, raw: str | None = None) -> dict:
    return {"status": "failed", "failure": failure, "detail": detail, "raw": raw, "run_id": run_id,
            "custom_id": job["custom_id"], "section_id": job["section_id"], "pass_id": job["pass_id"],
            "model": model, "prompt_version": prompt.version, "prompt_sha256": prompt.sha256,
            "method_id": method.id, "method_version": method.version, "method_sha256": method.sha256,
            "image_sha256": [f["view_sha256"] for f in job.get("frames", [])]}


def row_from_result(method: Method, prompt: Prompt, job: dict, model: str, run_id: str, result: Any) -> dict:
    """One ratings row from one batch result. A result that cannot be used becomes a failed row, never a default."""
    kind = result.result.type
    if kind != "succeeded":
        detail = ""
        if kind == "errored":
            err = getattr(getattr(result.result, "error", None), "error", None)
            detail = f"{getattr(err, 'type', '')}: {getattr(err, 'message', '')}"
        return _failed(job, model, prompt, method, run_id, kind, detail)
    msg = result.result.message
    usage = {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}
    extra = {"usage": usage, "cost_usd": actual_cost_usd(model, **usage), "stop_reason": msg.stop_reason}
    text = next((b.text for b in msg.content if b.type == "text"), "")
    if msg.stop_reason != "end_turn":
        return {**_failed(job, model, prompt, method, run_id, msg.stop_reason, "the model did not finish an answer", text), **extra}
    try:
        answer = json.loads(text)
    except json.JSONDecodeError as e:
        return {**_failed(job, model, prompt, method, run_id, "invalid_json", str(e), text), **extra}
    try:
        row = rating.section_rating(method, answer, _meta(job, model, prompt))
    except AnswerError as e:
        return {**_failed(job, model, prompt, method, run_id, "invalid_answer", str(e), text), **extra}
    return {"status": "rated", "run_id": run_id, "custom_id": job["custom_id"], "prompt_sha256": prompt.sha256,
            "answer": answer, **row, **extra}


def run(out_dir: str | Path, method: Method, prompt: Prompt, job_list: list[dict], model: str, run_id: str,
        cap_usd: float | None = None, execute: bool = False, client: Any = None) -> dict:
    """Plan a rating run and, only with execute, submit it as one batch. Returns the run record."""
    out_dir = Path(out_dir)
    run_dir = out_dir / "ratings" / run_id
    if (run_dir / "run.json").exists() and json.loads((run_dir / "run.json").read_text())["batch_id"]:
        raise RaterError(f"run {run_id} was already submitted; collect it or choose another run id")
    if len({j["custom_id"] for j in job_list}) != len(job_list) or not job_list:
        raise RaterError("a run needs at least one job and no job twice")
    ceiling = cost_ceiling_usd(prompt, job_list, model)
    record = {"run_id": run_id, "model": model, "prompt_version": prompt.version, "prompt_sha256": prompt.sha256,
              "method_id": method.id, "method_version": method.version, "method_sha256": method.sha256,
              "requests": len(job_list), "cost_ceiling_usd": round(ceiling, 4), "cap_usd": cap_usd,
              "executed": False, "batch_id": None, "jobs": job_list}
    if model not in P.RATING_MODELS:
        raise RaterError(f"{model} is not a rating model")
    if execute:
        if cap_usd is None:
            raise RaterError("a paid run needs a cap in US dollars")
        if client is None:
            raise RaterError("a paid run needs an API client")
        requests = [{"custom_id": j["custom_id"], "params": build_request(method, prompt, j, model, out_dir)} for j in job_list]
        Ledger(out_dir / "ratings" / "ledger.jsonl").reserve(run_id, ceiling, cap_usd, model=model, requests=len(job_list))
        batch = client.messages.batches.create(requests=requests)
        record.update(executed=True, batch_id=batch.id)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "run.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def collect(out_dir: str | Path, method: Method, prompt: Prompt, run_id: str, client: Any) -> dict | None:
    """Fetch a finished batch, write ratings.jsonl and settle the ledger. None while the batch is running."""
    out_dir = Path(out_dir)
    run_dir = out_dir / "ratings" / run_id
    record = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    if not record["batch_id"]:
        raise RaterError(f"run {run_id} was a dry run; there is nothing to collect")
    if (run_dir / "ratings.jsonl").exists():
        raise RaterError(f"run {run_id} was already collected")
    if prompt.sha256 != record["prompt_sha256"] or method.sha256 != record["method_sha256"]:
        raise RaterError("the prompt or the method file changed since the run was submitted")
    if client.messages.batches.retrieve(record["batch_id"]).processing_status != "ended":
        return None
    by_id = {j["custom_id"]: j for j in record["jobs"]}
    rows = {r.custom_id: row_from_result(method, prompt, by_id[r.custom_id], record["model"], run_id, r)
            for r in client.messages.batches.results(record["batch_id"])}
    for cid, job in by_id.items():
        rows.setdefault(cid, _failed(job, record["model"], prompt, method, run_id, "no_result", "the batch returned nothing for this request"))
    ordered = [rows[cid] for cid in by_id]
    with open(run_dir / "ratings.jsonl", "w", encoding="utf-8") as f:
        for r in ordered:
            f.write(json.dumps(r) + "\n")
    cost = sum(r.get("cost_usd", 0.0) for r in ordered)
    Ledger(out_dir / "ratings" / "ledger.jsonl").settle(run_id, cost, rated=sum(r["status"] == "rated" for r in ordered),
                                                        failed=sum(r["status"] == "failed" for r in ordered))
    return {"run_id": run_id, "rated": sum(r["status"] == "rated" for r in ordered),
            "failed": sum(r["status"] == "failed" for r in ordered), "cost_usd": round(cost, 4)}


def main(argv: list[str]) -> int:
    """``python -m condition rate``: plan a rating run, and submit or collect it only when told to."""
    import argparse
    import csv
    import sys

    from condition import frames, pilot
    from condition.manifest import load_manifest
    from condition.method import load_method, render_prompt

    ap = argparse.ArgumentParser(prog="python -m condition rate",
                                 description="Rate sections with a model. A dry run unless --execute is given.")
    ap.add_argument("manifest")
    ap.add_argument("--model", required=True, choices=sorted(P.RATING_MODELS))
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--sections", help="section ids, comma separated")
    ap.add_argument("--pilot", type=int, help="take this many sections spread along the road")
    ap.add_argument("--cap-usd", type=float, help="the most all runs in this survey's ledger may cost; needed with --execute")
    ap.add_argument("--execute", action="store_true", help="submit the batch; this spends money")
    ap.add_argument("--collect", action="store_true", help="fetch the results of a submitted run")
    a = ap.parse_args(argv)
    try:
        m = load_manifest(a.manifest)
        method = load_method()
        prompt = render_prompt(method)
        if a.execute and a.cap_usd is None:
            raise RaterError("--execute needs --cap-usd")
        client = None
        if a.execute or a.collect:
            import anthropic
            client = anthropic.Anthropic()
        if a.collect:
            done = collect(m.out_dir, method, prompt, a.run_id, client)
            print(f"[rate] {a.run_id}: " + ("still running" if done is None else json.dumps(done)))
            return 0
        chosen = a.sections.split(",") if a.sections else None
        if a.pilot:
            with open(m.out_dir / "section_frames.csv", newline="") as f:
                chosen = pilot.pick_sections(list(csv.DictReader(f)), a.pilot)
        job_list, empty = jobs(frames.read_frames_csv(m.out_dir / "frames.csv"), m.section_length_m, m.frame_spacing_m, chosen)
        record = run(m.out_dir, method, prompt, job_list, a.model, a.run_id, a.cap_usd, a.execute, client)
        what = f"submitted as {record['batch_id']}" if record["executed"] else "DRY RUN, nothing sent"
        print(f"[rate] {a.run_id}: {record['requests']} requests to {a.model}, at most ${record['cost_ceiling_usd']:.2f} by batch; "
              f"{len(empty)} section passes have no usable frame; {what}")
    except (RaterError, ValueError, FileNotFoundError, RuntimeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0
