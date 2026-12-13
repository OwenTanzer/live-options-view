const assert = require('node:assert/strict');

(async () => {
  const { default: worker, derivePasswordHash, randomSaltBase64, updateBotIndex } = await import('../backend/index.js');
  const { withD1 } = await import('./helpers/test_env.mjs');
  const { createStorage } = await import('../backend/storage.js');
  const objects = new Map();
  let revision = 0, failFinalization = false, quotes = 0;
  const env = withD1({ BOT_REGISTRATION_KEY: 'fixture-operator',
    LIVE_QUOTE_ORIGIN: 'https://fixture.invalid', LIVE_QUOTE_KEY: 'fixture-key',
    PAPER_TRADES: {
      async get(key) {
        const x = objects.get(key);
        return x ? { etag: x.etag, json: async () => JSON.parse(x.value) } : null;
      },
      async put(key, value, options = {}) {
        if (failFinalization && JSON.parse(value).status === 'rejected') {
          failFinalization = false;
          throw new Error('injected R2 finalization failure');
        }
        const current = objects.get(key);
        if (options.onlyIf?.etagDoesNotMatch === '*' && current) return null;
        if (options.onlyIf?.etagMatches && current?.etag !== options.onlyIf.etagMatches) return null;
        const etag = `e${++revision}`;
        objects.set(key, { value, etag });
        return { etag };
      },
    },
  });
  await updateBotIndex(env, [], { ready: true });
  const realFetch = global.fetch;
  const option = 'QQQ261125C00600000';
  global.fetch = async () => {
    quotes++;
    const stamp = new Date().toISOString();
    return Response.json({ quotes: [
      { symbol: 'AAPL', instrument_class: 'equity', bid: 99, ask: 100, bid_ts: stamp, ask_ts: stamp },
      { symbol: option, strike: 600, type: 'call', exp: '2026-11-25', bid: 1, ask: 1, bid_ts: stamp, ask_ts: stamp },
    ] });
  };
  const call = (path, body, cookie = '', headers = {}) => worker.fetch(new Request(`https://fixture.invalid${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: { 'Content-Type': 'application/json', Cookie: cookie, ...headers },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  }), env);
  const password = 'fixture-password';
  const storage = createStorage(env);
  async function seed(username, isBot = true) {
    const salt = randomSaltBase64();
    const record = { username, salt, hash: await derivePasswordHash(password, salt, 1000), iterations: 1000,
      version: 0, balance_cash: 5, trades: [], is_bot: isBot };
    await storage.users.insert(username, record);
    if (isBot) await storage.botMarkers.put(username, { username });
    await storage.sessions.create(username, username, 3600);
    return `session=${username}`;
  }
  const intent = id => ({ execution_request_id: id, sym: 'AAPL', instrument_type: 'share', side: 'buy', qty: 1 });
  try {
    const cookie = await seed('fixture_bot');
    const legacy = await (await call('/api/me', undefined, cookie)).json();
    assert.equal(legacy.starting_balance, null, 'missing seed is unknown, never invented');
    assert.equal(legacy.is_bot, true);
    assert.equal(legacy.trade_history_complete, true);
    assert.equal(legacy.paper_reduce_only, true);
    const marked = await storage.users.get('fixture_bot');
    marked.starting_balance = 20000;
    marked.trades = [{ sym: 'private-future', instrument_type: 'futures_option', side: 'buy', qty: 1, price: 1 }];
    await storage.users.put('fixture_bot', marked);
    const partial = await (await call('/api/me', undefined, cookie)).json();
    assert.equal(partial.starting_balance, 20000, 'use actual account seed');
    assert.equal(partial.trade_history_complete, false, 'filtered exposure cannot certify equity');
    assert.deepEqual(partial.trades, []);
    marked.trades = [];
    await storage.users.put('fixture_bot', marked);
    const id = '12345678-1234-4234-8234-123456789abc';
    failFinalization = true;
    assert.equal((await call('/api/paper-trade', intent(id), cookie)).status, 503);
    const closed = await storage.users.get('fixture_bot');
    assert.equal(closed.account_closed, true);
    assert.equal(closed.closure_reason, 'insufficient_balance');
    assert.equal(closed.balance_cash, 5);
    assert.deepEqual(closed.trades, []);
    assert.equal(closed.closure_execution.execution_request_id, id);
    const quoteCount = quotes;
    const replay = await call('/api/paper-trade', intent(id), cookie);
    assert.equal(replay.status, 400);
    assert.equal((await replay.json()).account_closed, true);
    assert.equal(quotes, quoteCount, 'closure recovery must not obtain a new quote');
    assert.equal(JSON.parse(objects.get(`paper-trades/requests/${id}.json`).value).status, 'rejected');
    assert.equal((await call('/api/paper-trade', intent(id), cookie)).status, 400);
    const next = intent('22345678-1234-4234-8234-123456789abc');
    assert.equal((await call('/api/paper-trade', next, cookie)).status, 403);
    assert.equal((await call('/api/paper-trade', { ...next, side: 'sell' }, cookie)).status, 403);
    assert.equal(quotes, quoteCount, 'closed accounts cannot attempt further executions');
    assert.equal((await call('/api/me', undefined, cookie)).status, 200, 'history remains readable');
    assert.equal((await (await call('/api/me', undefined, cookie)).json()).account_closed, true);
    const login = await call('/api/login', { username: 'fixture_bot', password });
    assert.equal(login.status, 200, 'restart can authenticate without re-registration');
    assert.equal((await call('/api/register', { username: 'fixture_bot', password }, '',
      { 'X-Bot-Registration-Key': 'fixture-operator' })).status, 409);
    assert.equal((await storage.users.get('fixture_bot')).balance_cash, 5, 'cannot receive a fresh starting balance');

    const human = await seed('fixture_human', false);
    const h = await call('/api/paper-trade', intent('32345678-1234-4234-8234-123456789abc'), human);
    assert.equal(h.status, 400);
    assert.equal((await storage.users.get('fixture_human')).account_closed, undefined);

    const guarded = await seed('fixture_reduce_only');
    const long = await storage.users.get('fixture_reduce_only');
    const held = { sym: option, instrument_type: 'option', side: 'buy', qty: 1, price: 1 };
    long.trades = [held];
    await storage.users.put(long.username, long);
    const sell = { ...intent('42345678-1234-4234-8234-123456789abc'),
      sym: option, instrument_type: 'option', side: 'sell', reduce_only: true };
    assert.equal((await call('/api/paper-trade', sell, guarded)).status, 201);
    assert.equal((await call('/api/paper-trade', sell, guarded)).status, 200, 'guarded exit replays by request ID');
    assert.equal((await call('/api/paper-trade', { ...sell, reduce_only: false }, guarded)).status, 409);

    // The initial D1 read passes the guard, but a late sell commits before
    // the guarded write. The CAS retry must recheck and reject on the flat book.
    const reopened = await storage.users.get(long.username);
    reopened.trades.push(held);
    await storage.users.put(long.username, reopened);
    const originalPrepare = env.DB.prepare;
    let lateFill = false;
    env.DB.prepare = function (sql) {
      const statement = originalPrepare.call(this, sql);
      if (!sql.startsWith('UPDATE users SET record = ?, version = ?, updated_at = ?')) return statement;
      return { bind: (...args) => ({ run: async () => {
        if (!lateFill) {
          lateFill = true;
          const current = await storage.users.get(long.username);
          current.version++;
          current.balance_cash += 100;
          current.trades.push({ ...held, side: 'sell', execution_request_id: 'late-fill' });
          await storage.users.put(long.username, current);
        }
        return statement.bind(...args).run();
      } }) };
    };
    const staleExit = { ...sell, execution_request_id: '52345678-1234-4234-8234-123456789abc' };
    try {
      const race = await call('/api/paper-trade', staleExit, guarded);
      assert.equal(race.status, 409);
      assert.equal((await race.json()).error, 'reduce_only_would_increase_exposure');
      assert.equal(lateFill, true);
    } finally { env.DB.prepare = originalPrepare; }
    assert.equal((await call('/api/paper-trade', staleExit, guarded)).status, 409, 'rejection is durable');
    assert.equal((await storage.users.get(long.username)).trades.length, 4, 'stale exit never opens a short');

    const operator = { 'X-Bot-Registration-Key': 'fixture-operator' };
    const uname = 'fixture_status';
    const statusCookie = await seed(uname);
    const statusRecord = await storage.users.get(uname);
    statusRecord.starting_balance = 10000;
    statusRecord.balance_cash = 99;
    await storage.users.put(uname, statusRecord);
    await updateBotIndex(env, [uname]);
    const summary = async () => (await (await call('/api/bots')).json()).bots.find(b => b.username === uname).account_summary;
    assert.equal((await summary()).status, 'unknown', 'a new roster read cannot invent an active runner check');
    const observed = new Date(Date.now() - 1000).toISOString();
    const heartbeat = { run_id: 'worker-1', cycle_sequence: 2, observed_at: observed,
      accounts: [{ username: uname, status: 'checked' }] };
    const beat = (body, headers = operator) => call('/api/bots/runner-status', body, '', headers);
    assert.equal((await beat(heartbeat, {})).status, 403);
    assert.equal((await beat(heartbeat)).status, 200);
    const version = async () => (await env.DB.prepare('SELECT version FROM bot_runner_status WHERE id = 1').first()).version;
    const savedVersion = await version();
    assert.equal((await beat(heartbeat)).status, 200);
    assert.equal(await version(), savedVersion, 'duplicate delivery is a no-op');
    assert.equal((await summary()).status, 'active');
    assert.equal((await beat({ ...heartbeat, observed_at: new Date(Date.now() - 6000).toISOString(),
      cycle_sequence: 1 })).status, 409);
    const restricted = { ...heartbeat, cycle_sequence: 3, observed_at: new Date().toISOString(),
      accounts: [{ username: uname, status: 'restricted' }] };
    assert.equal((await beat(restricted)).status, 200);
    assert.equal((await summary()).status, 'unknown');

    const now = new Date();
    const { accountSummary } = await import('../backend/bot-account-summary.js');
    assert.equal(accountSummary(statusRecord, [], new Map(), now, now, {
      at: +now - 12 * 60000, status: 'checked' }).status, 'unknown', 'silent runner expires');
    const longShare = { sym: 'AAPL', instrument_type: 'share', side: 'buy', qty: 1, price: 10 };
    const position = [{ ...longShare, multiplier: 1 }];
    const valueRecord = { ...statusRecord, trades: [longShare] };
    const stamp = now.toISOString();
    const quote = { server_ts: stamp, row: { symbol: 'AAPL', bid: 10, ask: 12,
      bid_ts: stamp, ask_ts: stamp, quote_ts: stamp } };
    const quotesFor = mark => new Map([['AAPL', mark]]);
    assert.equal(accountSummary(valueRecord, position, quotesFor(quote), now).equity, 110);
    assert.equal(accountSummary(valueRecord, position, quotesFor({ ...quote, server_ts: new Date(+now - 61000).toISOString() }), now).valuation_status, 'stale');
    assert.equal(accountSummary(valueRecord, position, new Map(), now).equity, null);
    assert.equal(accountSummary({ ...statusRecord, trades: null }, [], new Map(), now).equity, null);
    const receipt = { username: uname, origin: 'https://fixture.invalid', retired_at: stamp,
      reason: 'account_return_below_minus_99_percent', valuation: {
        below_threshold: true, account_fetched_at: stamp, starting_balance: '10000',
        net_equity: '99.999999999999999999999999', marks: {} } };
    const mirror = (r, headers = operator) => call('/api/bots/retirement', { username: uname, receipt: r }, '', headers);
    assert.equal((await mirror(receipt, {})).status, 403);
    assert.equal((await mirror({ ...receipt, origin: 'https://other.invalid' })).status, 400);
    assert.equal((await mirror({ ...receipt, valuation: { ...receipt.valuation, net_equity: '100' } })).status, 400);
    assert.equal((await mirror(receipt)).status, 200);
    const mirrored = await storage.users.get(uname);
    assert.deepEqual(await (await mirror(receipt)).json(), { username: uname, retired_at: stamp });
    assert.deepEqual(await storage.users.get(uname), mirrored, 'receipt replay is a no-op');
    assert.equal((await summary()).status, 'retired');
    assert.equal((await (await call('/api/me', undefined, statusCookie)).json()).retired_at, stamp);
    const blocked = await call('/api/paper-trade', intent('62345678-1234-4234-8234-123456789abc'), statusCookie);
    assert.equal((await blocked.json()).error, 'retired_requires_reduce_only');
    assert.equal((await storage.users.get(uname)).trades.length, 0);

    for (const username of ['crassus_freuding_phelps', 'crassus_trumpwhisp_phelps', 'crassus_newton_phelps']) {
      assert.equal((await call('/api/register', { username, password })).status, 400);
      assert.equal((await call('/api/register', { username, password }, '',
        { 'X-Bot-Registration-Key': 'wrong' })).status, 403);
      assert.equal((await call('/api/register', { username, password }, '',
        { 'X-Bot-Registration-Key': 'fixture-operator' })).status, 201);
      assert.equal((await call('/api/bot-metadata', { username, alias: 'Phelps fixture', strategy_id: 'momentum_qqq' }, '',
        { 'X-Bot-Registration-Key': 'fixture-operator' })).status, 200);
    }
    const roster = await (await call('/api/bots')).json();
    assert.equal(roster.bots.find(b => b.username === 'fixture_bot').account_closed, true);
    console.log('PASS: terminal bot closure, crash-safe rejection replay, preserved history, no reopening, bot username compatibility');
  } finally { global.fetch = realFetch; }
})().catch(error => { console.error(error); process.exitCode = 1; });
