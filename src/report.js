(() => {
  'use strict';

  const byId = id => document.getElementById(id);
  const snapshot = JSON.parse(byId('snapshot-data').textContent);
  const assets = Array.isArray(snapshot.assets) ? snapshot.assets : [];
  const sources = snapshot.sources ?? {};
  const unavailable = 'Unavailable';
  const integer = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 });
  const units = new Intl.NumberFormat('en-US', { maximumFractionDigits: 6 });
  const dollars = new Intl.NumberFormat('en-US', {
    style: 'currency', currency: 'USD', maximumFractionDigits: 2,
  });
  const compactDollars = new Intl.NumberFormat('en-US', {
    style: 'currency', currency: 'USD', notation: 'compact', maximumFractionDigits: 2,
  });
  const price = new Intl.NumberFormat('en-US', {
    style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 8,
  });
  const percent = value => `${value.toFixed(2)}%`;
  const isAmount = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
  const format = (value, formatter) => isAmount(value) ? formatter.format(value) : unavailable;

  const metrics = {
    ratio: {
      caption: 'Listed Solana mint supply ÷ global circulating units. Bars show a common scale; select any asset to inspect its inputs.',
      field: 'solana_share_pct',
      chartFormat: percent,
      detailFormat: percent,
    },
    value: {
      caption: 'Listed Solana mint supply × observed market price in USD. Bars show a common scale.',
      field: 'solana_supply_value_usd',
      chartFormat: value => compactDollars.format(value),
      detailFormat: value => dollars.format(value),
    },
  };

  let metric = 'ratio';
  let selected = assets[0];

  function parseTime(value) {
    if (typeof value !== 'string') return null;
    const match = /^(\d{4})-(\d{2})-(\d{2})T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/i.exec(value);
    if (!match) return null;
    const [, year, month, day] = match.map(Number);
    const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
    const monthDays = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    const milliseconds = Date.parse(value);
    if (day < 1 || day > (monthDays[month - 1] ?? 0) || !Number.isFinite(milliseconds)) return null;
    return milliseconds;
  }

  function showTime(value) {
    const milliseconds = parseTime(value);
    if (milliseconds === null) return unavailable;
    return new Date(milliseconds).toISOString().replace('T', ' ').replace('.000Z', ' UTC').replace(/Z$/, ' UTC');
  }

  function gapInSeconds(asset) {
    const market = parseTime(asset.market_time_reference);
    const block = parseTime(asset.solana_block_time);
    return market === null || block === null ? null : Math.abs(block - market) / 1000;
  }

  function showGap(seconds) {
    if (seconds === null) return unavailable;
    if (seconds < 60) return `${units.format(seconds)} s`;
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const remainder = seconds % 60;
    return `${hours ? `${hours} h ` : ''}${minutes} min ${units.format(remainder)} s`;
  }

  function metricValue(asset, type) {
    const gap = gapInSeconds(asset);
    if (gap === null || gap >= 48 * 60 * 60 || asset.cross_source_comparison_status !== 'comparable') return null;
    const value = asset[metrics[type].field];
    return isAmount(value) ? value : null;
  }

  function showMetric(asset, type) {
    const value = metricValue(asset, type);
    return value === null ? unavailable : metrics[type].detailFormat(value);
  }

  function marketProvider(value) {
    if (value === 'coingecko') return 'CoinGecko';
    if (value === 'defillama') return 'DeFiLlama (fallback)';
    return unavailable;
  }

  function priceProvider(asset) {
    const value = asset.price_source;
    const provider = marketProvider(value);
    if (provider !== unavailable) return provider;
    if (asset.market_source === 'defillama' && typeof value === 'string' && value.trim()) return value;
    return unavailable;
  }

  function timeBasis(asset) {
    if (parseTime(asset.market_time_reference) === null) return unavailable;
    if (asset.market_time_basis === 'coingecko-last-updated') return 'CoinGecko last_updated';
    if (asset.market_time_basis === 'http-last-modified') return 'HTTP Last-Modified (response proxy)';
    return unavailable;
  }

  function rawSupply(asset) {
    return typeof asset.solana_amount_raw === 'string' && /^\d+$/.test(asset.solana_amount_raw)
      ? asset.solana_amount_raw : unavailable;
  }

  function mintUnits(asset) {
    const raw = rawSupply(asset);
    const decimals = asset.decimals;
    if (raw === unavailable || !Number.isInteger(decimals) || decimals < 0 || decimals > 255) return unavailable;
    // Keep the chain's exact integer precision when converting to display units.
    const padded = raw.padStart(decimals + 1, '0');
    const whole = padded.slice(0, padded.length - decimals);
    const fraction = padded.slice(whole.length).replace(/0+$/, '');
    const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
    return fraction ? `${grouped}.${fraction}` : grouped;
  }

  function element(tag, className, content) {
    const result = document.createElement(tag);
    if (className) result.className = className;
    if (content !== undefined) result.textContent = content;
    return result;
  }

  function detailField(label, value, raw = false) {
    const row = element('div', 'field');
    row.append(element('dt', '', label), element('dd', raw ? 'raw' : '', value));
    return row;
  }

  function sourceLink(label, value) {
    if (typeof value !== 'string') return null;
    let url;
    try { url = new URL(value); } catch { return null; }
    if (!['http:', 'https:'].includes(url.protocol)) return null;
    const link = element('a', '', label);
    link.href = url.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
  }

  function showAsset(asset) {
    const fields = byId('asset-fields');
    const links = byId('source-links');
    fields.replaceChildren();
    links.replaceChildren();
    if (!asset) {
      byId('asset-name').textContent = 'No assets';
      byId('asset-summary').textContent = 'The snapshot has no mint observations.';
      return;
    }

    byId('asset-name').textContent = `${asset.symbol || 'Asset'} · ${asset.name || 'Unknown'}`;
    const provider = marketProvider(asset.market_source);
    const gap = gapInSeconds(asset);
    const derived = metricValue(asset, 'ratio') !== null || metricValue(asset, 'value') !== null;
    const quality = asset.status === 'complete' ? 'Complete inputs' : 'Partial inputs';
    let conclusion = 'Derived metrics unavailable because required observations are missing.';
    if (asset.status === 'complete') {
      if (gap === null) conclusion = 'Derived metrics require valid market and block timestamps.';
      else if (gap >= 48 * 60 * 60) conclusion = 'Derived metrics withheld because the time gap is at least 48 hours.';
      else if (derived) conclusion = `${showGap(gap)} between market and block observations.`;
    }
    byId('asset-summary').textContent = `${quality} · ${provider}. ${conclusion}`;

    const rows = [
      ['Mint supply (raw integer)', rawSupply(asset), true],
      ['Mint decimals', format(asset.decimals, integer)],
      ['Mint supply (tokens)', mintUnits(asset)],
      ['Global circulating units', format(asset.global_circulating_supply, units)],
      ['Observed USD price', format(asset.price_usd, price)],
      ['Supply ratio', showMetric(asset, 'ratio')],
      ['Estimated mint value', showMetric(asset, 'value')],
      ['Market source', provider],
      ['Price source', priceProvider(asset)],
      ['Market time (UTC)', showTime(asset.market_time_reference)],
      ['Market time basis', timeBasis(asset)],
      ['Block time (UTC)', showTime(asset.solana_block_time)],
      ['Absolute time gap', showGap(gap)],
      ['Finalized slot', format(asset.solana_slot, integer)],
      ['Mint address', asset.mint || unavailable, true],
    ];
    if (asset.market_source === 'defillama' || isAmount(asset.defillama_solana_circulating_supply)) {
      rows.push(['DeFiLlama Solana circulation (separate)', format(asset.defillama_solana_circulating_supply, units)]);
    }
    if (Array.isArray(asset.errors) && asset.errors.length) rows.push(['Data notes', asset.errors.join(' | ')]);
    fields.append(...rows.map(row => detailField(...row)));

    let marketLink = null;
    if (asset.market_source === 'coingecko') marketLink = sourceLink('CoinGecko markets API', sources.coingecko?.markets_url);
    else if (asset.market_source === 'defillama') marketLink = sourceLink('DeFiLlama stablecoins API', sources.defillama?.url);
    const availableLinks = [
      sourceLink('Mint identity source', asset.mint_source_url),
      asset.mint ? sourceLink('View mint on Solana Explorer', `https://explorer.solana.com/address/${encodeURIComponent(asset.mint)}`) : null,
      sourceLink('Solana RPC endpoint', sources.solana?.rpc_url),
      marketLink,
    ];
    links.append(...availableLinks.filter(Boolean));
  }

  function renderChart(restoreFocus = false) {
    const chart = byId('chart');
    byId('ratio-tab').setAttribute('aria-pressed', String(metric === 'ratio'));
    byId('value-tab').setAttribute('aria-pressed', String(metric === 'value'));
    byId('chart-context').textContent = metrics[metric].caption;

    const sorted = assets.map(asset => ({ asset, value: metricValue(asset, metric) }))
      .sort((a, b) => (b.value ?? -1) - (a.value ?? -1));
    const maximum = Math.max(0, ...sorted.map(entry => entry.value ?? 0));
    chart.replaceChildren();
    if (!sorted.length) chart.append(element('p', 'caption', 'No assets in the snapshot.'));

    let focusedRow;
    for (const { asset, value } of sorted) {
      const row = element('button', 'chart-row');
      row.type = 'button';
      row.setAttribute('aria-pressed', String(asset === selected));
      const symbol = element('span', 'asset-symbol', asset.symbol || '—');
      const track = element('span', 'track');
      track.setAttribute('aria-hidden', 'true');
      const fill = element('span', 'fill');
      fill.style.display = 'block';
      fill.style.width = `${value !== null && maximum > 0 ? value / maximum * 100 : 0}%`;
      track.append(fill);
      const figure = value === null ? element('span', 'figure missing', unavailable)
        : element('span', 'figure', metrics[metric].chartFormat(value));
      row.append(symbol, track, figure);
      row.addEventListener('click', () => {
        selected = asset;
        renderChart(document.activeElement === row);
        showAsset(selected);
      });
      chart.append(row);
      if (asset === selected) focusedRow = row;
    }
    if (restoreFocus) focusedRow?.focus({ preventScroll: true });
  }

  byId('asset-count').textContent = integer.format(assets.length);
  byId('ratio-count').textContent = integer.format(assets.filter(asset => metricValue(asset, 'ratio') !== null).length);
  byId('snapshot-time').textContent = showTime(snapshot.generated_at).replace(/ UTC$/, '');
  byId('ratio-tab').addEventListener('click', () => { metric = 'ratio'; renderChart(); });
  byId('value-tab').addEventListener('click', () => { metric = 'value'; renderChart(); });
  byId('download').addEventListener('click', () => {
    const file = new Blob([JSON.stringify(snapshot, null, 2) + '\n'], { type: 'application/json' });
    const url = URL.createObjectURL(file);
    const link = element('a');
    const date = parseTime(snapshot.generated_at);
    link.href = url;
    link.download = `solana-float-${date === null ? 'snapshot' : new Date(date).toISOString().slice(0, 10)}.json`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  renderChart();
  showAsset(selected);
})();
