import os
from typing import Any

from app.vector.chroma_client import chroma_client
from app.vector.embeddings import embedding_service


class VectorSearchService:
    """
    M-CPA semantic search service.

    Fallback retrieval layer for verified,
    active healthcare knowledge.
    """

    def init(self):
        self.collection = chroma_client.get_collection()

        self.top_k = int(os.getenv("VECTOR_TOP_K", "3"))
        self.distance_threshold = float(
            os.getenv("VECTOR_DISTANCE_THRESHOLD", "0.35")
        )

        if self.top_k < 1:
            raise ValueError("VECTOR_TOP_K must be at least 1.")

        if not 0 < self.distance_threshold <= 2:
            raise ValueError(
                "VECTOR_DISTANCE_THRESHOLD must be between 0 and 2."
            )

        print("M-CPA Vector Search ready.")

    def add_document(
        self,
        document_id: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict:
        """
        Store only verified and active knowledge.
        """

        if not document_id:
            raise ValueError("document_id is required.")

        if not content or not content.strip():
            raise ValueError("content cannot be empty.")

        metadata = metadata or {}

        if metadata.get("verified") is not True:
            raise ValueError(
                "Only verified knowledge can be added."
            )

        if metadata.get("active") is not True:
            raise ValueError(
                "Only active knowledge can be added."
            )

        embedding = embedding_service.embed_document(
            text=content,
            title=metadata.get("title"),
        )

        self.collection.upsert(
            ids=[document_id],
            documents=[content.strip()],
            embeddings=[embedding],
            metadatas=[metadata],
        )

        return {
            "status": "success",
            "document_id": document_id,
            "message": "Verified active knowledge stored successfully.",
        }

    def search(
        self,
        query: str,
        top_k: int | None = None,
    ) -> dict:
        """
        Search for semantically similar verified,
        active knowledge documents.
        """

        if not query or not query.strip():
            return {
                "status": "not_found",
                "results": [],
                "reason": "Empty query.",
            }

        if not hasattr(self, "collection"):
            raise RuntimeError(
                "Vector Search is not initialized."
            )

        search_limit = top_k if top_k is not None else self.top_k

        if search_limit < 1:
            raise ValueError("top_k must be at least 1.")

        total_documents = self.collection.count()

        if total_documents == 0:
            return {
                "status": "not_found",
                "results": [],
                "reason": "Vector knowledge base is empty.",
            }

        query_embedding = embedding_service.embed_query(query)

        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=min(search_limit, total_documents),
            include=["documents", "metadatas", "distances"],
        )

        documents = results.get("documents", [[]])[0]
        metadatas = results.get("metadatas", [[]])[0]
        distances = results.get("distances", [[]])[0]
        ids = results.get("ids", [[]])[0]

        formatted_results = []

        for index, document in enumerate(documents):
            metadata = (
                metadatas[index]
                if index < len(metadatas) and metadatas[index]
                else {}
            )

            distance = (
                distances[index]
                if index < len(distances)
                else None
            )

            document_id = (
                ids[index]
                if index < len(ids)
                else None
            )
            if metadata.get("verified") is not True:
                continue

            if metadata.get("active") is not True:
                continue

            if distance is None:
                continue

            if distance > self.distance_threshold:
                continue

            formatted_results.append(
                {
                    "id": document_id,
                    "content": document,
                    "metadata": metadata,
                    "distance": round(float(distance), 4),
                }
            )

        if not formatted_results:
            return {
                "status": "not_found",
                "results": [],
                "reason": (
                    "No verified active semantic match "
                    "met the similarity threshold."
                ),
            }

        return {
            "status": "found",
            "results": formatted_results,
            "count": len(formatted_results),
        }


vector_search_service = VectorSearchService()
