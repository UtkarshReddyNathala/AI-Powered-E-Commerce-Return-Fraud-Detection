"""The return-policy search (the RAG part of the Policy agent).

RAG steps used here:
1. Load the newest return-policy sections from PostgreSQL as Documents.
2. Turn them into embeddings (Gemini, through Bifrost).
3. Store them in the Qdrant vector database.
4. Create a retriever that finds the sections closest to a question.
"""

from __future__ import annotations

import structlog
from langchain_core.documents import Document
from langchain_openai import OpenAIEmbeddings
from langchain_qdrant import QdrantVectorStore
from qdrant_client import QdrantClient

from pipeline.models_config import model
from pipeline.settings import get_settings

log = structlog.get_logger()
COLLECTION_NAME = "policy_docs"


def get_embeddings() -> OpenAIEmbeddings:
    """The embedding model (Gemini Embedding, through Bifrost)."""
    settings = get_settings()
    embeddings = OpenAIEmbeddings(
        model=model("embed"),
        base_url=f"{settings.bifrost_url}/v1",
        api_key="bifrost",
        # Gemini is not an OpenAI model, so we skip OpenAI's own token counting.
        check_embedding_ctx_length=False,
    )
    return embeddings


async def reembed() -> dict:
    """Rebuild the policy search index from the newest policy version.

    This runs when an admin saves a new policy in the dashboard.
    """
    from pipeline import db

    rows = await db.fetchall(
        "SELECT id::text, version, slug, title, body FROM policy_docs "
        "WHERE active = true ORDER BY version DESC, slug"
    )
    if not rows:
        return {"embedded": 0}

    # Only the highest version is the policy "in force".
    newest_version = max(row["version"] for row in rows)
    live_rows = [row for row in rows if row["version"] == newest_version]

    # 1. Each policy section becomes one Document.
    docs = [
        Document(
            page_content=f"{row['title']}\n{row['body']}",
            metadata={
                "policy_version": row["version"],
                "slug": row["slug"],
                "title": row["title"],
                "body": row["body"],
            },
        )
        for row in live_rows
    ]
    print(f"Loaded {len(docs)} policy sections.")

    # 2 and 3. Create the embeddings and store them in Qdrant.
    # force_recreate=True deletes the old collection first, so only the new policy is stored.
    vectorstore = QdrantVectorStore.from_documents(
        documents=docs,
        embedding=get_embeddings(),
        url=get_settings().qdrant_url,
        collection_name=COLLECTION_NAME,
        force_recreate=True,
    )
    print("Vector database count:", vectorstore.client.count(COLLECTION_NAME).count)

    await db.execute(
        "UPDATE policy_docs SET embedded_at = now() WHERE version = %(v)s",
        {"v": newest_version},
    )
    log.info("policy_index.reembed", version=newest_version, chunks=len(docs))
    return {"embedded": len(docs), "policy_version": newest_version}


def get_retriever(k: int = 3):
    """Create a retriever that returns the top k policy sections for a question.
    Returns None if the policy has not been embedded yet.
    """
    client = QdrantClient(url=get_settings().qdrant_url)
    if not client.collection_exists(COLLECTION_NAME):
        return None

    vectorstore = QdrantVectorStore(
        client=client,
        collection_name=COLLECTION_NAME,
        embedding=get_embeddings(),
    )
    retriever = vectorstore.as_retriever(
        search_kwargs={"k": k}
    )
    return retriever


def retrieve(query: str, k: int = 3) -> tuple[list[dict], int | None]:
    """Find the policy sections closest to a question.

    Returns the sections and the policy version they come from.
    """
    retriever = get_retriever(k)
    if retriever is None:
        return [], None

    retrieved_docs = retriever.invoke(query)

    sections = [
        {
            "slug": doc.metadata["slug"],
            "title": doc.metadata["title"],
            "body": doc.metadata["body"],
        }
        for doc in retrieved_docs
    ]
    version = retrieved_docs[0].metadata["policy_version"] if retrieved_docs else None
    return sections, version


if __name__ == "__main__":
    import asyncio

    from pipeline import db

    async def main():
        """Rebuild the index, then try one sample search (make reembed-policy)."""
        await db.start()
        print(await reembed())

        query = "item returned 40 days after delivery"
        sections, version = retrieve(query)
        print("Policy version:", version)
        for i, section in enumerate(sections, 1):
            print("\n" + "=" * 60)
            print(f"SECTION {i}: {section['slug']}")
            print("=" * 60)
            print(section["body"])
        await db.stop()

    asyncio.run(main())
