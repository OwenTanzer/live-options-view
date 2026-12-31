"""Optional, single-item FRASER metadata lookup for a Board meeting."""
import argparse
from datetime import date, datetime
from http.client import HTTPSConnection, HTTPException
import json
from pathlib import Path
import re
from urllib.parse import urlencode
import xml.etree.ElementTree as ET

HOST = "fraser.stlouisfed.org"
LIMIT = 128 * 1024
NS = {"o": "http://www.openarchives.org/OAI/2.0/", "m": "http://www.loc.gov/mods/v3"}
PREFIX = "/docs/historical/FOMC/meetingdocuments/"
RIGHTS = {"http://rightsstatements.org/vocab/NoC-US/1.0/",
          "https://rightsstatements.org/vocab/NoC-US/1.0/"}
STEMS = {"minutes": "fomcminutes", "projections": "fomcprojtabl",
         "press_conference_transcript": "fomcpresconf"}

def read_metadata(path):
    """One GET, fixed host, no redirect or retry. Never fetch a returned link."""
    conn = HTTPSConnection(HOST, timeout=10)
    try:
        conn.request("GET", path, headers={"Accept": "application/xml, text/xml"})
        response = conn.getresponse()
        if response.status != 200:
            retry = response.getheader("Retry-After")
            raise ValueError(f"HTTP {response.status}" + (f"; Retry-After {retry}" if retry else ""))
        return response.read(LIMIT + 1)
    finally:
        conn.close()

def parse_record(raw, identifier):
    if len(raw) > LIMIT:
        raise ValueError("oversized XML")
    xml = raw.decode("utf-8-sig")
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml or "\0" in xml:
        raise ValueError("unsupported XML")
    root = ET.fromstring(xml)
    records = root.findall("o:GetRecord/o:record", NS)
    if (root.tag != "{%s}OAI-PMH" % NS["o"] or len(records) != 1
            or root.find("o:error", NS) is not None):
        raise ValueError("no single OAI record")
    record = records[0]
    header = record.find("o:header", NS)
    mods = record.findall("o:metadata/m:mods", NS)
    if (header is None or header.get("status") == "deleted" or len(mods) != 1
            or header.findtext("o:identifier", namespaces=NS) != identifier):
        raise ValueError("missing or mismatched item")
    stamp = header.findtext("o:datestamp", namespaces=NS) or ""
    if len(stamp) == 10:
        date.fromisoformat(stamp)
    else:
        datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    return mods[0], stamp

def lookup(*, item_id, meeting_end, kind, board_versions, alternate=None, read=None):
    """board_versions lists versions already held for this exact Board meeting and kind."""
    day = date.fromisoformat(meeting_end)
    if (day.isoformat() != meeting_end or not re.fullmatch(r"[1-9][0-9]{0,9}", item_id)
            or kind not in {*STEMS, "statement", "implementation_note"}
            or alternate not in (None, "preliminary", "final")
            or not isinstance(board_versions, list)
            or any(v not in ("unspecified", "preliminary", "final") for v in board_versions)):
        raise ValueError("invalid item, meeting, document kind or version")
    identifier = "oai:fraser.stlouisfed.org:item:" + item_id
    path = "/oai?" + urlencode(dict(verb="GetRecord", metadataPrefix="mods", identifier=identifier))
    out = dict(source="FRASER", record_id=identifier,
               metadata_url=f"https://{HOST}{path}", board_meeting_end=meeting_end,
               document_kind=kind, board_published_at=None, candidates=[])
    def result(status, reason):
        return dict(out, status=status, reason=reason)

    if board_versions and (alternate is None or alternate in board_versions):
        return result("covered", "Board already supplies this document identity")
    if read is None:
        return result("disabled", "metadata read was not requested")
    try:
        mods, stamp = parse_record(read(path), identifier)
    except (OSError, HTTPException, ValueError, ET.ParseError) as exc:
        return result("unavailable", str(exc))
    out["fraser_record_datestamp"] = stamp
    titles = mods.findall("m:titleInfo/m:title", NS)
    meeting_title = rf"Meeting, {day:%B} (?:[0-9]{{1,2}}[-–])?{day.day}, {day.year}"
    if (len(titles) != 1 or not re.fullmatch(meeting_title, titles[0].text or "")
            or mods.findtext("m:originInfo/m:sortDate", namespaces=NS) != meeting_end):
        return result("ambiguous", "catalog title or date disagrees with the Board meeting")
    rights = [node.text for node in mods.findall("m:accessCondition", NS)]
    if len(rights) != 1 or rights[0] not in RIGHTS:
        return result("review", "review the item rights before presenting links")
    out["rights_url"] = rights[0]
    if kind not in STEMS:
        return result("ambiguous", "monetary release filenames alone do not establish statement versus implementation note")
    stem = STEMS[kind] + day.strftime("%Y%m%d")
    found = {}
    for node in mods.findall("m:location/m:url[@access='raw object']", NS):
        path = node.text or ""
        name = path.removeprefix(PREFIX)
        match = re.fullmatch(re.escape(stem) + r"(?:_(preliminary|final))?\.pdf", name, re.I)
        if not path.startswith(PREFIX) or not match:
            continue
        version = (match[1] or "unspecified").lower()
        found.setdefault(version, set()).add(f"https://{HOST}{path}")
    # The September 2025 catalog explicitly identifies the retained earlier transcript.
    notes = " ".join(node.text or "" for node in mods.findall("m:note[@type='public']", NS)).lower()
    if (kind == "press_conference_transcript" and set(found) == {"unspecified", "final"}
            and "preliminary transcript" in notes and "initial version retained" in notes):
        found["preliminary"] = found.pop("unspecified")
    if alternate is not None and "unspecified" in board_versions:
        return result("ambiguous", "Board version is unspecified; alternate may duplicate it")
    versions = [alternate] if alternate else list(found)
    links = [(v, url) for v in versions for url in sorted(found.get(v, ()))]
    if not links:
        return result("missing", "no explicitly identified link for the requested kind and version")
    if len(links) != 1:
        return result("ambiguous", "multiple possible links; request a specific version or review the record")
    version, url = links[0]
    out["candidates"] = [dict(url=url, version=version, alternate=alternate is not None)]
    return result("candidate", "explicit alternate version" if alternate else "missing Board document")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path, help="JSON containing one explicit lookup")
    parser.add_argument("--read-metadata", action="store_true", help="allow one public OAI GetRecord")
    args = parser.parse_args()
    print(json.dumps(lookup(**json.loads(args.request.read_text()),
                            read=read_metadata if args.read_metadata else None), indent=2))
