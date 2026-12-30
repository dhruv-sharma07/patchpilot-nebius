"""Isolated sandbox workspace, safe edit applicator, diff generator, and test runner."""

from __future__ import annotations

import difflib
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .scanner import SKIP_DIRS


@dataclass
class TestRunResult:
    command: str
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False

    @property
    def passed(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    @property
    def combined_output(self) -> str:
        return (self.stdout + "\n" + self.stderr).strip()


def safe_resolve(root: Path, rel_path: str) -> Path:
    clean = rel_path.replace("\\", "/").lstrip("/")
    if clean.startswith("../") or "/../" in clean or clean == "..":
        raise ValueError(f"Unsafe path traversal rejected: {rel_path}")
    target = (root / clean).resolve()
    if not str(target).startswith(str(root.resolve())):
        raise ValueError(f"Target escapes sandbox root: {rel_path}")
    return target


class Sandbox:
    """Copies target repo into a temporary directory so source files are never mutated."""

    def __init__(self, source_repo: str | Path) -> None:
        self.source_repo = Path(source_repo).resolve()
        if not self.source_repo.is_dir():
            raise FileNotFoundError(f"Source repo does not exist: {self.source_repo}")
        self._tmpdir = tempfile.TemporaryDirectory(prefix="patchpilot_sbx_")
        self.work_dir = Path(self._tmpdir.name) / self.source_repo.name
        shutil.copytree(
            self.source_repo,
            self.work_dir,
            ignore=shutil.ignore_patterns(*SKIP_DIRS),
        )
        self.original_snapshots: dict[str, str] = {}

    def close(self) -> None:
        self._tmpdir.cleanup()

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def apply_edits(self, edits: list[dict[str, str]]) -> list[str]:
        """Apply structured edits safely: either {path, content} or {path, search, replace}."""
        touched: list[str] = []
        for edit in edits:
            rel = str(edit.get("path", "")).strip()
            if not rel:
                raise ValueError("Edit missing required 'path'.")
            target = safe_resolve(self.work_dir, rel)
            if rel not in self.original_snapshots:
                self.original_snapshots[rel] = (
                    target.read_text(encoding="utf-8", errors="replace")
                    if target.is_file()
                    else ""
                )

            if "content" in edit and edit["content"] is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(edit["content"]), encoding="utf-8")
            elif "search" in edit and "replace" in edit:
                if not target.is_file():
                    raise FileNotFoundError(f"Cannot search-replace missing file: {rel}")
                current = target.read_text(encoding="utf-8", errors="replace")
                needle = str(edit["search"])
                if needle not in current:
                    raise ValueError(f"Search block not found in {rel}")
                target.write_text(current.replace(needle, str(edit["replace"]), 1), encoding="utf-8")
            else:
                raise ValueError(f"Edit for {rel} must specify 'content' or ('search' and 'replace').")
            if rel not in touched:
                touched.append(rel)
        return touched

    def reset_files(self) -> None:
        for rel, original in self.original_snapshots.items():
            target = safe_resolve(self.work_dir, rel)
            if original == "" and target.is_file():
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(original, encoding="utf-8")

    def unified_diff(self) -> str:
        chunks: list[str] = []
        for rel, before in sorted(self.original_snapshots.items()):
            target = safe_resolve(self.work_dir, rel)
            after = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
            if before == after:
                continue
            diff = difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
            )
            chunks.append("".join(diff))
        return "\n".join(chunks).strip() + ("\n" if chunks else "")

    def run_tests(self, command: str, timeout: int = 60) -> TestRunResult:
        t0 = time.perf_counter()
        try:
            proc = subprocess.run(
                command,
                cwd=self.work_dir,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return TestRunResult(
                command=command,
                returncode=proc.returncode,
                stdout=proc.stdout[-8000:],
                stderr=proc.stderr[-8000:],
                duration_ms=int((time.perf_counter() - t0) * 1000),
                timed_out=False,
            )
        except subprocess.TimeoutExpired as exc:
            return TestRunResult(
                command=command,
                returncode=-1,
                stdout=str(exc.stdout or "")[-4000:],
                stderr=f"Test command timed out after {timeout}s",
                duration_ms=int((time.perf_counter() - t0) * 1000),
                timed_out=True,
            )
