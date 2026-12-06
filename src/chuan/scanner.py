"""Read-only Solana candidate discovery and ranking via the public DexScreener API.

This module never connects to a wallet, signs transactions, or submits trades. The
market screen is deliberately distinct from chuan's fee/holder scoring rubric: the
public discovery feed does not provide all fields required by that rubric.
"""
from __future__ import annotations

import json
import math
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from chuan.scorer import load_config

API = "https://api.dexscreener.com"
HEADERS = {"Accept": "application/json", "User-Agent": "chuan-readonly-scanner/0.1"}


class ScannerError(RuntimeError):
    """A discovery or market-data request could not be completed safely."""


def _get_json(url: str, timeout: float = 15.0) -> Any:
    request = Request(url, headers=HEADERS, method="GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise ScannerError(f"Data provider returned HTTP {response.status}")
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise ScannerError(f"Data provider returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ScannerError(f"Could not retrieve valid market data: {exc}") from exc


def _as_list(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("pairs", "tokens", "data"):
            if isinstance(payload.get(key), list):
                return [item for item in payload[key] if isinstance(item, dict)]
        return [payload] if payload.get("tokenAddress") else []
    return []


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return min(high, max(low, value))


def _band(value: float | None, bands: list[tuple[float, float, float]]) -> float | None:
    if value is None:
        return None
    for low, high, points in bands:
        if low <= value < high:
            return points
    return 0.0


def _dedupe_profiles(lists: list[list[dict[str, Any]]], limit: int) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result = []
    for items in lists:
        for item in items:
            if str(item.get("chainId", "")).lower() != "solana":
                continue
            address = item.get("tokenAddress")
            if not isinstance(address, str) or not address or address in seen:
                continue
            seen.add(address)
            result.append(item)
            if len(result) >= limit:
                return result
    return result


def discover_tokens(get_json: Callable[[str], Any] = _get_json, limit: int = 60) -> list[dict[str, Any]]:
    """Combine latest profiles and boost lists. Boosts identify visibility, not quality."""
    if not 1 <= limit <= 300:
        raise ValueError("limit must be between 1 and 300")
    feeds = []
    for endpoint in ("/token-profiles/latest/v1", "/token-boosts/latest/v1", "/token-boosts/top/v1"):
        feeds.append(_as_list(get_json(API + endpoint)))
    merged = _dedupe_profiles(feeds, limit)
    boosted = {str(item.get("tokenAddress")) for feed in feeds[1:] for item in feed if str(item.get("chainId", "")).lower() == "solana"}
    for item in merged:
        item["is_boosted"] = str(item.get("tokenAddress")) in boosted
    return merged


def _candidate_pairs(payload: Any, token_address: str) -> list[dict[str, Any]]:
    pairs = _as_list(payload)
    return [p for p in pairs if str(p.get("chainId", "")).lower() == "solana"
            and token_address in (p.get("baseToken", {}).get("address"), p.get("quoteToken", {}).get("address"))]


def _pick_pair(pairs: list[dict[str, Any]]) -> dict[str, Any] | None:
    # Use one deepest pool: summing pools could double-count volume relative to liquidity.
    return max(pairs, key=lambda p: _num((p.get("liquidity") or {}).get("usd")) or 0, default=None)


def _price_action(change: float | None) -> str | None:
    if change is None:
        return None
    if change <= -25:
        return "breakdown"
    if change < -5:
        return "weak"
    if change < 5:
        return "sideways"
    if change <= 30:
        return "higher_low"  # proxy from 24h change only; not chart structure verification
    return "weak"  # overheating is not rewarded by the screening score


def rank_pair(pair: dict[str, Any], profile: dict[str, Any], now_ms: int | None = None) -> dict[str, Any]:
    base = pair.get("baseToken") or {}
    address = str(profile.get("tokenAddress") or base.get("address") or "")
    # Orient the selected pair to the candidate even if it is the quote token.
    if base.get("address") != address:
        base = pair.get("quoteToken") or base
    volume = _num((pair.get("volume") or {}).get("h24"))
    liquidity = _num((pair.get("liquidity") or {}).get("usd"))
    market_cap = _num(pair.get("marketCap")) or _num(pair.get("fdv"))
    market_cap_basis = "marketCap" if _num(pair.get("marketCap")) is not None else ("fdv_proxy" if _num(pair.get("fdv")) is not None else None)
    txns = (pair.get("txns") or {}).get("h24") or {}
    buys, sells = _num(txns.get("buys")), _num(txns.get("sells"))
    buy_share = buys / (buys + sells) if buys is not None and sells is not None and buys + sells > 0 else None
    price_change = _num((pair.get("priceChange") or {}).get("h24"))
    created = _num(pair.get("pairCreatedAt"))
    age_hours = max(0.0, ((now_ms if now_ms is not None else int(time.time() * 1000)) - created) / 3_600_000) if created is not None else None
    vmc = volume / market_cap * 100 if volume is not None and market_cap and market_cap > 0 else None
    lmc = liquidity / market_cap * 100 if liquidity is not None and market_cap and market_cap > 0 else None
    vl = volume / liquidity if volume is not None and liquidity and liquidity > 0 else None

    # Transparent screening-only subscore (not the chuan full score / not a probability).
    parts = {
        "volume_to_market_cap": (_band(vmc, [(0, 2, 0), (2, 5, 10), (5, 15, 22), (15, 30.000001, 30), (30.000001, 40, 20), (40, 50, 10), (50, math.inf, 0)]), 30),
        "liquidity_to_market_cap": (_band(lmc, [(0, 5, 0), (5, 8, 12), (8, 10, 17), (10, math.inf, 20)]), 20),
        "volume_to_liquidity": (_band(vl, [(0, .2, 0), (.2, .5, 3), (.5, 2.000001, 15), (2.000001, 3, 8), (3, 5.000001, 3), (5.000001, math.inf, 0)]), 15),
        "buy_sell_balance": ((15 * _clamp((buy_share - .40) / .20) if buy_share is not None else None), 15),
        "24h_price_change": ((10 if 5 <= price_change <= 30 else 6 if 0 <= price_change < 5 else 3 if -5 <= price_change < 0 else 0) if price_change is not None else None, 10),
        "pair_age": ((10 if age_hours is not None and age_hours >= 48 else 0) if age_hours is not None else None, 10),
    }
    available = sum(weight for value, weight in parts.values() if value is not None)
    earned = sum(value for value, _ in parts.values() if value is not None)
    screen_score = round(earned / available * 100, 1) if available else None
    hard = load_config()["scoring"]["rubric"]["hard_filters"]
    reject_reasons = []
    if age_hours is not None and age_hours < hard["min_age_hours"]:
        reject_reasons.append("Selected pair age is below chuan's configured minimum (pair-age proxy only)")
    if market_cap is not None and not hard["market_cap_min_usd"] <= market_cap <= hard["market_cap_max_usd"]:
        reject_reasons.append("Market cap/FDV is outside chuan's configured range")
    if liquidity is not None and liquidity < hard["liquidity_min_usd"]:
        reject_reasons.append("Selected-pool liquidity is below chuan's configured minimum")
    if lmc is not None and lmc < hard["liquidity_to_mc_min_pct"]:
        reject_reasons.append("Liquidity/market cap is below chuan's configured minimum")
    if vmc is not None and not hard["volume_to_mc_min_pct"] <= vmc <= hard["volume_to_mc_max_pct"]:
        reject_reasons.append("24h volume/market cap is outside chuan's configured limits")
    if vl is not None and vl > hard["volume_to_liquidity_max"]:
        reject_reasons.append("24h volume/liquidity exceeds chuan's configured limit")
    missing = []
    if market_cap is None: missing.append("market_cap_or_fdv")
    if volume is None: missing.append("volume_24h")
    if liquidity is None: missing.append("liquidity")
    if age_hours is None: missing.append("selected_pair_created_at")
    if buy_share is None: missing.append("buy_sell_counts_24h")
    if price_change is None: missing.append("price_change_24h")
    # These feed fields are insufficient to calculate chuan's full score.
    missing.extend(["fee_24h_usd", "cr10_pct", "holder_growth_24h_pct", "price_action_structure"])
    warnings = []
    if profile.get("is_boosted"):
        warnings.append("This token appears in a paid/boosted discovery feed; visibility is not evidence of quality")
    if market_cap_basis == "fdv_proxy": warnings.append("FDV is used as a market-cap proxy; verify circulating market cap")
    if price_change is not None and price_change > 50:
        warnings.append("24h price rise exceeds 50%; possible momentum/volatility chase")
    if price_change is not None and price_change < -30:
        warnings.append("24h price decline exceeds 30%; severe momentum/volatility risk")
    if buy_share is not None and buy_share > .7:
        warnings.append("Buy-heavy transaction count can be wash activity or split-wallet activity; verify independently")
    if age_hours is not None:
        warnings.append("Pair age is only a proxy; it is not verified token creation age")
    warnings += ["Mint/freeze authority, holder concentration, fee quality and liquidity lock are not verified by this scan"]
    txns_total = (buys + sells) if buys is not None and sells is not None else None
    confidence = round(100 * (sum(v is not None for v in [volume, liquidity, market_cap, age_hours, buy_share, price_change]) / 6), 1)
    discovery_source = "latest profile" if not profile.get("is_boosted") else "boosted feed (visibility signal only)"
    return {
        "name": base.get("name"), "symbol": base.get("symbol"), "address": address,
        "chain": "solana", "pair_address": pair.get("pairAddress"), "pair_url": pair.get("url"),
        "not_financial_advice": True,
        "screen_score": screen_score, "score_out_of": 100, "score_type": "relative market screen; not a probability or buy recommendation",
        "observed_weight_points": round(earned, 1), "available_weight_points": available,
        "data_coverage_pct": confidence,
        "status": "reject" if reject_reasons else ("screen_only" if confidence == 100 else "incomplete"),
        "full_chuan_status": "incomplete",
        "reject_reasons": reject_reasons, "warnings": warnings, "missing_fields": missing,
        "metrics": {"selected_pair_age_hours": round(age_hours, 1) if age_hours is not None else None,
            "market_cap_usd": market_cap, "market_cap_basis": market_cap_basis,
            "volume_24h_usd": volume, "liquidity_usd_selected_pool": liquidity,
            "volume_to_market_cap_pct": round(vmc, 3) if vmc is not None else None,
            "liquidity_to_market_cap_pct": round(lmc, 3) if lmc is not None else None,
            "volume_to_liquidity": round(vl, 3) if vl is not None else None,
            "buys_24h": buys, "sells_24h": sells, "buy_share_of_count": round(buy_share, 3) if buy_share is not None else None,
            "transactions_24h": txns_total, "price_change_24h_pct": price_change},
        "components": {key: {"points": round(value, 2) if value is not None else None, "max_points": weight}
                       for key, (value, weight) in parts.items()},
        "discovery_source": discovery_source,
        "scan_time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def scan(limit: int = 60, get_json: Callable[[str], Any] = _get_json, now_ms: int | None = None) -> dict[str, Any]:
    profiles = discover_tokens(get_json, limit)
    scored = []
    for start in range(0, len(profiles), 30):
        batch = profiles[start:start + 30]
        addresses = [str(p["tokenAddress"]) for p in batch]
        payload = get_json(API + "/tokens/v1/solana/" + quote(",".join(addresses), safe=","))
        pairs = _as_list(payload)
        for profile in batch:
            address = str(profile["tokenAddress"])
            matching = _candidate_pairs(pairs, address)
            chosen = _pick_pair(matching)
            if chosen is None:
                continue
            enriched = dict(profile)
            # Carry visibility as a warning-only datum, never as ranking weight.
            enriched["is_boosted"] = profile.get("is_boosted", False)
            scored.append(rank_pair(chosen, enriched, now_ms))
    scored.sort(key=lambda item: (item["status"] == "reject", -(item["screen_score"] or 0), -(item["metrics"]["transactions_24h"] or 0)))
    for index, item in enumerate(scored, 1):
        item["rank"] = index
    return {"provider": "DexScreener public API", "read_only": True,
            "discovery_scope": "latest token profiles plus latest/top boosted lists; not an exhaustive Solana token universe",
            "ranking_note": "Paid boosts do not increase score. One deepest-liquidity pool is used per token.",
            "scan_time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "candidate_count": len(scored), "candidates": scored}
