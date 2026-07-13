"""
Creates all 8 DynamoDB tables for Phase 4 and seeds them with:
  - Plans   (product catalog: car, EV, home tiers)
  - Users   (4 demo users: Alice, Bob, Carol, David)
  - Policies (pre-existing policies for Alice, Bob, Carol)

Run order:
  upload_to_s3.py → ingest_pdf.py → index_to_pinecone.py → seed_dynamodb.py → streamlit run app.py

Tables created (prefix from DYNAMODB_TABLE_PREFIX env var, default: acme_):
  acme_plans, acme_users, acme_policies, acme_orders, acme_quotes,
  acme_claims, acme_conversations, acme_audit_log

Idempotent: skips table creation if table already exists.
Re-running seeds will overwrite existing items (put_item).
"""

import os
from datetime import date
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))

PREFIX = os.environ.get("DYNAMODB_TABLE_PREFIX", "acme_")
REGION = os.environ["AWS_REGION"]

dynamodb = boto3.resource(
    "dynamodb",
    region_name=REGION,
    aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
)
client = boto3.client(
    "dynamodb",
    region_name=REGION,
    aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
)

TODAY = date.today().isoformat()


# ---------------------------------------------------------------------------
# Table definitions
# ---------------------------------------------------------------------------

TABLE_DEFINITIONS = [
    {
        "TableName": f"{PREFIX}plans",
        "KeySchema": [{"AttributeName": "plan_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "plan_id",      "AttributeType": "S"},
            {"AttributeName": "product_type", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "product_type-index",
                "KeySchema": [{"AttributeName": "product_type", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
    {
        "TableName": f"{PREFIX}users",
        "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "user_id", "AttributeType": "S"},
        ],
    },
    {
        "TableName": f"{PREFIX}policies",
        "KeySchema": [{"AttributeName": "policy_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "policy_id", "AttributeType": "S"},
            {"AttributeName": "user_id",   "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "user_id-index",
                "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
    {
        "TableName": f"{PREFIX}orders",
        "KeySchema": [{"AttributeName": "order_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "order_id", "AttributeType": "S"},
            {"AttributeName": "user_id",  "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "user_id-index",
                "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
    {
        "TableName": f"{PREFIX}quotes",
        "KeySchema": [{"AttributeName": "quote_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "quote_id",     "AttributeType": "S"},
            {"AttributeName": "user_id",      "AttributeType": "S"},
            {"AttributeName": "reference_id", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "user_id-index",
                "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "reference_id-index",
                "KeySchema": [{"AttributeName": "reference_id", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
    },
    {
        "TableName": f"{PREFIX}claims",
        "KeySchema": [{"AttributeName": "claim_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "claim_id",  "AttributeType": "S"},
            {"AttributeName": "user_id",   "AttributeType": "S"},
            {"AttributeName": "policy_id", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "user_id-index",
                "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
            {
                "IndexName": "policy_id-index",
                "KeySchema": [{"AttributeName": "policy_id", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            },
        ],
    },
    {
        # Composite key: user_id (PK) + session_id (SK) -- one row per session
        "TableName": f"{PREFIX}conversations",
        "KeySchema": [
            {"AttributeName": "user_id",    "KeyType": "HASH"},
            {"AttributeName": "session_id", "KeyType": "RANGE"},
        ],
        "AttributeDefinitions": [
            {"AttributeName": "user_id",    "AttributeType": "S"},
            {"AttributeName": "session_id", "AttributeType": "S"},
        ],
    },
    {
        "TableName": f"{PREFIX}audit_log",
        "KeySchema": [{"AttributeName": "log_id", "KeyType": "HASH"}],
        "AttributeDefinitions": [
            {"AttributeName": "log_id",  "AttributeType": "S"},
            {"AttributeName": "user_id", "AttributeType": "S"},
        ],
        "GlobalSecondaryIndexes": [
            {
                "IndexName": "user_id-index",
                "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
            }
        ],
    },
]


# ---------------------------------------------------------------------------
# Table creation
# ---------------------------------------------------------------------------

def create_tables():
    for defn in TABLE_DEFINITIONS:
        table_name = defn["TableName"]
        try:
            kwargs = {
                "TableName":            table_name,
                "KeySchema":            defn["KeySchema"],
                "AttributeDefinitions": defn["AttributeDefinitions"],
                "BillingMode":          "PAY_PER_REQUEST",
            }
            if "GlobalSecondaryIndexes" in defn:
                kwargs["GlobalSecondaryIndexes"] = defn["GlobalSecondaryIndexes"]

            client.create_table(**kwargs)
            print(f"  Creating: {table_name}")
        except ClientError as e:
            if e.response["Error"]["Code"] == "ResourceInUseException":
                print(f"  Exists:   {table_name} (skipped)")
            else:
                raise

    # Wait for all tables to become ACTIVE before seeding
    print("\nWaiting for tables to become ACTIVE...")
    for defn in TABLE_DEFINITIONS:
        table_name = defn["TableName"]
        waiter = client.get_waiter("table_exists")
        waiter.wait(TableName=table_name)
        print(f"  Active: {table_name}")


# ---------------------------------------------------------------------------
# Seed data
# ---------------------------------------------------------------------------

def seed_plans():
    table = dynamodb.Table(f"{PREFIX}plans")
    plans = [
        {
            "plan_id":       "car_standard",
            "product_type":  "car",
            "tier":          "standard",
            "display_name":  "Car Insurance",
            "base_premium":  Decimal("67.50"),
            "features": {
                "liability_cover":       "Included",
                "collision_cover":       "Included",
                "comprehensive_cover":   "Included",
                "medical_payments":      "Up to £200",
                "courtesy_car":          "Included",
                "motor_legal_cover":     "Included",
                "protected_ncd":         "Optional add-on",
            },
            "active":      True,
            "created_at":  TODAY,
        },
        {
            "plan_id":       "car_plus",
            "product_type":  "car",
            "tier":          "plus",
            "display_name":  "Car Insurance Plus",
            "base_premium":  Decimal("89.00"),
            "features": {
                "liability_cover":       "Included",
                "collision_cover":       "Included",
                "comprehensive_cover":   "Included",
                "medical_payments":      "Up to £400",
                "courtesy_car":          "Included",
                "guaranteed_hire_car":   "Included",
                "motor_legal_cover":     "Included",
                "protected_ncd":         "Included",
            },
            "active":      True,
            "created_at":  TODAY,
        },
        {
            "plan_id":       "ev_standard",
            "product_type":  "ev",
            "tier":          "standard",
            "display_name":  "Electric Car Insurance",
            "base_premium":  Decimal("75.00"),
            "features": {
                "liability_cover":        "Included",
                "collision_cover":        "Included",
                "comprehensive_cover":    "Included",
                "battery_cover":          "Included",
                "charging_equipment":     "Home and portable",
                "cybersecurity":          "Included",
                "specialist_recovery":    "Flatbed towing",
                "medical_payments":       "Up to £200",
            },
            "active":      True,
            "created_at":  TODAY,
        },
        {
            "plan_id":       "home_essentials",
            "product_type":  "home",
            "tier":          "essentials",
            "display_name":  "Home Essentials",
            "base_premium":  Decimal("22.00"),
            "features": {
                "buildings_cover":          "Included",
                "contents_cover":           "Included",
                "alternative_accommodation": "Up to £25,000",
                "property_owner_liability":  "£1,000,000",
                "personal_liability":        "£2,000,000",
                "trace_and_access":          "Up to £2,500",
                "personal_possessions":      "Not included",
                "home_emergency":            "Optional add-on",
            },
            "active":      True,
            "created_at":  TODAY,
        },
        {
            "plan_id":       "home_insurance",
            "product_type":  "home",
            "tier":          "standard",
            "display_name":  "Home Insurance",
            "base_premium":  Decimal("32.00"),
            "features": {
                "buildings_cover":           "Included",
                "contents_cover":            "Included",
                "alternative_accommodation":  "Up to £50,000",
                "property_owner_liability":   "£2,000,000",
                "personal_liability":         "£2,000,000",
                "trace_and_access":           "Up to £5,000",
                "personal_possessions":       "Optional add-on",
                "home_emergency":             "Optional add-on",
                "family_legal_protection":    "Optional add-on",
            },
            "active":      True,
            "created_at":  TODAY,
        },
        {
            "plan_id":       "home_plus",
            "product_type":  "home",
            "tier":          "plus",
            "display_name":  "Home Plus",
            "base_premium":  Decimal("45.00"),
            "features": {
                "buildings_cover":           "Included",
                "contents_cover":            "Included",
                "alternative_accommodation":  "Up to buildings sum insured",
                "property_owner_liability":   "£5,000,000",
                "personal_liability":         "£5,000,000",
                "trace_and_access":           "Up to £10,000",
                "personal_possessions":       "Included (worldwide 60 days)",
                "home_emergency":             "Included",
                "family_legal_protection":    "Included",
                "accidental_damage":          "Included",
                "home_cyber_assistance":      "Included",
            },
            "active":      True,
            "created_at":  TODAY,
        },
    ]
    for plan in plans:
        table.put_item(Item=plan)
        print(f"  Plan: {plan['plan_id']} ({plan['display_name']})")


def seed_users():
    table = dynamodb.Table(f"{PREFIX}users")
    users = [
        {
            "user_id":     "user_001",
            "name":        "Alice Thompson",
            "email":       "alice.thompson@example.com",
            "phone":       "07700900001",
            "created_at":  "2024-03-10",
            "facts":       {},
        },
        {
            "user_id":     "user_002",
            "name":        "Bob Patel",
            "email":       "bob.patel@example.com",
            "phone":       "07700900002",
            "created_at":  "2024-07-22",
            "facts":       {},
        },
        {
            "user_id":     "user_003",
            "name":        "Carol Davies",
            "email":       "carol.davies@example.com",
            "phone":       "07700900003",
            "created_at":  "2023-11-05",
            "facts":       {},
        },
        {
            "user_id":     "user_004",
            "name":        "David Kim",
            "email":       "david.kim@example.com",
            "phone":       "07700900004",
            "created_at":  TODAY,
            "facts":       {},
        },
    ]
    for user in users:
        table.put_item(Item=user)
        print(f"  User: {user['user_id']} ({user['name']})")


def seed_policies():
    # Pre-existing policies -- created before the ordering system (source_order_id = LEGACY).
    # Alice: car_standard | Bob: home_essentials | Carol: car_standard + home_insurance
    # David: no policies (new customer)
    table = dynamodb.Table(f"{PREFIX}policies")
    policies = [
        {
            "policy_id":       "pol_001",
            "user_id":         "user_001",
            "plan_id":         "car_standard",
            "source_order_id": "LEGACY",
            "product_type":    "car",
            "start_date":      "2025-01-15",
            "status":          "active",
            "premium":         Decimal("87.50"),
            "endorsements":    {},
        },
        {
            "policy_id":       "pol_002",
            "user_id":         "user_002",
            "plan_id":         "home_essentials",
            "source_order_id": "LEGACY",
            "product_type":    "home",
            "start_date":      "2024-08-01",
            "status":          "active",
            "premium":         Decimal("22.00"),
            "endorsements":    {},
        },
        {
            "policy_id":       "pol_003",
            "user_id":         "user_003",
            "plan_id":         "car_standard",
            "source_order_id": "LEGACY",
            "product_type":    "car",
            "start_date":      "2024-02-20",
            "status":          "active",
            "premium":         Decimal("72.00"),
            "endorsements":    {},
        },
        {
            "policy_id":       "pol_004",
            "user_id":         "user_003",
            "plan_id":         "home_insurance",
            "source_order_id": "LEGACY",
            "product_type":    "home",
            "start_date":      "2024-02-20",
            "status":          "active",
            "premium":         Decimal("34.50"),
            "endorsements":    {},
        },
    ]
    for policy in policies:
        table.put_item(Item=policy)
        print(f"  Policy: {policy['policy_id']} ({policy['user_id']} / {policy['plan_id']})")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def seed():
    print("=== Creating tables ===")
    create_tables()

    print("\n=== Seeding plans ===")
    seed_plans()

    print("\n=== Seeding users ===")
    seed_users()

    print("\n=== Seeding policies ===")
    seed_policies()

    print(f"\nDone -- tables under prefix '{PREFIX}' in region '{REGION}'")


if __name__ == "__main__":
    seed()
