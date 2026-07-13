"""
Generates Voyage embeddings for the 3 product knowledge chunks and writes
them back to S3. Run once after upload_to_s3.py, and again whenever chunk
content changes.

Only the 3 product chunks are embedded -- guardrails and examples are always
injected in full and do not need retrieval.
"""

import json
import os

import boto3
import voyageai
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))

RAG_CHUNK_IDS = ["greetings_general", "car_insurance", "electric_car_insurance"]
VOYAGE_MODEL = "voyage-3"
KB_KEY = "knowledge/knowledge_base.json"


def generate():
    voyage = voyageai.Client(api_key=os.environ["VOYAGE_API_KEY"])
    s3 = boto3.client(
        "s3",
        region_name=os.environ["AWS_REGION"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
    )
    bucket = os.environ["S3_BUCKET_NAME"]

    # One GET for the entire knowledge base
    body = s3.get_object(Bucket=bucket, Key=KB_KEY)["Body"].read()
    chunks = json.loads(body)

    for chunk in chunks:
        if chunk["id"] not in RAG_CHUNK_IDS:
            continue
        result = voyage.embed(
            [chunk["content"]],
            model=VOYAGE_MODEL,
            input_type="document",
        )
        chunk["embedding"] = result.embeddings[0]
        dims = len(result.embeddings[0])
        print(f"  Embedded: {chunk['id']} ({dims} dims)")

    # One PUT to write everything back
    s3.put_object(
        Bucket=bucket,
        Key=KB_KEY,
        Body=json.dumps(chunks, indent=2),
        ContentType="application/json",
    )
    print(f"\nDone -- embeddings written to s3://{bucket}/{KB_KEY}")


if __name__ == "__main__":
    generate()
