#!/usr/bin/env python3
"""Driver for the 24-hour continuous backtest loop (Cian, 2026-11-28
19:35 CST). One cycle = one variant from queue_24h.json, run under
the strict harness (past-only features, thresholds fitted on train
only, both legs — direction vs 50% AND MAE vs predicting no change —
on held-out FINAL and FINAL2).

The driver only runs the compute. The calling agent (the hourly cron
run) reads the cycle result JSON, analyses what went right/wrong,
creates the Log Book entry, and updates the running summary. The
driver never writes to Notion and never edits the predictor.

Queue entries are appended to queue_24h.json as new variants are
implemented; the driver reads the queue fresh each cycle. When the
queue is exhausted it writes a queue-exhausted result (honest, not a
re-run of an old variant).
"""
import json, os, subprocess, sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
QUEUE = os.path.join(HERE, "queue_24h.json")
RESULTS = os.path.join(HERE, "loop_24h", "results")
os.makedirs(RESULTS, exist_ok=True)


def now_utc():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    q = json.load(open(QUEUE))
    cycle = int(q.get("cycle", 0)) + 1
    pending = [v for v in q["variants"] if v.get("status") == "pending"]
    result = {"cycle": cycle, "ran_at_utc": now_utc(),
              "variant_id": None, "script": None, "exit": None,
              "stdout": "", "result_file": None, "note": None}
    if not pending:
        result["note"] = ("queue exhausted — no new variant to test this "
                          "cycle; the calling agent should log this "
                          "honestly and may append a new variant to the "
                          "queue for the next cycle.")
        print(result["note"])
    else:
        v = pending[0]
        result["variant_id"] = v["id"]
        result["script"] = v["script"]
        result["result_file"] = v.get("result_file")
        script = os.path.join(HERE, v["script"])
        if not os.path.exists(script):
            result["exit"] = "script-missing"
            result["note"] = (f"script {v['script']} not implemented yet; "
                              "cycle skipped, variant left pending.")
            print(result["note"])
        else:
            r = subprocess.run([sys.executable, script], cwd=HERE,
                               capture_output=True, text=True, timeout=1800)
            result["exit"] = r.returncode
            result["stdout"] = (r.stdout + r.stderr)[-8000:]
            v["status"] = "done"
            v["cycle"] = cycle
            v["ran_at_utc"] = result["ran_at_utc"]
            print(f"cycle {cycle}: {v['id']} exit {r.returncode}")
            print(result["stdout"][-2000:])
    q["cycle"] = cycle
    q["last_ran_at_utc"] = result["ran_at_utc"]
    json.dump(q, open(QUEUE, "w"), indent=1)
    fn = os.path.join(RESULTS, f"cycle_{cycle:02d}.json")
    json.dump(result, open(fn, "w"), indent=1)
    print(f"wrote {fn}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
