"""Only observed counts support OI decisions. Missing is distinct from thin."""

INCOMPLETE_OI = "Incomplete open interest: missing or invalid contract count."


def incomplete_oi(rows, *, allow_empty=False):
    """Pass the entire board for PCR/pin, or only the selected skew window."""
    sides = {}
    seen = False
    for row in rows:
        seen = True
        if not isinstance(row, dict):
            return True
        oi = row.get("OpenInterest")
        if type(oi) not in (int, float) or not 0 <= oi < 2**53 or oi != int(oi):
            return True
        # The collector emits both sides of each strike, including zero counts.
        strike = row.get("Strike")
        if strike is not None:
            if type(strike) not in (float, int):
                return True
            if row.get("Type") not in ("call", "put"):
                return True
            sides.setdefault(strike, set()).add(row["Type"])
    return (not seen and not allow_empty) or any(pair != {"call", "put"} for pair in sides.values())
