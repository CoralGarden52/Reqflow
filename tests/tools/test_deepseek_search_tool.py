"""DeepSeek search uses the model key against the official search endpoint."""
import json

import httpx
import pytest

from reqflow.tools.builtin import BuiltinWebSearchTool


def test_env_selects_deepseek_and_reuses_model_key(monkeypatch):
    monkeypatch.setenv("REQFLOW_WEB_SEARCH", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-model-key")
    tool = BuiltinWebSearchTool()
    assert tool.provider == "deepseek"
    assert tool._search_fn.__self__.api_key == "test-model-key"
    assert "web_search" in tool.functions


def test_explicit_deepseek_requires_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ValueError, match="DEEPSEEK_API_KEY"):
        BuiltinWebSearchTool(provider="deepseek")


@pytest.fixture
def mock_search(monkeypatch):
    from reqflow.tools import deepseek_search_tool as module

    requests = []
    replies = []
    client_class = httpx.AsyncClient

    def handler(request):
        requests.append(request)
        status, payload = replies.pop(0)
        return httpx.Response(status, json=payload)

    monkeypatch.setattr(
        module.httpx, "AsyncClient",
        lambda **kwargs: client_class(transport=httpx.MockTransport(handler), **kwargs),
    )
    return requests, replies


@pytest.mark.asyncio
async def test_search_request_and_structured_response(mock_search):
    requests, replies = mock_search
    payload = {"results": [{"title": "Python", "url": "https://www.python.org/", "summary": "Python features"}]}
    replies.append((200, payload))
    tool = BuiltinWebSearchTool(provider="deepseek", api_key="test-model-key")
    result = await tool.web_search("Python 3 features", max_results=3)
    assert result.startswith('<external_content source="web_search">')
    assert "https://www.python.org/" in result
    request = requests[0]
    assert str(request.url) == "https://api.deepseek.com/v1/tools/search"
    assert request.headers["Authorization"] == "Bearer test-model-key"
    assert json.loads(request.content) == {"query": "Python 3 features", "count": 3, "need_content": False}
    assert "test-model-key" not in result


@pytest.mark.asyncio
async def test_multiple_queries_and_empty_results(mock_search):
    requests, replies = mock_search
    replies.extend([(200, {"results": []}), (200, {"results": [{"title": "second"}]})])
    tool = BuiltinWebSearchTool(provider="deepseek", api_key="test-key")
    data = json.loads(await tool._search_fn(["first", "second"], max_results=2))
    assert data["first"] == {"results": []}
    assert data["second"]["results"][0]["title"] == "second"
    assert len(requests) == 2


@pytest.mark.asyncio
async def test_http_errors_propagate(mock_search):
    requests, replies = mock_search
    replies.append((402, {"error": {"message": "Insufficient balance"}}))
    tool = BuiltinWebSearchTool(provider="deepseek", api_key="test-key")
    with pytest.raises(httpx.HTTPStatusError) as exc:
        await tool.web_search("Python")
    assert exc.value.response.status_code == 402
    assert len(requests) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("query,count", [("", 5), ("   ", 5), ("x" * 129, 5), ("valid", 0), ("valid", 51)])
async def test_invalid_parameters_fail_before_network(mock_search, query, count):
    requests, _ = mock_search
    tool = BuiltinWebSearchTool(provider="deepseek", api_key="test-key")
    with pytest.raises(ValueError):
        await tool.web_search(query, max_results=count)
    assert requests == []
