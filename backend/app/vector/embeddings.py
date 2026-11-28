import os

from google import genai
from google.genai import types


class GeminiEmbeddingService:
    """
    Google GenAI embedding service for M-CPA.

    Generates semantic vectors for:
    - Verified healthcare knowledge documents
    - User search queries
    """

    def __init__(self):
        api_key = os.getenv("GEMINI_API_KEY")

        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is missing. " "Please add it to backend/.env")

        self.model_name = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")

        self.client = genai.Client(api_key=api_key)

        print(
            f"Gemini Embedding ready | Model: {self.model_name}"
        )

    def embed_document(
        self,
        text: str,
        title: str | None = None
    ) -> list[float]:
        """
        Generate embedding for a verified knowledge document.
        """

        if not text or not text.strip():
            raise ValueError(
                "Document text cannot be empty."
            )

        config = types.EmbedContentConfig(
            task_type="RETRIEVAL_DOCUMENT",
            title=title
        )

        response = self.client.models.embed_content(
            model=self.model_name,
            contents=text.strip(),
            config=config
        )

        if not response.embeddings:
            raise RuntimeError(
                "Gemini did not return a document embedding."
            )

        return response.embeddings[0].values

    def embed_query(
        self,
        query: str
    ) -> list[float]:
        """
        Generate embedding for a user's semantic search query.
        """

        if not query or not query.strip():
            raise ValueError(
                "Query cannot be empty."
            )

        config = types.EmbedContentConfig(
            task_type="RETRIEVAL_QUERY"
        )

        response = self.client.models.embed_content(
            model=self.model_name,
            contents=query.strip(),
            config=config
        )

        if not response.embeddings:
            raise RuntimeError(
                "Gemini did not return a query embedding."
            )

        return response.embeddings[0].values


embedding_service = GeminiEmbeddingService()