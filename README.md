# PatchPilot — Autonomous Multi-Agent Bug Hunter & Verified PR Engineer

Built for the **Nebius AI Builder Hackathon** (*Coding Agents* track + *Best Use of NVIDIA* open-model bonus).

PatchPilot takes a real repository and a failing issue/test command, runs a multi-agent repair pipeline powered by **Nebius Token Factory** (`https://api.tokenfactory.nebius.com/v1/`), verifies every candidate patch inside an **isolated temporary sandbox**, feeds real test tracebacks back into a bounded **self-repair loop**, and outputs a verified unified `.diff`, cost/token ledger, and ready-to-submit Pull Request summary.

## Architecture

```text
Issue + Target Repo
        │
        ▼
[1] Repo Scanner Agent (AST + path + keyword + traceback scorer)
        │  ranked candidate files & minimal snippets
        ▼
[2] Patch Synthesizer Agent (Nebius Token Factory — OpenAI-compatible API)
        │  Default: nvidia/Nemotron-3-Ultra (swappable: Qwen, Llama, DeepSeek)
        │  Optional: Tavily docs search tool (TAVILY_API_KEY)
        ▼
[3] Isolated Sandbox Verifier (copies repo to temp dir, never mutates source)
        │  applies patch -> runs real test command (with timeout)
        ├── FAIL ──► feeds real traceback to [2] Self-Repair Loop (up to max_iters)
        ▼ PASS
[4] PR Reporter & Cost Ledger (unified .diff, token/latency ledger, PR_SUMMARY.md)
```

## Quickstart (Zero Extra Dependencies Required)

Requires **Python 3.10+**. Core runtime uses only the Python standard library (so it boots cleanly anywhere, including judge machines).

```bash
# 1. Configure Nebius Token Factory (optional for --demo mode)
cp .env.example .env
# Edit .env: set NEBIUS_API_KEY and NEBIUS_MODEL (default: nvidia/Nemotron-3-Ultra)

# 2. Run the included buggy-repo demo end-to-end (isolated sandbox + self-repair loop)
python -m patchpilot run --repo sample_buggy_repo --issue "Fix discount calculation, divide-by-zero edge case, and tax rounding bug" --test-cmd "python -m unittest discover -s tests" --demo

# 3. Run live with Nebius Token Factory
set NEBIUS_API_KEY=your_key_here
python -m patchpilot run --repo /path/to/repo --issue "Describe the failing behavior" --test-cmd "pytest -q"

# 4. Launch the interactive web trace console
python -m patchpilot serve --port 8765
# Open http://localhost:8765
```

## Multi-Model Benchmarking (Nebius Token Factory)

Compare open models (e.g., NVIDIA Nemotron vs Qwen vs DeepSeek) on the same bug and inspect pass rate, iterations, latency, and token cost:

```bash
python -m patchpilot bench --repo sample_buggy_repo --issue "Fix checkout bugs" --test-cmd "python -m unittest discover -s tests" --models nvidia/Nemotron-3-Ultra,Qwen/Qwen3-30B-A3B-Instruct
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT — open source for the Nebius AI Builder Hackathon.
