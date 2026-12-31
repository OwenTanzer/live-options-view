from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlencode

from . import config as cfg


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    url: str
    streams: tuple[str, ...]
    enabled: bool = True
    kind: str = "rss"  # "rss" | "federal_register" | "gdelt" | "ics" | "paid"
    via: str = "direct"  # "direct" | "archiveis"


SOURCES: dict[str, Source] = {}


def _add(src: Source) -> None:
    SOURCES[src.id] = src


# (1) All configured RSS feeds, enabled as-is.
_feed_iter = cfg.SOURCES.values() if isinstance(cfg.SOURCES, dict) else cfg.SOURCES
for _s in _feed_iter:
    _add(
        Source(
            id=_s.id,
            name=_s.name,
            url=_s.url,
            streams=tuple(_s.streams),
            enabled=_s.enabled,
            kind="rss",
            via="direct",
        )
    )


# (2) API kinds. Parsers are pure (no network/clock); fetching stays in rss.py.
_add(
    Source(
        id="federal_register",
        name="Federal Register",
        url="https://www.federalregister.gov/api/v1/documents.json",
        streams=("oil", "ai_buildout"),
        kind="federal_register",
        via="direct",
    )
)

# GDELT DOC 2.0 artlist. One combined source covering the market-moving core of
# both streams (oil: crude/OPEC/refinery/pipeline/sanctions/energy; ai_buildout:
# data center/semiconductor/chip/Nvidia/GPU/hyperscaler/AI capex) joined by OR.
# Kept short enough to stay well under 2000 chars; timespan matches the 15-min run.
_GDELT_QUERY = (
    '(oil OR crude OR OPEC OR refinery OR pipeline OR sanctions OR "data center" '
    'OR semiconductor OR chip OR Nvidia OR GPU OR hyperscaler OR "AI capex")'
)
_GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc?" + urlencode(
    {"query": _GDELT_QUERY, "mode": "artlist", "format": "json",
     "maxrecords": "250", "timespan": "15min"}
)
_add(
    Source(
        id="gdelt",
        name="GDELT DOC 2.0",
        url=_GDELT_URL,
        streams=("oil", "ai_buildout"),
        kind="gdelt",
        via="direct",
    )
)

# (3) BLS release schedule (iCalendar). URL intentionally blank: confirm the
# exact BLS iCalendar feed URL on the BLS release-schedule page before enabling.
_add(
    Source(
        id="bls_release_schedule",
        name="BLS Release Schedule",
        url="",  # TODO: confirm exact BLS iCalendar URL on the BLS schedule page.
        streams=("oil", "ai_buildout"),
        kind="ics",
        via="direct",
    )
)

# (4) Paid wires: straight through archive.is. No credential slots/env/keys.
# Front pages are placeholder listing URLs; section URLs to be confirmed.
_PAID = (
    ("reuters", "Reuters", "https://www.reuters.com/"),
    ("ap", "AP", "https://apnews.com/"),
    ("bloomberg", "Bloomberg", "https://www.bloomberg.com/"),
    ("dow_jones", "Dow Jones", "https://www.dowjones.com/"),
)
for _id, _name, _url in _PAID:
    _add(
        Source(
            id=_id,
            name=_name,
            url=_url,
            streams=("oil", "ai_buildout"),
            kind="paid",
            via="archiveis",
        )
    )


def enabled_sources() -> dict[str, Source]:
    """Every enabled source in the registry."""
    return {sid: s for sid, s in SOURCES.items() if s.enabled}


def by_kind(kind: str) -> dict[str, Source]:
    """Sources matching the given kind."""
    return {sid: s for sid, s in SOURCES.items() if s.kind == kind}
