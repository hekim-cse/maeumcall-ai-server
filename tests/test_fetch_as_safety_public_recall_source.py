from datetime import date
from io import BytesIO
from unittest.mock import Mock

import pytest

from scripts import fetch_as_safety_public_recall_source as fetch


class Response(BytesIO):
    status = 200

    def __init__(self, raw, url):
        super().__init__(raw)
        self.url = url

    def geturl(self):
        return self.url


def client(raw, url):
    opener = Mock()
    opener.open.return_value = Response(raw, url)
    return opener


def test_csv_fetch_is_unaltered_immutable_and_bounded(tmp_path):
    raw = (
        b"Recall Number,Product Safety Warning Number,Date,Recall Heading,Name of product,Hazard Description\n"
        b'25-001,,"January 1, 2025",test,device,heat\n'
    )
    output = tmp_path / "raw.csv"
    opener = client(raw, fetch.CSV_URL)
    actual = fetch.fetch_csv(output, opener=opener)
    assert output.read_bytes() == raw
    assert actual["bytes"] == len(raw)
    assert opener.open.call_args.kwargs["timeout"] == 60
    with pytest.raises(FileExistsError):
        fetch.fetch_csv(output, opener=opener)


def test_html_response_not_written(tmp_path):
    output = tmp_path / "raw.csv"
    with pytest.raises(ValueError, match="header"):
        fetch.fetch_csv(output, opener=client(b"<html>blocked</html>", fetch.CSV_URL))
    assert not output.exists()


def test_raw_not_written_to_repo():
    with pytest.raises(ValueError, match="outside"):
        fetch.fetch_csv(fetch.ROOT / "raw.csv", opener=Mock())


def test_api_probe_uses_bounded_documented_interval():
    url = f"{fetch.API_URL}?format=json&RecallDateStart=2025-01-01&RecallDateEnd=2025-01-31"
    opener = client(b'[{"RecallID":1,"RecallNumber":"25001","RecallDate":"2025-01-01"}]', url)
    result = fetch.probe_api(date(2025, 1, 1), date(2025, 1, 31), opener=opener)
    assert result["records"] == 1
    assert result["source_url"] == url
    with pytest.raises(ValueError, match="interval"):
        fetch.probe_api(date(2025, 1, 1), date(2025, 3, 1), opener=opener)


def test_unexpected_redirect_and_oversize_are_rejected():
    with pytest.raises(ValueError, match="endpoint"):
        fetch._download(
            fetch.CSV_URL, limit=4, timeout=1, opener=client(b"a", "https://example.com")
        )
    with pytest.raises(ValueError, match="byte limit"):
        fetch._download(fetch.CSV_URL, limit=4, timeout=1, opener=client(b"12345", fetch.CSV_URL))


@pytest.mark.parametrize(
    "header",
    [
        "Recall Number,Date,Recall Heading,Name of product,Hazard Description",
        "Recall Number,Product Safety Warning Number,Date,Recall Heading,Name of product,Hazard Description,Hazard Description",
    ],
)
def test_incomplete_or_duplicate_csv_header_is_rejected(tmp_path, header):
    target = tmp_path / "raw.csv"
    with pytest.raises(ValueError, match="header"):
        fetch.fetch_csv(target, opener=client((header + "\n").encode(), fetch.CSV_URL))
    assert not target.exists()


def test_redirect_with_changed_query_fails_before_following():
    from urllib.request import Request

    original = Request(fetch.API_URL + "?format=json")
    with pytest.raises(ValueError, match="redirect"):
        fetch.OfficialRedirectOnly().redirect_request(
            original, None, 302, "", {}, fetch.API_URL + "?format=xml"
        )
