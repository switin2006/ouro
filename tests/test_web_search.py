"""Tests for web_search, with the network replaced by canned replies."""
import json

import pytest

from ouro.tools import web_search as ws

STACK = {"items": [{
    "item_type": "answer", "answer_id": 7, "question_id": 3, "score": 12,
    "title": "Can&#39;t import", "excerpt": 'use <span class="highlight">pip</span>\n install',
}]}
WIKI = {"query": {"search": [{"title": "History of Python", "snippet": "<b>Python</b> 3"}]}}


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)


def search(**kwargs):
    return json.loads(ws.web_search(**kwargs))


def test_results_from_both_sources(monkeypatch):
    monkeypatch.setattr(ws, "_request", lambda url, *a, **k: STACK if url == ws.STACK_OVERFLOW else WIKI)
    result = search(query="import error")
    assert [r["url"] for r in result["results"]] == [
        "https://stackoverflow.com/a/7", "https://en.wikipedia.org/wiki/History_of_Python",
    ]
    assert "Can't import" in result["output"] and "use pip install" in result["output"]


def test_one_source_down_still_gives_results(monkeypatch):
    def request(url, *a, **k):
        if url == ws.STACK_OVERFLOW:
            raise OSError("busy")
        return WIKI
    monkeypatch.setattr(ws, "_request", request)
    result = search(query="python")
    assert result["status"] == "success" and "Stack Overflow: busy" in result["output"]


def test_all_sources_down_is_an_error_not_no_results(monkeypatch):
    def request(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(ws, "_request", request)
    result = search(query="python")
    assert result["status"] == "failed" and "offline" in result["error"]


def test_a_key_searches_the_whole_web(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "test-key")
    calls = []

    def request(url, params=None, body=None, headers=None):
        calls.append((url, headers["Authorization"]))
        return {"results": [{"title": "Docs", "url": "https://docs.python.org", "content": "text"}]}
    monkeypatch.setattr(ws, "_request", request)
    assert search(query="python")["results"][0]["url"] == "https://docs.python.org"
    assert calls == [(ws.TAVILY, "Bearer test-key")]


def test_empty_query():
    assert search(query="  ")["error"]
