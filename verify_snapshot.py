"""Verify a Solana Float snapshot offline, using only the Python standard library."""

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
import json
import math
from pathlib import Path
import re
import sys


MAX_GAP_SECONDS = 48 * 3600
EXPECTED_RULE = {
    "max_gap_hours_exclusive": 48,
    "requires_valid_timestamps": True,
    "gap_is_absolute": True,
    "suppressed_metric_value": None,
    "timestamp_fields": ["market_time_reference", "solana_block_time"],
    "metric_fields": ["solana_share_pct", "solana_supply_value_usd"],
}


def as_decimal(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    result = Decimal(str(value))
    return result if result.is_finite() else None


def time_reference(value):
    try:
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        elif as_decimal(value) is not None:
            parsed = datetime.fromtimestamp(float(value), timezone.utc)
        else:
            return None
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, OverflowError, OSError):
        return None


def same_number(actual, expected):
    if expected is None:
        return actual is None
    value = as_decimal(actual)
    if value is None:
        return False
    # The collector serializes Decimal results as IEEE-754 doubles. Allow a
    # few final binary rounding bits, without an absolute epsilon for tiny amounts.
    actual_float, expected_float = float(value), float(expected)
    return (math.isfinite(actual_float) and math.isfinite(expected_float)
            and math.isclose(actual_float, expected_float, rel_tol=1e-15, abs_tol=0.0))


def verify_snapshot(snapshot):
    errors = []
    reports = []

    def check(condition, message):
        if not condition:
            errors.append(message)

    if not isinstance(snapshot, dict):
        return ["Snapshot must be a JSON object."], reports
    check(snapshot.get("schema_version") == 1, "Expected schema_version 1.")
    check(snapshot.get("chain") == "solana", "Expected chain solana.")
    methodology = snapshot.get("methodology") or {}
    check(isinstance(methodology, dict) and methodology.get("cross_source_comparison") == EXPECTED_RULE,
          "Cross-source methodology does not match the strict 48-hour rule.")
    sources = snapshot.get("sources") or {}
    if not isinstance(sources, dict):
        return errors + ["Snapshot sources must be an object."], reports
    solana = sources.get("solana") or {}
    llama = sources.get("defillama") or {}
    if not isinstance(solana, dict) or not isinstance(llama, dict):
        return errors + ["Source records must be objects."], reports
    rows = snapshot.get("assets")
    if not isinstance(rows, list):
        return errors + ["Snapshot assets must be an array."], reports

    complete_count = share_count = 0
    ids = set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            errors.append(f"Row {index} must be an object.")
            continue
        label = f"Row {index} ({row.get('symbol', '?')})"

        def expect(field, expected, *, numeric=False):
            actual = row.get(field)
            matches = same_number(actual, expected) if numeric else actual == expected
            check(field in row and matches, f"{label}: {field} is {actual!r}; expected {expected!r}.")

        asset_id = row.get("id")
        check(isinstance(asset_id, str) and bool(asset_id) and asset_id not in ids,
              f"{label}: missing or duplicate asset ID.")
        if isinstance(asset_id, str):
            ids.add(asset_id)

        raw = row.get("solana_amount_raw")
        decimals = row.get("decimals")
        for field in ("solana_amount_raw", "price_usd", "global_circulating_supply", "market_time_reference"):
            check(field in row, f"{label}: missing required field {field}.")
        supply = None
        if raw is None:
            expect("decimals", None)
        elif (isinstance(raw, str) and re.fullmatch(r"[0-9]+", raw)
              and type(decimals) is int and 0 <= decimals <= 255):
            with localcontext() as ctx:
                ctx.prec = max(50, len(raw))
                supply = Decimal(raw) / (Decimal(10) ** decimals)
        else:
            errors.append(f"{label}: invalid raw mint integer or decimals.")
        expect("solana_supply", supply, numeric=True)
        expect("solana_slot", solana.get("slot"))
        expect("solana_block_time", solana.get("block_time"))

        price = as_decimal(row.get("price_usd"))
        global_supply = as_decimal(row.get("global_circulating_supply"))
        for field, value in (("price_usd", price), ("global_circulating_supply", global_supply)):
            if row.get(field) is not None:
                check(value is not None and value > 0, f"{label}: {field} must be positive and finite.")

        market_time = time_reference(row.get("market_time_reference"))
        block_time = time_reference(row.get("solana_block_time"))
        market_source = row.get("market_source")
        if market_source == "coingecko":
            expect("market_time_reference", row.get("coingecko_updated_at"))
            expect("market_time_reference", row.get("market_data_timestamp"))
            expect("market_time_basis", "coingecko-last-updated" if market_time else None)
        elif market_source == "defillama":
            expect("market_time_reference", llama.get("last_modified"))
            expect("market_time_basis", "http-last-modified" if market_time else None)
            expect("market_data_timestamp", None)
            expect("coingecko_updated_at", None)

        complete = supply is not None and price is not None and price > 0 and global_supply is not None and global_supply > 0
        expect("status", "complete" if complete else "partial")
        expected_share = expected_value = seconds = None
        if not complete:
            comparison_status = "unavailable_inputs"
        else:
            complete_count += 1
            if market_time is None or block_time is None:
                comparison_status = "missing_or_invalid_time"
            else:
                seconds = abs((block_time - market_time).total_seconds())
                if seconds >= MAX_GAP_SECONDS:
                    comparison_status = "gap_at_or_above_limit"
                else:
                    comparison_status = "comparable"
                    with localcontext() as ctx:
                        ctx.prec = 50
                        expected_share = 100 * supply / global_supply
                        expected_value = supply * price
                    share_count += 1

        expect("market_to_block_seconds", seconds, numeric=True)
        expect("market_to_block_hours", None if seconds is None else seconds / 3600, numeric=True)
        expect("cross_source_comparison_status", comparison_status)
        expect("solana_share_pct", expected_share, numeric=True)
        expect("solana_supply_value_usd", expected_value, numeric=True)
        reports.append((row.get("symbol", "?"), supply, global_supply, expected_share,
                        expected_value, seconds, comparison_status))

    expected_coverage = {
        "requested_count": len(rows),
        "complete_count": complete_count,
        "partial_count": len(rows) - complete_count,
        "share_count": share_count,
    }
    coverage = snapshot.get("coverage")
    if not isinstance(coverage, dict):
        errors.append("Snapshot coverage must be an object.")
    else:
        for key, expected in expected_coverage.items():
            actual = coverage.get(key)
            check(type(actual) is int and actual == expected,
                  f"Coverage {key} is {actual!r}; expected {expected}.")
    return errors, reports


def self_test():
    """Check valid and intentionally inconsistent records around the time boundary."""
    anchor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    timestamp = anchor.isoformat()
    row = {
        "id": "example", "symbol": "TEST", "solana_slot": 1,
        "solana_amount_raw": "12345", "decimals": 3, "solana_supply": 12.345,
        "global_circulating_supply": 100, "price_usd": 1.01,
        "market_source": "coingecko", "market_time_basis": "coingecko-last-updated",
        "market_time_reference": timestamp, "coingecko_updated_at": timestamp,
        "market_data_timestamp": timestamp, "solana_block_time": timestamp,
        "solana_share_pct": 12.345, "solana_supply_value_usd": 12.46845,
        "market_to_block_seconds": 0, "market_to_block_hours": 0,
        "cross_source_comparison_status": "comparable", "status": "complete",
    }
    base = {
        "schema_version": 1, "chain": "solana", "assets": [row],
        "sources": {"solana": {"slot": 1, "block_time": timestamp}, "defillama": {}},
        "methodology": {"cross_source_comparison": EXPECTED_RULE},
        "coverage": {"requested_count": 1, "complete_count": 1, "partial_count": 0, "share_count": 1},
    }

    def test(name, document, valid=True):
        issues, _ = verify_snapshot(document)
        if bool(issues) == valid:
            raise AssertionError(f"{name}: expected {'pass' if valid else 'failure'}; issues={issues}")

    def case_at_gap(gap):
        state = deepcopy(base)
        asset = state["assets"][0]
        new_time = (anchor + timedelta(seconds=gap)).isoformat()
        asset.update({"market_time_reference": new_time, "coingecko_updated_at": new_time,
                      "market_data_timestamp": new_time, "market_to_block_seconds": abs(gap),
                      "market_to_block_hours": abs(gap) / 3600})
        if abs(gap) >= MAX_GAP_SECONDS:
            asset.update({"solana_share_pct": None, "solana_supply_value_usd": None,
                          "cross_source_comparison_status": "gap_at_or_above_limit"})
            state["coverage"]["share_count"] = 0
        return state

    test("valid coincident timestamps", base)
    for gap in (172799, -172799, 172800, -172800, 172801, -172801):
        test(f"signed gap {gap}", case_at_gap(gap))
    exact_limit = case_at_gap(MAX_GAP_SECONDS)
    exact_limit["assets"][0]["solana_share_pct"] = 12.345
    test("reject published ratio at 48 hours", exact_limit, valid=False)

    fallback = deepcopy(base)
    fallback["sources"]["defillama"]["last_modified"] = timestamp
    fallback["assets"][0].update(market_source="defillama", market_time_basis="http-last-modified",
                                 market_data_timestamp=None, coingecko_updated_at=None)
    test("DeFiLlama Last-Modified fallback", fallback)
    for missing_time in (None, "invalid", "2026-01-01T00:00:00"):
        missing = deepcopy(fallback)
        missing["sources"]["defillama"]["last_modified"] = missing_time
        missing["assets"][0].update(market_time_reference=missing_time, market_time_basis=None,
                                    solana_share_pct=None, solana_supply_value_usd=None,
                                    market_to_block_seconds=None, market_to_block_hours=None,
                                    cross_source_comparison_status="missing_or_invalid_time")
        missing["coverage"]["share_count"] = 0
        test(f"missing/invalid fallback timestamp {missing_time!r}", missing)

    missing_block = deepcopy(base)
    missing_block["sources"]["solana"]["block_time"] = None
    missing_block["assets"][0].update(solana_block_time=None, solana_share_pct=None,
                                      solana_supply_value_usd=None, market_to_block_seconds=None,
                                      market_to_block_hours=None,
                                      cross_source_comparison_status="missing_or_invalid_time")
    missing_block["coverage"]["share_count"] = 0
    test("missing block timestamp", missing_block)

    for unavailable in ("solana", "market"):
        partial = deepcopy(base)
        asset = partial["assets"][0]
        if unavailable == "solana":
            asset.update(solana_amount_raw=None, decimals=None, solana_supply=None)
        else:
            asset.update(global_circulating_supply=None, price_usd=None, market_source=None)
        asset.update(status="partial", solana_share_pct=None, solana_supply_value_usd=None,
                     market_to_block_seconds=None, market_to_block_hours=None,
                     cross_source_comparison_status="unavailable_inputs")
        partial["coverage"].update(complete_count=0, partial_count=1, share_count=0)
        test(f"missing {unavailable} data", partial)

    for field, erroneous in (("solana_amount_raw", "12.3"), ("decimals", True),
                             ("solana_supply", 12345), ("solana_share_pct", 10),
                             ("solana_supply_value_usd", 1), ("market_to_block_seconds", 1)):
        corrupted = deepcopy(base)
        corrupted["assets"][0][field] = erroneous
        test(f"reject inconsistent {field}", corrupted, valid=False)
    corrupted = deepcopy(base)
    corrupted["coverage"]["share_count"] = 0
    test("reject inconsistent coverage", corrupted, valid=False)
    print("PASS: offline regression cases (strict threshold in both directions, fallback, missing inputs, corrupt values).")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=Path(__file__).parent / "data" / "snapshot.json")
    parser.add_argument("--self-test", action="store_true", help="also run synthetic offline regression cases")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    try:
        with args.snapshot.open(encoding="utf-8-sig") as stream:
            snapshot = json.load(stream, parse_float=Decimal)
    except (OSError, ValueError) as exc:
        print(f"FAIL: cannot load {args.snapshot}: {exc}", file=sys.stderr)
        return 1
    errors, reports = verify_snapshot(snapshot)
    if errors:
        print(f"FAIL: {len(errors)} issue(s) in {args.snapshot}", file=sys.stderr)
        for message in errors:
            print(f"- {message}", file=sys.stderr)
        return 1

    def fmt(number, suffix=""):
        return "unavailable" if number is None else f"{number:,.2f}{suffix}"

    for symbol, supply, global_supply, share, value, seconds, status in reports:
        print(f"{symbol}: Solana {fmt(supply)}, global {fmt(global_supply)}, "
              f"ratio {fmt(share, '%')}, estimated USD {fmt(value)}, gap {fmt(seconds, 's')} ({status})")
    coverage = snapshot["coverage"]
    print(f"PASS: {coverage['requested_count']} requested, {coverage['complete_count']} complete, "
          f"{coverage['partial_count']} partial, {coverage['share_count']} comparable in {args.snapshot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
