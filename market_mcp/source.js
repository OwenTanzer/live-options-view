'use strict';

// This module is the market-artifact I/O boundary. No credential/environment lookup,
// directory listing, provider request, or client-selected URL. The only Worker
// route is the exact public read-only observation window.
const fs = require('node:fs/promises');
const path = require('node:path');
const https = require('node:https');
const zlib = require('node:zlib');
const { createHash } = require('node:crypto');

const ORIGIN = 'https://pub-4d5c916b8cb74ffb8c0abd7dfadb02cf.r2.dev';
// News pages live in their own public bucket (backend/browser-data.js
// NEWS_R2_ORIGIN). Only the fixed index is readable here.
const NEWS_ORIGIN = 'https://pub-102bfd9119094f0092ad5c4c0a204200.r2.dev';
const NEWS_INDEX_KEY = 'news/v2/views/index.json';
const originFor = key => key === NEWS_INDEX_KEY ? NEWS_ORIGIN : ORIGIN;
const LIMITS = Object.freeze({ artifact_bytes: 4 * 1024 * 1024, expanded_artifact_bytes: 48 * 1024 * 1024, query_bytes: 64 * 1024 * 1024,
  output_bytes: 256 * 1024, requests: 12, timeout_ms: 15000, rows: 50, path_sweeps: 6,
  input_bytes: 16384, references: 64, reference_bytes: 16 * 1024 * 1024, reference_ttl_ms: 15 * 60 * 1000,
  jsonl_lines: 100000, jsonl_rows: 10000, jsonl_line_bytes: 256 * 1024, quote_line_bytes: 16384,
  csv_rows: 10000, csv_columns: 192, csv_cell_chars: 4096 });
const PATH_LINE_BYTES = 64 * 1024;
const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}';
// Every readable artifact name, one per line. An exact list: nothing a caller sends can add to it.
const KEYS = [
  'manifest\\.json',
  'theme-watchlist/v1/latest\\.json',
  'raw/weekly/\\d{8}/qqq_chain_\\d{8}_\\d{12}\\.csv',
  'crypto/latest\\.json',
  'intraday/overview_history_v1\\.json',
  'intraday/(?:spy/)?latest\\.json',
  'intraday/(?:prices|health|price_lane_health|treasury_curve)\\.json',
  'baselines/(?:qqq|spy)_rvol_buckets\\.json',
  'publications/v1/collector-chain/(?:QQQ|SPY)/(?:entries/\\d{12}\\.json|blobs/[0-9a-f]{64})',
  'etf-volume/v1/latest\\.json',
  'order-flow/qqq/(?:v1/recent|regime/v1/\\d{13})\\.json',
  'news/v2/views/index\\.json',
  'nasdaq/latest\\.json',
  'nasdaq/latest\\.provenance\\.json',
  'squeeze-scanner/v1/scheduled/(?:latest(?:-attempt|-schedule)?\\.json|runs/' + UUID + '/(?:manifest|results|inputs)\\.json)',
  'oa203/scanner/\\d{4}-\\d{2}-\\d{2}/(?:summary\\.json|universe\\.json|leaderboard\\.csv|qualified_ask_bid_v1\\.csv|sweeps/(?:manifest\\.jsonl|sweep_\\d{4}\\.jsonl\\.gz)|inprogress/(?:latest(?:-attempt)?\\.json|sweep_\\d{4}(?:\\.json|/rev_[0-9a-f]{64}/(?:summary\\.json|leaderboard\\.csv|qualified_ask_bid_v1\\.csv|manifest\\.jsonl))))',
  'oa203/windows/oa203-windows-v1/(?:weekly_cheapest/weekly-\\d{4}-W\\d{2}-cheapest|weekly_fixed/weekly-\\d{4}-W\\d{2}-fixed|weekly_cheapest_best_exit/weekly-\\d{4}-W\\d{2}-cheapest_best_exit|overnight/overnight-\\d{4}-\\d{2}-\\d{2}_\\d{4}-\\d{2}-\\d{2}|sessions_2/sessions2-\\d{4}-\\d{2}-\\d{2}_\\d{4}-\\d{2}-\\d{2}|sessions_3/sessions3-\\d{4}-\\d{2}-\\d{2}_\\d{4}-\\d{2}-\\d{2})/(?:summary\\.json|rankings\\.csv|paths\\.csv\\.gz|latest\\.json)',
];
const KEY = new RegExp(`^(?:${KEYS.join("|")})$`);

class DataError extends Error {
  constructor(code, message, key = null) { super(message); this.code = code; this.key = key; }
}
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
function permitted(key) {
  if (typeof key !== 'string' || !KEY.test(key)) throw new DataError('invalid_reference', 'Artifact is outside the market allowlist.');
}
function revisionReceipt(headers) {
  const etag = headers.etag, modified = headers['last-modified'];
  if (typeof etag !== 'string' || !/^"[\x21\x23-\x7e\x80-\xff]*"$/.test(etag) ||
      typeof modified !== 'string') return null;
  const stamp = Date.parse(modified);
  if (!Number.isFinite(stamp) || new Date(stamp).toUTCString() !== modified) return null;
  // The origin date is precise to seconds, rounded down.
  return {etag, availableAt:stamp + 1000};
}
function publicRead(key, remaining, timeout, request = https.get, onResponse = () => {}) {
  permitted(key);
  return new Promise((resolve, reject) => {
    let settled = false;
    const fail = e => { if (!settled) { settled = true; reject(e); } };
    const req = request(originFor(key) + '/' + key, { headers: { Accept: '*/*', 'Cache-Control': 'no-cache' } }, res => {
      if (res.statusCode !== 200) {
        fail(new DataError(res.statusCode === 404 ? 'missing_artifact' : res.statusCode === 429 ? 'rate_limited' : 'upstream_failure',
          `Public artifact returned HTTP ${res.statusCode}; redirects are never followed.`, key));
        res.destroy(); req.destroy();
        return;
      }
      onResponse(res.headers || {});
      let size = 0; const chunks = [];
      res.on('data', chunk => {
        size += chunk.length;
        if (size > remaining) { fail(new DataError('excessive_response', 'Artifact or query byte limit exceeded.', key)); res.destroy(); req.destroy(); }
        else chunks.push(chunk);
      });
      res.on('error', () => fail(new DataError('upstream_failure', 'Public artifact stream failed.', key)));
      res.on('end', () => { if (!settled) { settled = true; resolve(Buffer.concat(chunks)); } });
    });
    const timer = setTimeout(() => { fail(new DataError('upstream_timeout', 'Public artifact deadline exceeded.', key)); req.destroy(); }, timeout);
    req.on('error', () => fail(new DataError('upstream_failure', 'Public artifact transport failed.', key)));
    req.on('close', () => clearTimeout(timer));
  });
}

// A weekly detail read verifies the whole compressed member, but returns only
// the header and matching row to the ordinary CSV and pinned-detail checks.
async function selectWeeklyPath(raw, symbol, key, deadline, remainingBytes) {
  const gunzip = zlib.createGunzip();
  gunzip.end(raw);
  const selected = [];
  const prefix = Buffer.from(symbol + ',');
  let tail = Buffer.alloc(0), expanded = 0, first = true;
  function visit(line) {
    if (line.length > PATH_LINE_BYTES) throw new DataError('excessive_response', 'Weekly path line is too long.', key);
    if (first || line.subarray(0, prefix.length).equals(prefix)) {
      if (selected.length === 2) throw new DataError('incompatible_schema', 'Duplicate weekly contract path.', key);
      selected.push(line.toString('utf8'));
    }
    first = false;
  }
  try {
    for await (const chunk of gunzip) {
      expanded += chunk.length;
      if (expanded > remainingBytes) throw new DataError('excessive_or_malformed_artifact', 'Weekly path expansion exceeds its limit.', key);
      if (Date.now() >= deadline) throw new DataError('upstream_timeout', 'Weekly path scan deadline exceeded.', key);
      const block = tail.length ? Buffer.concat([tail, chunk]) : chunk;
      let start = 0, end;
      while ((end = block.indexOf(10, start)) !== -1) {
        visit(block.subarray(start, end));
        start = end + 1;
      }
      tail = block.subarray(start);
      if (tail.length > PATH_LINE_BYTES) throw new DataError('excessive_response', 'Weekly path line is too long.', key);
    }
    if (tail.length) visit(tail);
  } catch (error) {
    if (error instanceof DataError) throw error;
    throw new DataError('excessive_or_malformed_artifact', 'Weekly paths gzip is damaged.', key);
  } finally {
    gunzip.destroy();
  }
  return {text: selected.join('\n') + '\n', expanded};
}

class Source {
  constructor({ directory = null, publicAccess = false, read = null, observationFetch = null } = {}) {
    if (!directory && !publicAccess && !read) throw new Error('Choose an explicit fixture directory or --public.');
    this.directory = directory && path.resolve(directory);
    this.mode = directory ? 'local_artifacts' : read ? 'injected_test_artifacts' : 'public_anonymous';
    this.observationFetch = observationFetch ?? (this.mode==='public_anonymous' ? fetch : null);
    this.reader = read; // injectable only from code for hermetic tests
  }
  async observations(args) {
    const {parseScope, ROUTE, VERSION} = await import('../site/shared/one-clock-observation-query.js');
    const invalid = () => new DataError('invalid_filter','Invalid One Clock window.');
    if (!args || typeof args.session!=='string' || typeof args.instrument!=='string' ||
        !Number.isSafeInteger(args.from) || !Number.isSafeInteger(args.through) ||
        ('limit' in args && !Number.isSafeInteger(args.limit)) ||
        ('cursor' in args && typeof args.cursor!=='string') ||
        Object.keys(args).some(k=>!['session','instrument','from','through','limit','cursor'].includes(k))) throw invalid();
    const params = new URLSearchParams(args);
    const scope = parseScope(params);
    if (!scope) throw invalid();
    if (!this.observationFetch) throw new DataError('missing_artifact','No observation fixture configured.');
    const url = new URL(ROUTE,'https://options.moopertonic.net');
    url.search = params.toString();
    let response;
    try {
      response = await this.observationFetch(url,{method:'GET',redirect:'error',credentials:'omit',
        headers:{Accept:'application/json'},signal:AbortSignal.timeout(LIMITS.timeout_ms)});
    } catch { throw new DataError('upstream_failure','Observation service unavailable.'); }
    if (response.status===409) throw new DataError('snapshot_changed','Restart this window without a cursor.');
    if (response.status!==200 || !response.headers.get('content-type')?.startsWith('application/json'))
      throw new DataError('upstream_failure','Observation service unavailable.');
    const chunks = [];
    let size = 0;
    for await (const chunk of response.body) {
      if ((size+=chunk.length)>LIMITS.output_bytes) throw new DataError('excessive_response','Observation limit exceeded.');
      chunks.push(chunk);
    }
    const page = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    const [pin,position] = scope.cursor?.split('.') ?? [page.pagination?.snapshot,'0'];
    if (page.schema!==VERSION || !['partial','unavailable'].includes(page.status) ||
        !/^[a-f0-9]{64}$/.test(pin) || page.pagination?.snapshot!==pin || page.pagination.offset!==+position ||
        ['session','instrument','from','through','limit'].some(k=>page.query?.[k]!==scope[k]) ||
        !Array.isArray(page.coverage) || !Array.isArray(page.rows) || page.rows.length>scope.limit ||
        page.rows.some(row=>row.instrument!==scope.instrument || row.session!==scope.session ||
          row.origin!=='recorded' || !Number.isSafeInteger(row.availableAt) || !Number.isSafeInteger(row.eventAt) ||
          row.availableAt<scope.from || row.availableAt>scope.through || row.eventAt>row.availableAt))
      throw new DataError('incompatible_schema','Unexpected observation response or scope.');
    return page;
  }
  query(tool) {
    // Only the bundle combines the twelve health artifacts with the strip.
    // Reserve one fixed read under the same byte and deadline limits.
    let stripReserved = tool === 'monitor_bundle';
    const started = Date.now(); let requests = 0, bytes = 0;
    const evidence = [];
    let cutoff = null;
    const get = async (key, pathSymbol = null) => {
      permitted(key);
      if (stripReserved && key === 'intraday/prices.json') stripReserved = false;
      else if (++requests > LIMITS.requests) throw new DataError('excessive_request', 'Query request limit exceeded.', key);
      const remainingMs = LIMITS.timeout_ms - (Date.now() - started);
      if (remainingMs <= 0) throw new DataError('upstream_timeout', 'Query deadline exceeded.', key);
      const cap = Math.min(LIMITS.artifact_bytes, LIMITS.query_bytes - bytes);
      let raw, availableAt = null, entityTag = null;
      if (this.reader) {
        const result = await this.reader(key);
        if (result && Object.hasOwn(result, 'bytes') && Object.hasOwn(result, 'availableAt')) {
          raw = Buffer.from(result.bytes);
          availableAt = result.availableAt;
        } else raw = Buffer.from(result);
      }
      else if (this.directory) {
        try {
          const root = await fs.realpath(this.directory);
          const target = await fs.realpath(path.join(root, key));
          if (!target.startsWith(root + path.sep)) throw new DataError('invalid_reference', 'Local artifact escapes its root.', key);
          const handle = await fs.open(target, 'r');
          try {
            const stat = await handle.stat();
            if (!stat.isFile() || stat.size > cap) throw new DataError('excessive_response', 'Local artifact byte limit exceeded.', key);
            raw = Buffer.alloc(stat.size);
            const readResult = await handle.read(raw, 0, raw.length, 0);
            if (readResult.bytesRead !== raw.length) throw new DataError('upstream_failure', 'Local artifact changed during read.', key);
          } finally { await handle.close(); }
        } catch (e) {
          if (e instanceof DataError) throw e;
          throw new DataError(e.code === 'ENOENT' ? 'missing_artifact' : 'upstream_failure', 'Local artifact could not be read.', key);
        }
      } else raw = await publicRead(key, cap, remainingMs, https.get, headers => {
        const receipt = revisionReceipt(headers);
        if (receipt) {availableAt = receipt.availableAt; entityTag = receipt.etag;}
      });
      if (raw.length > cap) throw new DataError('excessive_response', 'Artifact or query byte limit exceeded.', key);
      bytes += raw.length;
      if (cutoff !== null && (!Number.isSafeInteger(availableAt) || availableAt < 1e12 || availableAt > cutoff))
        throw new DataError('unavailable_at_cursor', 'This retained revision has no qualifying availability evidence at the requested cutoff.', key);
      const entry = { locator: key, link: this.mode === 'public_anonymous' ? originFor(key) + '/' + key : null,
        retrieval_time: new Date().toISOString(), bytes: raw.length, retrieved_sha256: hash(raw),
        checksum_verification: 'not_verified_against_producer' };
      if (cutoff !== null) {
        entry.available_by_ms = availableAt;
        if (entityTag !== null) entry.etag = entityTag;
        entry.availability_basis = this.reader ? 'injected_fixture_receipt' : 'origin_last_modified_upper_bound';
      }
      evidence.push(entry);
      if (pathSymbol !== null && key.startsWith('oa203/windows/oa203-windows-v1/weekly_') && key.endsWith('/paths.csv.gz')) {
        const path = await selectWeeklyPath(raw, pathSymbol, key, started + LIMITS.timeout_ms, LIMITS.query_bytes - bytes);
        bytes += path.expanded;
        return path.text;
      }
      if (key.endsWith('.gz')) {
        try { raw = zlib.gunzipSync(raw, { maxOutputLength: Math.min(LIMITS.expanded_artifact_bytes, LIMITS.query_bytes - bytes) }); }
        catch { throw new DataError('excessive_or_malformed_artifact', 'Gzip is damaged or exceeds the expanded byte limit.', key); }
        bytes += raw.length;
        if (bytes > LIMITS.query_bytes) throw new DataError('excessive_response', 'Expanded query byte limit exceeded.', key);
      }
      return raw.toString('utf8');
    };
    return { evidence, get, atCutoff(value) { cutoff = value; }, json: async key => {
      const text = await get(key);
      try { return JSON.parse(text); }
      catch { throw new DataError('incompatible_schema', 'Artifact is not valid JSON.', key); }
    }, optionalJson: async key => {
      try { const text = await get(key); return { value: JSON.parse(text), error: null }; }
      catch (e) { return { value: null, error: errorRecord(e, key) }; }
    } };
  }
}
function errorRecord(e, key = null) {
  return { code: e.code || 'incompatible_schema', message: e instanceof DataError ? e.message : 'Artifact does not satisfy the supported contract.', locator: e.key || key };
}
module.exports = { Source, DataError, LIMITS, ORIGIN, NEWS_ORIGIN, NEWS_INDEX_KEY, UUID, hash, permitted, publicRead, revisionReceipt, errorRecord };


