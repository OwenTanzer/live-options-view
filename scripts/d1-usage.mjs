// Account-wide D1 row usage from Cloudflare Analytics.
import assert from 'node:assert/strict';
import { pathToFileURL } from 'node:url';

const api = 'https://api.cloudflare.com/client/v4';
const monthlyAllowance = { rowsRead: 25_000_000_000, rowsWritten: 50_000_000 };
const warningFraction = 0.8;
const dayMs = 86_400_000;

// Use bounded queries even for billing periods that span more than 30 days.
const analyticsWindowMs = 15 * dayMs;

function readCounters(payload) {
  if (payload.errors?.length) throw new Error('Cloudflare D1 Analytics rejected the usage query. Check Account Analytics Read permission and the query window.');
  const accounts = payload.data?.viewer?.accounts;
  assert.equal(accounts?.length, 1, 'Expected one Cloudflare account');
  const groups = accounts[0].d1AnalyticsAdaptiveGroups;
  assert.ok(Array.isArray(groups) && groups.length <= 1, 'Expected one account-wide sum');
  const counters = groups.length ? groups[0].sum : { rowsRead: 0, rowsWritten: 0 };

  for (const key of Object.keys(monthlyAllowance)) {
    const value = counters?.[key];
    assert.ok(Number.isSafeInteger(value) && value >= 0, 'Missing or invalid ' + key);
  }
  return counters;
}

function billingPeriod(payload, now) {
  assert.ok(payload.success === true && Array.isArray(payload.result),
    'Cloudflare did not return account subscriptions. Check the Billing Read permission.');
  // The Subscriptions API also lists unrelated paid products on the account.
  const subscriptions = payload.result.filter(subscription =>
    subscription.rate_plan?.id?.toUpperCase() === 'WORKERS_PAID' &&
    subscription.frequency === 'monthly' &&
    ['Paid', 'Provisioned'].includes(subscription.state));
  assert.equal(subscriptions.length, 1, 'Expected one active monthly Workers Paid subscription');
  const start = Date.parse(subscriptions[0].current_period_start);
  const end = Date.parse(subscriptions[0].current_period_end);
  assert.ok(start <= now && now < end && end - start <= 32 * dayMs,
    'Cloudflare returned an invalid or stale Workers Paid billing period');
  return { start, end };
}

export async function monitorUsage({ account, analyticsToken, billingToken, now = new Date(), request = fetch,
  log = console.log }) {
  assert.ok(account, 'Missing Cloudflare account ID');
  assert.ok(analyticsToken, 'Missing Cloudflare Analytics credential');

  async function queryUsage(query, variables) {
    const response = await request(api + '/graphql', {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + analyticsToken, 'Content-Type': 'application/json' },
      body: JSON.stringify({ query, variables: { account, ...variables } }),
      signal: AbortSignal.timeout(30_000),
    });
    if (!response.ok) throw new Error('Cloudflare D1 Analytics HTTP ' + response.status);
    return readCounters(await response.json());
  }

  const day = now.toISOString().slice(0, 10);
  const daily = await queryUsage(`query DailyUsage($account: string!, $day: Date!) {
    viewer { accounts(filter: {accountTag: $account}) {
      d1AnalyticsAdaptiveGroups(limit: 1, filter: {date: $day}) { sum { rowsRead rowsWritten } }
    } }
  }`, { day });
  log(`UTC day ${day}: ${daily.rowsRead} rows read, ${daily.rowsWritten} rows written`);

  assert.ok(billingToken, 'Missing D1_BILLING_READ_TOKEN GitHub Actions secret (Account Billing Read)');
  const response = await request(`${api}/accounts/${account}/subscriptions`, {
    headers: { Authorization: 'Bearer ' + billingToken },
    signal: AbortSignal.timeout(30_000),
  });
  if (!response.ok) throw new Error(`Cloudflare Subscriptions HTTP ${response.status}. Check Account Billing Read permission.`);
  const { start, end } = billingPeriod(await response.json(), now);
  const iso = time => new Date(time).toISOString();
  const through = now.getTime();
  const windows = [];
  for (let from = start; from < through; from += analyticsWindowMs) {
    windows.push(queryUsage(`query BillingUsage($account: string!, $from: Time!, $until: Time!) {
      viewer { accounts(filter: {accountTag: $account}) {
        d1AnalyticsAdaptiveGroups(limit: 1, filter: {datetime_geq: $from, datetime_lt: $until}) {
          sum { rowsRead rowsWritten }
        }
      } }
    }`, { from: iso(from), until: iso(Math.min(from + analyticsWindowMs, through)) }));
  }

  const billingRows = await Promise.all(windows);
  log(`Workers Paid billing period ${iso(start)} to ${iso(end)}, usage through ${iso(through)}`);
  const warnings = [];
  for (const [key, allowance] of Object.entries(monthlyAllowance)) {
    const used = billingRows.reduce((total, counters) => total + counters[key], 0);
    assert.ok(Number.isSafeInteger(used), 'Invalid billing-period total for ' + key);
    log(`Billing period ${key}: ${used} / ${allowance} (${(100 * used / allowance).toFixed(1)}%)`);
    if (used >= allowance * warningFraction) warnings.push(key);
  }
  if (warnings.length) {
    throw new Error(`D1 usage reached 80% of the Workers Paid billing-period allowance for ${warnings.join(' and ')}. Inspect D1 Insights.`);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  await monitorUsage({
    account: process.env.CLOUDFLARE_ACCOUNT_ID,
    analyticsToken: process.env.CLOUDFLARE_API_TOKEN,
    billingToken: process.env.D1_BILLING_READ_TOKEN,
  });
}
