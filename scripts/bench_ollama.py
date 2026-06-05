#!/usr/bin/env python3
"""IMP-200 Phase 1 — Ollama 모델 벤치마크.

각 모델에 동일한 시장 분석 prompt 전달 → 응답 시간 / token/sec / JSON 파싱 성공률 측정.
M4 16GB 환경에서 실사용 가능한 모델 선별.

사용:
    python3 scripts/bench_ollama.py
    python3 scripts/bench_ollama.py --models qwen2.5:7b,deepseek-r1:7b
    python3 scripts/bench_ollama.py --runs 3
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from urllib.error import URLError
from urllib.request import Request, urlopen


OLLAMA_URL = "http://localhost:11434/api/generate"
TIMEOUT_S = 60.0


# AI Native 시장 분석 prompt 샘플 — 실 사용 환경 모사
SAMPLE_PROMPT = """You are a crypto futures market analyst. Given the following market state, output a JSON object with keys:
- scenario: short string label (e.g., "BTC_TREND_ALT_WEAK")
- confidence: float 0.0~1.0
- style_preference: "scalp" | "swing" | "mixed"
- weapon_weights: dict[engine_name -> float 0.0~2.0] for engines: TrendPullback, Breakdown, MomentumBurst, VWAP, WyckoffSpring
- reasoning: 1-sentence explanation

MARKET STATE:
- BTC: $67,500, +1.2% / 24h, dominance 54.2%
- Funding (BTC/ETH/SOL): 0.0001 / 0.0002 / 0.0005
- Open Interest: +3.2% / 5min (BTC), -0.5% / 5min (alts)
- VIX: 14.5 (low), DXY: 103.5 (neutral)
- Recent liquidations (1h): $50M short, $5M long
- BTC 1h: EMA20>50, RSI 58, ADX 28

Output ONLY valid JSON, no other text."""


def call_ollama(model: str, prompt: str, timeout: float = TIMEOUT_S) -> tuple[str, float]:
    """Ollama /api/generate 동기 호출. (response_text, latency_ms) 반환."""
    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.2, "num_predict": 512},
    }).encode("utf-8")

    req = Request(OLLAMA_URL, data=body, headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        latency_ms = (time.time() - t0) * 1000.0
        return data.get("response", ""), latency_ms
    except URLError as e:
        latency_ms = (time.time() - t0) * 1000.0
        return f"ERROR: {e}", latency_ms


def try_parse_json(text: str) -> tuple[bool, dict | None]:
    """LLM 응답에서 JSON 파싱 시도. (success, parsed)."""
    text = text.strip()
    if text.startswith("```"):
        # ```json ... ``` 블록 제거
        lines = text.split("\n")
        text = "\n".join(lines[1:-1]) if lines[-1].startswith("```") else "\n".join(lines[1:])
    try:
        return True, json.loads(text)
    except json.JSONDecodeError:
        # 첫 { 와 마지막 } 사이만 시도
        try:
            s = text.index("{")
            e = text.rindex("}")
            return True, json.loads(text[s:e + 1])
        except (ValueError, json.JSONDecodeError):
            return False, None


def bench_model(model: str, runs: int = 1) -> dict:
    """단일 모델 N회 호출 → 통계."""
    print(f"\n=== {model} ===")
    latencies = []
    json_ok = 0
    has_required_keys = 0

    for i in range(runs):
        print(f"  run {i+1}/{runs}...", end=" ", flush=True)
        response, latency_ms = call_ollama(model, SAMPLE_PROMPT)
        latencies.append(latency_ms)

        parsed_ok, parsed = try_parse_json(response)
        if parsed_ok:
            json_ok += 1
            if parsed and all(k in parsed for k in ("scenario", "confidence", "weapon_weights")):
                has_required_keys += 1

        print(f"{latency_ms/1000:.1f}s  JSON_ok={parsed_ok}")

    return {
        "model": model,
        "runs": runs,
        "avg_latency_s": sum(latencies) / len(latencies) / 1000.0,
        "min_latency_s": min(latencies) / 1000.0,
        "max_latency_s": max(latencies) / 1000.0,
        "json_parse_rate": json_ok / runs,
        "schema_match_rate": has_required_keys / runs,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--models",
        default="qwen2.5:3b,qwen2.5:7b,deepseek-r1:7b,llama3:8b",
        help="Comma-separated model names",
    )
    parser.add_argument("--runs", type=int, default=2)
    args = parser.parse_args()

    models = [m.strip() for m in args.models.split(",") if m.strip()]
    results = []
    for m in models:
        try:
            results.append(bench_model(m, args.runs))
        except Exception as e:  # noqa: BLE001
            print(f"  [ERROR] {m}: {e}")
            results.append({"model": m, "error": str(e)})

    print("\n\n=== SUMMARY ===")
    print(f"{'model':<22} {'avg_s':<8} {'min_s':<8} {'max_s':<8} {'json%':<8} {'schema%':<8}")
    for r in results:
        if "error" in r:
            print(f"{r['model']:<22} ERROR: {r['error']}")
            continue
        print(
            f"{r['model']:<22} "
            f"{r['avg_latency_s']:<8.2f} "
            f"{r['min_latency_s']:<8.2f} "
            f"{r['max_latency_s']:<8.2f} "
            f"{r['json_parse_rate']*100:<8.0f} "
            f"{r['schema_match_rate']*100:<8.0f}"
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
