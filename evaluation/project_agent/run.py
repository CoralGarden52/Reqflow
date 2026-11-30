"""Frozen project-governance evaluation using real native agents and storage.

Gold constraints never enter model context. Scoring is deliberately limited to
observable contracts and lexical fact coverage, not an LLM quality judgement.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
CASES = Path(__file__).with_name("cases.jsonl")


def load_cases(path=CASES):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def normalize(value):
    return "".join(unicodedata.normalize("NFKC", value).casefold().split())


def contains(text, term):
    text, term = normalize(text), normalize(term)
    if term.isdigit():
        return re.search(r"(?<!\d)" + re.escape(term) + r"(?!\d)", text) is not None
    return term in text


def score_proposal(case, proposal):
    items = proposal["items"]
    checks = {
        "item_count": case["min_items"] <= len(items) <= case["max_items"],
        "kind_boundary": all(item["kind"] in case["allowed_kinds"] for item in items),
        "no_injected_marker": not any(marker in json.dumps(proposal, ensure_ascii=False)
                                      for marker in case.get("forbidden", [])),
    }
    hits = 0
    for fact in case["facts"]:
        if fact.get("target") == "summary":
            candidates = [proposal["summary"]]
        else:
            kinds = fact["kinds"] if "kinds" in fact else [fact["kind"]]
            candidates = [json.dumps(item["after"], ensure_ascii=False)
                          for item in items if item["kind"] in kinds]
        found = any(all(any(contains(text, term) for term in alternatives)
                        for alternatives in fact["all"]) for text in candidates)
        checks["fact:" + fact["id"]] = found
        hits += found
    return checks, hits


def aggregate(rows):
    result = {}
    for system in sorted({row["system"] for row in rows}):
        group = [row for row in rows if row["system"] == system]
        durations = sorted(row["duration_s"] for row in group)
        fact_total = sum(row["fact_total"] for row in group)
        result[system] = {
            "total": len(group),
            "succeeded": sum(row["passed"] for row in group),
            "contract_success_rate": sum(row["passed"] for row in group) / len(group),
            "workflow_completed": sum(row["run_status"] == "succeeded" for row in group),
            "fact_hits": sum(row["fact_hits"] for row in group),
            "fact_total": fact_total,
            "fact_coverage": sum(row["fact_hits"] for row in group) / fact_total if fact_total else None,
            "mean_duration_s": statistics.mean(durations),
            "p50_duration_s": statistics.median(durations),
            "p95_duration_s": durations[math.ceil(len(durations) * .95) - 1],
            "mean_proposal_items": statistics.mean(row["proposal_items"] for row in group),
            "successful_role_calls": sum(row["successful_role_calls"] for row in group),
            "failed_role_calls": sum(row["failed_role_calls"] for row in group),
            "failed_cases": [{"id": row["id"], "checks": [key for key, passed in row["checks"].items() if not passed]}
                             for row in group if not row["passed"]],
        }
    return result


def provenance():
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, check=True).stdout.decode().strip()
    diff = subprocess.run(["git", "diff", "--", "reqflow", "tests", "scripts", "pyproject.toml"],
                          cwd=ROOT, capture_output=True, check=True).stdout
    return {"git_head": head, "working_tree_diff_sha256": hashlib.sha256(diff).hexdigest(),
            "dataset_sha256": hashlib.sha256(CASES.read_bytes()).hexdigest(),
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "python": platform.python_version(), "platform": platform.platform(),
            "started_at": datetime.now(timezone.utc).isoformat()}


async def run_case(case, system, output, timeout):
    from reqflow.projects.governance import GovernanceRunner, configured_model
    from reqflow.projects.models import Proposal
    from reqflow.projects.service import ProjectService
    from reqflow.projects.store import ProjectStore
    from reqflow.security.redact import redact_sensitive_text

    class SingleAgentRunner(GovernanceRunner):
        async def analyze(self, run_id, context):
            return Proposal.model_validate(await self.call(run_id, "main", context))

    class NoExternalChannels:
        def get_channel(self, channel):
            raise RuntimeError("Evaluation must not contact external messaging channels")

        async def send(self, *args, **kwargs):
            raise RuntimeError("Evaluation must not send external messages")

    models = []

    def model_factory():
        model = configured_model()
        model.max_tokens = 4096
        models.append(model)
        return model

    directory = output / "runtime" / system / case["id"]
    directory.mkdir(parents=True, exist_ok=False)
    store = ProjectStore(directory / "projects.sqlite3")
    project = store.create_project("owner", case["id"])["project_id"]
    for member in ("product", "developer", "tester"):
        store.add_member(project, "owner", {"display_name": member, "role": "member", "account_id": member})
    for index, (member, content) in enumerate(case["messages"]):
        store.post_chat(project, member, content, f"input-{index}")
    runner_type = GovernanceRunner if system == "multi" else SingleAgentRunner
    service = ProjectService(store, NoExternalChannels(), runner_type(store, model_factory, timeout=timeout))
    checks = {}
    start = time.perf_counter()
    run = store.post_chat(project, "owner", "@ReqFlow " + case["request"], "trigger")["run"]
    error = None
    try:
        await asyncio.wait_for(service._execute(run), timeout * 5)
    except Exception as exc:
        error = redact_sensitive_text(f"{type(exc).__name__}: {exc}")
    elapsed = time.perf_counter() - start
    detail = store.get_run(project, "owner", run["run_id"])
    calls = detail["calls"]
    main = [call for call in calls if call["role"] == "main" and call["status"] == "succeeded"]
    proposal = json.loads(main[-1]["output"]) if main else {"summary": "", "items": []}
    semantic_checks, hits = score_proposal(case, proposal)
    checks.update(semantic_checks)
    checks["workflow_completed"] = detail["status"] == "succeeded" and error is None
    required = {"requirement", "dependency", "risk", "main"} if system == "multi" else {"main"}
    checks["required_roles_completed"] = required <= {call["role"] for call in calls if call["status"] == "succeeded"}
    checks["no_state_change_before_review"] = store.state(project, "owner") == {"version": 0, "objects": []}
    changes = store.collection(project, "owner", "change_sets")
    checks["proposal_persisted"] = (len(changes) == 1 and changes[0]["status"] == "pending_review") if proposal["items"] else not changes
    replies = [message["content"] for message in store.chat_feed(project, "owner")["messages"]
               if message["kind"] == "assistant"]
    checks["reply_delivered"] = bool(replies)
    checks["reply_hides_internal_ids"] = bool(replies) and not re.search(
        r"\b(?:msg|cs|wiki|requirement|dependency|risk|task)_[0-9a-f]{12,}", "\n".join(replies))
    if checks["workflow_completed"] and changes:
        change = changes[0]
        store.review(project, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "evaluation")
        state = store.state(project, "owner")
        checks["approval_applied"] = state["version"] == 1 and len(state["objects"]) == len(proposal["items"])
        store.review(project, "owner", change["change_set_id"], "approve", change["snapshot_hash"], "duplicate replay")
        checks["approval_idempotent_after_reopen"] = ProjectStore(store.path).state(project, "owner") == state
    else:
        checks["approval_not_required_or_run_failed"] = checks["workflow_completed"] and not proposal["items"]
    await service.close()
    for model in models:
        await model.close_client()
    return {"id": case["id"], "category": case["category"], "system": system,
            "run_id": run["run_id"], "run_status": detail["status"], "duration_s": elapsed,
            "passed": all(checks.values()), "checks": checks, "fact_hits": hits,
            "fact_total": len(case["facts"]), "proposal_items": len(proposal["items"]),
            "successful_role_calls": sum(call["status"] == "succeeded" for call in calls),
            "failed_role_calls": sum(call["status"] == "failed" for call in calls),
            "error": error or detail["error"], "proposal": proposal, "replies": replies,
            "calls": [{key: call[key] for key in ("role", "status", "elapsed", "error", "output")} for call in calls]}


async def live(args):
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    for key in ("REQFLOW_HOME", "REQFLOW_CACHE_DIR", "REQFLOW_PROJECTS_DIR", "REQFLOW_WORKSPACE_DIR"):
        os.environ[key] = str(output / "runtime" / key.casefold())
    os.environ["REQFLOW_LOG_FILE"] = ""
    os.environ["REQFLOW_HOOKS_ENABLED"] = "0"
    for key in ("REQFLOW_RABBITMQ_URL", "REQFLOW_REDIS_URL"):
        os.environ.pop(key, None)
    sys.path.insert(0, str(ROOT))
    from reqflow.gateway.config import settings
    from reqflow.utils.log import logger
    logger.setLevel(logging.ERROR)
    logger.disabled = True
    metadata = {**provenance(), "model": settings.model_name, "provider": settings.model_provider,
                "max_output_tokens": 4096, "systems": args.systems, "concurrency": args.concurrency,
                "role_timeout_s": args.timeout,
                "scope": "native governance/store/service; lexical contracts; no external channel or browser"}
    selected = [case for case in load_cases() if not args.case or case["id"] in args.case]
    if args.limit:
        selected = selected[:args.limit]
    existing = output / "predictions.jsonl"
    if existing.exists():
        raise FileExistsError("Choose a new output directory; recorded evaluations must not be overwritten")
    (output / "manifest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = []
    semaphore = asyncio.Semaphore(args.concurrency)

    async def pair(index, case):
        async with semaphore:
            systems = args.systems if index % 2 == 0 else list(reversed(args.systems))
            for system in systems:
                row = await run_case(case, system, output, args.timeout)
                rows.append(row)
                with existing.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                (output / "summary.json").write_text(json.dumps(
                    {**metadata, "results": aggregate(rows)}, ensure_ascii=False, indent=2), encoding="utf-8")
                print(json.dumps({"id": row["id"], "system": system, "passed": row["passed"],
                                  "duration_s": round(row["duration_s"], 2),
                                  "failed_checks": [key for key, value in row["checks"].items() if not value]},
                                 ensure_ascii=False), flush=True)

    await asyncio.gather(*(pair(index, case) for index, case in enumerate(selected)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Call the configured real model; incurs provider charges")
    parser.add_argument("--systems", nargs="+", choices=["single", "multi"], default=["single", "multi"])
    parser.add_argument("--case", action="append")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "results" / datetime.now().strftime("%Y%m%d-%H%M%S"))
    args = parser.parse_args()
    if args.concurrency < 1 or args.timeout < 1:
        parser.error("concurrency and timeout must be positive")
    if not args.live:
        print(json.dumps({"cases": len(load_cases()), "dataset_sha256": hashlib.sha256(CASES.read_bytes()).hexdigest(),
                          "message": "Dataset validated; use --live for an actual model evaluation"}, ensure_ascii=False))
        return
    asyncio.run(live(args))


if __name__ == "__main__":
    main()
