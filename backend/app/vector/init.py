from pathlib import Path
from dotenv import load_dotenv


def initialize_vector_services():
    env_path = Path(__file__).resolve().parents[2] / ".env"
    load_dotenv(dotenv_path=env_path, override=False)

    from app.vector.chroma_client import chroma_client
    from app.vector.vector_search import vector_search_service

    # Gemini service is already initialized on import.
    chroma_client.init()

    # Initialize vector search.
    vector_search_service.init()

    print("M-CPA VECTOR SERVICES: READY")

    return vector_search_service
