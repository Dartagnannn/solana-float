# Solana Float

Solana Float is an interactive, reproducible explorer of USD stablecoin mint supplies on Solana and their global market circulation. It brings four observed assets (USDC, USDT, PYUSD and FDUSD) together with their prices, supply comparisons, source timestamps and finalized mint observations.

## Explore the dashboard

Double-click [index.html](index.html) to open the latest included report in a browser. The page is self-contained and works offline, including its charts, asset details and downloadable JSON data. A web server, wallet and API key are unnecessary for viewing.

![Dashboard overview](screenshots/overview.png)

![Asset detail and source evidence](screenshots/observation.png)

[Watch the product demonstration (MP4, 1 minute 33 seconds, English captions)](demo/solana-float.mp4).

## Publish on GitHub Pages

Upload the project files directly to the root of a public GitHub repository. In **Settings → Pages**, select **Deploy from a branch**, choose the branch with the project files (usually `main`) and `/(root)`, and save. Open the published URL shown in the Pages settings after deployment. The included empty `.nojekyll` marker tells GitHub Pages to serve the static files directly, and the dashboard needs no API key or server to run.

## Run locally

Install Python 3.11 or newer. The included Python scripts use the standard library. Open a terminal in this project directory.

To rebuild the self-contained report from the included snapshot without an internet connection, run

```sh
python build.py
```

To check the included snapshot for internal consistency, recalculate its derived metrics, and exercise the comparison boundary conditions offline, run

```sh
python verify_snapshot.py --self-test
```

To collect a new snapshot from the public APIs and regenerate the report, run

```sh
python collect.py
python build.py
```

The second command assumes that the first completed successfully. The collector prints its coverage and provider status. It atomically replaces `data/snapshot.json` when at least two assets have a mint supply, global circulating supply and USD price, and preserves the last snapshot with a nonzero exit code if coverage falls below that minimum. Timestamp eligibility for the derived metrics is evaluated separately.

### Optional CoinGecko credentials

The public-data collector works without credentials. A CoinGecko key can also be supplied for authenticated market requests.

| Environment variable | Endpoint | Request header |
|---|---|---|
| `COINGECKO_DEMO_API_KEY` | `https://api.coingecko.com` | `x-cg-demo-api-key` |
| `COINGECKO_PRO_API_KEY` | `https://pro-api.coingecko.com` | `x-cg-pro-api-key` |

An Analyst plan key uses `COINGECKO_PRO_API_KEY`. If both variables are set, the Pro configuration takes precedence. If neither is set, the collector uses the anonymous public endpoint. The collector transmits the key in a request header and records the selected authentication mode in newly collected snapshots.

See [`.env.example`](.env.example) for the available variables. Python reads these from the process environment. Load your environment file with your terminal or environment manager before running the collector. Keep your key private.

### Network configuration

Python's URL handling supports the standard `HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY` environment variables. For CoinGecko and the primary Solana RPC endpoint, the collector also respects Windows' configured HTTPS proxy when no HTTPS proxy is set in the environment. The snapshot records the selected transport.

If a proxy is needed, set its actual URL for the current terminal session, for example in PowerShell:

```powershell
$env:HTTPS_PROXY = 'http://127.0.0.1:7890'  # Replace with your proxy address and port.
python collect.py
```

## Data and methodology

| Input | Provider and method |
|---|---|
| Global circulating units, USD price, market cap and update time | [CoinGecko `/coins/markets`](https://docs.coingecko.com/reference/coins-markets) |
| Global circulating units and USD price, if the CoinGecko request fails or either value is unavailable | [DeFiLlama stablecoin API](https://stablecoins.llama.fi/stablecoins?includePrices=true), with `circulating.peggedUSD` interpreted at peg for the selected USD stablecoins |
| Mint supply, decimals and finalized slot | Solana mainnet [`getMultipleAccounts`](https://solana.com/docs/rpc/http/getmultipleaccounts) with `jsonParsed` encoding and `finalized` commitment |
| Finalized slot timestamp | Solana [`getBlockTime`](https://solana.com/docs/rpc/http/getblocktime) |

### How Coingecko API is used

CoinGecko's `/coins/markets` endpoint is the primary source of global circulating supply, USD price, market capitalization and each market record's `last_updated` for all four stablecoins. The collector uses circulating supply as the denominator of the mint-to-global-circulation ratio, price for the estimated gross mint value, and `last_updated` to determine whether the market and chain observations can be compared. The included December 2 snapshot uses CoinGecko data for all four assets. If a CoinGecko request fails or lacks a valid circulating supply or USD price, the collector may use DeFiLlama and records the fallback provider and available time reference explicitly.

Market data is provided by [CoinGecko](https://www.coingecko.com/) with the [CoinGecko API](https://docs.coingecko.com/). The [CoinGecko attribution guide](https://brand.coingecko.com/resources/attribution-guide) describes the source credit. DeFiLlama is credited where fallback data appears, and the chain inputs are provided by Solana RPC.

### How Solana is used

The collector observes the four SPL token mints on Solana mainnet. It reads their integer supply and decimal precision using finalized `getMultipleAccounts` with `jsonParsed` encoding, then calls `getBlockTime` for the observed slot. The snapshot keeps the mint addresses and their source links, exact raw integer supplies, decimal precision, market provider identities, timestamps and request metadata. Solana's public mainnet endpoint is used first, with PublicNode available as an alternative endpoint for the mint-account request. These read-only observations require no wallet or transaction.

### Derived metrics

Normalized mint supply is the raw mint supply divided by 10 raised to the token's decimal precision. The approximate mint-to-global-circulation ratio is normalized mint supply divided by global circulating units, multiplied by 100. The estimated gross mint value is normalized mint supply multiplied by the observed USD price.

**Timing rule.** Both the ratio and the USD mint valuation require valid market and Solana block time references with an absolute gap strictly less than 48 hours. Both metrics are omitted for missing or invalid timestamps and for a gap of 48 hours or more. The market time reference is CoinGecko's `last_updated` or, when using the DeFiLlama fallback, the response's HTTP `Last-Modified` value. That response-level proxy has no per-asset update time. A qualifying timestamp gap allows comparison of the observations but cannot establish exact synchronization.

**Supply definition.** SPL mint supply can include locked, reserved and treasury balances and may exclude tokens issued by other bridged mints. Market provider circulation has a different scope. The resulting ratio measures outstanding supply at the listed mint relative to provider-reported global circulation. DeFiLlama's Solana chain circulation, when available, is presented separately. The dashboard displays the supply ratio and estimated gross mint value when the timing rule is satisfied. The downloadable JSON snapshot records market capitalization using the provider's reported figure when available, or an estimate calculated as global circulating units multiplied by price.

## Included observed snapshot

The snapshot was generated on December 2, 2026 at `12:15:21 UTC`. CoinGecko supplied all four market records with `last_updated` equal to `12:14:54 UTC`. The Solana finalized slot is `476564861`, with block time `12:15:15 UTC`. The two source time references differ by 21 seconds.

| Asset | Solana mint supply (units) | Global circulating supply (CoinGecko) | Approximate ratio | Estimated gross mint value (USD) |
|---|---:|---:|---:|---:|
| USDC | 8,343,994,976.24 | 68,800,707,374.93 | 12.13% | 8,340,165,371.14 |
| USDT | 3,839,902,952.76 | 173,404,691,141.52 | 2.21% | 3,836,595,051.94 |
| PYUSD | 736,682,819.24 | 2,334,091,893.54 | 31.56% | 736,664,719.19 |
| FDUSD | 8,528,075.94 | 278,330,633.31 | 3.06% | 8,478,613.24 |

PYUSD has the highest mint-to-global-circulation ratio in this four-asset snapshot (31.56%). USDC has the largest outstanding Solana mint supply (8.344 billion units). The two rankings answer different questions about the relative and absolute scale of a listed mint. All four assets have complete observations, and none required the DeFiLlama fallback. A future collection may change the amounts, providers or coverage.

## Project files

| Path | Purpose |
|---|---|
| `collect.py` | Fetches market and Solana observations and calculates derived metrics |
| `data/snapshot.json` | Reproducible snapshot with observations, provenance and timestamps |
| `src/page.html`, `src/style.css`, `src/report.js` | The dashboard source |
| `build.py` | Embeds the snapshot and dashboard source into `index.html` |
| `verify_snapshot.py` | Checks the recorded snapshot inputs for internal consistency and independently recalculates derived metrics, timing rule and coverage |
| `index.html` | Single-file explorer that can be shared or hosted as a static page |
| `.nojekyll` | Empty marker for direct static-file publishing on GitHub Pages |
| `screenshots/` | Dashboard and observation-detail previews |
| `demo/solana-float.mp4` | Product demonstration with English captions |
