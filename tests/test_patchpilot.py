import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from patchpilot.git_utils import build_composio_pr_payload
from patchpilot.nebius_client import NebiusClient
from patchpilot.orchestrator import extract_json_object, run_repair
from patchpilot.safety import scan_diff_for_secrets, validate_edits
from patchpilot.sandbox import Sandbox, safe_resolve
from patchpilot.scanner import scan_repository
from patchpilot.web import make_handler

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "sample_buggy_repo"


class PatchPilotTests(unittest.TestCase):
    def test_scanner_ranks_pricing_file_first(self) -> None:
        cands = scan_repository(SAMPLE, "Fix apply_discount percentage and split_bill divide by zero")
        self.assertTrue(len(cands) >= 1)
        self.assertEqual(cands[0].rel_path, "cart/pricing.py")

    def test_safe_resolve_blocks_traversal(self) -> None:
        with self.assertRaises(ValueError):
            safe_resolve(SAMPLE, "../etc/passwd")

    def test_extract_json_handles_fences(self) -> None:
        raw = "Here you go:\n```json\n{\"diagnosis\": \"ok\", \"edits\": []}\n```"
        obj = extract_json_object(raw)
        self.assertEqual(obj["diagnosis"], "ok")

    def test_demo_self_repair_passes_in_two_iters_without_mutating_source(self) -> None:
        before = (SAMPLE / "cart" / "pricing.py").read_text(encoding="utf-8")
        res = run_repair(
            repo_path=SAMPLE,
            issue="Fix discount percent, discount bounds, tax rounding, and split_bill zero guard",
            test_cmd="python -m unittest discover -s tests",
            demo=True,
        )
        after = (SAMPLE / "cart" / "pricing.py").read_text(encoding="utf-8")
        self.assertTrue(res.verified)
        self.assertEqual(res.iterations_used, 2)
        self.assertEqual(before, after, "Source repository must never be mutated!")
        self.assertIn("apply_discount", res.diff)
        self.assertGreater(res.ledger["total_tokens"], 0)
        self.assertIn("VERIFIED PASS", res.pr_markdown)

    def test_nebius_client_contract_and_ledger(self) -> None:
        captured: dict = {}

        class MockHandler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                return

            def do_POST(self) -> None:
                captured["path"] = self.path
                captured["auth"] = self.headers.get("Authorization")
                length = int(self.headers.get("Content-Length", "0"))
                captured["body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                resp = json.dumps(
                    {
                        "choices": [{"message": {"content": '{"ok": true}'}}],
                        "usage": {"prompt_tokens": 120, "completion_tokens": 30},
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        server = HTTPServer(("127.0.0.1", 0), MockHandler)
        t = threading.Thread(target=server.handle_request, daemon=True)
        t.start()
        try:
            port = server.server_address[1]
            client = NebiusClient(
                api_key="test-key-123",
                base_url=f"http://127.0.0.1:{port}/v1/",
                model="nvidia/Nemotron-3-Ultra",
            )
            out = client.chat(
                [{"role": "user", "content": "ping"}],
                step="unit_test",
                json_mode=True,
            )
            self.assertEqual(out, '{"ok": true}')
            self.assertEqual(captured["path"], "/v1/chat/completions")
            self.assertEqual(captured["auth"], "Bearer test-key-123")
            self.assertEqual(captured["body"]["model"], "nvidia/Nemotron-3-Ultra")
            self.assertEqual(captured["body"]["response_format"], {"type": "json_object"})
            self.assertEqual(client.ledger.total_tokens, 150)
        finally:
            server.server_close()

    def test_sandbox_applies_and_diffs(self) -> None:
        with Sandbox(SAMPLE) as sbx:
            sbx.apply_edits(
                [
                    {
                        "path": "cart/pricing.py",
                        "search": "    return total / people",
                        "replace": "    return total / max(1, people)",
                    }
                ]
            )
            diff = sbx.unified_diff()
            self.assertIn("-    return total / people", diff)
            self.assertIn("+    return total / max(1, people)", diff)

    def test_safety_guard_blocks_test_tampering_and_secrets(self) -> None:
        violations = validate_edits(
            [
                {"path": "tests/test_pricing.py", "search": "a", "replace": "b"},
                {"path": "cart/pricing.py", "search": "x", "replace": "k='nvapi-1234567890abcdefghijklmnop'"},
                {"path": "cart/pricing.py", "search": "y", "replace": "os.system('rm -rf /')"},
            ]
        )
        self.assertGreaterEqual(len(violations), 3)
        self.assertTrue(any("test file" in v for v in violations))
        self.assertTrue(any("NVIDIA key" in v for v in violations))
        self.assertTrue(any("recursive root delete" in v for v in violations))
        self.assertEqual(
            scan_diff_for_secrets("+token = 'ghp_1234567890abcdefghijklmnop'"),
            ["GitHub token"],
        )

    def test_composio_pr_payload_shape(self) -> None:
        payload = build_composio_pr_payload(
            repo_slug="dhruv-sharma07/demo",
            run_id="pp-1",
            issue="Fix pricing bugs",
            model="nvidia/nemotron-3.5-super-vl-120b-a12b",
            verified=True,
            pr_markdown="# PR",
        )
        self.assertEqual(payload["toolkit"], "composio-github")
        self.assertEqual(payload["action"], "GITHUB_CREATE_PULL_REQUEST")
        self.assertFalse(payload["draft"])

    def test_web_api_status_run_and_bench(self) -> None:
        import urllib.request

        srv = HTTPServer(("127.0.0.1", 0), make_handler(str(SAMPLE)))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=10) as r:
                status = json.loads(r.read().decode("utf-8"))
                self.assertIn("nvidia/nemotron-3.5-super-vl-120b-a12b", status["models"])

            req_run = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/run",
                data=json.dumps(
                    {
                        "repo": str(SAMPLE),
                        "issue": "Fix pricing discount, tax, and divide-by-zero",
                        "test_cmd": "python -m unittest discover -s tests",
                        "demo": True,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_run, timeout=15) as r:
                data = json.loads(r.read().decode("utf-8"))
                self.assertTrue(data["verified"])
                self.assertEqual(data["pr_payload"]["toolkit"], "composio-github")

            req_bench = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/bench",
                data=json.dumps(
                    {
                        "repo": str(SAMPLE),
                        "issue": "Fix pricing discount, tax, and divide-by-zero",
                        "test_cmd": "python -m unittest discover -s tests",
                        "models": ["nvidia/nemotron-3.5-super-vl-120b-a12b", "Qwen/Qwen3-30B-A3B-Instruct"],
                        "demo": True,
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_bench, timeout=20) as r:
                bdata = json.loads(r.read().decode("utf-8"))
                self.assertEqual(len(bdata["results"]), 2)
                self.assertTrue(all(row["verified"] for row in bdata["results"]))
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
