"""Repository scanner and AST/traceback-guided root-cause file ranker."""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    "dist",
    "build",
    ".patchpilot_runs",
}
CODE_EXTS = {".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".json", ".toml", ".yaml", ".yml"}
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "when", "into", "fail", "fails",
    "failed", "error", "bug", "fix", "test", "tests", "should", "does", "not", "all",
    "line", "file", "code", "case", "edge",
}


@dataclass
class FileCandidate:
    rel_path: str
    score: float
    symbols: list[str]
    reasons: list[str]
    size_bytes: int


def tokenize(text: str) -> set[str]:
    raw = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text.lower())
    out: set[str] = set()
    for tok in raw:
        if tok not in STOPWORDS:
            out.add(tok)
        for part in tok.split("_"):
            if len(part) >= 3 and part not in STOPWORDS:
                out.add(part)
    return out


def extract_python_symbols(content: str) -> list[str]:
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return []
    syms: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            syms.append(node.name)
    return syms[:40]


def extract_js_symbols(content: str) -> list[str]:
    return re.findall(
        r"(?:export\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_][A-Za-z0-9_]*)", content
    )[:40]


def extract_traceback_paths(traceback_text: str) -> set[str]:
    if not traceback_text:
        return set()
    paths = set()
    for m in re.finditer(r'File\s+"([^"]+)"', traceback_text):
        paths.add(os.path.basename(m.group(1)).lower())
    for m in re.finditer(r"([A-Za-z0-9_./\\-]+\.(?:py|js|mjs|ts))", traceback_text):
        paths.add(os.path.basename(m.group(1)).lower())
    return paths


def scan_repository(
    repo_path: str | Path,
    issue: str,
    traceback_text: str = "",
    max_candidates: int = 6,
) -> list[FileCandidate]:
    root = Path(repo_path).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository path not found: {root}")

    issue_tokens = tokenize(issue)
    tb_tokens = tokenize(traceback_text)
    tb_files = extract_traceback_paths(traceback_text)
    candidates: list[FileCandidate] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            ext = Path(fname).suffix.lower()
            if ext not in CODE_EXTS:
                continue
            full = Path(dirpath) / fname
            rel = full.relative_to(root).as_posix()
            try:
                size = full.stat().st_size
                if size > 120_000:
                    continue
                content = full.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue

            symbols = (
                extract_python_symbols(content)
                if ext == ".py"
                else extract_js_symbols(content)
                if ext in {".js", ".mjs", ".ts", ".tsx", ".jsx"}
                else []
            )
            rel_low = rel.lower()
            is_test = "test" in Path(rel_low).parts or fname.lower().startswith("test_")
            score = 0.0
            reasons: list[str] = []

            if fname.lower() in tb_files:
                score += 6.0 if not is_test else 2.0
                reasons.append("referenced in traceback")

            path_hits = [t for t in issue_tokens if t in rel_low]
            if path_hits:
                score += min(4.0, len(path_hits) * 1.5)
                reasons.append(f"path matches: {', '.join(sorted(path_hits)[:3])}")

            sym_low = {s.lower() for s in symbols}
            sym_hits = [t for t in (issue_tokens | tb_tokens) if any(t in s for s in sym_low)]
            if sym_hits:
                score += min(5.0, len(sym_hits) * 1.2)
                reasons.append(f"symbol matches: {', '.join(sorted(sym_hits)[:4])}")

            body_low = content.lower()
            content_hits = sum(1 for t in issue_tokens if t in body_low)
            if content_hits:
                score += min(3.0, content_hits * 0.4)
                reasons.append(f"{content_hits} keyword hits")

            if ext == ".py" and not is_test:
                score += 0.5  # gentle preference for source files over test files
            elif is_test:
                score -= 0.5

            if score > 0:
                candidates.append(
                    FileCandidate(
                        rel_path=rel,
                        score=round(score, 2),
                        symbols=symbols,
                        reasons=reasons or ["source file"],
                        size_bytes=size,
                    )
                )

    candidates.sort(key=lambda c: (-c.score, c.rel_path))
    return candidates[:max_candidates]


def build_context_bundle(
    repo_path: str | Path,
    candidates: list[FileCandidate],
    max_total_chars: int = 18_000,
) -> str:
    root = Path(repo_path).resolve()
    parts: list[str] = []
    used = 0
    for c in candidates:
        full = root / c.rel_path
        if not full.is_file():
            continue
        text = full.read_text(encoding="utf-8", errors="replace")
        header = f"=== FILE: {c.rel_path} (score={c.score}, symbols={', '.join(c.symbols[:10])}) ===\n"
        chunk = header + text + "\n"
        if used + len(chunk) > max_total_chars and parts:
            break
        parts.append(chunk)
        used += len(chunk)
    return "\n".join(parts)
