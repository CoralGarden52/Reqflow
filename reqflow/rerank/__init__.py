# -*- coding: utf-8 -*-
"""
@author: evelyn(2193436736@qq.com)
@description: Rerank module for document reranking.

Base class (Rerank) is dependency-free.
Specific providers (JinaRerank, ZhipuAIRerank, ...) may require additional
dependencies, but most use plain httpx (already in core).
"""
from reqflow.rerank.base import Rerank

__all__ = ["Rerank"]
