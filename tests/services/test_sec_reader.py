from maya_sawa.services import sec_reader as sr


def test_only_sec_archive_documents_are_allowed():
    ok = "https://www.sec.gov/Archives/edgar/data/1633978/000163397826000012/ex991.htm"
    assert sr.allowed_document_url(ok)
    assert sr.allowed_document_url("https://www.sec.gov/Archives/edgar/data/1/0001/xslF345X05/form4.xml")
    assert sr.allowed_document_url("https://www.sec.gov/Archives/edgar/data/1633978/000163397826000012/index.json")
    assert not sr.allowed_document_url("https://www.sec.gov/Archives/edgar/data/1633978/other.json")
    for bad in ["http://www.sec.gov/Archives/edgar/data/1/a.htm", "https://evil.com/Archives/edgar/data/1/a.htm",
                "https://www.sec.gov/cgi-bin/browse-edgar", "https://www.sec.gov/Archives/edgar/data/1/../x.htm",
                "https://www.sec.gov/Archives/edgar/data/1/a.htm?x=1", "https://www.sec.gov.evil.com/Archives/edgar/data/1/a.htm"]:
        assert not sr.allowed_document_url(bad), bad


def test_filings_are_filtered_and_linked():
    raw = {"cik": "0001633978", "filings": {"recent": {
        "form": ["4", "8-K", "SC 13G", "10-Q"], "accessionNumber": ["0001-26-1", "0001-26-2", "0001-26-3", "0001-26-4"],
        "filingDate": ["2026-12-10", "2026-11-05", "2026-11-01", "2026-11-06"], "reportDate": ["", "2026-11-05", "", "2026-09-27"],
        "primaryDocument": ["xslF345X05/f4.xml", "lite-8k.htm", "x.htm", "lite-10q.htm"], "items": ["", "2.02,9.01", "", ""],
        "primaryDocDescription": ["", "8-K", "", "10-Q"]}}}
    rows = sr.filings_from_submissions(raw, {"8-K", "10-Q"}, 10)
    assert [r["form"] for r in rows] == ["8-K", "10-Q"]
    assert rows[0]["items"] == "2.02,9.01"
    assert rows[0]["files"] == "https://www.sec.gov/Archives/edgar/data/1633978/0001262/index.json"
    assert rows[0]["url"] == "https://www.sec.gov/Archives/edgar/data/1633978/0001262/lite-8k.htm"
    assert sr.filings_from_submissions(raw, {"4", "8-K", "10-Q"}, 1)[0]["form"] == "4"


def test_document_rejects_other_hosts_before_fetching(monkeypatch):
    monkeypatch.setattr(sr, "_get", lambda url: (_ for _ in ()).throw(AssertionError("fetched")))
    try:
        sr.document("https://example.com/a.htm")
        raise AssertionError("no error")
    except ValueError:
        pass


def test_index_json_lists_files(monkeypatch):
    class R:
        text = ""
        def json(self):
            return {"directory": {"item": [{"name": "ex991.htm", "size": "123"}, {"name": "lite-8k.htm", "size": "9"}]}}
    sr._cache.clear()
    monkeypatch.setattr(sr, "_get", lambda url: R())
    out = sr.document("https://www.sec.gov/Archives/edgar/data/1633978/000163397826000012/index.json")
    assert out["files"][0] == {"name": "ex991.htm", "size": "123", "url": "https://www.sec.gov/Archives/edgar/data/1633978/000163397826000012/ex991.htm"}
