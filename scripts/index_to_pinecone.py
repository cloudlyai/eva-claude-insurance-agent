"""
Embeds all retrievable chunks via Voyage and upserts them to Pinecone.
Supersedes generate_embeddings.py -- Pinecone is now the embedding store,
S3 knowledge_base.json is content only (no embedding vectors).

Run order: upload_to_s3.py → ingest_pdf.py → index_to_pinecone.py

On each run this script:
  1. Reads all chunks from knowledge_base.json in S3
  2. Skips always-inject chunks (examples, guardrails) -- not retrieved, not embedded
  3. Embeds each retrievable chunk via Voyage (input_type="document")
  4. Upserts to Pinecone with metadata: id, content, description, source_doc
  5. Strips any stale embedding fields from knowledge_base.json and writes it back
"""

import json
import os

import boto3
import voyageai
from dotenv import load_dotenv
from pinecone import Pinecone

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))

VOYAGE_MODEL = "voyage-3"
KB_KEY = "knowledge/knowledge_base.json"

# Always-inject chunks -- never embedded, never retrieved via Pinecone
ALWAYS_INJECT_IDS = {"examples", "guardrails"}


def index():
    bucket = os.environ["S3_BUCKET_NAME"]

    s3 = boto3.client(
        "s3",
        region_name=os.environ["AWS_REGION"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
    )
    voyage = voyageai.Client(api_key=os.environ["VOYAGE_API_KEY"])
    pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
    index = pc.Index(os.environ["PINECONE_INDEX_NAME"])

    # Load all chunks from S3
    body = s3.get_object(Bucket=bucket, Key=KB_KEY)["Body"].read()
    all_chunks = json.loads(body)

    retrievable = [c for c in all_chunks if c["id"] not in ALWAYS_INJECT_IDS]
    print(f"Chunks to embed and index: {len(retrievable)}")
    print(f"Skipped (always-inject):   {[c['id'] for c in all_chunks if c['id'] in ALWAYS_INJECT_IDS]}")

    # Embed in batches of 8 -- free tier Voyage limit is 3 RPM / 10K TPM.
    # Sleep 21s between batches to stay within 3 RPM.
    import time
    batch_size = 8
    vectors = []
    for i in range(0, len(retrievable), batch_size):
        batch = retrievable[i:i + batch_size]
        contents = [c["content"] for c in batch]
        if i > 0:
            print(f"  (waiting 21s for Voyage rate limit...)")
            time.sleep(21)
        result = voyage.embed(contents, model=VOYAGE_MODEL, input_type="document")

        for chunk, embedding in zip(batch, result.embeddings):
            vectors.append({
                "id": chunk["id"],
                "values": embedding,
                "metadata": {
                    "content":     chunk["content"],
                    "description": chunk["description"],
                    "source_doc":  chunk.get("source_doc", "knowledge_base"),
                },
            })
            print(f"  Embedded: {chunk['id']} ({len(chunk['content'].split())} words)")

    # Upsert all vectors to Pinecone
    if vectors:
        index.upsert(vectors=vectors)
        print(f"\nUpserted {len(vectors)} vectors to Pinecone index '{os.environ['PINECONE_INDEX_NAME']}'")

    # Strip stale embedding fields from knowledge_base.json -- Pinecone is
    # now the embedding store; keeping vectors in S3 would be misleading
    cleaned = []
    for chunk in all_chunks:
        c = {k: v for k, v in chunk.items() if k != "embedding"}
        cleaned.append(c)

    s3.put_object(
        Bucket=bucket,
        Key=KB_KEY,
        Body=json.dumps(cleaned, indent=2),
        ContentType="application/json",
    )
    print(f"Stripped embedding fields from knowledge_base.json in S3")


if __name__ == "__main__":
    index()
