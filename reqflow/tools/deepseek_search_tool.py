"""DeepSeek's official web search API, authenticated with DEEPSEEK_API_KEY.

API reference: https://api-docs.deepseek.com/api/search/
"""
import json
import os
from typing import List, Optional, Union

import httpx

from reqflow.tools.base import Tool


DEEPSEEK_SEARCH_URL = "https://api.deepseek.com/v1/tools/search"


class DeepSeekSearchTool(Tool):
    """Search live web content using the same key as DeepSeek model calls."""

    def __init__(self, api_key: Optional[str] = None, timeout: int = 60):
        super().__init__(name="deepseek_search")
        self.api_key = api_key or os.getenv("DEEPSEEK_API_KEY")
        if not self.api_key:
            raise ValueError("DeepSeek search requires DEEPSEEK_API_KEY or api_key=...")
        self.timeout = timeout
        self.register(self.deepseek_search, concurrency_safe=True, is_read_only=True)

    async def deepseek_search(self, queries: Union[str, List[str]], max_results: int = 5) -> str:
        """Search one or more queries, returning titles, URLs and summaries.

        Queries must contain 1 to 128 Unicode characters. Each query returns
        between 1 and 50 results, controlled by max_results.
        """
        if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= 50:
            raise ValueError("DeepSeek search max_results must be an integer between 1 and 50")
        batch = [queries] if isinstance(queries, str) else queries
        if not isinstance(batch, list) or not batch:
            raise ValueError("DeepSeek search requires a query or a non-empty list of queries")
        for query in batch:
            if not isinstance(query, str) or not query.strip() or not 1 <= len(query) <= 128:
                raise ValueError("DeepSeek search queries must contain 1 to 128 non-blank characters")

        results = {}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for query in batch:
                response = await client.post(
                    DEEPSEEK_SEARCH_URL,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={"query": query, "count": max_results, "need_content": False},
                )
                response.raise_for_status()
                results[query] = response.json()
        payload = results[queries] if isinstance(queries, str) else results
        return json.dumps(payload, ensure_ascii=False)
