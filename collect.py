"""Collect stablecoin market data and Solana mint supplies, with optional CoinGecko API authentication."""

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib import request as http_request


ASSETS = (
    ("usd-coin", "USD Coin", "USDC", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
     "https://developers.circle.com/stablecoins/usdc-contract-addresses"),
    ("tether", "Tether", "USDT", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
     "https://github.com/DefiLlama/peggedassets-server/blob/master/src/adapters/peggedAssets/tether/config.ts#L38"),
    ("paypal-usd", "PayPal USD", "PYUSD", "2b1kV6DkPAnxd5ixfnxCpjxmKwqjjaYmCZfHsFu24GXo",
     "https://github.com/DefiLlama/peggedassets-server/blob/master/src/adapters/peggedAssets/paypal-usd/index.ts#L70"),
    ("first-digital-usd", "First Digital USD", "FDUSD", "9zNQRsGLjNKwCUU5Gq5LR8beUCPzQMVMqKAi3SSZh54u",
     "https://github.com/DefiLlama/peggedassets-server/blob/master/src/adapters/peggedAssets/first-digital-usd/index.ts#L21"),
)
MARKETS_QUERY = urlencode({
    "vs_currency": "usd",
    "ids": ",".join(asset[0] for asset in ASSETS),
    "sparkline": "false",
    "precision": "full",
})
MARKETS_URL = "https://api.coingecko.com/api/v3/coins/markets?" + MARKETS_QUERY
PRO_MARKETS_URL = "https://pro-api.coingecko.com/api/v3/coins/markets?" + MARKETS_QUERY
LLAMA_URL = "https://stablecoins.llama.fi/stablecoins?includePrices=true"
RPC_URLS = ("https://api.mainnet-beta.solana.com", "https://solana-rpc.publicnode.com")
TOKEN_PROGRAMS = {
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
}
TIMEOUT_SECONDS = 12
MAX_COMPARISON_HOURS = 48
MIN_COMPLETE = 2
TIME_CAVEAT = (
    "CoinGecko last_updated is its market record timestamp. DeFiLlama does not include per-asset update times in this endpoint, "
    "so HTTP Last-Modified is used only as the response timestamp proxy. The estimated mint USD value and supply ratio require "
    "both time references to be valid, with an absolute gap strictly less than 48 hours. Both are omitted if either timestamp "
    "is missing or invalid, or if the gap is 48 hours or more. The reference interval does not prove exact synchronization."
)


def cross_source_comparison_rule():
    return {
        "max_gap_hours_exclusive": MAX_COMPARISON_HOURS,
        "requires_valid_timestamps": True,
        "gap_is_absolute": True,
        "suppressed_metric_value": None,
        "timestamp_fields": ["market_time_reference", "solana_block_time"],
        "metric_fields": ["solana_share_pct", "solana_supply_value_usd"],
    }


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def utc_iso(value):
    try:
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            dt = datetime.fromtimestamp(value, tz=timezone.utc)
        else:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (AttributeError, ValueError, TypeError, OverflowError, OSError):
        return None


def http_time(value):
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, TypeError, OverflowError):
        return None


def coingecko_connection():
    pro_key = os.environ.get("COINGECKO_PRO_API_KEY", "").strip()
    if pro_key:
        return "pro", PRO_MARKETS_URL, ("x-cg-pro-api-key", pro_key)
    demo_key = os.environ.get("COINGECKO_DEMO_API_KEY", "").strip()
    if demo_key:
        return "demo", MARKETS_URL, ("x-cg-demo-api-key", demo_key)
    return "anonymous", MARKETS_URL, None


def request_json(url, payload=None, prefer_system_proxy=False, api_key_header=None):
    headers = {"Accept": "application/json", "User-Agent": "SolanaFloatDashboard/1.0"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    request = http_request.Request(url, data=body, headers=headers)
    if api_key_header is not None:
        # urllib does not forward unredirected headers when following redirects.
        request.add_unredirected_header(*api_key_header)
    opener = http_request.urlopen
    transport = "default"
    registry_proxies = getattr(http_request, "getproxies_registry", None)
    if prefer_system_proxy and registry_proxies:
        # A NO_PROXY-only environment can suppress Windows' configured HTTPS proxy
        # in urllib's default opener. Respect the existing Windows configuration.
        environment_proxies = http_request.getproxies_environment()
        if not environment_proxies.get("https"):
            configured_proxies = registry_proxies()
            if configured_proxies.get("https"):
                opener = http_request.build_opener(http_request.ProxyHandler(configured_proxies)).open
                transport = "windows-system-proxy"
    try:
        with opener(request, timeout=TIMEOUT_SECONDS) as response:
            raw = json.load(response, parse_float=Decimal)
            cache_age = response.headers.get("Age")
            return raw, {
                "retrieved_at": now_iso(),
                "http_date": http_time(response.headers.get("Date")),
                "last_modified": http_time(response.headers.get("Last-Modified")),
                "cache_age_seconds": cache_age if cache_age and cache_age.isascii() and cache_age.isdecimal() else None,
                "transport": transport,
            }
    except HTTPError as exc:
        retry_after = exc.headers.get("Retry-After")
        if api_key_header is not None:
            # Do not include server-controlled reason text or headers in authenticated errors.
            detail = f"HTTP {exc.code}"
            if retry_after:
                detail += " (Retry-After received; no retry this run)"
            raise RuntimeError(detail) from None
        detail = f"HTTP {exc.code}: {exc.reason}"
        if retry_after:
            detail += f" (Retry-After: {retry_after}; no retry this run)"
        raise RuntimeError(detail) from exc
    except (OSError, RuntimeError, ValueError) as exc:
        if api_key_header is not None:
            raise RuntimeError(f"Authenticated CoinGecko request failed ({type(exc).__name__})") from None
        raise


def rpc(url, method, params):
    data, timing = request_json(url, {
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
    }, prefer_system_proxy=(url == RPC_URLS[0]))
    if data.get("error"):
        error = data["error"]
        raise RuntimeError(f"{method}: {error.get('code')}, {error.get('message')}")
    if "result" not in data:
        raise ValueError(f"{method}: missing result")
    return data["result"], timing


def positive(value):
    try:
        number = Decimal(str(value))
        if number.is_finite() and number > 0:
            return number
    except InvalidOperation:
        pass
    return None


def number(value):
    return float(value) if value is not None else None


def blank_asset(spec):
    asset_id, name, symbol, mint, source = spec
    return {
        "id": asset_id,
        "name": name,
        "symbol": symbol,
        "mint": mint,
        "mint_source_url": source,
        "market_source": None,
        "price_source": None,
        "price_usd": None,
        "market_cap_usd": None,
        "market_cap_method": None,
        "global_circulating_supply": None,
        "coingecko_updated_at": None,
        "market_data_timestamp": None,
        "market_time_reference": None,
        "market_time_basis": None,
        "market_to_block_hours": None,
        "market_to_block_seconds": None,
        "cross_source_comparison_status": "unavailable_inputs",
        "defillama_solana_circulating_supply": None,
        "solana_supply": None,
        "solana_amount_raw": None,
        "decimals": None,
        "solana_slot": None,
        "solana_block_time": None,
        "solana_share_pct": None,
        "solana_supply_value_usd": None,
        "status": "partial",
        "errors": [],
    }


def collect_markets(rows, sources):
    coingecko = sources["coingecko"]
    auth_mode, markets_url, api_key_header = coingecko_connection()
    coingecko.update({"auth_mode": auth_mode, "markets_url": markets_url})
    try:
        result, timing = request_json(markets_url, prefer_system_proxy=True, api_key_header=api_key_header)
        if not isinstance(result, list):
            raise ValueError("Expected a list of market rows")
        coingecko.update(timing)
        by_id = {asset.get("id"): asset for asset in result}
    except (OSError, RuntimeError, ValueError) as exc:
        coingecko["errors"].append(str(exc))
        by_id = {}

    needs_fallback = []
    for row in rows:
        market = by_id.get(row["id"], {})
        supply = positive(market.get("circulating_supply"))
        price = positive(market.get("current_price"))
        if supply is None or price is None:
            needs_fallback.append(row)
            continue
        reported_cap = positive(market.get("market_cap"))
        timestamp = utc_iso(market.get("last_updated"))
        row.update({
            "market_source": "coingecko",
            "price_source": "coingecko",
            "price_usd": number(price),
            "market_cap_usd": number(reported_cap if reported_cap is not None else supply * price),
            "market_cap_method": "reported" if reported_cap is not None else "circulating_supply_times_price",
            "global_circulating_supply": number(supply),
            "coingecko_updated_at": timestamp,
            "market_data_timestamp": timestamp,
            "market_time_reference": timestamp,
            "market_time_basis": "coingecko-last-updated" if timestamp else None,
        })

    if not needs_fallback:
        return
    llama = sources["defillama"]
    try:
        result, timing = request_json(LLAMA_URL)
        by_id = {asset.get("gecko_id"): asset for asset in result["peggedAssets"]}
        llama.update(timing)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
        llama["errors"].append(str(exc))
        by_id = {}

    for row in needs_fallback:
        market = by_id.get(row["id"], {})
        supply = positive(market.get("circulating", {}).get("peggedUSD"))
        price = positive(market.get("price"))
        if supply is None or price is None:
            row["errors"].append("Global circulating supply or USD price unavailable from CoinGecko and DeFiLlama.")
            continue
        timestamp = llama.get("last_modified")
        chain_float = positive(market.get("chainCirculating", {}).get("Solana", {})
                               .get("current", {}).get("peggedUSD"))
        row.update({
            "market_source": "defillama",
            "price_source": market.get("priceSource") or "defillama",
            "price_usd": number(price),
            "market_cap_usd": number(supply * price),
            "market_cap_method": "circulating_supply_times_price",
            "global_circulating_supply": number(supply),
            "market_time_reference": timestamp,
            "market_time_basis": "http-last-modified" if timestamp else None,
            "defillama_solana_circulating_supply": number(chain_float),
        })


def read_mint(account):
    if not isinstance(account, dict) or account.get("owner") not in TOKEN_PROGRAMS:
        raise ValueError("Missing account or invalid token program owner")
    parsed = account["data"]["parsed"]
    if parsed["type"] != "mint" or not parsed["info"]["isInitialized"]:
        raise ValueError("Account is not an initialized SPL mint")
    info = parsed["info"]
    raw = info["supply"]
    decimals = info["decimals"]
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal():
        raise ValueError("Invalid raw mint supply")
    if not isinstance(decimals, int) or not 0 <= decimals <= 255:
        raise ValueError("Invalid mint decimals")
    return raw, decimals


def collect_solana(rows, source):
    mints = [row["mint"] for row in rows]
    for url in RPC_URLS:
        try:
            result, timing = rpc(url, "getMultipleAccounts", [
                mints, {"encoding": "jsonParsed", "commitment": "finalized"},
            ])
            slot = result["context"]["slot"]
            accounts = result["value"]
            if not isinstance(slot, int) or len(accounts) != len(rows):
                raise ValueError("Invalid account count or finalized slot")
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            source["errors"].append(f"{url}: {exc}")
            continue
        source.update(timing)
        source.update({"rpc_url": url, "slot": slot})
        block_time = None
        try:
            value, block_timing = rpc(url, "getBlockTime", [slot])
            block_time = utc_iso(value)
            if not block_time:
                raise ValueError("Missing or invalid block timestamp")
            source["block_time_retrieved_at"] = block_timing["retrieved_at"]
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            source["errors"].append(f"{url}: getBlockTime failed: {exc}")
        source["block_time"] = block_time
        for row, account in zip(rows, accounts):
            row["solana_slot"] = slot
            row["solana_block_time"] = block_time
            try:
                raw, decimals = read_mint(account)
                row.update({
                    "solana_amount_raw": raw,
                    "decimals": decimals,
                    "solana_supply": number(Decimal(raw).scaleb(-decimals)),
                })
            except (ValueError, TypeError, KeyError) as exc:
                row["errors"].append(f"Mint supply unavailable: {exc}")
        return
    for row in rows:
        row["errors"].append("Solana mint supply unavailable from public mainnet RPC endpoints.")


def derive_metrics(row):
    row.update({
        "solana_share_pct": None,
        "solana_supply_value_usd": None,
        "market_to_block_hours": None,
        "market_to_block_seconds": None,
        "cross_source_comparison_status": "unavailable_inputs",
        "status": "partial",
    })
    if row["solana_amount_raw"] is None or row["global_circulating_supply"] is None:
        return
    if row["price_usd"] is None:
        return
    row["status"] = "complete"
    block_reference = utc_iso(row["solana_block_time"])
    market_reference = utc_iso(row["market_time_reference"])
    if not block_reference or not market_reference:
        row["cross_source_comparison_status"] = "missing_or_invalid_time"
        row["errors"].append("Estimated USD mint value and supply ratio omitted: missing or invalid market or block timestamp.")
        return
    block_time = datetime.fromisoformat(block_reference)
    market_time = datetime.fromisoformat(market_reference)
    gap = abs(block_time - market_time)
    row["market_to_block_seconds"] = gap.total_seconds()
    row["market_to_block_hours"] = row["market_to_block_seconds"] / 3600
    if gap >= timedelta(hours=MAX_COMPARISON_HOURS):
        row["cross_source_comparison_status"] = "gap_at_or_above_limit"
        row["errors"].append(
            f"Estimated USD mint value and supply ratio omitted: absolute market-to-block gap is {gap}."
        )
        return
    row["cross_source_comparison_status"] = "comparable"
    supply = Decimal(row["solana_amount_raw"]).scaleb(-row["decimals"])
    global_supply = Decimal(str(row["global_circulating_supply"]))
    price = Decimal(str(row["price_usd"]))
    row["solana_supply_value_usd"] = number(supply * price)
    row["solana_share_pct"] = number(supply / global_supply * 100)


def collect():
    rows = [blank_asset(asset) for asset in ASSETS]
    sources = {
        "coingecko": {
            "markets_url": MARKETS_URL,
            "token_list_url": None,  # Mint identity is documented independently below.
            "retrieved_at": None,
            "errors": [],
        },
        "defillama": {
            "url": LLAMA_URL,
            "retrieved_at": None,
            "last_modified": None,
            "http_date": None,
            "errors": [],
        },
        "solana": {
            "rpc_url": None,
            "retrieved_at": None,
            "commitment": "finalized",
            "method": "getMultipleAccounts (jsonParsed) + getBlockTime",
            "slot": None,
            "block_time": None,
            "errors": [],
        },
    }
    collect_markets(rows, sources)
    collect_solana(rows, sources["solana"])
    for row in rows:
        derive_metrics(row)
    complete = sum(row["status"] == "complete" for row in rows)
    return {
        "schema_version": 1,
        "generated_at": now_iso(),
        "chain": "solana",
        "sources": sources,
        "coverage": {
            "requested_count": len(rows),
            "complete_count": complete,
            "partial_count": len(rows) - complete,
            "share_count": sum(row["solana_share_pct"] is not None for row in rows),
        },
        "methodology": {
            "ratio_definition": "100 × Solana mint supply in token units (raw integer divided by 10^decimals) / global circulating units. Approximation, not a circulating-market-share measurement.",
            "supply_caveat": "SPL or Token-2022 mint supply includes minted balances held, locked or reserved and omits other bridged mint variants. Global provider circulation excludes or treats some balances differently. DeFiLlama's Solana chain circulation is shown separately when available.",
            "price_caveat": "USD price is supplied by the market provider. Multiplying price by Solana mint supply gives a gross estimated mint value. DeFiLlama market cap is calculated from its global circulation and USD price.",
            "time_caveat": TIME_CAVEAT,
            "cross_source_comparison": cross_source_comparison_rule(),
            "global_supply_fields": "CoinGecko circulating_supply, or DeFiLlama circulating.peggedUSD (USD-pegged assets expressed at peg).",
            "minimum_complete_assets": MIN_COMPLETE,
        },
        "assets": rows,
    }


def write_snapshot(snapshot, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                         suffix=".tmp", delete=False) as stream:
            temp_path = Path(stream.name)
            json.dump(snapshot, stream, indent=2, ensure_ascii=True, allow_nan=False)
            stream.write("\n")
        temp_path.replace(output)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Set COINGECKO_PRO_API_KEY for Pro/Analyst or COINGECKO_DEMO_API_KEY for Demo. "
               "Pro takes precedence when both are set. With neither configured, the anonymous endpoint is used.",
    )
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "data" / "snapshot.json")
    args = parser.parse_args()
    snapshot = collect()
    coverage = snapshot["coverage"]
    if coverage["complete_count"] < MIN_COMPLETE:
        print(f"Only {coverage['complete_count']} complete rows; snapshot was not replaced.", file=sys.stderr)
        for name, source in snapshot["sources"].items():
            for error in source["errors"]:
                print(f"{name}: {error}", file=sys.stderr)
        return 1
    write_snapshot(snapshot, args.output)
    print(f"Saved {coverage['complete_count']}/{coverage['requested_count']} complete rows to {args.output}")
    for row in snapshot["assets"]:
        print(f"{row['symbol']}: {row['status']} ({row['market_source']}), slot={row['solana_slot']}")
    for name, source in snapshot["sources"].items():
        for error in source["errors"]:
            print(f"{name}: {error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
