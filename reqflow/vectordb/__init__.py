# -*- coding: utf-8 -*-
"""
@author: evelyn(2193436736@qq.com)
@description: Vector databases for RAG.

Base classes (VectorDb, Distance) are dependency-free.
Specific backends require their own extras:
    pip install reqflow[rag]           # basic + InMemoryVectorDb
    pip install reqflow[qdrant]        # + Qdrant
    pip install reqflow[chroma]        # + ChromaDB
    pip install reqflow[lancedb]       # + LanceDB
    pip install reqflow[pgvector]      # + pgvector
"""
from .base import VectorDb, Distance, SearchType
