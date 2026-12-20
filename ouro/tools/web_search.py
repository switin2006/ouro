"""
Web search from official sources that need no key: Stack Overflow for
programming questions and Wikipedia for general facts. With a Tavily key
(they have a free plan) the whole web is searched instead.
"""
import gzip
import html
import json
import os
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from ouro.utils.schema_helper import tool

STACK_OVERFLOW = "https://api.stackexchange.com/2.3/search/excerpts"
WIKIPEDIA = "https://en.wikipedia.org/w/api.php"
TAVILY = "https://api.tavily.com/search"
TIMEOUT = 15            # seconds
MAX_RESULTS = 10
SNIPPET_CHARS = 400


def _request(url: str, params: dict = None, body: dict = None, headers: dict = None) -> dict:
    """Call a JSON API and return its reply."""
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"User-Agent": "Ouro (terminal coding agent)", "Accept-Encoding": "gzip",
                 "Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        data = response.read()
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return json.loads(data)


def _plain(text) -> str:
    """Text without HTML tags, on one line, cut to a readable length."""
    text = html.unescape(re.sub(r"<[^>]+>", "", str(text or "")))
    text = " ".join(text.split())
    return text if len(text) <= SNIPPET_CHARS else text[:SNIPPET_CHARS] + "…"


def _stack_overflow(query: str, count: int) -> list:
    data = _request(STACK_OVERFLOW, {
        "q": query, "site": "stackoverflow", "sort": "relevance", "order": "desc", "pagesize": count,
    })
    results = []
    for item in data.get("items", []):
        is_answer = item.get("item_type") == "answer"
        path = f"a/{item['answer_id']}" if is_answer else f"q/{item['question_id']}"
        kind = "answer" if is_answer else "question"
        results.append({
            "source": f"Stack Overflow {kind}, score {item.get('score', 0)}",
            "title": _plain(item.get("title")),
            "url": f"https://stackoverflow.com/{path}",
            "snippet": _plain(item.get("excerpt") or item.get("body")),
        })
    return results


def _wikipedia(query: str, count: int) -> list:
    data = _request(WIKIPEDIA, {
        "action": "query", "list": "search", "format": "json", "srsearch": query, "srlimit": count,
    })
    return [
        {
            "source": "Wikipedia",
            "title": item["title"],
            "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(item["title"].replace(" ", "_")),
            "snippet": _plain(item.get("snippet")),
        }
        for item in data.get("query", {}).get("search", [])
    ]


def _tavily(query: str, count: int) -> list:
    data = _request(
        TAVILY,
        body={"query": query, "max_results": count},
        headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY'].strip()}"},
    )
    return [
        {"source": "Web", "title": _plain(r.get("title")), "url": r.get("url", ""), "snippet": _plain(r.get("content"))}
        for r in data.get("results", [])
    ]


def _search(query: str, count: int) -> tuple:
    """(results, problems) from every source in use, best source first."""
    if os.getenv("TAVILY_API_KEY", "").strip():
        sources = [("Tavily", _tavily, count)]
    else:
        sources = [("Stack Overflow", _stack_overflow, count), ("Wikipedia", _wikipedia, min(count, 3))]
    results, problems = [], []
    with ThreadPoolExecutor(len(sources)) as pool:
        jobs = [(name, pool.submit(search, query, n)) for name, search, n in sources]
        for name, job in jobs:
            try:
                results += job.result()
            except Exception as e:
                problems.append(f"{name}: {e}")
    return results, problems


@tool
def web_search(query: str, num_results: int = 5) -> str:
    """
    Searches the web (Stack Overflow and Wikipedia unless a web search key is set).
    Best for error messages and programming questions. Open a result with fetch_url
    to read it in full. For a library's own documentation, use fetch_url on its site.

    Use a few specific keywords, like "asyncio gather return_exceptions", not a
    full sentence. Name the source URL in your answer.

    :param query: The search keywords.
    :param num_results: Results wanted from each source (1-10, default 5).
    """
    result = {"status": "failed", "query": query, "results": [], "output": "", "error": None}
    if not query or not query.strip():
        result["error"] = "Query cannot be empty."
        return json.dumps(result)

    results, problems = _search(query.strip(), max(1, min(int(num_results), MAX_RESULTS)))
    if problems and not results:
        result["error"] = "Search failed. " + "; ".join(problems)
        return json.dumps(result)

    result["status"] = "success"
    result["results"] = results
    lines = [
        f"[{i}] {r['title']} ({r['source']})\n    {r['url']}\n    {r['snippet']}\n"
        for i, r in enumerate(results, 1)
    ]
    if not results:
        lines.append(f"No results for '{query}'. Try fewer, more specific keywords.")
    if problems:
        lines.append("Some sources did not answer: " + "; ".join(problems))
    result["output"] = "\n".join(lines)
    return json.dumps(result)
