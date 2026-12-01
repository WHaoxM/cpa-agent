"""CLI entrypoint (`cpa-eval`) for running Suite A / Suite B with pass@k, pass^k & HealthBench scores."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from runners.agent_bridge import EvalSuiteRunner, load_suite_yaml

EVALS_ROOT = Path(__file__).resolve().parent
DATASETS_DIR = EVALS_ROOT / "datasets"


def _output_dir() -> Path:
    raw = os.environ.get("CPA_EVAL_OUTPUT_DIR", "").strip()
    target = Path(raw).expanduser() if raw else (Path.home() / ".cpa-evals" / "reports")
    target.mkdir(parents=True, exist_ok=True)
    return target


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="cpa-eval", description="CPA-Agent Three-Layer Eval CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="List available evaluation suites and cases")

    p_run = sub.add_parser("run", help="Run evaluation suites across k independent trials")
    p_run.add_argument("--suite", default="all", choices=["a", "b", "all"])
    p_run.add_argument("--k", type=int, default=1, help="Number of independent trials per case (for pass@k & pass^k)")

    args = parser.parse_args(argv)

    if args.cmd == "list":
        for name in ("suite_a_os_regression.yaml", "suite_b_career_rubric.yaml"):
            data = load_suite_yaml(DATASETS_DIR / name)
            print(f"[{data.get('suite')}] {data.get('description')}")
            for c in data.get("cases") or []:
                print(f"  - {c['id']} ({c.get('tier')}): {c.get('title')}")
        return

    runner = EvalSuiteRunner()
    all_results = []
    if args.suite in ("a", "all"):
        all_results.extend(
            asyncio.run(
                runner.run_suite(
                    DATASETS_DIR / "suite_a_os_regression.yaml",
                    k=args.k,
                    mount_intel_mcp=False,
                )
            )
        )
    if args.suite in ("b", "all"):
        all_results.extend(
            asyncio.run(
                runner.run_suite(
                    DATASETS_DIR / "suite_b_career_rubric.yaml",
                    k=args.k,
                    mount_intel_mcp=True,
                )
            )
        )

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "k": args.k,
        "total_cases": len(all_results),
        "cases_pass_power_k_100pct": sum(1 for r in all_results if r.pass_power_k == 1.0),
        "results": [r.model_dump(mode="json") for r in all_results],
    }
    out_file = _output_dir() / f"run_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({**report, "saved_report": str(out_file)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
