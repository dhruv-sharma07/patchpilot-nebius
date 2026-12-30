"""Safety guards for autonomous coding-agent patches and diffs."""

from __future__ import annotations

import re
from pathlib import Path

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("OpenAI/API key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("NVIDIA key", re.compile(r"\bnvapi-[A-Za-z0-9_-]{20,}\b")),
    ("Tavily key", re.compile(r"\btvly-[A-Za-z0-9_-]{16,}\b")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
]

DANGEROUS_DIFF_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("recursive root delete", re.compile(r"rm\s+-rf\s+/(?:[\s'\"\)\];&|]|$)")),
    ("remote pipe-to-shell", re.compile(r"(?:curl|wget)[^\n|]+\|\s*(?:sh|bash)")),
    ("subprocess destructive call", re.compile(r"shutil\.rmtree\(\s*['\"]/['\"]")),
]


def is_test_path(rel_path: str) -> bool:
    p = Path(rel_path.replace("\\", "/"))
    parts_low = {part.lower() for part in p.parts}
    name_low = p.name.lower()
    return (
        "tests" in parts_low
        or "test" in parts_low
        or name_low.startswith("test_")
        or name_low.endswith("_test.py")
        or name_low.endswith(".test.js")
        or name_low.endswith(".test.mjs")
    )


def validate_edits(edits: list[dict[str, str]], *, allow_test_edits: bool = False) -> list[str]:
    """Return a list of policy violations; empty list means edits are allowed."""
    issues: list[str] = []
    if not isinstance(edits, list):
        return ["'edits' must be a list."]
    for idx, edit in enumerate(edits):
        rel = str(edit.get("path", "")).strip()
        if not rel:
            issues.append(f"Edit #{idx + 1} is missing 'path'.")
            continue
        if not allow_test_edits and is_test_path(rel):
            issues.append(
                f"Blocked edit to test file '{rel}' (anti-cheat guard; pass allow_test_edits=True to override)."
            )
        content = str(edit.get("replace", "")) + "\n" + str(edit.get("content", ""))
        for label, pat in SECRET_PATTERNS:
            if pat.search(content):
                issues.append(f"Potential secret detected in edit to '{rel}': {label}.")
        for label, pat in DANGEROUS_DIFF_PATTERNS:
            if pat.search(content):
                issues.append(f"Dangerous command pattern detected in edit to '{rel}': {label}.")
    return issues


def scan_diff_for_secrets(diff_text: str) -> list[str]:
    """Scan added lines in a unified diff for accidental secret leaks."""
    findings: list[str] = []
    for line in diff_text.splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        for label, pat in SECRET_PATTERNS:
            if pat.search(line):
                findings.append(label)
    return sorted(set(findings))
