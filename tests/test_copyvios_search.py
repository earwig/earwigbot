# Copyright (C) 2009-2024 Ben Kurtovic <ben.kurtovic@gmail.com>
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

import io
import json
import os
import urllib.parse
import urllib.request
from email.message import Message
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

import pytest

from earwigbot import exceptions
from earwigbot.wiki.copyvios.search import TinyFishSearchEngine, get_search_engine


def _response(body: bytes, code: int = 200) -> MagicMock:
    response = MagicMock()
    response.read.return_value = body
    response.getcode.return_value = code
    response.headers = {}
    return response


def _engine(body: bytes, code: int = 200, cred=None):
    opener = MagicMock()
    opener.open.return_value = _response(body, code)
    engine = TinyFishSearchEngine(cred or {"key": "test-key"}, opener)
    return engine, opener


RESULTS = {
    "query": "q",
    "results": [
        {"position": 1, "title": "A", "url": "https://a.example/1", "snippet": "s"},
        {"position": 2, "title": "B", "url": "https://b.example/2", "snippet": "s"},
        {"position": 3, "title": "C", "url": "https://c.example/3", "snippet": "s"},
    ],
}


def test_returns_ranked_urls():
    engine, _ = _engine(json.dumps(RESULTS).encode())
    assert engine.search("some chunk") == [
        "https://a.example/1",
        "https://b.example/2",
        "https://c.example/3",
    ]


def test_quotes_query_and_sends_key_in_header():
    engine, opener = _engine(json.dumps(RESULTS).encode())
    engine.search('a "quoted" chunk of article text')

    request = opener.open.call_args.args[0]
    assert isinstance(request, urllib.request.Request)
    parsed = urllib.parse.urlparse(request.full_url)
    assert parsed.netloc == "api.search.tinyfish.ai"
    assert urllib.parse.parse_qs(parsed.query) == {
        "query": ['"a quoted chunk of article text"']
    }
    assert request.get_header("X-api-key") == "test-key"
    assert "test-key" not in request.full_url


def test_honors_count():
    engine, _ = _engine(json.dumps(RESULTS).encode())
    engine.count = 2
    assert len(engine.search("chunk")) == 2


def test_proxy_domain():
    engine, opener = _engine(
        json.dumps(RESULTS).encode(),
        cred={"key": "k", "proxy": "tinyfish-proxy.example"},
    )
    engine.search("chunk")
    request = opener.open.call_args.args[0]
    assert urllib.parse.urlparse(request.full_url).netloc == "tinyfish-proxy.example"


def test_skips_results_without_url_and_handles_missing_results():
    body = {"results": [{"title": "no url"}, {"url": "https://x.example"}]}
    engine, _ = _engine(json.dumps(body).encode())
    assert engine.search("chunk") == ["https://x.example"]

    engine, _ = _engine(b"{}")
    assert engine.search("chunk") == []


def test_bad_json_raises():
    engine, _ = _engine(b"not json")
    with pytest.raises(exceptions.SearchQueryError, match="TinyFish Error"):
        engine.search("chunk")


def _http_error(code: int, retry_after: str | None = None) -> HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    url = "https://api.search.tinyfish.ai/"
    return HTTPError(url, code, "error", headers, io.BytesIO(b"{}"))


@pytest.mark.parametrize(
    "error",
    [
        _http_error(401),
        _http_error(429),  # Not a per-minute limit
        _http_error(429, "3600"),
    ],
)
def test_error_status_raises_without_retry(error):
    engine, opener = _engine(b"")
    opener.open.side_effect = error
    with patch("earwigbot.wiki.copyvios.search.time.sleep") as sleep:
        with pytest.raises(exceptions.SearchQueryError, match="TinyFish Error"):
            engine.search("chunk")
    assert opener.open.call_count == 1
    sleep.assert_not_called()


def test_rate_limit_waits_and_retries():
    engine, opener = _engine(b"")
    response = _response(json.dumps(RESULTS).encode())
    opener.open.side_effect = [_http_error(429, "7"), response]
    with patch("earwigbot.wiki.copyvios.search.time.sleep") as sleep:
        assert len(engine.search("chunk")) == 3
    sleep.assert_called_once_with(7)


def test_rate_limit_gives_up_after_retries():
    engine, opener = _engine(b"")
    opener.open.side_effect = [_http_error(429, "1") for _ in range(3)]
    with patch("earwigbot.wiki.copyvios.search.time.sleep"):
        with pytest.raises(exceptions.SearchQueryError, match="429"):
            engine.search("chunk")
    assert opener.open.call_count == 3


def test_get_search_engine_builds_tinyfish():
    config = {"engine": "TinyFish", "credentials": {"key": "test-key"}}
    engine = get_search_engine(config, [("User-Agent", "test")])
    assert isinstance(engine, TinyFishSearchEngine)
    assert engine.name == "TinyFish"


@pytest.mark.skipif(
    not os.environ.get("TINYFISH_API_KEY"), reason="TINYFISH_API_KEY not set"
)
def test_live_search_finds_copies():
    config = {
        "engine": "TinyFish",
        "credentials": {"key": os.environ["TINYFISH_API_KEY"]},
    }
    engine = get_search_engine(config, [("User-Agent", "EarwigBot tests")])
    urls = engine.search(
        "Photosynthesis is a biological process by which photosynthetic organisms"
    )
    assert 0 < len(urls) <= engine.count
    assert all(url.startswith("http") for url in urls)
