"""Bounded source discovery and official daily Treasury observations."""
import json
import math
import threading
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import requests

from market_data.overview import INSTRUMENTS
from .config import (
    CONTRACT_RESOLVE_RETRY_MAX_SECS, CONTRACT_RESOLVE_RETRY_MIN_SECS,
    PRICE_TICKERS, R2_BUCKET, TASTY_BASE, log,
)
from .oauth import _bearer_headers

RESOLVED_CONTRACTS = {}
_RESOLVE_LOCK = threading.Lock()
_RESOLVED_FOR_DATE = None
_RESOLVE_ATTEMPTS = 0
_RESOLVE_RETRY_AT = None
_RESOLVE_STATE = {
    "state": "never_attempted", "last_attempt_at": None, "last_success_at": None,
    "last_error": None, "attempts": 0, "retry_at": None, "carried": [],
}
TREASURY_URL = 'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml'
# Full official par yield curve (#492), read from the response the UST2Y row
# already downloads. Written only when its content changes, about once a day.
TREASURY_CURVE_KEY = 'intraday/treasury_curve.json'
TREASURY_CURVE_DAYS = 40
TREASURY_TENORS = {
    'BC_1MONTH': '1M', 'BC_2MONTH': '2M', 'BC_3MONTH': '3M', 'BC_4MONTH': '4M', 'BC_6MONTH': '6M',
    'BC_1YEAR': '1Y', 'BC_2YEAR': '2Y', 'BC_3YEAR': '3Y', 'BC_5YEAR': '5Y', 'BC_7YEAR': '7Y',
    'BC_10YEAR': '10Y', 'BC_20YEAR': '20Y', 'BC_30YEAR': '30Y',
}
_CURVE_LOCK = threading.Lock()
# What the file is. The market MCP reader (#502) refuses anything else.
TREASURY_CURVE_IDENTITY = {
    'schema_version': 1, 'dataset': 'treasury_par_curve', 'source': 'treasury',
    'source_series': 'daily_treasury_yield_curve', 'unit': 'percent',
    'observation_granularity': 'day', 'observation_timezone': 'America/New_York',
}
# published: the usable days in storage, or None until they have been read once.
# intact: False while the stored file itself still has to be replaced.
_CURVE = {'latest': None, 'published': None, 'intact': True}


def _resolution_failed(reason, now):
    """Record a resolution gap without touching the published/subscribed map."""
    global _RESOLVE_ATTEMPTS, _RESOLVE_RETRY_AT
    _RESOLVE_ATTEMPTS += 1
    delay = min(CONTRACT_RESOLVE_RETRY_MAX_SECS,
                CONTRACT_RESOLVE_RETRY_MIN_SECS * (2 ** (_RESOLVE_ATTEMPTS - 1)))
    _RESOLVE_RETRY_AT = now + timedelta(seconds=delay)
    _RESOLVE_STATE.update(
        state="degraded", last_error=reason, attempts=_RESOLVE_ATTEMPTS,
        last_attempt_at=now.isoformat(), retry_at=_RESOLVE_RETRY_AT.isoformat(),
        carried=[])


def resolution_status():
    """Resolution state for the lane health record (never mutates anything)."""
    with _RESOLVE_LOCK:
        return {
            **_RESOLVE_STATE,
            "resolved_for_date": _RESOLVED_FOR_DATE,
            "labels": {label: contract.get("symbol")
                       for label, contract in RESOLVED_CONTRACTS.items()},
        }


def resolve_futures(access_token, *, force=False, now=None):
    """Resolve provider-designated active months; never discard a good mapping.

    The provider is the only authority for the active month. A request that
    fails, returns no items, or leaves a product without an eligible active
    contract is a resolution gap: the last good contract stays published and
    subscribed, and the retry is bounded. Only a genuine provider answer
    replaces the shared mapping. Clearing it first -- the November 9 defect --
    unsubscribed every futures symbol while the market was still open.
    """
    global _RESOLVED_FOR_DATE, _RESOLVE_ATTEMPTS, _RESOLVE_RETRY_AT
    now = now or datetime.now(timezone.utc)
    futures = [r for r in INSTRUMENTS if r['profile'] == 'FU' and r['enabled']]
    today = now.date().isoformat()
    with _RESOLVE_LOCK:
        if not force and _RESOLVED_FOR_DATE == today and RESOLVED_CONTRACTS:
            return dict(RESOLVED_CONTRACTS)
        if (not force and _RESOLVE_RETRY_AT is not None
                and now < _RESOLVE_RETRY_AT and RESOLVED_CONTRACTS):
            return dict(RESOLVED_CONTRACTS)
        _RESOLVE_STATE['last_attempt_at'] = now.isoformat()
        try:
            response = requests.get(TASTY_BASE + '/instruments/futures',
                params={'product-code[]': [r['id'][4:].upper() for r in futures]},
                headers=_bearer_headers(access_token), timeout=15)
            response.raise_for_status()
            items = response.json()['data']['items']
            if not isinstance(items, list) or not items:
                raise ValueError('empty_futures_instrument_response')
        except Exception as exc:
            status = getattr(getattr(exc, 'response', None), 'status_code', None)
            reason = f'auth_rejected_{status}' if status in (401, 403) else type(exc).__name__
            _resolution_failed(reason, now)
            log.warning('overview futures discovery unavailable; keeping last known contracts')
            return dict(RESOLVED_CONTRACTS)
        resolved = {}
        carried = []
        unresolved = []
        for r in futures:
            root = r['id'][4:].upper()
            candidates = [i for i in items if i.get('active-month') and i.get('active')
                and not i.get('is-closing-only') and i.get('expiration-date', '') >= today
                and i.get('future-product', {}).get('code') == root]
            symbol = candidates[0].get('streamer-symbol') if len(candidates) == 1 else None
            if symbol and ':' in symbol:
                i = candidates[0]
                resolved[r['label']] = {'symbol': symbol, 'root': root,
                    'expiry': i['expiration-date'], 'exchange': symbol.split(':', 1)[1],
                    'selection': 'provider_active_month'}
                continue
            prior = RESOLVED_CONTRACTS.get(r['label'])
            if prior and prior.get('expiry', '') >= today:
                resolved[r['label']] = dict(prior)
                carried.append(r['label'])
            else:
                unresolved.append(root)
        if not resolved:
            _resolution_failed('no_active_contracts', now)
            return dict(RESOLVED_CONTRACTS)
        # Commit atomically, and only after a usable answer exists.
        RESOLVED_CONTRACTS.clear()
        RESOLVED_CONTRACTS.update(resolved)
        for r in futures:
            contract = resolved.get(r['label'])
            PRICE_TICKERS[r['label']] = contract['symbol'] if contract else None
        _RESOLVED_FOR_DATE = today
        _RESOLVE_ATTEMPTS = 0
        _RESOLVE_RETRY_AT = None
        _RESOLVE_STATE.update(
            state='ok' if not unresolved and not carried else 'partial',
            last_success_at=now.isoformat(), last_error=None, attempts=0,
            retry_at=None, carried=carried)
        if carried or unresolved:
            log.warning(f"overview futures resolution partial: carried={carried} unresolved={unresolved}")
        return dict(RESOLVED_CONTRACTS)


def futures_snapshot():
    """Atomic label->streamer-symbol view of the shared futures mapping.

    The price lane compares this each cycle so a chain-session resolution (or a
    daily roll) is reconciled into its own subscription instead of being read
    only at authentication.
    """
    with _RESOLVE_LOCK:
        return {r['label']: PRICE_TICKERS.get(r['label'])
                for r in INSTRUMENTS if r['profile'] == 'FU' and r['enabled']}


def treasury_observation(xml, now=None):
    """2-year constant-maturity yield, percent; official dated observation, not a trade."""
    now = now or datetime.now(timezone.utc).isoformat()
    values = {}
    for node in ElementTree.fromstring(xml).iter():
        if node.tag.split('}')[-1] != 'properties':
            continue
        fields = {c.tag.split('}')[-1]: c.text for c in node}
        try:
            date = datetime.fromisoformat(fields['NEW_DATE']).date().isoformat()
            value = float(fields['BC_2YEAR'])
            if math.isfinite(value):
                values[date] = value
        except (TypeError, ValueError, KeyError):
            continue
    ordered = sorted(values.items())
    if not ordered:
        raise ValueError('no dated Treasury observations')
    def pair(item):
        date, value = item
        return {'instrument_id': 'yld.us02y.cmt', 'value': value, 'source': 'treasury',
            'source_symbol': 'BC_2YEAR', 'price_basis': 'daily_close',
            'observed_at': None, 'observation_time_reason': 'official_daily_series_has_no_intraday_time',
            'observation_date': date, 'observation_timezone': 'America/New_York',
            'observation_granularity': 'day', 'session': 'daily',
            'adjustment_basis': 'unadjusted', 'resolved_contract': None}
    row = pair(ordered[-1])
    row['price'] = row.pop('value')
    row.update(bid=None, ask=None, volume=None, prev_close=None, quote_ts=None,
        collector_received_at=None, acquired_at=now, last_success_at=now,
        last_attempt_at=now, refresh_error=None,
        reference=pair(ordered[-2]) if len(ordered)>1 else None)
    return row


def treasury_curve(documents, now=None):
    """Official daily par yields, percent, newest last. Dated, never a live quote.

    A tenor the Treasury did not publish for a date is absent from that date.
    A date after the acquisition day cannot be an observation and is dropped.
    """
    acquired_at = now or datetime.now(timezone.utc).isoformat()
    today = _new_york_day(acquired_at)
    days = {}
    for xml in documents:
        for node in ElementTree.fromstring(xml).iter():
            if node.tag.split('}')[-1] != 'properties':
                continue
            fields = {c.tag.split('}')[-1]: c.text for c in node}
            try:
                date = datetime.fromisoformat(fields['NEW_DATE']).date().isoformat()
            except (TypeError, ValueError, KeyError):
                continue
            yields = {}
            for tag, tenor in TREASURY_TENORS.items():
                try:
                    value = float(fields[tag])
                except (TypeError, ValueError, KeyError):
                    continue
                if math.isfinite(value):
                    yields[tenor] = value
            if yields and date <= today:
                days[date] = yields
    if not days:
        raise ValueError('no dated Treasury curve')
    return {**TREASURY_CURVE_IDENTITY, 'acquired_at': acquired_at,
            'days': [{'date': d, 'yields': days[d]} for d in sorted(days)[-TREASURY_CURVE_DAYS:]]}


def _new_york_day(instant):
    """New York date of an ISO instant; ValueError unless it is a real time with an offset."""
    at = datetime.fromisoformat(instant)
    if at.tzinfo is None:
        raise ValueError('instant has no offset')
    return at.astimezone(ZoneInfo('America/New_York')).date().isoformat()


def _curve_day(day):
    """One stored row in published form, or None when it is not one."""
    try:
        date, yields = datetime.strptime(day['date'], '%Y-%m-%d').date().isoformat(), day['yields']
        known = yields and all(tenor in TREASURY_TENORS.values() and type(value) in (int, float)
                               and math.isfinite(value) for tenor, value in yields.items())
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
        return None
    return {'date': date, 'yields': dict(yields)} if known else None


def _stored_curve(s3, acquired_at):
    """(days, intact) from storage, read once per process so a restart keeps them.

    Days are reused only from a file with the full published identity and a
    real acquisition time, because the next write calls all of them U.S.
    Treasury data. Of those, a day after the file's own acquisition or after
    ``acquired_at`` (the download about to be written) cannot be an observation
    and is left out. ``intact`` is False when the file has to be replaced even
    if no day changed.

    An absent file is an empty history. Any other read failure raises: writing
    without knowing what is stored could drop days the Treasury download for
    the current year no longer contains.
    """
    try:
        body = s3.get_object(Bucket=R2_BUCKET, Key=TREASURY_CURVE_KEY)['Body'].read()
    except Exception as error:
        code = str((getattr(error, 'response', None) or {}).get('Error', {}).get('Code'))
        if code in ('404', 'NoSuchKey', 'NotFound'):
            return [], False
        raise
    try:
        stored = json.loads(body)
        for field, value in TREASURY_CURVE_IDENTITY.items():
            if type(stored[field]) is not type(value) or stored[field] != value:
                raise ValueError(field)
        last = min(_new_york_day(stored['acquired_at']), _new_york_day(acquired_at))
        rows = [_curve_day(day) for day in stored['days']]
        days = {row['date']: row for row in rows if row and row['date'] <= last}
        days = [days[date] for date in sorted(days)]
        later = datetime.fromisoformat(stored['acquired_at']) > datetime.fromisoformat(acquired_at)
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as error:
        log.warning(f'Stored Treasury curve unusable, starting over: {type(error).__name__}')
        return [], False
    if days != stored['days']:
        log.warning(f"Stored Treasury curve: kept {len(days)} of {len(stored['days'])} days")
    return days, days == stored['days'] and not later


def _with_stored_days(stored, downloaded, today):
    """Newest TREASURY_CURVE_DAYS of both, none after ``today``. The download
    decides every date it spans; stored days outside that span are kept, so
    neither the February rollover nor a lagging response can shorten the
    history."""
    first, last = downloaded[0]['date'], downloaded[-1]['date']
    kept = [day for day in stored if not first <= day['date'] <= last]
    merged = [day for day in kept + downloaded if day['date'] <= today]
    return sorted(merged, key=lambda day: day['date'])[-TREASURY_CURVE_DAYS:]


def publish_treasury_curve(s3):
    """Write the curve when its dated content changed. Returns True on a write."""
    with _CURVE_LOCK:
        curve, stored, intact = _CURVE['latest'], _CURVE['published'], _CURVE.get('intact', True)
    if curve is None:
        return False
    if stored is None:
        stored, intact = _stored_curve(s3, curve['acquired_at'])
        with _CURVE_LOCK:
            _CURVE.update(published=stored, intact=intact)
    days = _with_stored_days(stored, curve['days'], _new_york_day(curve['acquired_at']))
    if not days or (intact and days == stored):
        return False
    s3.put_object(Bucket=R2_BUCKET, Key=TREASURY_CURVE_KEY,
                  Body=json.dumps({**curve, 'days': days}, allow_nan=False).encode(),
                  ContentType='application/json', CacheControl='no-cache, max-age=0')
    with _CURVE_LOCK:
        _CURVE.update(published=days, intact=True)
    return True


def fetch_treasury():
    now = datetime.now(timezone.utc)
    # Include December at the year boundary so a prior observation is retained.
    years = [now.year] + ([now.year-1] if now.month == 1 else [])
    rows, documents = [], []
    for year in years:
        response = requests.get(TREASURY_URL, params={'data': 'daily_treasury_yield_curve',
            'field_tdr_date_value': str(year)}, timeout=20)
        response.raise_for_status()
        # Treasury can return an empty Atom feed before January's first close.
        # Only skip a metadata-only feed. An error document or unusable entry
        # must still fail even if December has a valid observation.
        root = ElementTree.fromstring(response.content)
        atom = '{http://www.w3.org/2005/Atom}'
        metadata = {atom + tag for tag in ('title', 'id', 'updated', 'link', 'author',
                                            'category', 'generator', 'subtitle', 'rights', 'icon', 'logo')}
        if (root.tag == atom + 'feed' and not (root.text or '').strip()
                and all(child.tag in metadata and not (child.tail or '').strip() for child in root)
                and not any(node.tag.split('}')[-1] in ('entry', 'properties', 'error') for node in root.iter())):
            continue
        rows.append(treasury_observation(response.content, now.isoformat()))
        documents.append(response.content)
    if not rows:
        raise ValueError('no dated Treasury observations')
    # The curve is an extra: a problem here must not cost the UST2Y row.
    try:
        curve = treasury_curve(documents, now.isoformat())
        with _CURVE_LOCK:
            _CURVE['latest'] = curve
    except Exception as error:
        log.warning(f'Treasury curve unavailable: {type(error).__name__}')
    current = max(rows, key=lambda r: r['observation_date'])
    if current['reference'] is None:
        earlier = [r for r in rows if r['observation_date'] < current['observation_date']]
        if earlier:
            ref = max(earlier, key=lambda r: r['observation_date']).copy()
            ref['value'] = ref.pop('price')
            ref.pop('reference', None)
            current['reference'] = ref
    return current
