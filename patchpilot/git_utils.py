"""PR payload exporter (compatible with GitHub REST API / Composio GitHub toolkit)."""

from __future__ import annotations

from typing import Any


def build_composio_pr_payload(
    *,
    repo_slug: str,
    run_id: str,
    issue: str,
    model: str,
    verified: bool,
    pr_markdown: str,
    base_branch: str = "main",
) -> dict[str, Any]:
    branch = f"patchpilot/{run_id}"
    short_issue = " ".join(issue.strip().split())[:68]
    status_tag = "verified" if verified else "draft"
    return {
        "toolkit": "composio-github",
        "action": "GITHUB_CREATE_PULL_REQUEST",
        "repo": repo_slug,
        "head": branch,
        "base": base_branch,
        "draft": not verified,
        "title": f"[PatchPilot/{status_tag}] {short_issue}",
        "labels": ["patchpilot", "nebius-token-factory", "automated-repair" if verified else "needs-review"],
        "model": model,
        "body": pr_markdown,
        "apply_instructions": [
            f"git checkout -b {branch}",
            "git apply patch.diff",
            f'git commit -am "fix: {short_issue}"',
            f"git push -u origin {branch}",
        ],
    }
