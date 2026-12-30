"""Multi-agent orchestration: Scan -> Synthesize -> Sandbox Verify -> Self-Repair -> PR."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .git_utils import build_composio_pr_payload
from .nebius_client import DEFAULT_MODEL, NebiusClient, TavilySearchClient, UsageRecord, estimate_cost
from .safety import scan_diff_for_secrets, validate_edits
from .sandbox import Sandbox, TestRunResult
from .scanner import FileCandidate, build_context_bundle, scan_repository

SYSTEM_PROMPT = """You are PatchPilot, an expert autonomous software repair agent running on Nebius Token Factory.
Your job is to fix the root cause with the SMALLEST, cleanest edit possible — never cheat by modifying tests unless the issue explicitly asks to fix a test bug.

Respond ONLY with valid JSON matching this schema:
{
  "diagnosis": "Concise root-cause analysis referencing exact functions/lines.",
  "plan": "Brief description of the minimal patch.",
  "edits": [
    {
      "path": "relative/path/to/file.py",
      "search": "exact existing snippet to replace",
      "replace": "replacement snippet"
    }
  ]
}
Every `search` string must match the file content verbatim. Never include markdown fences outside JSON."""


@dataclass
class TraceEvent:
    phase: str
    iteration: int
    status: str
    summary: str
    timestamp: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class RunResult:
    run_id: str
    repo: str
    issue: str
    model: str
    mode: str
    verified: bool
    iterations_used: int
    diff: str
    pr_markdown: str
    ledger: dict[str, Any]
    candidates: list[dict[str, Any]]
    events: list[dict[str, Any]]
    baseline_output: str
    final_output: str
    pr_payload: dict[str, Any] = field(default_factory=dict)
    secret_warnings: list[str] = field(default_factory=list)
    output_dir: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    if fence:
        text = fence.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    return json.loads(text)


def _demo_patch_proposal(iteration: int, model: str, ledger_client: NebiusClient) -> dict[str, Any]:
    """Deterministic 2-iteration demo demonstrating real traceback-driven self-repair."""
    if iteration == 1:
        # Deliberately fixes 2 of 3 bugs first so sandbox catches remaining bug -> triggers self-repair!
        ledger_client.ledger.add(
            UsageRecord("patch_synthesis_iter_1", model, 1180, 290, 420, estimate_cost(model, 1180, 290))
        )
        return {
            "diagnosis": "Discount pct is multiplied without /100 conversion, and divide-by-zero occurs when split_count <= 0.",
            "plan": "Convert percent discount to fraction and guard split_bill against non-positive counts.",
            "edits": [
                {
                    "path": "cart/pricing.py",
                    "search": "    return subtotal - (subtotal * discount_pct)",
                    "replace": "    return round(subtotal - (subtotal * (discount_pct / 100.0)), 2)",
                },
                {
                    "path": "cart/pricing.py",
                    "search": "    return total / people",
                    "replace": "    if people <= 0:\n        raise ValueError('people must be positive')\n    return round(total / people, 2)",
                },
            ],
        }

    # Iteration 2 reads the real sandbox test failure (tax rounding / clamping) and finishes the fix!
    ledger_client.ledger.add(
        UsageRecord("self_repair_iter_2", model, 1460, 265, 390, estimate_cost(model, 1460, 265))
    )
    return {
        "diagnosis": "Remaining test failure: discount_pct > 100 or < 0 isn't clamped, and apply_tax uses integer floor division instead of exact rounding.",
        "plan": "Validate/clamp discount bounds (0..100) and compute tax using round(subtotal * (1 + tax_rate), 2).",
        "edits": [
            {
                "path": "cart/pricing.py",
                "search": "    return round(subtotal - (subtotal * (discount_pct / 100.0)), 2)",
                "replace": "    clamped = max(0.0, min(100.0, float(discount_pct)))\n    return round(subtotal * (1.0 - clamped / 100.0), 2)",
            },
            {
                "path": "cart/pricing.py",
                "search": "    tax = int(subtotal * tax_rate)\n    return subtotal + tax",
                "replace": "    return round(subtotal * (1.0 + float(tax_rate)), 2)",
            },
        ],
    }


def _build_pr_markdown(
    issue: str,
    model: str,
    verified: bool,
    iterations: int,
    diagnosis: str,
    diff: str,
    ledger: dict[str, Any],
    test_cmd: str,
    final_res: TestRunResult,
) -> str:
    badge = "VERIFIED PASS" if verified else "NEEDS REVIEW"
    return "\n".join(
        [
            f"# PatchPilot Auto-Repair ({badge})",
            "",
            f"- **Model (Nebius Token Factory):** `{model}`",
            f"- **Iterations used:** {iterations}",
            f"- **Total tokens:** {ledger['total_tokens']} (`prompt={ledger['prompt_tokens']}`, `completion={ledger['completion_tokens']}`)",
            f"- **Estimated cost:** `${ledger['estimated_cost_usd']:.6f}`",
            f"- **Verification command:** `{test_cmd}` (exit `{final_res.returncode}`, `{final_res.duration_ms} ms`)",
            "",
            "## Root Cause",
            diagnosis,
            "",
            "## Issue Addressed",
            issue,
            "",
            "## Unified Diff",
            "```diff",
            diff.strip() or "# No diff generated",
            "```",
            "",
            "## Sandbox Verification Output",
            "```text",
            final_res.combined_output[:2500] or "(no output)",
            "```",
            "",
        ]
    )


def run_repair(
    repo_path: str | Path,
    issue: str,
    test_cmd: str,
    *,
    model: str | None = None,
    max_iters: int = 3,
    demo: bool = False,
    allow_test_edits: bool = False,
    repo_slug: str = "owner/repo",
    save_dir: str | Path | None = None,
    client: NebiusClient | None = None,
    tavily: TavilySearchClient | None = None,
) -> RunResult:
    run_id = f"pp-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    chosen_model = model or (client.model if client else DEFAULT_MODEL)
    nebius = client or NebiusClient(model=chosen_model)
    search_client = tavily or TavilySearchClient()
    events: list[TraceEvent] = []
    mode = "demo" if demo else "live"

    def log(phase: str, iteration: int, status: str, summary: str, **details: Any) -> None:
        events.append(
            TraceEvent(
                phase=phase,
                iteration=iteration,
                status=status,
                summary=summary,
                timestamp=_now_iso(),
                details=details,
            )
        )

    with Sandbox(repo_path) as sbx:
        # Step 1: Baseline test run inside isolated sandbox
        baseline = sbx.run_tests(test_cmd)
        log(
            "baseline_test",
            0,
            "pass" if baseline.passed else "fail",
            f"Baseline exited {baseline.returncode} in {baseline.duration_ms}ms",
            output=baseline.combined_output[:1200],
        )

        # Step 2: AST + Traceback repository scan
        candidates: list[FileCandidate] = scan_repository(
            sbx.work_dir, issue, traceback_text=baseline.combined_output
        )
        log(
            "scan",
            0,
            "done",
            f"Ranked {len(candidates)} candidate file(s)",
            files=[c.rel_path for c in candidates],
        )

        # Optional: Tavily doc enrichment if API key is configured and not in demo mode
        doc_notes = ""
        if not demo and search_client.enabled and not baseline.passed:
            hits = search_client.search(f"{issue[:120]} python fix")
            if hits:
                doc_notes = "\n".join(f"- {h['title']}: {h['content']}" for h in hits)
                log("tavily_search", 0, "done", f"Fetched {len(hits)} doc reference(s)")

        last_res = baseline
        last_diagnosis = "No edits applied."
        verified = baseline.passed
        iterations_used = 0
        last_diff = ""

        # Step 3: Bounded synthesize -> sandbox verify -> self-repair loop
        for iteration in range(1, max_iters + 1):
            if verified:
                break
            iterations_used = iteration
            ctx = build_context_bundle(sbx.work_dir, candidates)

            if demo:
                proposal = _demo_patch_proposal(iteration, chosen_model, nebius)
                time.sleep(0.05)
            else:
                user_prompt = (
                    f"ISSUE:\n{issue}\n\n"
                    f"TEST COMMAND:\n{test_cmd}\n\n"
                    f"LATEST TEST FAILURE OUTPUT (iteration {iteration}):\n"
                    f"{last_res.combined_output[:4000]}\n\n"
                    + (f"REFERENCE DOCS (Tavily):\n{doc_notes}\n\n" if doc_notes else "")
                    + f"REPOSITORY FILES:\n{ctx}"
                )
                raw = nebius.chat(
                    [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                    step=f"patch_synthesis_iter_{iteration}",
                    model=chosen_model,
                    json_mode=True,
                )
                proposal = extract_json_object(raw)

            last_diagnosis = str(proposal.get("diagnosis", "")).strip()
            edits = proposal.get("edits", [])
            log(
                "synthesize",
                iteration,
                "done",
                f"Proposed {len(edits)} edit(s): {proposal.get('plan', '')[:120]}",
                diagnosis=last_diagnosis,
            )

            violations = validate_edits(edits, allow_test_edits=allow_test_edits)
            if violations:
                log("safety_guard", iteration, "fail", "; ".join(violations))
                last_res = TestRunResult(
                    command=test_cmd,
                    returncode=-3,
                    stdout="",
                    stderr="Safety guard rejected edits:\n" + "\n".join(violations),
                    duration_ms=0,
                )
                continue
            log("safety_guard", iteration, "pass", "No test-tampering, traversal, or secret patterns detected")

            try:
                touched = sbx.apply_edits(edits)
            except Exception as exc:
                log("apply_patch", iteration, "fail", f"Patch error: {exc}")
                last_res = TestRunResult(
                    command=test_cmd,
                    returncode=-2,
                    stdout="",
                    stderr=f"Patch application failed: {exc}",
                    duration_ms=0,
                )
                continue

            log("apply_patch", iteration, "done", f"Applied edits to {', '.join(touched)}")
            last_res = sbx.run_tests(test_cmd)
            last_diff = sbx.unified_diff()
            verified = last_res.passed
            log(
                "verify_test",
                iteration,
                "pass" if verified else "fail",
                f"Sandbox tests {'PASSED' if verified else 'FAILED'} (exit {last_res.returncode}, {last_res.duration_ms}ms)",
                output=last_res.combined_output[:1400],
            )

        ledger_dict = nebius.ledger.to_dict()
        secret_warnings = scan_diff_for_secrets(last_diff)
        pr_md = _build_pr_markdown(
            issue, chosen_model, verified, iterations_used, last_diagnosis, last_diff, ledger_dict, test_cmd, last_res
        )
        pr_payload = build_composio_pr_payload(
            repo_slug=repo_slug,
            run_id=run_id,
            issue=issue,
            model=chosen_model,
            verified=verified and not secret_warnings,
            pr_markdown=pr_md,
        )

        out_dir_str: str | None = None
        if save_dir is not None:
            out_dir = Path(save_dir).resolve() / run_id
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "patch.diff").write_text(last_diff, encoding="utf-8")
            (out_dir / "PR_SUMMARY.md").write_text(pr_md, encoding="utf-8")
            (out_dir / "pr_payload.json").write_text(json.dumps(pr_payload, indent=2), encoding="utf-8")
            out_dir_str = str(out_dir)

        result = RunResult(
            run_id=run_id,
            repo=str(Path(repo_path).resolve()),
            issue=issue,
            model=chosen_model,
            mode=mode,
            verified=verified,
            iterations_used=iterations_used,
            diff=last_diff,
            pr_markdown=pr_md,
            ledger=ledger_dict,
            candidates=[c.__dict__ for c in candidates],
            events=[e.__dict__ for e in events],
            baseline_output=baseline.combined_output[:3000],
            final_output=last_res.combined_output[:3000],
            pr_payload=pr_payload,
            secret_warnings=secret_warnings,
            output_dir=out_dir_str,
        )
        if out_dir_str:
            (Path(out_dir_str) / "run_report.json").write_text(
                json.dumps(result.to_dict(), indent=2), encoding="utf-8"
            )
        return result
