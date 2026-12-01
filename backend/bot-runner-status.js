import { BOT_USERNAME_RE, jsonResponse, readJsonBody } from './common.js';

export const RUNNER_TTL_MS = 12 * 60_000;
const MAX_ACCOUNTS = 500;
const statuses = new Set(['checked', 'restricted', 'unknown']);

async function loadSnapshot(env) {
  const row = await env.DB.prepare('SELECT accounts, version FROM bot_runner_status WHERE id = 1').first();
  if (!row) return { accounts: new Map(), version: 0 };
  const accounts = new Map(JSON.parse(row.accounts));
  if (accounts.size > MAX_ACCOUNTS) throw new Error('Invalid runner snapshot');
  return { accounts, version: row.version };
}

export async function runnerObservations(env) {
  try { return (await loadSnapshot(env)).accounts; }
  catch { return new Map(); } // Account closure and retirement remain independently readable.
}

export async function handleRunnerStatus(request, env) {
  if (!env.BOT_REGISTRATION_KEY || request.headers.get('X-Bot-Registration-Key') !== env.BOT_REGISTRATION_KEY) {
    return jsonResponse({ error: 'Invalid bot registration key' }, 403);
  }
  const body = await readJsonBody(request);
  if (body.error) return body.error;
  const { observed_at, run_id, cycle_sequence, accounts } = body.body ?? {};
  const at = Date.parse(observed_at), now = Date.now();
  if (typeof observed_at !== 'string' || !Number.isFinite(at) || at > now || at + RUNNER_TTL_MS <= now ||
      typeof run_id !== 'string' || !/^[a-zA-Z0-9_.-]{1,128}$/.test(run_id) ||
      !Number.isSafeInteger(cycle_sequence) || cycle_sequence < 0 ||
      !Array.isArray(accounts) || accounts.length > MAX_ACCOUNTS ||
      accounts.some(a => typeof a?.username !== 'string' || !BOT_USERNAME_RE.test(a.username) ||
        !statuses.has(a.status)) || new Set(accounts.map(a => a.username.toLowerCase())).size !== accounts.length) {
    return jsonResponse({ error: 'Invalid or expired runner observation' }, 400);
  }
  const ack = { observed_at, run_id, cycle_sequence };
  try {
    for (let attempt = 0; attempt < 3; attempt++) {
      const current = await loadSnapshot(env);
      const next = new Map([...current.accounts].filter(([, a]) => a.at + RUNNER_TTL_MS > now));
      let changed = false;
      for (const { username, status } of accounts) {
        const name = username.toLowerCase(), previous = next.get(name);
        if (previous && (previous.at > at || (previous.run_id === run_id && previous.cycle_sequence > cycle_sequence))) {
          return jsonResponse({ error: 'Superseded runner observation' }, 409);
        }
        if (previous && previous.at === at) {
          if (previous.run_id !== run_id || previous.cycle_sequence !== cycle_sequence || previous.status !== status) {
            return jsonResponse({ error: 'Conflicting runner observation' }, 409);
          }
          continue;
        }
        changed = true;
        next.set(name, { at, run_id, cycle_sequence, status });
      }
      if (!changed) return jsonResponse(ack, 200);
      if (next.size > MAX_ACCOUNTS) return jsonResponse({ error: 'Runner roster limit exceeded' }, 409);
      const outcome = await env.DB.prepare(
        'INSERT INTO bot_runner_status(id, version, accounts) VALUES(1, ?, ?) ' +
        'ON CONFLICT(id) DO UPDATE SET version=excluded.version, accounts=excluded.accounts ' +
        'WHERE bot_runner_status.version = ?',
      ).bind(current.version + 1, JSON.stringify([...next]), current.version).run();
      if (outcome.meta.changes === 1) return jsonResponse(ack, 200);
    }
  } catch { /* An unreadable snapshot must never be replaced or acknowledged. */ }
  return jsonResponse({ error: 'Runner snapshot unavailable, retry' }, 503);
}
