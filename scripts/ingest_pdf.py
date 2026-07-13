"""
Ingests policy PDFs from S3, chunks them by section heading, and appends
the resulting chunks to knowledge_base.json.

Run order: upload_to_s3.py → ingest_pdf.py → index_to_pinecone.py

On each run this script:
  1. Reads knowledge_base.json from S3
  2. Keeps only always-inject chunks (examples, guardrails) -- drops any
     stale product chunks that are now superseded by PDFs
  3. Downloads each whitelisted PDF from S3, chunks it by section
  4. Appends PDF chunks and writes knowledge_base.json back to S3
"""

import io
import json
import os
import re
from datetime import date

import boto3
from dotenv import load_dotenv
from pypdf import PdfReader

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))

# Only these PDFs are ingested -- deliberate whitelist, not auto-discover
PDF_FILES = [
    "acme_car_policy.pdf",
    "acme_master_home_insurance_policy_booklet.pdf",
]

# These chunk IDs are always-inject and must never be dropped or embedded
ALWAYS_INJECT_IDS = {"examples", "guardrails"}

# Short prefix per source doc -- used in chunk ID generation
DOC_PREFIX = {
    "acme_car_policy.pdf": "car",
    "acme_master_home_insurance_policy_booklet.pdf": "home_master",
}

KB_KEY = "knowledge/knowledge_base.json"


# ---------------------------------------------------------------------------
# Heading detection -- 4 patterns
# ---------------------------------------------------------------------------

def _is_running_header(line: str) -> bool:
    # Strips per-page boilerplate found in master home policy
    return "Fictitious portfolio document" in line


def _is_heading(line: str) -> bool:
    if not line:
        return False
    # Pattern 4: numbered section -- "1. Title" or "10. Long Title"
    if re.match(r'^\d+\.\s+[A-Z]', line):
        return True
    # Pattern 2: SECTION N: prefix
    if re.match(r'^SECTION\s+\d+', line, re.IGNORECASE):
        return True
    # Pattern 1: ALL CAPS line (at least 3 words, predominantly uppercase)
    words = line.split()
    if (len(words) >= 3
            and all(w.isupper() or not w.isalpha() for w in words)
            and any(w.isalpha() for w in words)):
        return True
    # Pattern 3: FAQ question ending with ? (not too long to be body text)
    if line.endswith('?') and len(line) < 150:
        return True
    return False


def _make_id(source_doc: str, heading: str) -> str:
    prefix = DOC_PREFIX.get(source_doc, source_doc.split(".")[0])
    slug = re.sub(r'[^a-zA-Z0-9\s]', '', heading)
    slug = re.sub(r'\s+', '_', slug.strip().lower())[:50].rstrip('_')
    return f"{prefix}_{slug}"


# ---------------------------------------------------------------------------
# PDF chunking
# ---------------------------------------------------------------------------

def _chunk_pdf(pdf_bytes: bytes, source_doc: str) -> list:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    today = date.today().isoformat()

    # Skip page 0 (cover/title page), strip running headers from remainder
    lines = []
    for page in reader.pages[1:]:
        raw = page.extract_text() or ""
        for line in raw.split("\n"):
            stripped = line.strip()
            if stripped and not _is_running_header(stripped):
                lines.append(stripped)
        lines.append("")  # paragraph separator between pages

    # Walk lines, split at headings
    raw_chunks = []
    current_heading = None
    current_body = []

    for line in lines:
        if _is_heading(line):
            if current_heading is not None:
                raw_chunks.append((current_heading, " ".join(current_body).strip()))
            current_heading = line
            current_body = []
        else:
            if line:
                current_body.append(line)

    if current_heading and current_body:
        raw_chunks.append((current_heading, " ".join(current_body).strip()))

    # Post-process: merge thin chunks, split fat chunks
    merged = []
    for heading, content in raw_chunks:
        if not content:
            continue
        if len(content.split()) < 50 and merged:
            # Merge into previous chunk -- too thin to be a useful retrieval unit
            merged[-1]["content"] += " " + content
        else:
            merged.append({
                "id":          _make_id(source_doc, heading),
                "description": heading,
                "content":     content,
                "source_doc":  source_doc,
                "version":     "1.0",
                "updated_at":  today,
            })

    final = []
    for chunk in merged:
        words = len(chunk["content"].split())
        if words <= 500:
            final.append(chunk)
        else:
            # Split at double-newline paragraph boundaries
            paragraphs = [p.strip() for p in chunk["content"].split("  ") if p.strip()]
            part, buf, buf_words = 1, [], 0
            for para in paragraphs:
                pw = len(para.split())
                if buf_words + pw > 500 and buf:
                    sub = dict(chunk)
                    sub["id"] = f"{chunk['id']}_part{part}"
                    sub["content"] = " ".join(buf)
                    final.append(sub)
                    part += 1
                    buf, buf_words = [para], pw
                else:
                    buf.append(para)
                    buf_words += pw
            if buf:
                sub = dict(chunk)
                sub["id"] = f"{chunk['id']}_part{part}" if part > 1 else chunk["id"]
                sub["content"] = " ".join(buf)
                final.append(sub)

    return final


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def ingest():
    bucket = os.environ["S3_BUCKET_NAME"]
    s3 = boto3.client(
        "s3",
        region_name=os.environ["AWS_REGION"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
    )

    # Load existing knowledge_base.json -- keep only always-inject chunks
    body = s3.get_object(Bucket=bucket, Key=KB_KEY)["Body"].read()
    existing = json.loads(body)
    kept = [c for c in existing if c["id"] in ALWAYS_INJECT_IDS]
    dropped = [c["id"] for c in existing if c["id"] not in ALWAYS_INJECT_IDS]
    if dropped:
        print(f"  Dropping stale product chunks: {dropped}")

    # Process each whitelisted PDF
    pdf_chunks = []
    for pdf_name in PDF_FILES:
        key = f"knowledge/{pdf_name}"
        print(f"\nIngesting {pdf_name}...")
        pdf_bytes = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        chunks = _chunk_pdf(pdf_bytes, pdf_name)
        for c in chunks:
            print(f"  Chunk: {c['id']} ({len(c['content'].split())} words)")
        pdf_chunks.extend(chunks)
        print(f"  {len(chunks)} chunks from {pdf_name}")

    # Write back: always-inject chunks first, then PDF chunks
    updated = kept + pdf_chunks
    s3.put_object(
        Bucket=bucket,
        Key=KB_KEY,
        Body=json.dumps(updated, indent=2),
        ContentType="application/json",
    )
    print(f"\nDone -- {len(updated)} total chunks written to s3://{bucket}/{KB_KEY}")
    print(f"  Always-inject (not embedded): {[c['id'] for c in kept]}")
    print(f"  PDF chunks (will be embedded): {len(pdf_chunks)}")


if __name__ == "__main__":
    ingest()
