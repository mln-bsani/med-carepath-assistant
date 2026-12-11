from pathlib import Path
from dotenv import load_dotenv

# Load backend environment before importing Firebase or Gemini services.
env_path = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=env_path, override=False)

from app.core.firebase import get_firestore_client
from app.vector.init import initialize_vector_services


def sync_firestore_to_chroma(vector_service=None):
    """
    Synchronize verified and active Firestore knowledge into ChromaDB.

    Firestore remains the source of truth. Only records previously marked
    source="firestore" are eligible for stale-record cleanup.
    """

    service = vector_service or initialize_vector_services()
    db = get_firestore_client()

    firestore_docs = (
        db.collection("knowledge_base")
        .where("verified", "==", True)
        .where("active", "==", True)
        .stream()
    )

    eligible_ids = set()
    synced_count = 0
    skipped_count = 0

    # Upsert every eligible Firestore document first.
    # If an upsert fails, execution stops before stale records are deleted.
    for doc in firestore_docs:
        data = doc.to_dict() or {}
        eligible_ids.add(doc.id)

        content = data.get("content")
        if not isinstance(content, str) or not content.strip():
            skipped_count += 1
            print(f"SYNC SKIPPED: {doc.id} — missing or invalid content")
            continue

        title = data.get("title")
        category = data.get("category")

        metadata = {
            "title": title.strip() if isinstance(title, str) else "",
            "category": category.strip() if isinstance(category, str) else "",
            "verified": True,
            "active": True,
            "source": "firestore",
        }

        result = service.add_document(
            document_id=doc.id,
            content=content.strip(),
            metadata=metadata,
        )

        if isinstance(result, dict):
            if result.get("success") is False:
                raise RuntimeError(
                    f"ChromaDB upsert failed for Firestore document {doc.id}"
                )
            if result.get("status") not in (None, "success"):
                raise RuntimeError(
                    f"Unexpected upsert result for Firestore document {doc.id}"
                )

        synced_count += 1

    # Clean up only records managed by this Firestore sync.
    collection = service.collection
    existing = collection.get(
        where={"source": "firestore"},
        include=["metadatas"],
    )

    existing_ids = set(existing.get("ids", []))
    stale_ids = existing_ids - eligible_ids

    if stale_ids:
        collection.delete(ids=list(stale_ids))

    summary = {
        "status": "success",
        "firestore_eligible": len(eligible_ids),
        "synced": synced_count,
        "skipped": skipped_count,
        "stale_records_removed": len(stale_ids),
        "chromadb_managed_records": synced_count,
    }

    print("FIRESTORE → CHROMADB SYNC COMPLETE")
    for key, value in summary.items():
        print(f"{key.upper()}: {value}")

    return summary
