# -*- coding: utf-8 -*-
"""
@author: evelyn(2193436736@qq.com)
@description: Knowledge module: RAG knowledge base orchestration.

Base class (Knowledge) is dependency-free.
Integrations (LangChainKnowledge, LlamaIndexKnowledge) require their own libs.

For a complete RAG stack with vector DB:
    pip install reqflow[rag]                # basic RAG
    pip install reqflow[qdrant]             # + Qdrant
    pip install reqflow[chroma]             # + ChromaDB
    pip install reqflow[lancedb]            # + LanceDB
    pip install reqflow[pgvector]           # + pgvector
"""
from .base import Knowledge
from .langchain_knowledge import LangChainKnowledge
from .llamaindex_knowledge import LlamaIndexKnowledge
