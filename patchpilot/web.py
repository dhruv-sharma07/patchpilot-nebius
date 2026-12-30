"""Zero-dependency local web trace console for PatchPilot."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .nebius_client import DEFAULT_MODEL, MODEL_PRICING_PER_1M
from .orchestrator import run_repair

STATIC_DIR = Path(__file__).resolve().parent / "static"


def make_handler(default_repo: str) -> type[BaseHTTPRequestHandler]:
    last_runs: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            return

        def _send_json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/" or self.path.startswith("/index.html"):
                html = (STATIC_DIR / "index.html").read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if self.path == "/api/status":
                self._send_json(
                    200,
                    {
                        "has_nebius_key": bool(os.environ.get("NEBIUS_API_KEY")),
                        "has_tavily_key": bool(os.environ.get("TAVILY_API_KEY")),
                        "default_model": os.environ.get("NEBIUS_MODEL", DEFAULT_MODEL),
                        "models": list(MODEL_PRICING_PER_1M.keys()),
                        "default_repo": default_repo,
                        "default_issue": "Fix discount percentage math, negative/over-100 discount clamping, divide-by-zero in split_bill, and integer tax truncation.",
                        "default_test_cmd": "python -m unittest discover -s tests",
                        "recent_runs": last_runs[-10:][::-1],
                    },
                )
                return
            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(400, {"error": "Invalid JSON body"})
                return

            if self.path == "/api/run":
                repo = str(body.get("repo") or default_repo).strip()
                issue = str(body.get("issue") or "").strip()
                test_cmd = str(body.get("test_cmd") or "python -m unittest discover -s tests").strip()
                model = str(body.get("model") or DEFAULT_MODEL).strip()
                demo = bool(body.get("demo", not bool(os.environ.get("NEBIUS_API_KEY"))))
                max_iters = max(1, min(5, int(body.get("max_iters", 3))))
                if not issue:
                    self._send_json(400, {"error": "Issue description is required."})
                    return
                try:
                    res = run_repair(
                        repo_path=repo,
                        issue=issue,
                        test_cmd=test_cmd,
                        model=model,
                        max_iters=max_iters,
                        demo=demo,
                        save_dir=".patchpilot_runs",
                    )
                except Exception as exc:
                    self._send_json(500, {"error": str(exc)})
                    return
                data = res.to_dict()
                last_runs.append(
                    {
                        "run_id": data["run_id"],
                        "model": data["model"],
                        "mode": data["mode"],
                        "verified": data["verified"],
                        "iterations_used": data["iterations_used"],
                        "total_tokens": data["ledger"]["total_tokens"],
                        "cost_usd": data["ledger"]["estimated_cost_usd"],
                    }
                )
                self._send_json(200, data)
                return

            if self.path == "/api/bench":
                repo = str(body.get("repo") or default_repo).strip()
                issue = str(body.get("issue") or "").strip()
                test_cmd = str(body.get("test_cmd") or "python -m unittest discover -s tests").strip()
                raw_models = body.get("models") or [
                    "nvidia/nemotron-3.5-super-vl-120b-a12b",
                    "Qwen/Qwen3-30B-A3B-Instruct",
                    "deepseek-ai/DeepSeek-V4-Pro",
                ]
                models = [str(m).strip() for m in raw_models if str(m).strip()][:5]
                demo = bool(body.get("demo", not bool(os.environ.get("NEBIUS_API_KEY"))))
                max_iters = max(1, min(5, int(body.get("max_iters", 3))))
                if not issue or not models:
                    self._send_json(400, {"error": "Issue and at least one model are required."})
                    return
                rows = []
                for m in models:
                    try:
                        r = run_repair(
                            repo_path=repo,
                            issue=issue,
                            test_cmd=test_cmd,
                            model=m,
                            max_iters=max_iters,
                            demo=demo,
                            save_dir=".patchpilot_runs",
                        )
                        rows.append(
                            {
                                "model": m,
                                "mode": r.mode,
                                "verified": r.verified,
                                "iterations": r.iterations_used,
                                "total_tokens": r.ledger["total_tokens"],
                                "latency_ms": r.ledger["total_latency_ms"],
                                "cost_usd": r.ledger["estimated_cost_usd"],
                            }
                        )
                    except Exception as exc:
                        rows.append({"model": m, "verified": False, "error": str(exc)})
                self._send_json(200, {"results": rows})
                return

            self._send_json(404, {"error": "Not found"})

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8765, default_repo: str = "sample_buggy_repo") -> None:
    httpd = ThreadingHTTPServer((host, port), make_handler(default_repo))
    print(f"PatchPilot Trace Console running at http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
