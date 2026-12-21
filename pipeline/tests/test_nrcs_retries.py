"""Which NRCS errors the pipeline retries. NRCS sometimes answers a GitHub runner with a temporary 403 (seen on
2026-12-20 12:07 UTC: the snapshot step failed in 3 s without retrying), so 403, 408 and 429 are retried like
timeouts and 5xx. A bad request (400, 404) can't change on retry and fails at once."""
import io
import sys
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import snotel_api  # noqa: E402


def answers(*codes):
    """An urlopen stand-in that fails with each HTTP code in turn, then returns an empty JSON list."""
    calls = []

    def urlopen(req, timeout=None):
        calls.append(req.full_url)
        if len(calls) <= len(codes):
            raise HTTPError(req.full_url, codes[len(calls) - 1], "x", {}, io.BytesIO(b""))
        return io.BytesIO(b"[]")
    return urlopen, calls


class NrcsRetries(unittest.TestCase):
    def test_temporary_refusals_are_retried(self):
        for code in (403, 408, 429):
            with self.subTest(code=code):
                urlopen, calls = answers(code)
                with mock.patch("urllib.request.urlopen", urlopen), mock.patch.object(snotel_api.time, "sleep"):
                    self.assertEqual(snotel_api.get_json("https://wcc.sc.egov.usda.gov/x"), [])
                self.assertEqual(len(calls), 2)

    def test_a_bad_request_fails_at_once(self):
        for code in (400, 404):
            with self.subTest(code=code):
                urlopen, calls = answers(code)
                with mock.patch("urllib.request.urlopen", urlopen), mock.patch.object(snotel_api.time, "sleep"):
                    with self.assertRaises(HTTPError):
                        snotel_api.get_json("https://wcc.sc.egov.usda.gov/x")
                self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
