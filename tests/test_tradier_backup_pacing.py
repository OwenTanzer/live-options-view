"""The backup and the options scanner sharing one Tradier token, simulated.

Both sides are the real client. The provider is a model of Tradier's published
rule: 120 market-data requests per access token in a one-minute interval that
starts with the first request, and HTTP 400 "Quota Violation" beyond it. This
shows how the two pace each other; it is not a measurement of the live account.
"""
import heapq
import itertools
import threading
import unittest
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

from market_data.options_scanner.tradier import Tradier
from market_data.tradier_backup import __main__ as cli

START = datetime(2026, 12, 28, 17, 0, tzinfo=timezone.utc)
LATENCY = 0.2


class VirtualTime:
    """Threads that only ever run one at a time, in simulated time order."""

    def __init__(self):
        self.now, self.queue, self.order = 0.0, [], itertools.count()

    def time(self):
        return self.now

    def _hand_over(self):
        self.now, _, turn = heapq.heappop(self.queue)
        turn.set()

    def sleep(self, seconds):
        turn = threading.Event()
        heapq.heappush(self.queue, (self.now + max(0.0, seconds), next(self.order), turn))
        self._hand_over()
        turn.wait()

    def run(self, *actors):
        def wrap(start, body, turn):
            turn.wait()
            try:
                body()
            finally:
                if self.queue:
                    self._hand_over()
        threads = []
        for start, body in actors:
            turn = threading.Event()
            heapq.heappush(self.queue, (start, next(self.order), turn))
            threads.append(threading.Thread(target=wrap, args=(start, body, turn), daemon=True))
        for thread in threads:
            thread.start()
        self._hand_over()
        for thread in threads:
            thread.join(20)
            assert not thread.is_alive(), "simulation did not finish"


class Token:
    """One access token's published limit."""

    def __init__(self, vt, limit=120):
        self.vt, self.limit, self.opened, self.used = vt, limit, None, 0
        self.by, self.violations = Counter(), 0

    def session(self, name):
        token = self

        class Session:
            headers = {}

            def request(self, method, url, params=None, data=None, timeout=None):
                token.vt.sleep(LATENCY)
                if token.opened is None or token.vt.now >= token.opened + 60:
                    token.opened, token.used = token.vt.now, 0
                response = requests.Response()
                if token.used >= token.limit:
                    token.violations += 1
                    response.status_code, response._content = 400, b"Quota Violation: Expires 0"
                    return response
                token.used += 1
                token.by[name] += 1
                response.status_code = 200
                response._content = b'{"expirations": null}' if name == "scanner" else answer(url, params, data)
                response.headers.update({
                    "X-Ratelimit-Allowed": str(token.limit), "X-Ratelimit-Available": str(token.limit - token.used),
                    "X-Ratelimit-Expiry": str(int((token.opened + 60) * 1000))})
                return response
        return Session()


def answer(url, params, data):
    if url.endswith("expirations"):
        return b'{"expirations": {"expiration": {"date": "2026-12-28", "strikes": {"strike": [675]}}}}'
    return b'{"options": null}' if url.endswith("chains") else b'{"quotes": null}'


def simulate(phase, scanner=True, seconds=180, limit=120):
    vt = VirtualTime()
    token, cycles = Token(vt, limit), []
    scan = Tradier("t", max_rpm=100, reserve=10, session=token.session("scanner"), clock=vt.time, sleep=vt.sleep)
    back = Tradier("t", max_rpm=cli.MAX_RPM, reserve=cli.RESERVE, session=token.session("backup"),
                   clock=vt.time, sleep=vt.sleep)

    def scanner_loop():
        while vt.now < seconds:
            scan.request("GET", "/markets/options/expirations")

    def backup_loop():
        for cycle in range(2):
            begun = vt.now
            done = cli.capture(back, ["QQQ", "SPY", "IBIT", "SLV", "DRAM"], lambda r: None,
                               clock=lambda: START + timedelta(seconds=vt.now))
            lost = [r for r in done if r["status"] in ("failed", "skipped")]
            cycles.append((round(vt.now - begun, 1), len(done) - len(lost), {r["reasons"][0] for r in lost}))
            vt.sleep(max(0, begun + 60 - vt.now))
    vt.run(*([(0.0, scanner_loop)] if scanner else []), (float(phase), backup_loop))
    return token, cycles


class PacingTests(unittest.TestCase):
    def test_backup_alone_finishes_a_cycle_well_inside_a_minute(self):
        token, cycles = simulate(0, scanner=False)
        self.assertEqual([(done, lost) for _, done, lost in cycles], [(5, set())] * 2)
        self.assertLess(max(took for took, _, _ in cycles), 20)
        self.assertEqual((token.by["backup"], token.violations), (30, 0))

    def test_sharing_with_a_full_rate_scanner_never_breaks_the_limit(self):
        for phase in range(0, 60, 10):
            with self.subTest(phase=phase):
                token, cycles = simulate(phase)
                self.assertEqual(token.violations, 0)
                for took, done, lost in cycles:
                    self.assertLessEqual(took, cli.RUN_SECONDS + 1)
                    self.assertTrue(done == 5 or lost <= {"shared_request_reserve_reached", "run_deadline_reached"})

    def test_a_smaller_shared_limit_degrades_with_a_named_reason(self):
        token, cycles = simulate(5, limit=30)
        self.assertTrue(any(lost for _, _, lost in cycles))
        for _, _, lost in cycles:
            self.assertLessEqual(lost, {"shared_request_reserve_reached", "run_deadline_reached", "shared_rate_limit_exhausted"})


if __name__ == "__main__":
    for phase in range(0, 60, 5):
        token, cycles = simulate(phase)
        print(f"backup starts {phase:2d}s into the minute: cycles (seconds, symbols done, reasons) {cycles}; "
              f"scanner {token.by['scanner']} in 180s; violations {token.violations}")
    print("scanner alone in 180s:", simulate(170)[0].by["scanner"])
