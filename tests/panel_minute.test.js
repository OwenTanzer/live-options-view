const test = require('node:test');
const assert = require('node:assert/strict');
const { rows } = require('../site/js/panel-minute.js');
const now = Date.parse('2026-11-24T15:30:00Z');
const old = {symbol:'BTC', source:'coinbase', price:1, high_24h:5};
const baseline = {constructed_at:'2026-11-24T15:00:00Z', coins:[old]};
const overlay = {feed:'crypto',schema_version:'panel_minute.v1',baseline_at:baseline.constructed_at,
  completed_at:new Date(now).toISOString(),prices:{BTC:{source:'coinbase',price_usd:2,provider_observed_at:new Date(now-5000).toISOString()}}};
test('minute marks age independently of unchanged enrichment', () => {
  assert.match(rows('crypto',baseline,overlay,now)[0].minuteLabel,/fresh/);
  assert.match(rows('crypto',baseline,overlay,now+60000)[0].minuteLabel,/stale/);
  assert.equal(rows('crypto',baseline,overlay,now)[0].high_24h,5);
  assert.equal(rows('crypto',baseline,overlay,now+120000)[0],old);
  assert.equal(rows('crypto',baseline,{...overlay, baseline_at:'other'},now)[0],old);
  assert.equal(old.price,1);
});
test('missing price and old provider times cannot promote the hour', () => {
  const marks={...overlay,prices:{BTC:{source:'coinbase',price_usd:null}}};
  assert.equal(rows('crypto',baseline,marks,now)[0].price,null);
  const newer={...baseline,coins:[{...old,provider_observed_at:new Date(now).toISOString()}]};
  assert.equal(rows('crypto',newer,overlay,now)[0].price,1);
});
test('crypto freshness and both price timestamps follow the selected mark', () => {
  const stamp = overlay.prices.BTC.provider_observed_at;
  const base = {...baseline, coins:[{...old, freshness:'fresh', as_of:stamp, provider_observed_at:stamp}]};
  for (const [mark, expectedTime, freshness] of [
    [overlay.prices.BTC, stamp, 'fresh'],
    [{source:'coinbase', price_usd:null, provider_observed_at:stamp}, null, 'unavailable'],
    [{source:'coinbase', price_usd:2}, null, 'unavailable'],
  ]) {
    // A priced mark without a timestamp may overlay an undated hourly price.
    const hourly = mark.price_usd && !mark.provider_observed_at ? baseline : base;
    const [row] = rows('crypto', hourly, {...overlay,prices:{BTC:mark}}, now);
    assert.deepEqual([row.as_of, row.provider_observed_at, row.freshness],
      [expectedTime, expectedTime, freshness]);
  }
});

test('Stocks keeps Yahoo hourly until a newer valid primary minute arrives', () => {
  const row = {symbol:'AAPL',price:10,price_basis:'yahoo_regular_market_price',
    provider_observed_at:new Date(now-30000).toISOString()};
  const base = {as_of:overlay.baseline_at,stocks:[row]};
  const read = mark => rows('nasdaq',base,{...overlay,feed:'nasdaq',prices:{AAPL:mark}},now)[0];
  const good = {source:'nasdaq_watchlist',price_usd:12,provider_observed_at:new Date(now-1000).toISOString()};
  assert.equal(read({...good,price_usd:null}),row);
  assert.equal(read({...good,provider_observed_at:new Date(now+1).toISOString()}),row);
  assert.equal(read({...good,source:'other'}),row);
  assert.equal(read(good).price_provider,'nasdaq');
  assert.equal(read(good).price,12);
});


test('stale roster contributes identity only and expires by trade time', () => {
  const base = {as_of:overlay.baseline_at,stocks:[{symbol:'AAPL',price:999,percent_change:2,rank:1}]};
  const mark = {source:'nasdaq_primary',freshness:'fresh',price_usd:12,
    provider_observed_at:new Date(now-5000).toISOString(),received_at:new Date(now).toISOString()};
  const minute = {...overlay,feed:'nasdaq',enrichment_status:'stale',prices:{AAPL:mark}};
  const [stock] = rows('nasdaq',base,minute,now);
  assert.equal(stock.price,12);
  assert.equal(stock.provider_observed_at,mark.provider_observed_at);
  assert.equal(stock.percent_change,undefined);
  assert.equal(stock.rank,undefined);
  assert.equal(rows('nasdaq',base,minute,now+56000)[0].price,null);
  assert.equal(base.stocks[0].price,999);
});
