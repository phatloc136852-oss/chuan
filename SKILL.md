---
name: chuan-solana-scoring
version: 1.2.0
description: Score and backtest Solana meme coin snapshots using fee and volume criteria. No live price tracking or trading.
---

# Chuan Solana Scoring

A deterministic, read-only heuristic tool for Solana meme coin risk/quality screening. It evaluates point-in-time metrics using `fee.json`, and can summarize forward-return backtests from CSV. **It does not fetch live data, provide financial advice, or execute trades.**

## Scoring a token
Call the local `chuan-evaluate` CLI with one JSON snapshot. Required fields:
- `age_hours`
- `market_cap_usd`
- `volume_24h_usd`
- `liquidity_usd`
- `fee_24h_usd`
- `cr10_pct`
- `holder_growth_24h_pct`
- `price_action` (`consolidation`, `higher_low`, `sideways`, `weak`, or `breakdown`)

Optional field: `pool_fee_tier_pct` (nominal fee percentage, warning-only comparison). Percentage inputs use percentage units, not fractions. Ratios are calculated from raw USD metrics. Use same pool scope and 24-hour window for fee, volume and liquidity. For CR10, exclude known LP/pool, burn, treasury and exchange wallets where possible. Missing input means incomplete, never zero.

## Hard screens and results
Thresholds are in `fee.json`. Hard rejects include token age <48 hours, market cap outside $50k–$5m, liquidity < $20k, liquidity/MC <5%, V/MC <2% or >80%, fee/volume <0.15% or >1.5%, and volume/liquidity >5x. A reject cannot be rescued by a high score. Other results are `pass` (>=70), `warn` (60–69.99), `fail` (<60), or `incomplete`. Inspect component points, `warnings`, and `missing_fields`; these are heuristics, not validated predictive signals.

## Backtesting
Use `chuan-backtest` with historical CSV snapshots and a forward-return column. Never include future return in input features. Include failed, rugged, or delisted tokens to avoid survivorship bias. Results are descriptive, not proof of future edge; validate with time-separated walk-forward tests and realistic fees/slippage.

## Read-only scan

Run `chuan-scan --limit 60` to discover and rank Solana token candidates from the public DexScreener feeds. The result is a partial market screen only; inspect status, coverage, warnings and missing fields before using a lead. It does not trade. See README for field definitions and risk boundaries.
