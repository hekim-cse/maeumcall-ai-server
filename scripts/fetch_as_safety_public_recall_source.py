"""Fetch the public CPSC recall catalogue for offline source-intake development.

The CSV is a fallback to the documented REST API, whose live probe may fail.
Only official fixed endpoints are requested. Raw downloads stay outside the
repository; selection artifacts must not include contact or narrative fields.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from scripts.as_safety_public_recall_intake import CSV_FIELDS
from scripts.as_safety_training_artifact_io import publish_bytes

ROOT = Path(__file__).resolve().parents[1]
CSV_URL = "https://www.cpsc.gov/s3fs-public/recall-data/recalls_recall_listing.csv"
API_URL = "https://www.saferproducts.gov/RestWebServices/Recall"
CSV_LIMIT = 50_000_000
API_LIMIT = 6_000_000


class OfficialRedirectOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        original, target = urlparse(req.full_url), urlparse(newurl)
        if (
            target.scheme != "https"
            or target.netloc != original.netloc
            or target.path != original.path
            or target.query != original.query
            or target.fragment != original.fragment
        ):
            raise ValueError("unexpected redirect from official recall endpoint")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str, *, limit: int, timeout: float, opener=None) -> bytes:
    client = opener if opener is not None else build_opener(OfficialRedirectOnly())
    request = Request(url, headers={"User-Agent": "maeumcall-development-source-audit/1.0"})
    with client.open(request, timeout=timeout) as response:
        if response.geturl() != url:
            raise ValueError("unexpected final recall endpoint")
        if response.status != 200:
            raise ValueError("official recall endpoint did not return HTTP 200")
        length = response.headers.get("Content-Length")
        expected = None
        if length is not None:
            if not length.strip().isascii() or not length.strip().isdecimal():
                raise ValueError("invalid official recall Content-Length")
            expected = int(length)
            if expected > limit:
                raise ValueError("official recall response exceeds byte limit")
        raw = response.read(limit + 1)
        if expected is not None and len(raw) != expected:
            raise ValueError("official recall response length differs from Content-Length")
    if not raw or len(raw) > limit:
        raise ValueError("official recall response is empty or exceeds byte limit")
    return raw


def fetch_csv(output: Path, *, opener=None) -> dict:
    """Write one immutable raw catalogue outside the repo; emit only provenance."""
    output = Path(output)
    if output.suffix.lower() != ".csv" or output.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("raw recall CSV must be stored outside the repository")
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    raw = _download(CSV_URL, limit=CSV_LIMIT, timeout=60, opener=opener)
    text = io.StringIO(raw.decode("utf-8-sig"), newline="")
    header = next(csv.reader(text), [])
    if tuple(header) != CSV_FIELDS:
        raise ValueError("official recall CSV header differs")
    publish_bytes(output, raw)
    return {"source_url": CSV_URL, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def probe_api(start: date, end: date, *, opener=None) -> dict:
    """Check documented JSON retrieval separately; do not persist its raw content."""
    if type(start) is not date or type(end) is not date or not 0 <= (end - start).days <= 31:
        raise ValueError("API probe window must be an ordered interval of at most 32 days")
    url = f"{API_URL}?{urlencode({'format': 'json', 'RecallDateStart': start.isoformat(), 'RecallDateEnd': end.isoformat()})}"
    raw = _download(url, limit=API_LIMIT, timeout=30, opener=opener)
    records = json.loads(raw)
    if not isinstance(records, list) or any(
        not isinstance(row, dict) or not {"RecallID", "RecallNumber", "RecallDate"} <= set(row)
        for row in records
    ):
        raise ValueError("unexpected recall REST JSON schema")
    return {
        "source_url": url,
        "records": len(records),
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--csv-output", type=Path)
    mode.add_argument("--probe-api", action="store_true")
    parser.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2025, 1, 31))
    args = parser.parse_args()
    result = fetch_csv(args.csv_output) if args.csv_output else probe_api(args.start, args.end)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
