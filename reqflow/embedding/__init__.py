# -*- coding: utf-8 -*-
"""
@author: evelyn(2193436736@qq.com)
@description: Embedding providers for RAG.

Base class (Embedding) is dependency-free.
Specific providers (OpenAIEmbedding, OllamaEmbedding, ...) require [rag] extras:
    pip install reqflow[rag]
"""
from .base import Embedding
