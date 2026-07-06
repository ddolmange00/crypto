# CRYPTO PROJECT

Risk-first crypto futures trading scaffold inspired by the
`scanner -> signal -> risk -> execution -> review` workflow.

**Recommended execution mode: `binance_virtual` (Binance USD-M Futures testnet).**
The `paper` mode is available for offline smoke tests. Binance mainnet order
endpoints are permanently blocked — live/real trading is not supported under
any configuration.

## Quick Start

```bash
python main.py --health
python main.py --once --no-execute
pytest tests/ -q
```

If your shell only has `python3`, the equivalent commands are:

```bash
python3 main.py --health
python3 main.py --once --no-execute
python3 -m pytest tests/ -q
```

`main.py` is pinned to `binance_virtual`. Use `--once --no-execute` for
scan/signal-only smoke checks.

To send risk-gated orders to Binance Futures virtual/testnet, provide testnet
credentials in environment variables and run `--once` without `--no-execute`:

```bash
export BINANCE_TESTNET_API_KEY=...
export BINANCE_TESTNET_SECRET_KEY=...
python main.py --once
```

Telegram entry alerts are optional. When configured, accepted entry orders
(`filled`, `new`, or `partially_filled`) send a Telegram message:

```bash
export TELEGRAM_BOT_TOKEN=...
export TELEGRAM_CHAT_ID=...
```

TradingView chart markers live in:

```text
tradingview/crypto_project_macro_bias.pine
```

The long-lived system map for humans and external AI collaborators lives in:

```text
docs/architecture/SYSTEM_ARCHITECTURE.md
```

The active Phase board and repository file-role map live in:

```text
pipeline/board/pipeline/board/phase/PROGRESS.md
pipeline/board/PROJECT_FILE_INDEX.md
```

## Current Scope

- Phase 0 project structure
- Long-lived system architecture map for external AI collaboration
- Testnet-first policy: binance_virtual is the recommended mode; paper is for offline smoke tests; live trading is permanently blocked
- Paper broker interface and in-memory bidirectional paper broker (long/short)
- Binance USD-M Futures virtual/testnet broker adapter
- Optional Telegram entry notifications
- TradingView Pine v6 macro-bias signal overlay
- Risk gate skeleton with leverage, symbol, kill-switch, and position checks
- Stop-loss based paper position sizing with a per-trade risk cap
- Static market data scanner for smoke tests
- Crypto futures analysis layer adapted from STOCKBOT_V2 patterns:
  multi-timeframe trend, volatility regime, event risk, and orderbook pressure
- US risk-asset directional bias layer:
  Nasdaq/S&P 500, VIX, dollar/yields, macro releases, mega-cap earnings,
  speeches, and social shocks feed long/short-favored posture
- Component-based market bias package with event severity/TTL policy
- Runtime state store scaffolds for position, exposure, cooldown, regime, and session state
- Replay runner that reuses the live `MarketSnapshot` schema
- Orderbook confluence capped as an auxiliary signal
- Trend Pullback v0 signal module skeleton
- JSONL review journal
- Active Phase roadmap lives in `pipeline/board/pipeline/board/phase/PROGRESS.md`

## Non-Goals

- No real trading — Binance mainnet order endpoints are permanently blocked
- No Binance real order endpoint
- No Binance mainnet/live switch
- No leverage above the configured testnet cap
- No martingale, averaging down, or cross-margin automation
