"""Activation regression checks without provider calls or credentials."""
import threading
import unittest
from unittest.mock import patch
from datetime import datetime, timezone

from market_data.live_market import overview_sources as sources, prices
from market_data.overview import INSTRUMENTS, COMPACT_LABELS, producer_maps


class Activation(unittest.TestCase):
    def test_exact_universe_and_preserved_strip(self):
        self.assertEqual(len(INSTRUMENTS), 100)
        self.assertTrue(all(r['enabled'] for r in INSTRUMENTS))
        self.assertEqual(len(COMPACT_LABELS), 18)
        dx, yahoo = producer_maps()
        self.assertEqual(len(dx), 99)
        self.assertIsNone(dx['USD/JPY'])
        self.assertNotIn('JPY/USD', yahoo)
        self.assertEqual(yahoo['USD/JPY'], 'JPY=X')

    def test_resolver_uses_active_contract_and_preserves_it_on_failure(self):
        items = [{'active-month': True, 'active': True, 'expiration-date': '2099-01-20',
            'future-product': {'code': 'CL'}, 'streamer-symbol': '/CLF99:XNYM'},
            {'active-month': False, 'active': True, 'expiration-date': '2099-02-20',
            'future-product': {'code': 'CL'}, 'streamer-symbol': '/CLG99:XNYM'}]
        with patch.object(sources, 'PRICE_TICKERS', {}), patch.object(sources, 'RESOLVED_CONTRACTS', {}), patch.object(sources, '_RESOLVED_FOR_DATE', None), patch.object(sources, '_RESOLVE_RETRY_AT', None), patch.object(sources, '_RESOLVE_ATTEMPTS', 0), patch.object(sources.requests, 'get') as get:
            get.return_value.json.return_value = {'data': {'items': items}}
            sources.resolve_futures('test')
            self.assertEqual(sources.PRICE_TICKERS['/CL'], '/CLF99:XNYM')
            self.assertEqual(sources.RESOLVED_CONTRACTS['/CL']['root'], 'CL')
            # A same-day repeat is a cache read, so the shared lane/session
            # caller cannot clear the other's symbols mid-publish.
            sources.resolve_futures('test')
            self.assertEqual(get.call_count, 1)
            # A failed forced refresh keeps the last good contract subscribed
            # and records a bounded retry. Clearing it here is exactly the
            # November 9 defect that froze every futures row for an evening.
            get.side_effect = RuntimeError('provider unavailable')
            sources.resolve_futures('test', force=True)
            self.assertEqual(sources.PRICE_TICKERS['/CL'], '/CLF99:XNYM')
            self.assertEqual(sources.RESOLVED_CONTRACTS['/CL']['root'], 'CL')
            self.assertIsNotNone(sources._RESOLVE_RETRY_AT)
            self.assertEqual(sources.resolution_status()['last_error'], 'RuntimeError')

    def test_treasury_dates_sort_and_yield_units_are_preserved(self):
        xml = '<root><properties><NEW_DATE>2026-11-06T00:00:00</NEW_DATE><BC_2YEAR>4.12</BC_2YEAR></properties><properties><NEW_DATE>2026-11-05T00:00:00</NEW_DATE><BC_2YEAR>4.10</BC_2YEAR></properties></root>'
        row = sources.treasury_observation(xml)
        self.assertEqual(row['price'], 4.12)
        self.assertEqual(row['reference']['value'], 4.10)
        self.assertEqual(row['observation_date'], '2026-11-06')
        self.assertIsNone(row['observed_at'])

    @staticmethod
    def _xml(*days):
        rows = ''.join('<properties><NEW_DATE>%sT00:00:00</NEW_DATE>%s</properties>' % (
            date, ''.join(f'<{tag}>{value}</{tag}>' for tag, value in fields.items())) for date, fields in days)
        return f'<root>{rows}</root>'.encode()

    def test_treasury_curve_is_dated_sorted_and_never_fills_a_missing_tenor(self):
        old = self._xml(('2026-12-31', {'BC_2YEAR': '4.80', 'BC_10YEAR': '5.00'}))
        new = self._xml(('2027-01-05', {'BC_2YEAR': '4.90', 'BC_10YEAR': '', 'BC_30YEAR': 'nan', 'BC_30YEARDISPLAY': '5.4'}),
                        ('2027-01-04', {'BC_1MONTH': '4.36', 'BC_2YEAR': '4.85', 'BC_10YEAR': '5.04'}), ('2027-01-06', {}))
        curve = sources.treasury_curve([new, old], '2027-01-06T12:00:00+00:00')
        self.assertEqual(curve['days'], [
            {'date': '2026-12-31', 'yields': {'2Y': 4.8, '10Y': 5.0}},
            {'date': '2027-01-04', 'yields': {'1M': 4.36, '2Y': 4.85, '10Y': 5.04}},
            {'date': '2027-01-05', 'yields': {'2Y': 4.9}}])
        self.assertEqual((curve['schema_version'], curve['unit'], curve['observation_granularity']), (1, 'percent', 'day'))
        with self.assertRaises(ValueError):
            sources.treasury_curve([b'<root/>'])
        many = self._xml(*((f'2026-{m:02d}-{d:02d}', {'BC_2YEAR': '4'}) for m in (1, 2) for d in range(1, 29)))
        self.assertEqual(len(sources.treasury_curve([many])['days']), sources.TREASURY_CURVE_DAYS)

    def test_treasury_curve_reuses_the_ust2y_download_and_cannot_break_it(self):
        xml = self._xml(('2026-12-24', {'BC_2YEAR': '4.85'}), ('2026-12-28', {'BC_2YEAR': '4.85', 'BC_10YEAR': '5.04'}))
        for broken in (False, True):
            state = {'latest': None, 'published': None}
            with patch.object(sources, '_CURVE', state), patch.object(sources.requests, 'get') as get, patch.object(
                    sources, 'treasury_curve', side_effect=ValueError if broken else sources.treasury_curve):
                get.return_value.content = xml
                row = sources.fetch_treasury()
                self.assertEqual((row['price'], row['observation_date']), (4.85, '2026-12-28'))
                self.assertEqual(state['latest'] is None, broken)
                self.assertLessEqual(get.call_count, 2)  # one per year, two only in January

    def test_treasury_curve_is_written_once_per_change_and_retried_after_a_failure(self):
        from unittest.mock import Mock
        day = {'date': '2026-12-28', 'yields': {'2Y': 4.85}}
        state, s3 = {'latest': None, 'published': None}, Mock()
        s3.get_object.side_effect = self._missing()
        with patch.object(sources, '_CURVE', state):
            self.assertFalse(sources.publish_treasury_curve(s3))
            state['latest'] = {'days': [day], 'acquired_at': '2026-12-29T01:00:00+00:00'}
            s3.put_object.side_effect = RuntimeError('down')
            with self.assertRaises(RuntimeError):
                sources.publish_treasury_curve(s3)
            s3.put_object.side_effect = None
            self.assertTrue(sources.publish_treasury_curve(s3))
            state['latest'] = {'days': [dict(day)], 'acquired_at': '2026-12-29T02:00:00+00:00'}
            self.assertFalse(sources.publish_treasury_curve(s3), 'a new download of the same days is not a change')
            state['latest'] = {'days': [day, {'date': '2026-12-29', 'yields': {'2Y': 4.9}}], 'acquired_at': '2026-12-30T01:00:00+00:00'}
            self.assertTrue(sources.publish_treasury_curve(s3))
        self.assertEqual(s3.put_object.call_args.kwargs['Key'], 'intraday/treasury_curve.json')
        self.assertEqual(s3.put_object.call_count, 3)
        self.assertEqual(s3.get_object.call_count, 1, 'storage is read once per process')

    @staticmethod
    def _missing(code='NoSuchKey'):
        error = RuntimeError(code)
        error.response = {'Error': {'Code': code}}
        return error

    class _Store:
        """One in-memory object with the two calls the publisher makes."""
        def __init__(self, body=None, error=None):
            self.body, self.error, self.reads, self.writes = body, error, 0, 0

        def get_object(self, Bucket, Key):
            from io import BytesIO
            self.reads += 1
            if self.error or self.body is None:
                raise self.error or Activation._missing()
            return {'Body': BytesIO(self.body)}

        def put_object(self, Bucket, Key, Body, **_):
            self.writes += 1
            self.body = Body

        def days(self):
            import json
            return json.loads(self.body)['days']

    def _refresh(self, state, documents, now, *, with_row=False):
        """One daily download at ``now``; returns the years requested."""
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)
        requested = []
        def get(url, params, timeout):
            requested.append(params['field_tdr_date_value'])
            response = unittest.mock.Mock()
            response.content = documents[params['field_tdr_date_value']]
            return response
        with patch.object(sources, '_CURVE', state), patch.object(sources, 'datetime', Clock), patch.object(sources.requests, 'get', get):
            row = sources.fetch_treasury()
        return (requested, row) if with_row else requested

    def test_january_empty_atom_keeps_december_date_until_first_new_observation(self):
        state = {"latest": None, "published": None}
        empty = b'<feed xmlns="http://www.w3.org/2005/Atom"><title>Rates</title></feed>'
        docs = {"2027": empty, "2026": self._xml(("2026-12-31", {"BC_2YEAR": "4.2"}))}
        years, row = self._refresh(state, docs, datetime(2027, 1, 1, tzinfo=timezone.utc), with_row=True)
        self.assertEqual(years, ["2027", "2026"])
        self.assertEqual((row["observation_date"], row["price"]), ("2026-12-31", 4.2))
        self.assertEqual(state["latest"]["days"][-1]["date"], "2026-12-31")
        docs["2027"] = self._xml(("2027-01-04", {"BC_2YEAR": "4.3"}))
        _, row = self._refresh(state, docs, datetime(2027, 1, 5, tzinfo=timezone.utc), with_row=True)
        self.assertEqual((row["observation_date"], row["price"]), ("2027-01-04", 4.3))
        self.assertEqual(row["reference"]["observation_date"], "2026-12-31")
        self.assertEqual(state["latest"]["days"][-1]["date"], "2027-01-04")

    def test_treasury_empty_is_not_an_error_or_malformed_feed(self):
        empty = b'<feed xmlns="http://www.w3.org/2005/Atom"/>'
        now = datetime(2027, 1, 1, tzinfo=timezone.utc)
        old = self._xml(("2026-12-31", {"BC_2YEAR": "4.2"}))
        for new, prior in [(empty, empty), (b'<html/>', old), (b'<feed', old),
                           (empty.replace(b'/>', b'><entry/></feed>'), old),
                           (empty.replace(b'/>', b'><error/></feed>'), old)]:
            with self.subTest(new=new), self.assertRaises((ValueError, sources.ElementTree.ParseError)):
                self._refresh({}, {"2027": new, "2026": prior}, now)
        with patch.object(sources.requests, "get", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            sources.fetch_treasury()

    def test_february_rollover_and_restart_keep_forty_days_without_extra_requests(self):
        # CM-32's review case: the same latest observation on Jan 31 and Feb 1 shrank 40 days to 21.
        from datetime import timedelta
        def weekdays(first, last):
            day, out = datetime.fromisoformat(first), []
            while day <= datetime.fromisoformat(last):
                if day.weekday() < 5:
                    out.append((day.date().isoformat(), {'BC_2YEAR': '4.5', 'BC_10YEAR': '5.0'}))
                day += timedelta(days=1)
            return out
        january = weekdays('2027-01-01', '2027-01-29')
        documents = {'2026': self._xml(*weekdays('2026-10-01', '2026-12-31')), '2027': self._xml(*january)}
        state, store = {'latest': None, 'published': None}, self._Store()
        def publish(s):
            with patch.object(sources, '_CURVE', s):
                return sources.publish_treasury_curve(store)
        self.assertEqual(self._refresh(state, documents, datetime(2027, 1, 31, 17, tzinfo=timezone.utc)), ['2027', '2026'])
        self.assertTrue(publish(state))
        before = store.days()
        self.assertEqual((len(before), before[-1]['date']), (40, '2027-01-29'))

        first_of_february = datetime(2027, 2, 1, 17, tzinfo=timezone.utc)
        restarted = {'latest': None, 'published': None}
        for running in (state, restarted):
            self.assertEqual(self._refresh(running, documents, first_of_february), ['2027'], 'no extra provider request')
            self.assertEqual(len(running['latest']['days']), 21)
            self.assertFalse(publish(running), 'the same latest observation changes nothing')
            self.assertEqual(store.days(), before)
        self.assertEqual((store.writes, store.reads), (1, 2))

        # The next observation moves the window by one day, and a correction replaces its own date only.
        documents['2027'] = self._xml(*january[:-1], ('2027-01-29', {'BC_2YEAR': '4.6'}), ('2027-02-01', {'BC_2YEAR': '4.7'}))
        self._refresh(restarted, documents, datetime(2027, 2, 2, 1, tzinfo=timezone.utc))
        self.assertTrue(publish(restarted))
        after = store.days()
        self.assertEqual([d['date'] for d in after], [d['date'] for d in before][1:] + ['2027-02-01'])
        self.assertEqual(after[-2], {'date': '2027-01-29', 'yields': {'2Y': 4.6}})
        # A response that lags what is stored does not take days away.
        documents['2027'] = self._xml(*january[:10])
        self._refresh(restarted, documents, datetime(2027, 2, 2, 2, tzinfo=timezone.utc))
        self.assertFalse(publish(restarted))
        self.assertEqual(store.days(), after)

    def test_an_unreadable_store_is_never_overwritten_but_a_broken_file_is(self):
        import json
        curve = sources.treasury_curve([self._xml(('2027-02-01', {'BC_2YEAR': '4.7'}))], '2027-02-02T01:00:00+00:00')
        good = {**curve, 'days': [{'date': '2027-01-29', 'yields': {'2Y': 4.5}}]}
        store = self._Store(json.dumps(good).encode(), error=self._missing('InternalError'))
        state = {'latest': curve, 'published': None}
        with patch.object(sources, '_CURVE', state):
            with self.assertRaises(RuntimeError):
                sources.publish_treasury_curve(store)
            self.assertEqual((store.writes, state['published']), (0, None))
            store.error = None
            self.assertTrue(sources.publish_treasury_curve(store))
            self.assertEqual([d['date'] for d in store.days()], ['2027-01-29', '2027-02-01'])
        for body in (b'{', b'null', json.dumps({**good, 'source_series': 'other'}).encode(),
                     json.dumps({**good, 'days': [{'date': '2027-01-29', 'yields': {'2Y': '4.5'}}]}).encode()):
            store = self._Store(body)
            with patch.object(sources, '_CURVE', {'latest': curve, 'published': None}):
                self.assertTrue(sources.publish_treasury_curve(store), body)
            self.assertEqual([d['date'] for d in store.days()], ['2027-02-01'])

    def _january(self, acquired_at='2027-02-01T17:00:00+00:00'):
        """The 21 January rows a Feb 1 download contains."""
        days = [f'2027-01-{d:02d}' for d in range(1, 30) if datetime(2027, 1, d).weekday() < 5]
        curve = sources.treasury_curve([self._xml(*((d, {'BC_2YEAR': '4.5'}) for d in days))], acquired_at)
        self.assertEqual((len(curve['days']), curve['days'][-1]['date']), (21, '2027-01-29'))
        return curve

    def _restart(self, stored, curve):
        """Publish twice after a restart that finds ``stored``; returns (store, file)."""
        import json
        store = self._Store(json.dumps(stored).encode())
        with patch.object(sources, '_CURVE', {'latest': curve, 'published': None}):
            written = sources.publish_treasury_curve(store)
            self.assertFalse(sources.publish_treasury_curve(store), 'the second cycle has nothing to add')
        self.assertEqual((store.reads, store.writes), (1, int(written)))
        return store, json.loads(store.body)

    def test_restart_reuses_rows_only_from_a_file_with_the_full_identity(self):
        # CM-32's review case: one Dec 31 row, with only its source (or time zone, or granularity) changed.
        curve = self._january()
        good = {**curve, 'acquired_at': '2027-01-04T17:00:00+00:00', 'days': [{'date': '2026-12-31', 'yields': {'2Y': 4.25}}]}
        self.assertEqual(self._restart(good, curve)[1]['days'], good['days'] + curve['days'])
        for field in sources.TREASURY_CURVE_IDENTITY:
            absent = {k: v for k, v in good.items() if k != field}
            for foreign in ({**good, field: 'other'}, {**good, field: None}, absent):
                self.assertEqual(self._restart(foreign, curve)[1], curve, field)
        self.assertEqual(self._restart({**good, 'schema_version': True}, curve)[1], curve)
        for acquired_at in (None, '', '2027-01-04', '2027-01-04T17:00:00', '2027-02-30T17:00:00+00:00', '0001-01-01T00:00:00+00:00', 1):
            self.assertEqual(self._restart({**good, 'acquired_at': acquired_at}, curve)[1], curve, acquired_at)

    def test_restart_drops_impossible_dates_and_keeps_the_rest(self):
        curve = self._january()
        december = [{'date': f'2026-12-{d}', 'yields': {'2Y': 4.25}} for d in (28, 29, 30, 31)]
        future = {'date': '2027-02-03', 'yields': {'2Y': 9.9}}
        # CM-32's review case: a stored Feb 3 row and a Feb 1 acquisition, whatever the stored file claims.
        for acquired_at in ('2027-01-29T23:00:00+00:00', '2027-02-04T01:00:00+00:00'):
            _, out = self._restart({**curve, 'acquired_at': acquired_at, 'days': december + curve['days'] + [future]}, curve)
            self.assertEqual(out['days'], december + curve['days'])
            self.assertEqual(out['acquired_at'], curve['acquired_at'])
        # Dated after the file's own acquisition, though not after this one.
        early = {**curve, 'acquired_at': '2026-12-30T23:00:00+00:00', 'days': december}
        self.assertEqual(self._restart(early, curve)[1]['days'], december[:3] + curve['days'])
        # 04:30 UTC on Feb 2 is still Feb 1 in New York.
        late = self._january('2027-02-02T04:30:00+00:00')
        self.assertEqual(self._restart({**late, 'days': december + [{**future, 'date': '2027-02-02'}]}, late)[1]['days'], december + late['days'])
        # One broken row costs itself, not the history.
        for broken in ({'date': '2026-12-30', 'yields': {'2Y': '4'}}, {'date': '2026-02-30', 'yields': {'2Y': 4}}, {'date': '2026-12-30', 'yields': {}}, {'date': '2026-12-30', 'yields': {'2Y': 10 ** 400}}, None):
            rows = december[:2] + [broken] + december[3:]
            self.assertEqual(self._restart({**curve, 'days': rows}, curve)[1]['days'], december[:2] + december[3:] + curve['days'])

    def test_a_lagging_response_keeps_valid_stored_days_and_an_unchanged_file_is_not_rewritten(self):
        full = self._january()
        lagging = {**full, 'days': full['days'][:10]}
        store, out = self._restart(full, lagging)
        self.assertEqual((store.writes, out), (0, full))
        # Same days, but a file the reader would refuse is replaced.
        store, out = self._restart({**full, 'acquired_at': '2027-02-09T17:00:00+00:00'}, full)
        self.assertEqual((store.writes, out), (1, full))
        store, out = self._restart({**full, 'days': full['days'] + [{'date': '2027-02-03', 'yields': {'2Y': 9.9}}]}, full)
        self.assertEqual((store.writes, out), (1, full))

    def test_a_date_after_the_acquisition_day_is_not_an_observation(self):
        xml = self._xml(('2027-02-01', {'BC_2YEAR': '4.7'}), ('2027-02-02', {'BC_2YEAR': '4.8'}))
        # 01:00 UTC on Feb 2 is still Feb 1 in New York.
        self.assertEqual([d['date'] for d in sources.treasury_curve([xml], '2027-02-02T01:00:00+00:00')['days']], ['2027-02-01'])
        with self.assertRaises(ValueError):
            sources.treasury_curve([xml], '2027-01-31T12:00:00+00:00')

    def test_late_success_is_consumed_without_second_fetch(self):
        release = threading.Event()
        def delayed(labels):
            release.wait(2)
            return {'AAPL': {'price': 123, 'observation_date': '2026-11-06'}}
        with patch.object(prices, '_yf_cache', {'ts': None, 'data': None}), patch.object(prices, '_yf_inflight', None), patch.object(prices, '_yf_result', None), patch.object(prices, 'YF_FETCH_TIMEOUT_SECS', 0.01), patch.object(prices, 'fetch_yf_prices', side_effect=delayed) as fetch:
            first = prices.fetch_yf_prices_bounded(['AAPL'])
            self.assertIsNone(first['AAPL']['price'])
            worker = prices._yf_inflight
            release.set()
            worker.join(2)
            second = prices.fetch_yf_prices_bounded(['AAPL'])
            self.assertEqual(second['AAPL']['price'], 123)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(fetch.call_args.args, ({'AAPL'},))


if __name__ == '__main__':
    unittest.main()
