import os

import voyageai
from dotenv import load_dotenv
from pinecone import Pinecone

load_dotenv()

_voyage = voyageai.Client(api_key=os.environ["VOYAGE_API_KEY"])
_MODEL = "voyage-3"

_pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
_index = _pc.Index(os.environ["PINECONE_INDEX_NAME"])

# -- Phase 2 numpy implementation (superseded by Pinecone in Phase 3) -------
# import numpy as np
# from knowledge_store import KNOWLEDGE
# _RAG_CHUNK_IDS = ["greetings_general", "car_insurance", "electric_car_insurance"]
#
# def _cosine_similarity(a, b):
#     a, b = np.array(a), np.array(b)
#     return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))
#
# def get_relevant_chunks(query: str, top_k: int = 2) -> str:
#     result = _voyage.embed([query], model=_MODEL, input_type="query")
#     query_embedding = result.embeddings[0]
#     scores = []
#     for chunk_id in _RAG_CHUNK_IDS:
#         chunk = KNOWLEDGE[chunk_id]
#         if chunk["embedding"] is None:
#             raise RuntimeError(f"Chunk '{chunk_id}' has no embedding -- "
#                                "run scripts/generate_embeddings.py first")
#         sim = _cosine_similarity(query_embedding, chunk["embedding"])
#         scores.append((sim, chunk["content"]))
#     scores.sort(reverse=True)
#     return " ".join(content for _, content in scores[:top_k])
# ---------------------------------------------------------------------------


def get_relevant_chunks(query: str, top_k: int = 3) -> str:
    result = _voyage.embed([query], model=_MODEL, input_type="query")
    query_embedding = result.embeddings[0]

    response = _index.query(
        vector=query_embedding,
        top_k=top_k,
        include_metadata=True,
    )

    print(f"\n[RAG] Query: \"{query}\"")
    for i, match in enumerate(response.matches, 1):
        m = match.metadata
        print(f"  {i}. {match.id} | score={match.score:.3f} | {m.get('source_doc','?')} | {m.get('description','')}")

    return " ".join(match.metadata["content"] for match in response.matches)
