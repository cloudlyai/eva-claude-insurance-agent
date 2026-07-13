import json
import os

import boto3
from dotenv import load_dotenv

load_dotenv()

KB_KEY = "knowledge/knowledge_base.json"


def _fetch_knowledge():
    bucket = os.environ["S3_BUCKET_NAME"]
    s3 = boto3.client(
        "s3",
        region_name=os.environ["AWS_REGION"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
    )

    try:
        body = s3.get_object(Bucket=bucket, Key=KB_KEY)["Body"].read()
    except s3.exceptions.NoSuchKey:
        raise RuntimeError(
            f"s3://{bucket}/{KB_KEY} not found -- "
            "run scripts/upload_to_s3.py first"
        )

    chunks = json.loads(body)
    return {
        chunk["id"]: {
            "content":     chunk["content"],
            "description": chunk["description"],
            # "embedding" field removed -- Pinecone is now the embedding store
            # (Phase 3). Kept commented to show what was here in Phase 2.
            # "embedding": chunk.get("embedding"),
        }
        for chunk in chunks
    }


# Loaded once at import -- 1 S3 GET regardless of how many chunks exist
KNOWLEDGE = _fetch_knowledge()
