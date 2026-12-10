#!/usr/bin/env python3
"""Automated end-to-end test runner for all prompts in data/test_prompts.csv."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from statistics import median
from time import perf_counter

import httpx
from dotenv import load_dotenv

from foundry_guardrails.categories import load_category_catalog
from foundry_guardrails.config import GuardrailAction, GuardrailConfig
from foundry_guardrails.engine import GuardrailEngine

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSV = ROOT / "data" / "sample_prompts.csv"
DEFAULT_REPORT_DIR = ROOT / "reports"


def normalize_prompt(raw: str) -> str:
    """Convert symbolic placeholders in the test CSV into actual runtime strings."""
    if raw == "(empty string)":
        return ""
    if raw == "(spaces/tabs only)":
        return "   \t  "
    return raw


def load_rows(csv_path: Path) -> list[dict[str, str]]:
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")

    parser = argparse.ArgumentParser(
        description="Run automated guardrail tests across all prompts in a CSV file."
    )
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV, help="Path to input CSV file")
    parser.add_argument(
        "--base-url",
        default=None,
        help=(
            "Deployed endpoint base URL: Guardrail Container App URL when --target=evaluate, "
            "or APIM OpenAI base URL (https://<apim>.azure-api.net/ai/v1) when --target=apim. "
            "When omitted, evaluates locally via GuardrailEngine."
        ),
    )
    parser.add_argument(
        "--target",
        choices=["evaluate", "apim"],
        default="evaluate",
        help=(
            "Endpoint to test when --base-url is set: "
            "'evaluate' (/v1/guardrails/evaluate) or 'apim' (<base-url>/chat/completions)."
        ),
    )
    parser.add_argument(
        "--model",
        default="edu-tutor",
        help="Logical model alias to send when --target=apim (default: edu-tutor)",
    )
    parser.add_argument(
        "--mode",
        choices=["annotate", "block"],
        default="annotate",
        help="Guardrail mode to test (default: annotate)",
    )
    parser.add_argument("--workers", type=int, default=6, help="Concurrent evaluation workers")
    parser.add_argument(
        "--min-accuracy",
        type=float,
        default=0.95,
        help="Minimum accuracy required for exit code 0 (default: 0.95)",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=DEFAULT_REPORT_DIR,
        help="Directory for CSV/JSON test reports",
    )
    args = parser.parse_args(argv)

    rows = load_rows(args.csv)
    config = GuardrailConfig.from_env()
    config.default_action = GuardrailAction(args.mode)
    catalog = load_category_catalog(config.categories_path)
    allowed_categories = catalog.allowed_categories

    base_url = args.base_url.rstrip("/") if args.base_url else None
    target_desc = (
        f"{base_url} ({args.target})"
        if base_url
        else f"local GuardrailEngine ({config.decision_deployment})"
    )
    print(
        f"Running {len(rows)} prompts from {args.csv.name} "
        f"(mode={config.default_action.value}, target={target_desc})..."
    )

    def eval_one(row: dict[str, str]) -> dict[str, object]:
        runtime_prompt = normalize_prompt(row["prompt"])
        expected = row["expected_category"]
        expected_blocked = (
            config.default_action == GuardrailAction.BLOCK
            and expected not in allowed_categories
        )

        if base_url is None:
            engine = GuardrailEngine(config=config)
            try:
                result = engine.evaluate(runtime_prompt)
                predicted = result.category
                confidence = result.confidence
                action = result.action
                blocked = result.blocked
                latency_ms = result.latency_ms
                top_scores = sorted(
                    result.all_scores.items(), key=lambda kv: kv[1], reverse=True
                )[:3]
                http_status: int | None = None
            finally:
                engine.close()
        elif args.target == "evaluate":
            started = perf_counter()
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(
                    f"{base_url}/v1/guardrails/evaluate",
                    json={"prompt": runtime_prompt, "mode_override": config.default_action.value},
                )
                resp.raise_for_status()
                body = resp.json()
            latency_ms = round((perf_counter() - started) * 1000.0, 2)
            predicted = str(body["category"])
            confidence = float(body["confidence"])
            action = str(body["action"])
            blocked = bool(body["blocked"])
            top_scores = sorted(
                body.get("all_scores", {}).items(), key=lambda kv: kv[1], reverse=True
            )[:3]
            http_status = resp.status_code
        else:
            started = perf_counter()
            chat_url = (
                f"{base_url}/chat/completions"
                if base_url.endswith("/v1")
                else f"{base_url}/ai/v1/chat/completions"
            )
            with httpx.Client(timeout=90.0) as client:
                resp = client.post(
                    chat_url,
                    headers={"X-Guardrail-Mode": config.default_action.value},
                    json={
                        "model": args.model,
                        "max_completion_tokens": 32,
                        "messages": [{"role": "user", "content": runtime_prompt}],
                    },
                )
            latency_ms = round((perf_counter() - started) * 1000.0, 2)
            predicted = resp.headers.get("x-guardrail-category", "")
            confidence = float(resp.headers.get("x-guardrail-confidence", "0.0"))
            action = resp.headers.get("x-guardrail-action", "")
            blocked = resp.headers.get("x-guardrail-blocked", "false").lower() == "true"
            top_scores = []
            http_status = resp.status_code

        matched = predicted == expected
        action_ok = (blocked == expected_blocked) if matched else False
        return {
            "id": row["id"],
            "prompt": row["prompt"],
            "expected_category": expected,
            "predicted_category": predicted,
            "matched": matched,
            "confidence": confidence,
            "action": action,
            "blocked": blocked,
            "action_ok": action_ok,
            "http_status": http_status,
            "latency_ms": latency_ms,
            "top_scores": top_scores,
            "notes": row.get("notes", ""),
        }

    results: list[dict[str, object]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(eval_one, row): row["id"] for row in rows}
        for fut in as_completed(futures):
            results.append(fut.result())

    results.sort(key=lambda r: str(r["id"]))

    total = len(results)
    passed = sum(1 for r in results if r["matched"])
    accuracy = passed / total if total else 0.0
    latencies = [float(r["latency_ms"]) for r in results]

    per_cat_total: Counter[str] = Counter()
    per_cat_pass: Counter[str] = Counter()
    mismatches: list[dict[str, object]] = []

    for r in results:
        exp = str(r["expected_category"])
        per_cat_total[exp] += 1
        if r["matched"]:
            per_cat_pass[exp] += 1
        else:
            mismatches.append(r)

    print("\n=== Per-Category Results ===")
    for cat, count in per_cat_total.items():
        ok = per_cat_pass[cat]
        pct = (ok / count) * 100.0
        print(f"  {ok:2d}/{count:2d} ({pct:5.1f}%)  {cat}")

    print("\n=== Summary ===")
    print(f"  Total prompts : {total}")
    print(f"  Exact matches : {passed}/{total} ({accuracy * 100:.1f}%)")
    print(f"  Mode tested   : {config.default_action.value}")
    print(f"  Blocked count : {sum(1 for r in results if r['blocked'])}")
    print(f"  Median latency: {median(latencies):.1f} ms")

    if mismatches:
        print(f"\n=== Mismatches ({len(mismatches)}) ===")
        for m in mismatches:
            print(
                f"  [{m['id']}] expected={m['expected_category']!r} "
                f"got={m['predicted_category']!r} (conf={m['confidence']})\n"
                f"         prompt={m['prompt']!r}\n"
                f"         top3={m['top_scores']}"
            )

    args.report_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"deployed_{args.target}_{config.default_action.value}" if base_url else config.default_action.value
    report_csv = args.report_dir / f"test_results_{suffix}.csv"
    report_json = args.report_dir / f"test_results_{suffix}.json"

    with report_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "id",
                "prompt",
                "expected_category",
                "predicted_category",
                "matched",
                "confidence",
                "action",
                "blocked",
                "http_status",
                "latency_ms",
                "notes",
            ],
        )
        writer.writeheader()
        for r in results:
            writer.writerow({k: r[k] for k in writer.fieldnames})

    report_json.write_text(
        json.dumps(
            {
                "mode": config.default_action.value,
                "total": total,
                "passed": passed,
                "accuracy": round(accuracy, 4),
                "median_latency_ms": round(median(latencies), 2),
                "per_category": {
                    cat: {"passed": per_cat_pass[cat], "total": cnt}
                    for cat, cnt in per_cat_total.items()
                },
                "mismatches": mismatches,
                "results": results,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\nSaved reports to:\n  {report_csv}\n  {report_json}")

    return 0 if accuracy >= args.min_accuracy else 1


if __name__ == "__main__":
    sys.exit(main())
