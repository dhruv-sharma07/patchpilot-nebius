# PatchPilot — Devpost Submission Packet (Nebius AI Builder Hackathon)

- **Track:** Coding Agents (+ Best Use of NVIDIA, optional Tavily & Composio partner tags)
- **Deadline:** March 11, 2027, 12:00 PM PST (March 12, 2027, 1:30 AM IST)
- **License:** MIT (`LICENSE` at repository root)

## Core Nebius Usage (Required for Judging)
- Direct API integration with **Nebius Token Factory**: `https://api.tokenfactory.nebius.com/v1/chat/completions` (`Authorization: Bearer $NEBIUS_API_KEY`).
- No third-party routers — calls Nebius directly with JSON-mode structured edits, retry backoff, and full token/latency/USD ledger.
- Default model catalog highlights **`nvidia/nemotron-3.5-super-vl-120b-a12b`** and **`nvidia/Nemotron-3-Ultra`**, plus **`Qwen/Qwen3-30B-A3B-Instruct`**, **`Qwen/Qwen3.8-27B`**, **`deepseek-ai/DeepSeek-V4-Pro`**, and **`meta-llama/Meta-Llama-3.1-70B-Instruct`**.
- **Optional partner hooks:**
  - **Tavily:** `TAVILY_API_KEY` enriches the self-repair prompt with live documentation search (`patchpilot/nebius_client.py`).
  - **Composio (GitHub):** Exports `pr_payload.json` structured for `GITHUB_CREATE_PULL_REQUEST` (`patchpilot/git_utils.py`).

## ≤ 3-Minute YouTube Demo Script
1. **0:00–0:25:** Show the buggy repo (`sample_buggy_repo`) failing `unittest` on baseline.
2. **0:25–0:55:** Show `patchpilot/nebius_client.py` pointing directly to `https://api.tokenfactory.nebius.com/v1/` and explain how **Nebius Token Factory** + **NVIDIA Nemotron** power patch synthesis.
3. **0:55–1:55:** Run a repair in the web trace console (`http://127.0.0.1:8765`) — highlight:
   - AST + traceback file ranking
   - **Safety Guard** blocking test-file tampering / secret leaks
   - Iteration 1 partial fix → real sandbox failure → Iteration 2 self-repair → **VERIFIED PASS**
   - Clean unified diff, `PR_SUMMARY.md`, and `pr_payload.json`
4. **1:55–2:35:** Click **Benchmark Models** to compare **Nemotron vs Qwen vs DeepSeek** (iterations, tokens, latency, USD cost).
5. **2:35–2:55:** Recap MIT open-source repo, zero-dependency boot, and next steps (Dockerized sandbox + live Composio PR opening).

## Pre-Submit Checklist
- [ ] Apply for **$25 Token Factory + $25 AI Cloud + $25 Tavily** credits at `https://dev.nebius.com/builders`.
- [ ] Run at least 1 live repair + 1 live `patchpilot bench` with `NEBIUS_API_KEY`.
- [ ] Push to a public GitHub repo (ensure `.env` is NOT committed — only `.env.example`).
- [ ] Select used partner technologies on Devpost & answer the Nebius feedback questions.
