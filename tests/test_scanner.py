from chuan.scanner import discover_tokens, rank_pair, scan


def profile(address, **extra):
    return {"chainId": "solana", "tokenAddress": address, **extra}


def pair(address, **overrides):
    result = {
        "chainId": "solana", "pairAddress": "pool-" + address, "url": "https://dexscreener.com/solana/" + address,
        "baseToken": {"address": address, "name": "Test", "symbol": "T"},
        "quoteToken": {"address": "So11111111111111111111111111111111111111112", "name": "SOL", "symbol": "SOL"},
        "volume": {"h24": 120_000}, "liquidity": {"usd": 60_000}, "marketCap": 600_000,
        "fdv": 700_000, "pairCreatedAt": 1_000_000,
        "txns": {"h24": {"buys": 60, "sells": 40}}, "priceChange": {"h24": 10},
    }
    result.update(overrides)
    return result


def test_discovery_deduplicates_and_uses_only_solana():
    feeds = {
        "/token-profiles/latest/v1": [profile("A"), profile("B", chainId="ethereum")],
        "/token-boosts/latest/v1": [profile("A", amount=2), profile("C")],
        "/token-boosts/top/v1": [profile("D")],
    }
    got = discover_tokens(lambda url: next(value for key, value in feeds.items() if url.endswith(key)), 10)
    assert [item["tokenAddress"] for item in got] == ["A", "C", "D"]


def test_pair_rank_shows_missing_full_rubric_data_and_no_false_pass():
    result = rank_pair(pair("TOKEN"), profile("TOKEN"), now_ms=1_000_000 + 72 * 3_600_000)
    assert result["screen_score"] is not None
    assert result["status"] == "screen_only"
    assert result["full_chuan_status"] == "incomplete"
    assert {"fee_24h_usd", "cr10_pct", "holder_growth_24h_pct"}.issubset(result["missing_fields"])
    assert "Mint/freeze authority, holder concentration, fee quality and liquidity lock are not verified by this scan" in result["warnings"]


def test_sub_minimum_pool_liquidity_is_rejected():
    result = rank_pair(pair("TOKEN", liquidity={"usd": 10_000}), profile("TOKEN"), now_ms=1_000_000 + 72 * 3_600_000)
    assert result["status"] == "reject"
    assert result["reject_reasons"]


def test_scan_uses_deepest_pool_per_candidate_and_boost_not_score():
    t0 = 1_000_000
    feeds = {
        "/token-profiles/latest/v1": [profile("TOKEN")],
        "/token-boosts/latest/v1": [profile("TOKEN", amount=999)],
        "/token-boosts/top/v1": [],
        "/tokens/v1/solana/TOKEN": [pair("TOKEN", pairAddress="small", liquidity={"usd": 10_000}), pair("TOKEN", pairAddress="deep", liquidity={"usd": 60_000})],
    }
    result = scan(get_json=lambda url: next(v for k, v in feeds.items() if url.endswith(k)), now_ms=t0 + 72 * 3_600_000)
    item = result["candidates"][0]
    assert item["pair_address"] == "deep"
    assert item["metrics"]["liquidity_usd_selected_pool"] == 60_000
    assert item["status"] == "screen_only"
    assert item["full_chuan_status"] == "incomplete"
    assert any("boosted discovery" in warning for warning in item["warnings"])
    assert result["read_only"] is True
