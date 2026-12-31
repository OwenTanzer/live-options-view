"""Channel 1 telemetry only. Never retain payloads or update price state."""

_FIELDS = frozenset(("eventType", "eventSymbol", "bidPrice", "askPrice",
                     "bidTime", "askTime", "bidSize", "askSize", "time",
                     "eventTime", "sequence", "bidExchangeCode", "askExchangeCode"))
_MISSING = object()
_LIMIT = 2**31 - 1


def _counts():
    return dict.fromkeys(("absent", "null", "zero", "malformed", "valid"), 0)


def _count(counts, value, parsed):
    # "valid" means parseable provider milliseconds, not fresh or eligible.
    if value is _MISSING:
        key = "absent"
    elif value is None:
        key = "null"
    elif isinstance(value, bool):
        key = "malformed"
    elif parsed is not None:
        key = "valid"
    elif value == 0 or (isinstance(value, str) and value.strip() in ("0", "0.0")):
        key = "zero"
    else:
        key = "malformed"
    if counts[key] < _LIMIT:
        counts[key] += 1


class QuoteClockDiagnostic:
    """Owned by the feed lock. Counters reset on reconnect or schema change."""

    def __init__(self):
        self.format = None
        self.fields = None
        self.bid = _counts()
        self.ask = _counts()
        self.unmapped = 0

    def configure(self, msg):
        fmt = msg.get("dataFormat", self.format)
        if fmt not in ("FULL", "COMPACT"):
            fmt = None
        groups = msg.get("eventFields")
        fields = self.fields
        if "eventFields" in msg and not isinstance(groups, dict):
            fields = None
        if isinstance(groups, dict) and "Quote" in groups:
            names = groups["Quote"]
            if (isinstance(names, list) and len(names) <= 64
                    and all(isinstance(n, str) and 0 < len(n) <= 64 for n in names)
                    and len(set(names)) == len(names)):
                fields = tuple(n if n in _FIELDS else None for n in names)
            else:
                fields = None
        if (fmt, fields) != (self.format, self.fields):
            self.bid, self.ask, self.unmapped = _counts(), _counts(), 0
            self.format, self.fields = fmt, fields

    def full(self, event, bid_time, ask_time):
        _count(self.bid, event.get("bidTime", _MISSING), bid_time)
        _count(self.ask, event.get("askTime", _MISSING), ask_time)

    def compact(self, data, parse):
        # DXLink COMPACT interleaves event names and flat batches. Only
        # negotiated positions are meaningful. Unknown layout is not absence.
        for i in range(0, len(data), 2):
            if data[i] != "Quote":
                continue
            values = data[i+1] if i+1 < len(data) else None
            names = self.fields
            if (self.format != "COMPACT" or not names or not isinstance(values, list)
                    or len(values) % len(names)):
                self.unmapped = min(_LIMIT, self.unmapped + 1)
                continue
            for name, counts in (("bidTime", self.bid), ("askTime", self.ask)):
                index = names.index(name) if name in names else None
                for start in range(0, len(values), len(names)):
                    if index is None:
                        _count(counts, _MISSING, None)
                    else:
                        value = values[start+index]
                        _count(counts, value, parse(value))

    def snapshot(self):
        return {"format": self.format, "quote_fields": self.fields,
                "bidTime": self.bid.copy(), "askTime": self.ask.copy(),
                "unmapped_compact_batches": self.unmapped, "counter_limit": _LIMIT}
