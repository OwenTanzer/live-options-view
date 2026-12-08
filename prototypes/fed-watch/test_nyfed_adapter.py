from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3
import unittest

from nyfed_adapter import latest, parse, NOTICE

FIXTURES = Path(__file__).resolve().parent / "nyfed"


class NyFedTest(unittest.TestCase):
    def test_real_responses_and_first_receipt(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        outputs = []
        for prefix in ("", "dated-"):
            receipt = json.loads((FIXTURES / (prefix + "receipt.json")).read_text())
            raw = (FIXTURES / (prefix + "response.json")).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(),receipt["sha256"])
            outputs.append(latest(db, lambda _:raw, lambda:datetime.fromisoformat(receipt["received_at"])))
        self.assertEqual(outputs[0],outputs[1])
        row = outputs[0]
        self.assertEqual((row["effective_date"],row["rate_percent"],row["target_lower_percent"],
                          row["target_upper_percent"],row["volume_usd_billions"],row["revision_indicator"]),
                         ("2026-12-03",3.89,3.75,4.00,96,""))
        self.assertIsNone(row["published_at"])
        self.assertEqual(row["notice"],NOTICE)
        self.assertEqual(row["first_received_at"],"2026-12-07T01:36:03.659678Z")

    def test_optional_fields_and_revision(self):
        source=json.loads((FIXTURES / "response.json").read_bytes())
        row=source["refRates"][0]
        del row["revisionIndicator"], row["volumeInBillions"]
        output=parse(json.dumps(source))
        self.assertIsNone(output["revision_indicator"])
        self.assertIsNone(output["volume_usd_billions"])
        row["revisionIndicator"]="R"  # Synthetic nonblank flag; preserve issuer text.
        self.assertEqual(parse(json.dumps(source))["revision_indicator"],"R")

    def test_reject_malformed_records(self):
        for changes in ({"type":"OTHER"},{"targetRateFrom":5},{"effectiveDate":"2026-12-06"},
                        {"percentRate":True},{"volumeInBillions":-1},{"revisionIndicator":42}):
            source=json.loads((FIXTURES / "response.json").read_bytes())
            source["refRates"][0].update(changes)
            with self.assertRaises(ValueError):
                parse(json.dumps(source))
