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
from unittest.mock import MagicMock
from urllib.error import HTTPError

import pytest

from earwigbot import exceptions
from earwigbot.wiki.copyvios.search import (
    KeenableSearchEngine,
    TinyFishSearchEngine,
    get_search_engine,
)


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


def _http_error(code: int) -> HTTPError:
    url = "https://api.search.tinyfish.ai/"
    return HTTPError(url, code, "error", Message(), io.BytesIO(b"{}"))


@pytest.mark.parametrize("code", [401, 429])
def test_error_status_raises_without_retry(code):
    engine, opener = _engine(b"")
    opener.open.side_effect = _http_error(code)
    with pytest.raises(exceptions.SearchQueryError, match="TinyFish Error"):
        engine.search("chunk")
    assert opener.open.call_count == 1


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


def _keenable_engine(body: bytes, code: int = 200, cred=None):
    opener = MagicMock()
    opener.open.return_value = _response(body, code)
    engine = KeenableSearchEngine(cred or {"key": "test-key"}, opener)
    return engine, opener


KEENABLE_RESULTS = {
    "results": [
        {"title": "A", "url": "https://a.example/1", "snippet": "s"},
        {"title": "B", "url": "https://b.example/2", "snippet": "s"},
        {"title": "C", "url": "https://c.example/3", "snippet": "s"},
    ],
}


def test_keenable_returns_ranked_urls():
    engine, _ = _keenable_engine(json.dumps(KEENABLE_RESULTS).encode())
    assert engine.search("some chunk") == [
        "https://a.example/1",
        "https://b.example/2",
        "https://c.example/3",
    ]


def test_keenable_quotes_query_and_sends_key_in_header():
    engine, opener = _keenable_engine(json.dumps(KEENABLE_RESULTS).encode())
    engine.search('a "quoted" chunk of article text')

    request = opener.open.call_args.args[0]
    assert isinstance(request, urllib.request.Request)
    parsed = urllib.parse.urlparse(request.full_url)
    assert parsed.netloc == "api.keenable.ai"
    assert parsed.path == "/v1/search"
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {
        "query": '"a quoted chunk of article text"',
        "max_results": engine.count,
    }
    assert request.get_header("X-api-key") == "test-key"
    assert "test-key" not in request.full_url


def test_keenable_honors_count():
    engine, opener = _keenable_engine(json.dumps(KEENABLE_RESULTS).encode())
    engine.count = 2
    assert len(engine.search("chunk")) == 2
    request = opener.open.call_args.args[0]
    assert json.loads(request.data)["max_results"] == 2


def test_keenable_proxy_domain():
    engine, opener = _keenable_engine(
        json.dumps(KEENABLE_RESULTS).encode(),
        cred={"key": "k", "proxy": "keenable-proxy.example"},
    )
    engine.search("chunk")
    request = opener.open.call_args.args[0]
    assert urllib.parse.urlparse(request.full_url).netloc == "keenable-proxy.example"


def test_keenable_skips_results_without_url_and_handles_missing_results():
    body = {"results": [{"title": "no url"}, {"url": "https://x.example"}]}
    engine, _ = _keenable_engine(json.dumps(body).encode())
    assert engine.search("chunk") == ["https://x.example"]

    engine, _ = _keenable_engine(b"{}")
    assert engine.search("chunk") == []


def test_keenable_bad_json_raises():
    engine, _ = _keenable_engine(b"not json")
    with pytest.raises(exceptions.SearchQueryError, match="Keenable Error"):
        engine.search("chunk")


@pytest.mark.parametrize("code", [401, 429])
def test_keenable_error_status_raises_without_retry(code):
    engine, opener = _keenable_engine(b"")
    opener.open.side_effect = HTTPError(
        "https://api.keenable.ai/v1/search", code, "error", Message(), io.BytesIO(b"{}")
    )
    with pytest.raises(exceptions.SearchQueryError, match="Keenable Error"):
        engine.search("chunk")
    assert opener.open.call_count == 1


def test_get_search_engine_builds_keenable():
    config = {"engine": "Keenable", "credentials": {"key": "test-key"}}
    engine = get_search_engine(config, [("User-Agent", "test")])
    assert isinstance(engine, KeenableSearchEngine)
    assert engine.name == "Keenable"
