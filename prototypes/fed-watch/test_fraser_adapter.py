"""Synthetic MODS metadata tests; all readers are local."""
import unittest
from unittest.mock import Mock

from fraser_adapter import lookup

DAY = "2025-09-17"
REQUEST = dict(item_id="703961", meeting_end=DAY, kind="minutes", board_versions=[])
PATH = "/docs/historical/FOMC/meetingdocuments/"

def fixture(*names, day=DAY):
    links = "".join(f'<m:url access="raw object">{PATH}{name}</m:url>' for name in names)
    return f"""<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"
       xmlns:m="http://www.loc.gov/mods/v3"><GetRecord><record>
       <header><identifier>oai:fraser.stlouisfed.org:item:703961</identifier>
       <datestamp>2026-06-24T22:27:18Z</datestamp></header><metadata><m:mods>
       <m:titleInfo><m:title>Meeting, September 16-17, 2025</m:title></m:titleInfo>
       <m:originInfo><m:sortDate>{day}</m:sortDate></m:originInfo>
       <m:note type="public">Preliminary transcript deposited; initial version retained.</m:note>
       <m:accessCondition>https://rightsstatements.org/vocab/NoC-US/1.0/</m:accessCondition>
       <m:location>{links}</m:location></m:mods></metadata></record></GetRecord></OAI-PMH>""".encode()

class FraserTests(unittest.TestCase):
    def resolve(self, raw, **changes):
        read = Mock(return_value=raw)
        result = lookup(**dict(REQUEST, **changes), read=read)
        read.assert_called_once_with("/oai?verb=GetRecord&metadataPrefix=mods&identifier=oai%3Afraser.stlouisfed.org%3Aitem%3A703961")
        return result

    def test_board_coverage_skips_even_equivalent_formats(self):
        read = Mock()
        for versions, alternate in [(["unspecified"], None), (["final"], "final")]:
            result = lookup(**dict(REQUEST, board_versions=versions), alternate=alternate, read=read)
            self.assertEqual((result["status"], result["candidates"]), ("covered", []))
        read.assert_not_called()
        self.assertEqual(lookup(**REQUEST)["status"], "disabled")

    def test_missing_minutes_and_duplicate_links(self):
        name = "fomcminutes20250917.pdf"
        result = self.resolve(fixture(name, name, "fomcminutes20250918.pdf", "fomcprojtabl20250917.pdf"))
        self.assertEqual(result["status"], "candidate")
        self.assertEqual(result["candidates"], [dict(url="https://fraser.stlouisfed.org"+PATH+name,
                                                     version="unspecified", alternate=False)])
        self.assertIsNone(result["board_published_at"])
        self.assertEqual(result["fraser_record_datestamp"], "2026-06-24T22:27:18Z")

    def test_explicit_transcript_version(self):
        raw = fixture("FOMCpresconf20250917.pdf", "FOMCpresconf20250917_final.pdf")
        request = dict(kind="press_conference_transcript")
        self.assertEqual(self.resolve(raw, **request)["status"], "ambiguous")
        result = self.resolve(raw, **request, alternate="preliminary", board_versions=["final"])
        self.assertEqual(result["candidates"][0]["version"], "preliminary")
        self.assertTrue(result["candidates"][0]["alternate"])
        self.assertEqual(self.resolve(raw, **request, alternate="final",
                                      board_versions=["unspecified"])["candidates"], [])

    def test_malformed_missing_or_wrong_record(self):
        for raw in [b"<", b'<OAI-PMH><error code="idDoesNotExist"/></OAI-PMH>',
                    fixture().replace(b"item:703961", b"item:12")]:
            self.assertEqual(self.resolve(raw)["status"], "unavailable")
        self.assertEqual(self.resolve(fixture(day="2028-09-17"))["status"], "ambiguous")
        self.assertEqual(self.resolve(fixture("fomcprojtabl20250917.pdf"))["status"], "missing")

    def test_rights_and_unclassified_documents(self):
        self.assertEqual(self.resolve(fixture().replace(b"NoC-US", b"CNE"))["status"], "review")
        self.assertEqual(self.resolve(fixture("monetary20250917a1.pdf"),
                                      kind="implementation_note")["status"], "ambiguous")

if __name__ == "__main__":
    unittest.main()
