"""CLI entrypoint for PatchPilot (`python -m patchpilot`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .nebius_client import DEFAULT_MODEL, load_dotenv
from .orchestrator import run_repair
from .web import serve


def cmd_run(args: argparse.Namespace) -> int:
    res = run_repair(
        repo_path=args.repo,
        issue=args.issue,
        test_cmd=args.test_cmd,
        model=args.model,
        max_iters=args.max_iters,
        demo=args.demo,
        save_dir=args.out,
    )
    print(f"\n=== PatchPilot Run: {res.run_id} ===")
    print(f"Mode:       {res.mode} | Model: {res.model}")
    print(f"Status:     {'VERIFIED PASS' if res.verified else 'FAILED'} in {res.iterations_used} iteration(s)")
    print(f"Tokens:     {res.ledger['total_tokens']} | Est. Cost: ${res.ledger['estimated_cost_usd']:.6f}")
    if res.output_dir:
        print(f"Artifacts:  {res.output_dir}")
    print("\n--- Unified Diff ---")
    print(res.diff or "(none)")
    return 0 if res.verified else 1


def cmd_bench(args: argparse.Namespace) -> int:
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    rows = []
    for m in models:
        r = run_repair(
            repo_path=args.repo,
            issue=args.issue,
            test_cmd=args.test_cmd,
            model=m,
            max_iters=args.max_iters,
            demo=args.demo,
            save_dir=args.out,
        )
        rows.append(
            {
                "model": m,
                "verified": r.verified,
                "iterations": r.iterations_used,
                "total_tokens": r.ledger["total_tokens"],
                "latency_ms": r.ledger["total_latency_ms"],
                "cost_usd": r.ledger["estimated_cost_usd"],
            }
        )
    print(json.dumps(rows, indent=2))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    serve(host=args.host, port=args.port, default_repo=args.repo)
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(
        prog="patchpilot",
        description="Autonomous multi-agent bug hunter & PR engineer for Nebius Token Factory.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run a single repair session in an isolated sandbox.")
    p_run.add_argument("--repo", required=True, help="Path to target repository.")
    p_run.add_argument("--issue", required=True, help="Bug description or failing requirement.")
    p_run.add_argument("--test-cmd", required=True, help="Test command to run inside sandbox.")
    p_run.add_argument("--model", default=DEFAULT_MODEL, help="Nebius Token Factory model ID.")
    p_run.add_argument("--max-iters", type=int, default=3)
    p_run.add_argument("--demo", action="store_true", help="Run deterministic offline self-repair demo.")
    p_run.add_argument("--out", default=".patchpilot_runs", help="Directory to write diff/PR artifacts.")
    p_run.set_defaults(func=cmd_run)

    p_bench = sub.add_parser("bench", help="Benchmark multiple Nebius models on the same bug.")
    p_bench.add_argument("--repo", required=True)
    p_bench.add_argument("--issue", required=True)
    p_bench.add_argument("--test-cmd", required=True)
    p_bench.add_argument("--models", required=True, help="Comma-separated Nebius model IDs.")
    p_bench.add_argument("--max-iters", type=int, default=3)
    p_bench.add_argument("--demo", action="store_true")
    p_bench.add_argument("--out", default=".patchpilot_runs")
    p_bench.set_defaults(func=cmd_bench)

    p_srv = sub.add_parser("serve", help="Start the local live trace web console.")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument(
        "--repo",
        default=str(Path(__file__).resolve().parent.parent / "sample_buggy_repo"),
        help="Default repo path for the UI.",
    )
    p_srv.set_defaults(func=cmd_serve)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
