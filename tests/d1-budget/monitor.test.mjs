import assert from 'node:assert/strict';
import test from 'node:test';
import { monitorUsage } from '../../scripts/d1-usage.mjs';

const subscription = {
  rate_plan: { id: 'WORKERS_PAID' },
  frequency: 'monthly',
  state: 'Paid',
  current_period_start: '2026-10-24T16:20:00Z',
  current_period_end: '2026-11-24T16:20:00Z',
};
const counters = (rowsRead, rowsWritten) => ({ rowsRead, rowsWritten });
const payload = sum => ({ data: { viewer: { accounts: [{
  d1AnalyticsAdaptiveGroups: sum ? [{ sum }] : [],
}] } } });

function fixture({ date = '2026-11-24T15:20:00Z', periods = [subscription],
  today = counters(6_000_000, 130_000), monthly = [],
  billingStatus = 200, billingToken = 'billing-fixture' } = {}) {
  const log = [];
  const windows = [];
  const dailyDates = [];
  const run = () => monitorUsage({
    account: 'fixture-account',
    analyticsToken: 'analytics-fixture',
    billingToken,
    now: new Date(date),
    log: message => log.push(message),
    request: async (url, options) => {
      if (url.endsWith('/accounts/fixture-account/subscriptions')) {
        assert.equal(options.method ?? 'GET', 'GET');
        assert.equal(options.headers.Authorization, 'Bearer billing-fixture');
        return Response.json({ success: true, result: periods }, { status: billingStatus });
      }

      assert.equal(url, 'https://api.cloudflare.com/client/v4/graphql');
      assert.equal(options.method, 'POST');
      assert.equal(options.headers.Authorization, 'Bearer analytics-fixture');
      const { query, variables } = JSON.parse(options.body);
      assert.equal(variables.account, 'fixture-account');
      if (query.includes('query DailyUsage')) {
        dailyDates.push(variables.day);
        return Response.json(payload(today));
      }

      assert.match(query, /datetime_geq: \$from, datetime_lt: \$until/);
      const counters = monthly[windows.length];
      windows.push([variables.from, variables.until]);
      return Response.json(payload(counters));
    },
  });
  return { run, log, windows, dailyDates };
}

test('reports daily counts and sums adjacent subscription-period windows', async () => {
  const { run, log, windows, dailyDates } = fixture({
    periods: [{ ...subscription, rate_plan: { id: 'R2' } }, subscription],
    monthly: [counters(2_000, 15_000_000), counters(3_000, 10_000_000)],
  });
  await run();
  assert.deepEqual(dailyDates, ['2026-11-24']);
  assert.deepEqual(windows, [
    ['2026-10-24T16:20:00.000Z', '2026-11-08T16:20:00.000Z'],
    ['2026-11-08T16:20:00.000Z', '2026-11-23T16:20:00.000Z'],
    ['2026-11-23T16:20:00.000Z', '2026-11-24T15:20:00.000Z'],
  ]);
  assert.match(log[0], /6000000 rows read, 130000 rows written/);
  assert.match(log[1], /2026-11-24T16:20:00.000Z/);
  assert.match(log[2], /5000 \/ 25000000000/);
  assert.match(log[3], /25000000 \/ 50000000 \(50.0%\)/);
});

test('alerts at 80% of each monthly allowance with both counters visible', async () => {
  for (const [usage, expected] of [
    [counters(20_000_000_000, 0), /80%.*rowsRead/],
    [counters(0, 40_000_000), /80%.*rowsWritten/],
  ]) {
    const { run, log } = fixture({ monthly: [usage] });
    await assert.rejects(run, expected);
    assert.equal(log.length, 4);
  }
});

test('starts a fresh billing period at renewal without including earlier usage', async () => {
  const { run, windows, dailyDates } = fixture({
    date: '2026-11-24T16:21:00Z',
    periods: [{
      ...subscription,
      current_period_start: subscription.current_period_end,
      current_period_end: '2026-12-24T16:20:00Z',
    }],
  });
  await run();
  assert.deepEqual(dailyDates, ['2026-11-24']);
  assert.deepEqual(windows, [['2026-11-24T16:20:00.000Z', '2026-11-24T16:21:00.000Z']]);
});

test('keeps the daily totals visible when billing access or period lookup fails', async () => {
  for (const [options, expected] of [
    [{ billingToken: '' }, /Missing D1_BILLING_READ_TOKEN/],
    [{ billingStatus: 403 }, /Subscriptions HTTP 403/],
    [{ date: subscription.current_period_end }, /invalid or stale/],
    [{ periods: [subscription, subscription] }, /Expected one active/],
  ]) {
    const { run, log, windows } = fixture(options);
    await assert.rejects(run, expected);
    assert.match(log[0], /UTC day/);
    assert.deepEqual(windows, []);
  }
});

test('rejects missing row counters instead of assuming zero usage', async () => {
  const { run } = fixture({ monthly: [{ rowsRead: 0 }] });
  await assert.rejects(run, /Missing or invalid rowsWritten/);
});
