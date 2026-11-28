import os
from typing import Any
from dotenv import load_dotenv
load_dotenv()
from app.vector.chroma_client import chroma_client
from app.vector.embeddings import embedding_service

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    raise RuntimeError("GEMINI_API_KEY is missing. please check your .env file.")



class VectorSearchService:
    """
    M-CPA semantic search service.

    This is a fallback retrieval layer used when
    deterministic Firestore search returns NOT_FOUND.
    """

    def __init__(self):
        self.collection = chroma_client.get_collection()
        
        self.top_k = int(
            os.getenv("VECTOR_TOP_K", "3")
        )

        self.distance_threshold = float(
            os.getenv("VECTOR_DISTANCE_THRESHOLD", "0.35")
        )

    def add_document(
        self,
        document_id: str,
        content: str,
        metadata: dict[str, Any] | None = None
    ) -> dict:
        """
        Add or update a verified knowledge document
        in the M-CPA vector database.
        """

        if not document_id:
            raise ValueError(
                "document_id is required."
            )

        if not content or not content.strip():
            raise ValueError(
                "content cannot be empty."
            )

        metadata = metadata or {}

        # Healthcare safety:
        # Only verified knowledge should enter
        # the semantic fallback database.
        if metadata.get("verified") is not True:
            raise ValueError(
                "Only verified knowledge can be added "
                "to the M-CPA vector database."
            )

        title = metadata.get("title")

        embedding = (
            embedding_service.embed_document(
                text=content,
                title=title
            )
        )

        self.collection.upsert(
            ids=[document_id],
            documents=[content.strip()],
            embeddings=[embedding],
            metadatas=[metadata]
        )

        return {
            "status": "success",
            "document_id": document_id,
            "message": (
                "Verified knowledge stored successfully "
                "in ChromaDB."
            )
        }

    def search(
        self,
        query: str,
        top_k: int | None = None
    ) -> dict:
        """
        Perform semantic similarity search.

        Returns:
        - found
        - not_found
        """

        if not query or not query.strip():
            return {
                "status": "not_found",
                "results": [],
                "reason": "Empty query."
            }

        search_limit = top_k if top_k else 3

        total_documents = self.collection.count()

        if total_documents == 0:
            return {
                "status": "not_found",
                "results": [],
                "reason": (
                    "Vector knowledge base is empty."
                )
            }

        query_embedding = (
            embedding_service.embed_query(query)
        )

        results = self.collection.query(
            query_embeddings=[query_embedding],
            n_results=min(
                search_limit,
                total_documents
            ),
            include=[
                "documents",
                "metadatas",
                "distances"
            ]
        )

        documents = (
            results.get("documents", [[]])[0]
        )

        metadatas = (
            results.get("metadatas", [[]])[0]
        )

        distances = (
            results.get("distances", [[]])[0]
        )

        ids = (
            results.get("ids", [[]])[0]
        )

        formatted_results = []

        for index, document in enumerate(documents):
            metadata = (
                metadatas[index]
                if index < len(metadatas)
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
            
            # Final safety verification:
            # Ignore anything that is not explicitly verified.
            if metadata.get("verified") is not True:
                continue

            if distance is None:
                continue

            # Lower cosine distance = better semantic match.
            if distance > self.distance_threshold:
                continue

            formatted_results.append(
                {
                    "id": document_id,
                    "content": document,
                    "metadata": metadata,
                    "distance": round(
                        float(distance),
                        4
                    )
                }
            )

        if not formatted_results:
            return {
                "status": "not_found",
                "results": [],
                "reason": (
                    "No verified semantic match met "
                    "the similarity threshold."
                )
            }

        return {
            "status": "found",
            "results": formatted_results,
            "count": len(formatted_results)
        }

vector_search_service = VectorSearchService()
            