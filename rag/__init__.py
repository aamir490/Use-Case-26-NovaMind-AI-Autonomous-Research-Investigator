"""NovaMind Phase 2A Bedrock Knowledge Bases retrieval contracts."""

from rag.client import BedrockRetrieveClient
from rag.models import (
    BedrockRetrievalRequest,
    CitationReference,
    RetrievalQuery,
    RetrievalResultSet,
    RetrievalStatus,
    TrustedAccessContext,
)
from rag.service import BedrockRetrievalRequestBuilder, KnowledgeBaseRetriever

__all__ = [
    "CitationReference",
    "BedrockRetrievalRequest",
    "BedrockRetrievalRequestBuilder",
    "BedrockRetrieveClient",
    "KnowledgeBaseRetriever",
    "RetrievalQuery",
    "RetrievalResultSet",
    "RetrievalStatus",
    "TrustedAccessContext",
]
