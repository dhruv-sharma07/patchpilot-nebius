"""Nebius Token Factory OpenAI-compatible client (+ optional Tavily search)."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

DEFAULT_BASE_URL = "https://api.tokenfactory.nebius.com/v1"
DEFAULT_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"

# Indicative USD per 1M tokens for run-ledger estimation (overrideable via catalog).
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "nvidia/nemotron-3.5-super-vl-120b-a12b": (0.35, 1.00),
    "nvidia/Nemotron-3-Ultra": (0.60, 1.80),
    "Qwen/Qwen3-30B-A3B-Instruct": (0.15, 0.45),
    "Qwen/Qwen3.8-27B": (0.20, 0.60),
    "deepseek-ai/DeepSeek-V4-Pro": (0.55, 1.65),
    "meta-llama/Meta-Llama-3.1-70B-Instruct": (0.25, 0.75),
}


@dataclass
class UsageRecord:
    step: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    estimated_cost_usd: float


@dataclass
class UsageLedger:
    records: list[UsageRecord] = field(default_factory=list)

    def add(self, rec: UsageRecord) -> None:
        self.records.append(rec)

    @property
    def prompt_tokens(self) -> int:
        return sum(r.prompt_tokens for r in self.records)

    @property
    def completion_tokens(self) -> int:
        return sum(r.completion_tokens for r in self.records)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def total_latency_ms(self) -> int:
        return sum(r.latency_ms for r in self.records)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(r.estimated_cost_usd for r in self.records), 6)

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "total_latency_ms": self.total_latency_ms,
            "estimated_cost_usd": self.total_cost_usd,
            "calls": [r.__dict__ for r in self.records],
        }


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    in_price, out_price = MODEL_PRICING_PER_1M.get(model, (0.30, 0.90))
    return round((prompt_tokens * in_price + completion_tokens * out_price) / 1_000_000, 6)


def load_dotenv(path: str = ".env") -> None:
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v


class NebiusClient:
    """Zero-dependency client for Nebius Token Factory `/v1/chat/completions`."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: int = 90,
        max_retries: int = 2,
    ) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("NEBIUS_API_KEY", "")
        raw_base = base_url or os.environ.get("NEBIUS_BASE_URL", DEFAULT_BASE_URL)
        self.base_url = raw_base.rstrip("/")
        self.model = model or os.environ.get("NEBIUS_MODEL", DEFAULT_MODEL)
        self.timeout = timeout
        self.max_retries = max_retries
        self.ledger = UsageLedger()

    def build_payload(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        step: str = "llm_call",
        model: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> str:
        if not self.api_key:
            raise RuntimeError(
                "NEBIUS_API_KEY is not set. Export NEBIUS_API_KEY or pass --demo for offline replay."
            )
        chosen_model = model or self.model
        url = f"{self.base_url}/chat/completions"
        payload = self.build_payload(
            messages,
            model=chosen_model,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=json_mode,
        )
        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "PatchPilot/0.1 (Nebius-AI-Builder-Hackathon)",
        }

        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                latency_ms = int((time.perf_counter() - t0) * 1000)
                usage = data.get("usage") or {}
                pt = int(usage.get("prompt_tokens", 0))
                ct = int(usage.get("completion_tokens", 0))
                self.ledger.add(
                    UsageRecord(
                        step=step,
                        model=chosen_model,
                        prompt_tokens=pt,
                        completion_tokens=ct,
                        latency_ms=latency_ms,
                        estimated_cost_usd=estimate_cost(chosen_model, pt, ct),
                    )
                )
                return str(data["choices"][0]["message"]["content"])
            except urllib.error.HTTPError as err:
                err_body = err.read().decode("utf-8", errors="replace")[:400]
                last_err = RuntimeError(f"Nebius API HTTP {err.code}: {err_body}")
                if err.code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise last_err
            except Exception as err:
                last_err = err
                if attempt < self.max_retries:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                raise last_err
        raise last_err or RuntimeError("Nebius API call failed.")


class TavilySearchClient:
    """Optional Tavily web/docs search helper (enabled when TAVILY_API_KEY is set)."""

    def __init__(self, api_key: str | None = None, timeout: int = 15) -> None:
        self.api_key = api_key if api_key is not None else os.environ.get("TAVILY_API_KEY", "")
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def search(self, query: str, max_results: int = 3) -> list[dict[str, str]]:
        if not self.api_key:
            return []
        payload = json.dumps(
            {
                "api_key": self.api_key,
                "query": query,
                "max_results": max_results,
                "search_depth": "basic",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.tavily.com/search",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return [
                {
                    "title": str(item.get("title", "")),
                    "url": str(item.get("url", "")),
                    "content": str(item.get("content", ""))[:400],
                }
                for item in data.get("results", [])[:max_results]
            ]
        except Exception:
            return []
