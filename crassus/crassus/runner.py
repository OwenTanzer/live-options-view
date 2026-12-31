"""The loop.

Single process, Eastern-Time clock, stoppable by hand. On every cycle each
account observes the market, asks its strategy for an intent, executes it if
there is one, reconciles against the server, and writes exactly one audit
record -- including when it decided to do nothing, and including when it
failed.

Accounts are processed sequentially and share one global rate limiter, since
the limit that binds is per-IP rather than per-account.
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import signal
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urljoin

from .strategies.max_pain_episodes import MAX_BOARD_AGE_SECONDS, THRESHOLDS as PIN_EPISODES
from .strategies.me_bots import IDS as ME_BOTS, price_for as me_limit_price
from .strategies.me_bots_inputs import Inputs as MeBotInputs
from .strategies.oi_associator import IDS as OI_ASSOCIATORS, checked_flatten as oi_share_flatten
from .strategies.oi_skew import REFERENCE_ROOTS as _OI_REFERENCE_ROOTS
from .strategies.trump_oi_skew import ROOTS as _TRUMP_OI_SKEW_ROOTS
from typing import Any

from . import clock, strategies  # noqa: F401  (import registers strategies)
from .audit import DecisionLedger, Outcome
from .retirement import LossRetirement, verified_value, verified_book, reduces_only
from .archive import from_environment as archive_from_environment
from .oi_skew_publisher import from_environment as oi_skew_publisher_from_environment
from .bs_edge import annotate_buy_decision
from .client import (
    AccountLiquidated,
    AccountSession,
    Book,
    CrassusError,
    ExecutionClient,
    ExecutionResult,
    RateLimiter,
)
from .config import (
    BASE_URL,
    BOT_REGISTRATION_KEY,
    DEFAULT_LEDGER_DIR,
    DEFAULT_STATE_DIR,
    SNAPSHOT_URL,
    load_accounts,
)
from . import forward_skew
from .skew_bars import ForwardBars
from .exchange_calendar import is_holiday, session_close
from .flatten import maybe_flatten
from .exits import (
    ExitConfigError,
    ExitStateStore,
    activation_from_environment as exits_activated,
    evaluate as evaluate_exits,
    reentry_blocked,
    resolve_policy,
)
from .key_health import KeyHealthConfig, KeyHealthMonitor
from .market import QuoteRateLimited, QuoteReader, SnapshotReader, intent_lineage, unavailable_lineage
from .observability import configure_logging, event, rejection_reason
from .supervisor import HEARTBEAT_FD, report_cycle, supervise
from .strategy import REGISTRY, Decision, StrategyContext, get as get_strategy

log = logging.getLogger("crassus")

# Strategies that read a non-QQQ snapshot, by root.
REFERENCE_ROOTS = {**_OI_REFERENCE_ROOTS, **_TRUMP_OI_SKEW_ROOTS}


# The four November 26 paper comparisons use a completed regular-session
# board. Other accounts retain their existing execution policies.
SESSION_BOARD_ACCOUNTS = frozenset({
    "crassus_oiskew_absolute", "crassus_newton_pin",
    "crassus_mp_mouse_cheap", "crassus_mp_rat_cheap",
})


def _entry_board_hold(username, ctx, strategy):
    if username not in SESSION_BOARD_ACCOUNTS or not ctx.book.is_flat:
        return None
    now = ctx.now_et
    day = now.date()
    if (day.weekday() >= 5 or is_holiday(day)
            or not clock.MARKET_OPEN <= now.time() < session_close(day)):
        reason = "New entry requires an open NYSE regular session."
    else:
        stamp = forward_skew.snap_time(getattr(ctx.snapshot, "timestamp", None))
        if stamp is not None:
            stamp = stamp.astimezone(clock.ET)
        if (stamp is not None and stamp.date() == day
                and stamp.time() >= clock.MARKET_OPEN
                and 0 <= (now - stamp).total_seconds() <= MAX_BOARD_AGE_SECONDS
                and ctx.snapshot.expiration == day.isoformat()):
            return None
        reason = "New entry requires a fresh 0DTE board observed in this regular session."
    return Decision.no_trade(reason, strategy.strategy_id, strategy.strategy_version)


def _validate_strategy_ids(accounts: list[Any]) -> None:
    """Fail at startup, not mid-run, on a misconfigured strategy_id.

    `get_strategy()` used to run per-account, per-cycle, with no error
    boundary around it: one account referencing an unregistered strategy
    (as the example config's five P3 placeholders do -- only
    `smoke_atm_roundtrip` is implemented) would raise `KeyError` and kill
    the whole process, taking every other account down with it mid-cycle.
    """
    bad = {a.alias: a.strategy_id for a in accounts if a.strategy_id not in REGISTRY}
    if bad:
        offenders = ", ".join(f"{alias!r} -> {sid!r}" for alias, sid in bad.items())
        raise ValueError(
            f"Unregistered strategy_id(s) in accounts config: {offenders}. "
            f"Registered strategies: {sorted(REGISTRY)}. Fix accounts.json before "
            f"starting the runner -- a bad strategy_id must be a startup error, "
            f"not a mid-run crash."
        )


def _validate_bot_registration_key(key: str | None) -> None:
    """Fail at startup if the operator key is missing.

    Deliberately checked here rather than only at the first request. Without
    the key an account registers successfully as an ordinary *human* user and
    never enters the /api/bots roster -- a silent wrong result, not an error,
    and an unrecoverable one because the username is then taken. Better to
    refuse to start than to burn six usernames discovering it.
    """
    if not key:
        raise ValueError(
            "BOT_REGISTRATION_KEY is not set. The runner registers bot accounts with "
            "this operator key so they enter the /api/bots roster behind the site's "
            "Automated tab; without it, first-run accounts are created as ordinary "
            "users, never appear there, and their usernames cannot be reclaimed. Set "
            "it to the Worker's BOT_REGISTRATION_KEY secret before starting the runner."
        )


def _unresolved(outcome_class: str) -> bool:
    """Whether an outcome still needs reconciliation before its intent can
    be considered acknowledged.

    `ambiguous` specifically means "retries exhausted, still unknown
    whether the trade happened" -- the intent that carries the only
    recovery marker for it must survive so a later cycle or restart can
    reconcile against `/api/me`, rather than being finalized alongside a
    resolved outcome like `filled` or `rejected`.
    """
    return outcome_class == Outcome.AMBIGUOUS


def decision_base(*, decision_id: str, alias: str, strategy_id: str,
                  strategy_version: str, snapshot: Any) -> dict[str, Any]:
    """The identity every ledger record for one account/cycle carries.

    Extracted so the immutable snapshot/readings join can be exercised without
    standing up a full runner; the values are identical to what
    `_run_account` records.
    """
    join = getattr(snapshot, "readings_join", None) if snapshot else None
    if not isinstance(join, dict):
        # Older/fake snapshot objects (and snapshots from before the collector
        # published readings) have no join; say so rather than failing a cycle.
        join = {
            "schema_version": "market_readings_join.v1",
            "snapshot_key": None,
            "snapshot_key_status": "unavailable",
            "snapshot_timestamp": None,
            "readings_digest": None,
            "reading_ids": [],
            "status": "unavailable",
        }
    return {
        "decision_id": decision_id,
        "account_alias": alias,
        "strategy_id": strategy_id,
        "strategy_version": strategy_version,
        "market_snapshot_timestamp": snapshot.timestamp if snapshot else None,
        "market_snapshot_url_or_hash": snapshot.provenance if snapshot else None,
        "market_snapshot_lineage": (snapshot.lineage if snapshot
                                    else unavailable_lineage("unavailable")),
        "market_readings_join": join,
        # Source revision of the running image (Railway sets this for git
        # deploys; the scanner already records the same variable). Explicitly
        # null when unknown -- never guessed.
        "code_revision": os.getenv("RAILWAY_GIT_COMMIT_SHA") or None,
    }


def _pair_recovery_accounts(accounts):
    """Schedule each recovery account immediately after its ordinary signal account."""
    source_for = {
        "crassus_oif_recover": "crassus_oiskew",
        "crassus_oif_ibit_recover": "crassus_skew_ibit",
        "crassus_oif_slv_recover": "crassus_skew_slv",
        "crassus_oif_dram_recover": "crassus_skew_dram",
        "crassus_flow_recover": "crassus_flowskew",
    }
    by_name = {a.username: a for a in accounts}
    cohorts = {}
    for recovery, source in source_for.items():
        if recovery not in by_name or source not in by_name:
            continue
        strategy = by_name[source].strategy_id
        if by_name[recovery].strategy_id != strategy:
            continue
        # Keep the forward comparison baseline, stop and protection nearby
        # too. Otherwise recovery could move a minute ahead of its controls.
        controls = [a for a in accounts if a.strategy_id == strategy
                    and a.params.get("forward_skew_arm") in ("baseline", "stop", "protect_only")]
        cohorts[source] = [by_name[recovery], *controls]
    moved = {a.username for cohort in cohorts.values() for a in cohort}
    ordered = []
    for account in accounts:
        if account.username not in moved:
            ordered.append(account)
            ordered.extend(cohorts.get(account.username, ()))
    return ordered


class Runner:
    def __init__(
        self,
        accounts: list[Any],
        *,
        base_url: str = BASE_URL,
        snapshot_url: str = SNAPSHOT_URL,
        ledger_dir: Path = DEFAULT_LEDGER_DIR,
        state_dir: Path = DEFAULT_STATE_DIR,
        interval_s: float = 300.0,
        dry_run: bool = False,
        bot_registration_key: str | None = None,
        key_health: KeyHealthMonitor | None = None,
    ):
        _validate_strategy_ids(accounts)
        key = bot_registration_key if bot_registration_key is not None else BOT_REGISTRATION_KEY
        _validate_bot_registration_key(key)

        self.accounts = _pair_recovery_accounts(accounts)
        self.interval_s = interval_s
        self.dry_run = dry_run
        self.state_dir = Path(state_dir)
        self.me_inputs = MeBotInputs(self.state_dir / "me-bots")
        self.forward_directory = self.state_dir / forward_skew.VERSION
        self.forward_bars = ForwardBars(self.forward_directory)
        self.forward_bar_sources = {root: (self.forward_bars if root == "QQQ"
                                           else ForwardBars(self.forward_directory, root))
                                    for root in forward_skew.FAMILIES}
        self.forward_accounts = [a for a in accounts if forward_skew.arm_for(a)]
        if self.forward_accounts:
            for root, family in forward_skew.FAMILIES.items():
                active = {a.username for a in self.forward_accounts if a.username in family["arms"]}
                if active and active != set(family["arms"]):
                    raise ValueError(f"activate all {len(family['arms'])} {root} comparison accounts together")
            if base_url.rstrip("/") != forward_skew.PAPER_ORIGIN:
                raise ValueError("forward comparison requires the Options View paper API")
        self.stop_file = Path(state_dir) / "STOP"
        # Periodic registration-key health (#41). Constructed by `main()` and
        # injected, not built here: tests and one-off Runner constructions must
        # not start probing a live Worker, while every deployed process gets
        # the check by default. `None` means "this runtime was not asked to
        # monitor the key", which is a fact worth keeping distinct from
        # "monitoring is broken".
        self.key_health = key_health

        self.ledger = DecisionLedger(
            ledger_dir, account_names={account.alias: account.username for account in accounts},
            audit_origin="paper" if not dry_run and base_url.rstrip("/") == forward_skew.PAPER_ORIGIN else "simulation",
        )
        self.snapshots = SnapshotReader(snapshot_url)
        roots = {REFERENCE_ROOTS[a.strategy_id] for a in accounts if a.strategy_id in REFERENCE_ROOTS}
        if roots and base_url.rstrip("/") != forward_skew.PAPER_ORIGIN:
            raise ValueError("Reference skew accounts require the Options View paper API")
        self.reference_readers = {root: SnapshotReader(urljoin(snapshot_url, f"{root.lower()}/latest.json"), expected_root=root)
                                  for root in roots}
        self.rate_limiter = RateLimiter()
        # Quotes share the account RateLimiter -- the binding limit is
        # per-IP, so quote polling must draw from the same global budget.
        self.quotes = QuoteReader(base_url, rate_limiter=self.rate_limiter)

        self.sessions: dict[str, AccountSession] = {}
        self.loss_retirement = LossRetirement(self.state_dir, base_url)
        self.loss_restrictions = {}
        self.mirror_receipts: dict[str, dict] = {}
        self.mirror_checked_session = {}
        self.checked_accounts: set[str] = set()
        self.executors: dict[str, ExecutionClient] = {}
        for account in accounts:
            session = AccountSession(
                account,
                base_url=base_url,
                rate_limiter=self.rate_limiter,
                bot_registration_key=key,
            )
            self.sessions[account.alias] = session
            restricted = self._loss_receipt(account) is not None
            session.registration_allowed = not restricted
            session.recovery_reduce_only = restricted
            self.executors[account.alias] = ExecutionClient(session, self.state_dir)

        self._stop = threading.Event()
        self.retired: set[str] = set()
        self.cycle_count = 0
        # Re-entry guard state for the exit layer (#86): a small durable record
        # of recent exits, so a restart immediately after a stop-out cannot
        # re-open the contract it just closed. It is given the ledger directory
        # so a corrupt state file can be rebuilt from durable exit rows.
        self.exit_state = ExitStateStore(
            self.state_dir, ledger_dir=self.ledger.paths.ledger.parent
        )
        # Deployment-level switch for the exit policy. Off unless
        # CRASSUS_EXITS_ENABLED is set, so this branch is inert until the
        # reviewed thresholds and precedence are approved.
        self.exits_activated = exits_activated()

    # -- lifecycle --------------------------------------------------------

    def install_signal_handlers(self) -> None:
        def handle(signum, _frame):
            log.info("Received signal %s; finishing current cycle then stopping.", signum)
            self._stop.set()

        signal.signal(signal.SIGINT, handle)
        signal.signal(signal.SIGTERM, handle)

    @property
    def should_stop(self) -> bool:
        # A sentinel file is the kill switch that works when the process is
        # not attached to a terminal.
        return self._stop.is_set() or self.stop_file.exists()

    def startup(self) -> None:
        """Log in and resolve anything left in flight by a previous run.

        Recovery happens before the first new decision so a crashed cycle can
        never turn into a duplicate fill.
        """
        log.info("run_id=%s ledger=%s", self.ledger.run_id, self.ledger.paths.ledger)
        for account in self.accounts:
            session = self.sessions[account.alias]
            receipt = self._loss_receipt(account) if getattr(self, "loss_retirement", None) else None
            if receipt is not None:
                self._queue_receipt(account, receipt)
                session.registration_allowed = False
                session.recovery_reduce_only = True
            try:
                state = session.ensure_session()
                log.info(
                    "%s: session established (balance_cash=%.2f, trades=%d)",
                    account.alias,
                    state.balance_cash,
                    len(state.trades),
                )
            except AccountLiquidated:
                self._retire(account, "Account was already liquidated at startup.")
                continue
            except CrassusError as exc:
                log.error("%s: could not establish session: %s", account.alias, exc)
                self.ledger.record(
                    decision_id=self.ledger.new_decision_id(),
                    account_alias=account.alias,
                    strategy_id=account.strategy_id,
                    strategy_version="n/a",
                    outcome_class=Outcome.TRANSPORT_ERROR,
                    reason=f"Startup session failure: {exc}",
                    market_snapshot_lineage=unavailable_lineage("not_observed"),
                )
                continue

            self._recover_pending(account)
            if (getattr(state, "account_closed", False)
                    and not self.executors[account.alias].pending_intent()
                    and not getattr(session, "recovery_reduce_only", False)):
                self._retire_closed(account, state)

        self._sync_receipts()

    def _queue_receipt(self, account: Any, receipt: dict) -> None:
        if (not self.dry_run and receipt.get("reason") == "account_return_below_minus_99_percent"
                and receipt.get("username") == account.username and receipt.get("retired_at")):
            self.mirror_receipts[account.alias] = receipt

    def _sync_receipts(self) -> None:
        # Kept outside account eligibility: a flat retired bot is skipped by the trading loop.
        # Replay at startup and across the session close. Retry failed acknowledgements next cycle.
        if not getattr(self, "mirror_receipts", None):
            return
        now = clock.now_et()
        session_window = (now.date(), now.time() >= session_close(now.date()))
        for alias, receipt in self.mirror_receipts.items():
            if self.mirror_checked_session.get(alias) == session_window:
                continue
            try:
                self.sessions[alias].mirror_retirement(receipt)
            except (CrassusError, ValueError) as exc:
                event(log, "loss_retirement_mirror_pending", level=logging.WARNING,
                      account_alias=alias, error_type=type(exc).__name__, reason=str(exc))
            else:
                self.mirror_checked_session[alias] = session_window

    def _publish_runner_status(self, observed_at: str) -> None:
        if getattr(self, "dry_run", True) or not self.accounts:
            return
        statuses = []
        for account in self.accounts:
            session = self.sessions[account.alias]
            if (account.alias in self.retired or session.recovery_reduce_only
                    or account.username in self.loss_restrictions):
                status = "restricted"
            elif account.username in self.checked_accounts:
                status = "checked"
            else:
                status = "unknown"
            statuses.append({"username": account.username, "status": status})
        try:
            self.sessions[self.accounts[0].alias].publish_runner_status({
                "observed_at": observed_at, "run_id": self.ledger.run_id,
                "cycle_sequence": self.cycle_count, "accounts": statuses,
            })
        except (CrassusError, ValueError) as exc:
            event(log, "runner_status_publish_failed", level=logging.WARNING,
                  error_type=type(exc).__name__, reason=str(exc))

    def _recover_pending(self, account: Any) -> bool:
        """Resolve an intent left in flight by a crash, idempotently.

        Two crash points matter here, not one:

        1. Between execution and the ledger write -- the intent on disk is
           the only record of what was decided, so it must carry the full
           decision envelope, and the recovered outcome must be written to
           the ledger before anything is cleared.
        2. Between the ledger write and clearing the intent file -- without
           checking the ledger first, this would rediscover the same trade
           via `/api/me` and write a second record for it. Checking by
           `execution_request_id` before touching the server makes recovery
           idempotent across restarts.

        Returns True when a pending intent consumed this visit. A quarantined
        intent moves out of the active slot so verified exits can still run.
        """
        executor = self.executors[account.alias]
        intent = executor.pending_intent()
        if not intent:
            return False

        request_id = intent.get("execution_request_id")
        loss_store = getattr(self, "loss_retirement", None)
        quarantined = {}
        if loss_store is not None and getattr(self.sessions[account.alias], "recovery_reduce_only", False):
            try:
                quarantined = loss_store.quarantined(account.username)
            except (OSError, ValueError) as exc:
                self._loss_error(account, exc, "quarantine_read")
                return True
            if request_id in quarantined:
                # A crash after the durable copy can leave both markers.
                executor.finalize(request_id)
                return False
        existing = self.ledger.find_by_execution_request_id(request_id) if request_id else None
        if existing and not _unresolved(existing.get("outcome_class")):
            # A *resolved* record already exists for this execution -- the
            # crash happened between that ledger write and clearing the
            # intent. An `ambiguous` existing record does not count: that
            # was deliberately left unresolved and still needs another
            # recovery attempt, not to be waved through as already handled.
            log.warning(
                "%s: intent %s already durably recorded (decision_id=%s, outcome=%s); clearing stale marker.",
                account.alias, request_id, existing.get("decision_id"), existing.get("outcome_class"),
            )
            executor.finalize(request_id)
            return True

        recovered = executor.recover_pending()
        if not recovered:
            return False

        if recovered.quarantine:
            try:
                loss_store.save_quarantine(account.username, {**quarantined, request_id: intent})
            except (OSError, ValueError) as exc:
                self._loss_error(account, exc, "quarantine_write")
                return True
            self._record_recovered(account, intent, recovered)
            executor.finalize(request_id)
            return False

        self._record_recovered(account, intent, recovered)
        if _unresolved(recovered.outcome_class):
            log.warning("%s: replay still ambiguous after recovery; intent retained for the next pass.",
                        account.alias)
        else:
            executor.finalize(recovered.execution_request_id)
        return True

    def _record_recovered(self, account: Any, intent: dict, recovered: ExecutionResult) -> None:
        log.warning("%s: %s", account.alias, recovered.note)
        self.ledger.record(
            decision_id=intent.get("decision_id") or self.ledger.new_decision_id(),
            account_alias=account.alias,
            strategy_id=intent.get("strategy_id") or account.strategy_id,
            strategy_version=intent.get("strategy_version") or "n/a",
            # Persisted on the intent at submit time (see ExecutionClient.
            # submit) so recovery reflects the account's strategy assignment
            # *as of the decision*, not whatever the config says now -- the
            # two can diverge if the account was reassigned before a crash
            # was recovered from. Only intents from before this field
            # existed fall back to current config.
            account_strategy_id=intent.get("account_strategy_id") or account.strategy_id,
            outcome_class=recovered.outcome_class,
            decision=intent.get("decision"),
            strategy_decided_at=intent.get("strategy_decided_at"),
            reason=recovered.note,
            market_snapshot_timestamp=intent.get("market_snapshot_timestamp"),
            market_snapshot_url_or_hash=intent.get("market_snapshot_url_or_hash"),
            market_snapshot_lineage=intent_lineage(intent.get("market_snapshot_lineage")),
            account_state_before=intent.get("account_state_before"),
            execution_request_id=recovered.execution_request_id,
            http_status=recovered.http_status,
            server_response=recovered.server_response,
            latency_ms=recovered.latency_ms,
            account_state_after=recovered.state_after.summary() if recovered.state_after else None,
        )

    def _reconcile_quarantine(self, account: Any, state: Any, intents: dict) -> bool:
        """Reconcile fills from verified history without reissuing quarantined orders."""
        if not intents or verified_book(state, account.username) is None:
            return bool(intents)
        fills = {trade.get("execution_request_id"): trade for trade in state.trades
                 if isinstance(trade.get("execution_request_id"), str)}
        remaining = intents.copy()
        for request_id in intents.keys() & fills.keys():
            existing = self.ledger.find_by_execution_request_id(request_id)
            if not existing or _unresolved(existing.get("outcome_class")):
                self._record_recovered(account, intents[request_id], ExecutionResult(
                    Outcome.RECONCILED_AFTER_AMBIGUITY, request_id,
                    server_response=fills[request_id], state_after=state,
                    note="Reconciled a late fill from the retirement quarantine.",
                ))
            del remaining[request_id]
        if remaining != intents:
            self.loss_retirement.save_quarantine(account.username, remaining)
        return bool(remaining)

    def run(self) -> None:
        self.install_signal_handlers()
        self.startup()

        while not self.should_stop:
            started = time.monotonic()
            self.run_cycle()
            if self.should_stop:
                break
            self._sleep(self.interval_s - (time.monotonic() - started))

        log.info("Stopped cleanly. Ledger: %s", self.ledger.paths.ledger)

    def run_cycle(self) -> bool:
        """Record completion only after all eligible account calls return.

        Completion measures loop progress, not successful trading or healthy
        data. Individual no_trade/error outcomes remain in the decision ledger.
        The continuous CLI supervisor also consumes these progress records.
        """
        self.cycle_count += 1
        started = time.monotonic()
        phase = clock.session_phase()
        fields = {
            "run_id": self.ledger.run_id,
            "cycle_sequence": self.cycle_count,
            "cycle_started_at": clock.iso_utc(),
            "phase": phase,
        }
        log.info("--- cycle @ %s ET (%s) ---", clock.now_et().strftime("%H:%M:%S"), phase)
        event(log, "cycle_started", **fields)
        report_cycle("cycle_started", **fields)
        # Bounded key health (#41): at most one non-mutating probe per
        # configured interval, on a monotonic clock, inside the cycle that is
        # already running. A failed probe is a diagnostic, never a reason to
        # stop trading -- per-account registration errors remain authoritative.
        #
        # The monitor reports through ordinary structured logging
        # (`event()`/`event(log, "key_health_ok"|...)`). It must never write to
        # the supervisor pipe: `Progress.accept` accepts only cycle_started,
        # cycle_completed and cycle_failed and fails closed on anything else,
        # so a diagnostic there becomes a supervisor restart. That happened in
        # production once; `report_cycle` now also refuses non-protocol names.
        if getattr(self, "key_health", None) is not None:
            try:
                self.key_health.maybe_check()
            except Exception as exc:  # never let a diagnostic break a cycle
                log.warning("key health check failed to run: %s", type(exc).__name__)
        self.checked_accounts = set()
        processed = 0
        skipped = 0
        try:
            try:
                snapshot = self.snapshots.read()
            except Exception as exc:
                log.error("Snapshot read failed: %s", exc)
                snapshot = None

            reference_snapshots = {}
            for root, reader in getattr(self, "reference_readers", {}).items():
                try:
                    reference_snapshots[root] = reader.read()
                except Exception as exc:
                    log.warning("%s snapshot unavailable: %s", root, type(exc).__name__)
            for account in self.accounts:
                if self.should_stop:
                    event(
                        log, "cycle_interrupted", **fields,
                        accounts_processed=processed, accounts_skipped=skipped,
                    )
                    return False
                if account.alias in self.retired:
                    skipped += 1
                    continue
                root = REFERENCE_ROOTS.get(getattr(account, "strategy_id", None))
                self._run_account(account, reference_snapshots.get(root) if root else snapshot, phase)
                processed += 1
        except BaseException as exc:
            report_cycle("cycle_failed", **fields, error_type=type(exc).__name__)
            event(
                log, "cycle_failed", level=logging.ERROR, **fields,
                accounts_processed=processed, accounts_skipped=skipped,
                error_type=type(exc).__name__,
                duration_seconds=round(time.monotonic() - started, 3),
            )
            raise
        self._sync_receipts()
        self._publish_runner_status(fields["cycle_started_at"])
        completed_at = clock.iso_utc()
        duration = round(time.monotonic() - started, 3)
        report_cycle("cycle_completed", **fields, cycle_completed_at=completed_at,
                     duration_seconds=duration)
        event(
            log, "cycle_completed", **fields,
            cycle_completed_at=completed_at,
            duration_seconds=duration,
            accounts_processed=processed, accounts_skipped=skipped,
            snapshot_available=snapshot is not None,
        )
        return True

    def _sleep(self, seconds: float) -> None:
        """Interruptible wait, so a stop signal does not have to sit through
        a full five-minute interval before being noticed."""
        deadline = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < deadline and not self.should_stop:
            time.sleep(min(1.0, deadline - time.monotonic()))

    def _retire(self, account: Any, reason: str) -> None:
        self.retired.add(account.alias)
        log.warning("%s retired: %s", account.alias, reason)

    def _loss_error(self, account: Any, exc: Exception, operation: str) -> dict:
        restriction = {"status": "receipt_unavailable", "operation": operation,
                       "error_type": type(exc).__name__}
        if self.loss_restrictions.get(account.username) != restriction:
            event(log, "loss_retirement_receipt_error", level=logging.ERROR,
                  account_alias=account.alias, **restriction)
        self.loss_restrictions[account.username] = restriction
        return restriction

    def _loss_receipt(self, account: Any) -> dict | None:
        try:
            receipt = self.loss_retirement.read(account.username)
            if (receipt is None and account.username not in self.loss_restrictions
                    and self.loss_retirement.quarantined(account.username)):
                receipt = {"status": "receipt_unavailable", "reason": "pending_retirement_reconciliation"}
        except (OSError, ValueError, TypeError) as exc:
            return self._loss_error(account, exc, "read")
        if receipt is not None:
            self.loss_restrictions[account.username] = receipt
        # Disappearance after a read/write error is not clearance to reopen.
        return receipt or self.loss_restrictions.get(account.username)

    def _retire_closed(self, account: Any, state: Any, snapshot: Any = None) -> None:
        self.ledger.record(
            decision_id=self.ledger.new_decision_id(), account_alias=account.alias,
            strategy_id=account.strategy_id, strategy_version="n/a",
            outcome_class=Outcome.NO_TRADE, account_closed=True,
            market_snapshot_timestamp=snapshot.timestamp if snapshot else None,
            market_snapshot_url_or_hash=snapshot.provenance if snapshot else None,
            market_snapshot_lineage=snapshot.lineage if snapshot else unavailable_lineage("not_observed"),
            account_state_before=state.summary(),
            reason=f"Account closed: {state.closure_reason}; trading permanently stopped.",
        )
        self._retire(account, f"Account closed: {state.closure_reason}")

    # -- one account, one cycle -------------------------------------------

    def _run_account(self, account: Any, snapshot: Any, phase: str) -> None:
        alias = account.alias
        session = self.sessions[alias]
        loss_store = getattr(self, "loss_retirement", None)
        retirement = self._loss_receipt(account) if loss_store is not None else None
        if retirement is not None:
            session.registration_allowed = False
            session.recovery_reduce_only = True
        executor = self.executors[alias]
        decision_id = self.ledger.new_decision_id()
        strategy = get_strategy(account.strategy_id)

        base = decision_base(
            decision_id=decision_id,
            alias=alias,
            strategy_id=account.strategy_id,
            strategy_version=getattr(strategy, "strategy_version", "unknown"),
            snapshot=snapshot,
        )

        arm = forward_skew.arm_for(account)
        forward_bars = None
        if arm:
            sources = getattr(self, "forward_bar_sources", None) or {"QQQ": self.forward_bars}
            forward_bars = sources[forward_skew.root_for(account)]
            if phase == "open":
                forward_bars.read(self.cycle_count, clock.now_et())
            base.update(comparison_version=forward_skew.VERSION, comparison_arm=arm,
                        comparison_cycle=self.cycle_count, source_revision=os.getenv("RAILWAY_GIT_COMMIT_SHA"))
        # Reconcile first: the server's view of cash and trades is the only
        # authority, and both the mandatory EOD flatten and the account's own
        # strategy should decide against current reality. This only needs
        # /api/me, not a market snapshot -- deliberately not gated on
        # `snapshot` being present, so a snapshot-service outage during the
        # flatten window can't strand a held position that flatten.
        # maybe_flatten would otherwise close (it never touches `snapshot`).
        try:
            if self._recover_pending(account):
                return

            state = session.me()
        except AccountLiquidated as exc:
            self._record_liquidation(base, exc)
            self._retire(account, str(exc))
            return
        except CrassusError as exc:
            self.ledger.record(
                **base,
                outcome_class=exc.outcome_class,
                reason=f"Could not reconcile account state: {exc}",
            )
            return

        if retirement is None and getattr(session, "server_retired_at", None):
            retirement = {"retired_at": session.server_retired_at, "source": "paper_api"}
            self.loss_restrictions[account.username] = retirement
        quarantine_pending = False
        if retirement is not None:
            try:
                quarantine_pending = self._reconcile_quarantine(
                    account, state, loss_store.quarantined(account.username)
                )
            except (OSError, ValueError) as exc:
                self._loss_error(account, exc, "quarantine_reconcile")
                return

        if getattr(state, "account_closed", False):
            if quarantine_pending:
                return
            self._retire_closed(account, state, snapshot)
            return

        if retirement is not None and verified_book(state, account.username) is None:
            self.ledger.record(**base, outcome_class=Outcome.NO_TRADE,
                               loss_retirement=retirement,
                               reason="Loss retirement restriction: no verified position book; orders held.")
            return
        book = Book(state.trades)
        state_before = {**state.summary(), **book.summary()}

        if loss_store is not None:
            if retirement is None and state.username == account.username:
                try:
                    value = verified_value(state, book, self.quotes.quotes)
                except Exception as exc:
                    # A mark outage must not prevent an already-authorized exit.
                    base["retirement_valuation_error"] = type(exc).__name__
                    value = None
                if value is not None and not value["below_threshold"]:
                    self.checked_accounts.add(account.username)
                if value is not None and value["below_threshold"]:
                    try:
                        retirement = ({"valuation": value, "dry_run": True} if self.dry_run
                                      else loss_store.record(account.username, value))
                        self._queue_receipt(account, retirement)
                    except (OSError, ValueError, TypeError) as exc:
                        retirement = self._loss_error(account, exc, "write")
            if retirement is not None:
                session.registration_allowed = False
                session.recovery_reduce_only = True
                base["loss_retirement"] = retirement
                if (book.is_flat and not quarantine_pending and state.username == account.username
                        and retirement.get("status") != "receipt_unavailable"
                        and verified_value(state, book, lambda _: {}) is not None):
                    self.ledger.record(**base, outcome_class=Outcome.NO_TRADE,
                                       account_state_before=state_before,
                                       reason="Account return below -99%; permanently retired, flat.")
                    self._retire(account, "Verified return below -99%; flat.")
                    return

        observed_quotes: dict[str, Any] = {}

        def quotes_for_decision(symbols: list[str]) -> dict[str, Any]:
            missing = [s for s in symbols if s not in observed_quotes] if arm else symbols
            result = self.quotes.quotes(missing) if missing else {}
            observed_quotes.update(result)
            if arm:
                return {s:observed_quotes[s] for s in symbols if s in observed_quotes
                        and observed_quotes[s].age_seconds is not None and observed_quotes[s].age_seconds >= 0}
            return result

        ctx = StrategyContext(
            snapshot=snapshot,
            account_state=state.summary(),
            book=book,
            now_et=clock.now_et(),
            session_phase=phase,
            quotes=quotes_for_decision,
            params=account.params,
            account_alias=alias,
            state_dir=self.state_dir if account.strategy_id in PIN_EPISODES else None,
            decision_id=decision_id,
        )

        if account.strategy_id in ME_BOTS:
            inputs = self.me_inputs.read(self.cycle_count, ctx.now_et, phase)
            ctx.now_et = clock.now_et()
            ctx.params = {**ctx.params, "_me_inputs": inputs, "_me_directory": self.me_inputs.directory}

        if account.strategy_id == "qqq_gated_strangle" and phase == "open":
            ctx.params = {**ctx.params, "_completed_bars": self.forward_bars.read(self.cycle_count, ctx.now_et)}

        try:
            exit_policy = None
            flatten_decision = maybe_flatten(ctx, account.params)
            if flatten_decision is not None:
                decision: Decision = flatten_decision
                if account.strategy_id in OI_ASSOCIATORS and decision.is_trade:
                    decision = oi_share_flatten(ctx, account.strategy_id, observed_quotes.get("QQQ"))
                if account.strategy_id in ME_BOTS and decision.is_trade:
                    limit = me_limit_price(ctx, decision.symbol, decision.action)
                    if limit is None:
                        decision = Decision.no_trade("Flatten awaiting executable limit quote",
                                                     decision.strategy_id, decision.strategy_version)
                    else:
                        decision.limit_price = limit
            elif (entry_hold := _entry_board_hold(account.username, ctx, strategy)) is not None:
                decision = entry_hold
            elif account.strategy_id in PIN_EPISODES:
                decision = strategy(ctx)
            elif arm and arm != "baseline":
                decision = forward_skew.decide(ctx, account, arm, forward_bars,
                                               self.forward_directory, decision_id)
            else:
                # Configurable profit/protective exits (#86) sit between the
                # mandatory flatten and the account's own strategy: session
                # beats risk control, risk control beats the signal. A bad
                # `exits` block is recorded against this account only.
                try:
                    exit_policy = resolve_policy(
                        account.strategy_id,
                        account.params,
                        activated=bool(getattr(self, "exits_activated", False)),
                    )
                except ExitConfigError as exc:
                    self.ledger.record(
                        **base,
                        outcome_class=Outcome.RUNNER_ERROR,
                        reason=f"Invalid exit configuration: {exc}",
                        account_state_before=state_before,
                    )
                    return
                # Risk exits are decided from the book, the documented cost
                # basis and a fresh liquidation quote -- not from the scanner
                # snapshot. They are therefore evaluated *before* the snapshot
                # gate below, so a snapshot outage cannot suspend a stop.
                exit_decision = evaluate_exits(ctx, exit_policy, strategy_id=account.strategy_id)
                if exit_decision is not None:
                    decision = exit_decision
                elif snapshot is None and getattr(strategy, "requires_snapshot", True):
                    # New entries do need a snapshot. No flatten and no exit
                    # fired, so there's nothing safe to open this cycle.
                    self.ledger.record(
                        **base,
                        outcome_class=Outcome.RUNNER_ERROR,
                        reason="No market snapshot available this cycle.",
                        account_state_before=state_before,
                    )
                    return
                else:
                    decision = strategy(ctx)
                    # `exit_state` is created by __init__; a Runner assembled
                    # directly by a test helper may not have one, in which case
                    # the cooldown guard is simply absent rather than crashing
                    # that account's cycle.
                    store = getattr(self, "exit_state", None)
                    if store is not None:
                        blocked = reentry_blocked(
                            decision,
                            username=state.username,
                            store=store,
                            policy=exit_policy,
                            book=book,
                        )
                        if blocked is not None:
                            decision = blocked
        except QuoteRateLimited as exc:
            # Classified as rate_limited, not a generic strategy failure --
            # the quote-side 429 already honored Retry-After globally via
            # the shared RateLimiter before giving up.
            log.warning("%s: quote request rate limited: %s", alias, exc)
            self.ledger.record(
                **base,
                outcome_class=Outcome.RATE_LIMITED,
                reason=f"Could not get quotes for {account.strategy_id}: {exc}",
                account_state_before=state_before,
            )
            return
        except Exception as exc:
            log.exception("%s: strategy raised", alias)
            self.ledger.record(
                **base,
                outcome_class=Outcome.RUNNER_ERROR,
                reason=f"Strategy {account.strategy_id} raised: {exc}",
                account_state_before=state_before,
            )
            return

        if retirement is not None and decision.is_trade and (
                verified_book(state, account.username) is None or not reduces_only(decision, book)):
            decision = Decision.no_trade("Loss retirement blocks new or increased exposure.",
                                         decision.strategy_id, decision.strategy_version)
        if retirement is not None and decision.is_trade and not state.paper_reduce_only:
            decision = Decision.no_trade("Paper API has not advertised reduce-only execution.",
                                         decision.strategy_id, decision.strategy_version)

        if arm:
            if arm == "baseline" and decision.action == "buy":
                observed = forward_skew.snap_time(snapshot.timestamp) if snapshot else None
                if not observed or not 0 <= (ctx.now_et-observed).total_seconds() <= 360:
                    decision = Decision.no_trade("OI reading outside causal freshness window",
                                                 account.strategy_id, forward_skew.VERSION)
        # Freeze the final action before further quotes, metadata sync or submission.
        decided_at = clock.iso_utc()
        if arm:
            # Retain a liquidation mark for every held symbol, including no-trades.
            try:
                quotes_for_decision(list(book.positions))
            except Exception as exc:
                base["comparison_mark_error"] = type(exc).__name__
            base["comparison_quotes"] = {sym:vars(q) for sym,q in observed_quotes.items()}
            base["comparison_positions"] = {sym:vars(pos) for sym,pos in book.positions.items()}
            base["comparison_decided_at"] = ctx.now_et.isoformat()
        # Annotate the proposal before it enters either the durable intent
        # or the ledger. The strategy's own quote is reused without I/O.
        annotate_buy_decision(decision, snapshot, observed_quotes.get(decision.symbol),
                              ctx.now_et, account.params)

        # From here on a Decision exists and may not have come from the
        # account's own strategy (see maybe_flatten) -- attribute the record
        # to whichever one actually produced it, not the account's assigned
        # strategy_id, while keeping that assignment around separately so a
        # record can still be grouped by account/strategy.
        decision_fields = {
            **base,
            "strategy_decided_at": decided_at,
            "strategy_id": decision.strategy_id,
            "strategy_version": decision.strategy_version,
            "account_strategy_id": account.strategy_id,
        }

        # Optional public strategy summary for the Automated card. Best-effort:
        # a metadata write failure must not turn a valid trading decision into
        # a skipped cycle, and only strategies that opt in send this field.
        # This is a real Worker write, so it is skipped in dry-run mode below.

        if not decision.is_trade:
            if not self.dry_run:
                strategy_state = (decision.metadata or {}).get("strategy_state")
                if isinstance(strategy_state, dict):
                    try:
                        session.sync_metadata(strategy_state=strategy_state)
                    except Exception as exc:
                        log.warning("%s: strategy_state metadata sync failed: %s", alias, exc)
            log.info("%s: no_trade -- %s", alias, decision.reason)
            self.ledger.record(
                **decision_fields,
                outcome_class=Outcome.NO_TRADE,
                decision=decision.to_dict(),
                reason=decision.reason,
                account_state_before=state_before,
                account_state_after=state_before,
                quote_rate_limit_note=self.quotes.last_retry_note,
            )
            return

        if self.dry_run:
            log.info("%s: DRY RUN would %s %s x%s -- %s", alias, decision.action, decision.symbol, decision.quantity, decision.reason)
            self.ledger.record(
                **decision_fields,
                outcome_class=Outcome.NO_TRADE,
                decision=decision.to_dict(),
                reason=f"[dry-run] {decision.reason}",
                account_state_before=state_before,
                account_state_after=state_before,
                quote_rate_limit_note=self.quotes.last_retry_note,
            )
            return

        strategy_state = (decision.metadata or {}).get("strategy_state")
        if isinstance(strategy_state, dict):
            try:
                session.sync_metadata(strategy_state=strategy_state)
            except Exception as exc:
                log.warning("%s: strategy_state metadata sync failed: %s", alias, exc)

        log.info("%s: %s %s x%s -- %s", alias, decision.action, decision.symbol, decision.quantity, decision.reason)
        exit_trigger = (decision.metadata or {}).get("exit_trigger")
        store = getattr(self, "exit_state", None)
        if exit_trigger and isinstance(decision.symbol, str) and store is not None:
            # Recorded *before* submission on purpose: the cooldown must hold
            # even when the exit is rejected or its outcome stays ambiguous.
            # A stop-out that fails to fill is exactly the moment an
            # unchanged signal would buy the same contract straight back.
            store.record(
                state.username,
                decision.symbol,
                trigger=str(exit_trigger),
                quantity=decision.quantity or 0,
                decision_id=decision_id,
            )

        try:
            result = executor.submit(
                **({"execution_request_id": decision_id} if arm or account.strategy_id in PIN_EPISODES else {}),
                **({"reduce_only": True} if retirement is not None else {}),
                symbol=decision.symbol,
                side=decision.action,
                quantity=decision.quantity,
                instrument_type=decision.instrument_type,
                **({"limit_price": decision.limit_price} if decision.limit_price is not None else {}),
                decision_id=decision_id,
                strategy_decided_at=decided_at,
                strategy_id=decision.strategy_id,
                strategy_version=decision.strategy_version,
                account_strategy_id=account.strategy_id,
                reason=decision.reason,
                decision=decision.to_dict(),
                market_snapshot_timestamp=base["market_snapshot_timestamp"],
                market_snapshot_url_or_hash=base["market_snapshot_url_or_hash"],
                market_snapshot_lineage=base["market_snapshot_lineage"],
                account_state_before=state_before,
            )
        except AccountLiquidated as exc:
            pending = executor.pending_intent()
            request_id = pending.get("execution_request_id") if pending else None
            self._record_liquidation(
                decision_fields, exc, decision=decision, state_before=state_before, execution_request_id=request_id
            )
            if request_id:
                # Only cleared now that the margin call is durably recorded.
                executor.finalize(request_id)
            self._retire(account, str(exc))
            return

        self.ledger.record(
            **decision_fields,
            outcome_class=result.outcome_class,
            decision=decision.to_dict(),
            reason=decision.reason,
            account_state_before=state_before,
            account_state_after=result.state_after.summary() if result.state_after else None,
            execution_request_id=result.execution_request_id,
            http_status=result.http_status,
            server_response=result.server_response,
            latency_ms=result.latency_ms,
            note=result.note,
            quote_rate_limit_note=self.quotes.last_retry_note,
        )
        if _unresolved(result.outcome_class):
            # Retries exhausted with the outcome still ambiguous -- the
            # intent must survive on disk so a later cycle or restart can
            # reconcile it against /api/me, rather than being finalized
            # alongside a resolved outcome like `filled` or `rejected`.
            log.warning(
                "%s: ambiguous execution unresolved after retries; intent retained for reconciliation.",
                alias,
            )
        else:
            # Only cleared now that the outcome is durably recorded in the ledger.
            executor.finalize(result.execution_request_id)
        log.info("%s: -> %s (http=%s)", alias, result.outcome_class, result.http_status)
        if result.outcome_class == Outcome.REJECTED:
            event(
                log, "execution_rejected", level=logging.WARNING,
                run_id=self.ledger.run_id, account_alias=alias,
                decision_id=decision_id, execution_request_id=result.execution_request_id,
                http_status=result.http_status,
                rejection_reason=rejection_reason(result.server_response),
            )
            if isinstance(result.server_response, dict) and result.server_response.get("account_closed") is True:
                self._retire(account, "Worker closed account; terminal rejection preserved in ledger.")

    def _record_liquidation(
        self,
        base: dict,
        exc: Exception,
        decision: Decision | None = None,
        state_before: dict | None = None,
        execution_request_id: str | None = None,
    ) -> None:
        """Record a 410 as an explicit margin call.

        The raw status alone would leave the record ambiguous later; the
        annotation says plainly that the account was margin called and that
        the Worker deleted it, which is the fact an evaluation needs.
        """
        self.ledger.record(
            **base,
            outcome_class=Outcome.ACCOUNT_LIQUIDATED,
            decision=decision.to_dict() if decision else None,
            execution_request_id=execution_request_id,
            reason=f"MARGIN CALL -- account liquidated and deleted by the Worker: {exc}",
            account_state_before=state_before,
            http_status=410,
            margin_called=True,
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Crassus / Golden Goose bot runner")
    parser.add_argument("--accounts", type=Path, default=None, help="Path to accounts JSON")
    parser.add_argument("--interval", type=float, default=300.0, help="Seconds between cycles (default 300)")
    parser.add_argument("--once", action="store_true", help="Run a single cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="Decide and log, but never submit an order")
    parser.add_argument("--me-paper-roster", action="store_true", help="Require an explicit isolated Me Bot roster")
    parser.add_argument("--only", action="append", help="Limit to these account aliases")
    parser.add_argument("--base-url", default=BASE_URL)
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)

    configure_logging(args.verbose)

    if not math.isfinite(args.interval) or args.interval <= 0:
        parser.error("--interval must be finite and positive")
    if not args.once and HEARTBEAT_FD not in os.environ:
        return supervise([sys.executable, "-m", "crassus.runner",
                          *(sys.argv[1:] if argv is None else argv)], args.interval)

    if args.me_paper_roster and (not args.accounts or args.base_url.rstrip("/") != forward_skew.PAPER_ORIGIN):
        parser.error("Me Bot provisional mode requires --accounts and the paper execution origin")
    accounts = load_accounts(args.accounts, me_paper_only=True) if args.me_paper_roster else load_accounts(args.accounts)
    if args.only:
        accounts = [a for a in accounts if a.alias in set(args.only)]
        if not accounts:
            log.error("No accounts matched --only %s", args.only)
            return 2

    runner = Runner(
        accounts,
        base_url=args.base_url,
        interval_s=args.interval,
        dry_run=args.dry_run,
        # Deployed processes get periodic key health by default (#41). The
        # cadence, heartbeat and probe timeout come from the environment so
        # rollout and rollback are configuration changes, not code changes;
        # CRASSUS_KEY_HEALTH_INTERVAL_S=0 turns the periodic check off. The
        # cycle period is passed in so the report can state a *conditional*
        # detection bound and its condition, rather than claiming a hard
        # maximum the loop cannot enforce.
        key_health=KeyHealthMonitor(
            config=KeyHealthConfig.from_environment(cycle_interval_s=args.interval)
        ),
    )
    archive = archive_from_environment(runner.ledger.paths.ledger.parent, runner.state_dir)
    from .one_clock_archive_worker import from_environment as archive_projection_from_environment
    projection = archive_projection_from_environment(archive, runner.state_dir)
    if projection:
        projection.start()
        archive.projection_wake = projection.wake
    if archive:
        archive.start()
    # Sanitized public OI skew meter projection (H1). Off unless its own
    # CRASSUS_OI_SKEW_PUBLIC_* settings are complete; never affects trading.
    oi_skew_publisher = oi_skew_publisher_from_environment()
    if oi_skew_publisher:
        runner.ledger.observers.append(oi_skew_publisher.offer)
    try:
        if args.once:
            runner.install_signal_handlers()
            runner.startup()
            if not runner.run_cycle():
                log.warning("Single cycle interrupted. Ledger: %s", runner.ledger.paths.ledger)
                return 130
            log.info("Single cycle complete. Ledger: %s", runner.ledger.paths.ledger)
            return 0

        runner.run()
        return 0
    finally:
        if oi_skew_publisher:
            oi_skew_publisher.close()
        if projection:
            projection.close()
        if archive:
            archive.close()


if __name__ == "__main__":
    sys.exit(main())
