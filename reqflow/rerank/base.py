# -*- coding: utf-8 -*-
"""
@author:evelyn(2193436736@qq.com)
@description: Base class for rerankers.
"""
from typing import List

from pydantic import BaseModel, ConfigDict
from reqflow.knowledge.document import Document


class Rerank(BaseModel):
    """Base class for rerankers"""

    model_config = ConfigDict(arbitrary_types_allowed=True, populate_by_name=True)

    def rerank(self, query: str, documents: List[Document]) -> List[Document]:
        raise NotImplementedError
