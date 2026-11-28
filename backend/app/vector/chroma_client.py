import os

import chromadb
from chromadb.api.models.Collection import Collection


class ChromaClient:
    """
    M-CPA ChromaDB connection manager.

    Responsibilities:
    - Create persistent ChromaDB connection
    - Create or retrieve the M-CPA knowledge collection
    """

    COLLECTION_NAME = "m_cpa_knowledge_base"

    def init(self):
        persist_directory = os.getenv(
            "CHROMADB_PERSIST_DIR",
            "./data/chromadb"
        )

        self.client = chromadb.PersistentClient(
            path=persist_directory
        )

        self.collection: Collection = (
            self.client.get_or_create_collection(
                name=self.COLLECTION_NAME,
                metadata={
                    "description": (
                        "Med CarePath Assistant verified "
                        "semantic knowledge base"
                    ),
                    "hnsw:space": "cosine"
                }
            )
        )

        print(
            f"ChromaDB ready | Collection: {self.COLLECTION_NAME}"
        )

    def get_collection(self) -> Collection:
        """
        Return the active M-CPA ChromaDB collection.
        """

        return self.collection

chroma_client = ChromaClient()