"""python -m scripts.archive_drain --help"""
import argparse
import json

from . import fixture, mediaflow
from .core import Hold


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline synthetic archive only", allow_abbrev=False)
    parser.add_argument("fixture", nargs="?", help="generated basename in the current directory")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--init-fixture", action="store_true", help="create a new disposable spool")
    group.add_argument("--banana", action="store_true", help="inspect simulated writer capacity")
    group.add_argument("--copy-fixture", action="store_true", help="create missing fixture objects only")
    group.add_argument("--replay-index", action="store_true", help="repair fixture D1 from archive only")
    group.add_argument("--restore", action="store_true", help="read back without the local spool")
    args = parser.parse_args(argv)
    if bool(args.fixture) == (args.init_fixture or args.banana):
        parser.error("supply one generated fixture name, --init-fixture or --banana")
    report = {}
    try:
        if args.init_fixture:
            report["fixture"] = fixture.initialize(mediaflow.synthetic())
        elif args.banana:
            report["simulated_writer_samples"] = fixture.banana()
        else:
            mode = "restore" if args.restore else "copy-fixture" if args.copy_fixture else "inspect"
            fixture.run(args.fixture, "replay-index" if args.replay_index else mode, report)
    except Exception as exc:  # Preserve accounting even on unexpected SDK/reader errors.
        report.update(state="protected", reclaim_eligible=False,
                      reason=str(exc) if isinstance(exc, Hold) else type(exc).__name__)
    if "mode" in report:
        local = report["local_bytes"]
        report["eligible_bytes"] = local if report["reclaim_eligible"] else 0
        report["protected_bytes"] = 0 if report["reclaim_eligible"] else local
    print(json.dumps(report, sort_keys=True))
    return 2 if report.get("state") == "protected" else 0


if __name__ == "__main__":
    raise SystemExit(main())
