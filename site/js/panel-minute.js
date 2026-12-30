// The minute object carries only prices. Enrichment keeps its hourly clock.
(function (root) {
  'use strict';
  const readers = new Map();
  function rows(feed, baseline, overlay, now) {
    const original = baseline[feed === 'crypto' ? 'coins' : 'stocks'];
    const baselineAt = baseline.constructed_at || baseline.as_of;
    if (!overlay || overlay.schema_version !== 'panel_minute.v1' || overlay.feed !== feed ||
        overlay.baseline_at !== baselineAt || !overlay.prices ||
        !(now >= Date.parse(overlay.completed_at) && now - Date.parse(overlay.completed_at) < 120000)) {
      return original;
    }
    return original.map(row => {
      const mark = overlay.prices[row.symbol];
      if (feed === 'nasdaq' && overlay.enrichment_status === 'stale') {
        const time = Date.parse(mark?.provider_observed_at);
        const received = Date.parse(mark?.received_at);
        const valid = ['nasdaq_watchlist', 'nasdaq_primary'].includes(mark?.source) &&
          mark.freshness === 'fresh' && Number.isFinite(mark.price_usd) && mark.price_usd > 0 &&
          time <= received && received <= now && now - time <= 60000;
        const identity = {symbol: row.symbol, name: row.name, minuteOnly: true};
        return valid ? {...identity, price: mark.price_usd, price_provider: 'nasdaq',
          price_basis: mark.source, source_symbol: row.symbol, status: 'ok',
          provider_observed_at: mark.provider_observed_at, collector_received_at: mark.received_at,
          minuteLabel: 'Nasdaq minute · ' + mark.provider_observed_at}
          : {...identity, price: null, status: 'source_unavailable', minuteLabel: 'Minute unavailable'};
      }
      if (!mark || (feed === 'crypto' && mark.source !== row.source)) return row;
      const time = Date.parse(mark.provider_observed_at);
      const hourlyTime = Date.parse(row.provider_observed_at);
      if (Number.isFinite(hourlyTime) && Number.isFinite(mark.price_usd) &&
          (!Number.isFinite(time) || time < hourlyTime)) return row;
      const price = Number.isFinite(mark.price_usd) && mark.price_usd > 0 ? mark.price_usd : null;
      const fallback = feed === 'nasdaq' && row.price_basis === 'yahoo_regular_market_price';
      if (fallback && (price === null || !Number.isFinite(time) || time > now ||
          !['nasdaq_watchlist', 'nasdaq_primary'].includes(mark.source))) return row;
      const state = price === null ? 'missing' : Number.isFinite(time)
        ? (time <= now && now - time <= 60000 ? 'fresh' : 'stale')
        : (mark.freshness === 'stale' ? 'stale' : 'time unknown');
      const when = mark.provider_observed_at || mark.provider_time_label || 'no provider time';
      const age = feed === 'crypto' && state === 'stale' && time <= now
        ? ' (' + Math.floor((now - time) / 1000) + 's old)' : '';
      const observedAt = price !== null && Number.isFinite(time) ? mark.provider_observed_at : null;
      const timing = feed === 'crypto' ? {
        provider_observed_at: observedAt,
        as_of: observedAt,
        freshness: observedAt === null ? 'unavailable' : state,
      } : fallback ? {
        price_provider: 'nasdaq', price_basis: mark.source, source_symbol: row.symbol,
        provider_observed_at: observedAt, collector_received_at: mark.received_at || null,
        freshness: {status: state, observed_at: observedAt, basis: mark.source}
      } : {};
      return {...row, ...timing, price, minuteLabel: 'Minute price · ' + state + age + ' · ' + when,
        status: price === null ? 'source_unavailable' : 'ok'};
    });
  }
  function watch(feed, base, callback) {
    if (readers.has(feed)) return;
    let busy = false;
    async function refresh() {
      const panel = document.getElementById(feed + '-panel');
      if (busy || document.hidden || !panel || panel.classList.contains('hidden')) return;
      busy = true;
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 5000);
      try {
        const response = await fetch(base + '/' + feed + '/prices.json?_=' + Date.now(),
          {cache: 'no-store', signal: controller.signal});
        await callback(response.ok ? await response.json() : null);
      } catch (_) { await callback(null); }
      finally { clearTimeout(timeout); busy = false; }
    }
    readers.set(feed, refresh);
    setInterval(refresh, 60000);
    document.addEventListener('visibilitychange', refresh);
    refresh();
  }
  const api = {rows, watch, refresh: feed => readers.get(feed)?.()};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.PanelMinute = api;
})(typeof window !== 'undefined' ? window : this);
