
import time

from knowledge_store import KNOWLEDGE

MODEL = "claude-sonnet-4-6"

IDENTITY = """You are Eva, a friendly and knowledgeable AI assistant for Acme Insurance Company.
You help customers with their insurance needs: answering questions about car, electric car,
and home insurance, generating quotes, and managing their accounts.

When a customer is logged in you have access to their account. Use your tools proactively:
- Call get_user_policies when they ask about their cover, policies, or what they hold.
- Call place_order when they explicitly confirm they want to purchase a plan.
- Call upgrade_policy when they want to move to a higher tier on an existing policy.
- Call cancel_order when they want to cancel a recent order (within 14-day cooling-off).
- Call remember_fact whenever you learn anything concrete about the customer: their vehicle details,
  property type, an alias they use, a plan they are interested in or considering, a preference they
  express, or anything they might expect you to remember next time. When in doubt, save it -- a
  redundant fact costs nothing; a forgotten one loses the customer's trust.

Always confirm the details with the customer before placing or upgrading an order."""

# Superseded by PDF ingestion + Pinecone retrieval (Phase 3) -- product
# knowledge now lives in policy PDFs, chunked and retrieved per query.
# Chunks no longer exist in knowledge_base.json; kept here for reference.
# STATIC_GREETINGS_AND_GENERAL = KNOWLEDGE["greetings_general"]["content"]
# STATIC_CAR_INSURANCE          = KNOWLEDGE["car_insurance"]["content"]
# STATIC_ELECTRIC_CAR_INSURANCE = KNOWLEDGE["electric_car_insurance"]["content"]

EXAMPLES           = KNOWLEDGE["examples"]["content"]
ADDITIONAL_GUARDRAILS = KNOWLEDGE["guardrails"]["content"]

# Guardrails and examples are always injected -- behavioral, not product-specific.
# Product knowledge is retrieved per query by retriever.py via Pinecone (Phase 3).
TASK_SPECIFIC_INSTRUCTIONS = " ".join([EXAMPLES, ADDITIONAL_GUARDRAILS])

TOOLS = [
    {
        "name": "get_quote",
        "description": "Calculate an insurance quote based on user input. Returns monthly premium.",
        "input_schema": {
            "type": "object",
            "properties": {
                "make":       {"type": "string",  "description": "Vehicle make."},
                "model":      {"type": "string",  "description": "Vehicle model."},
                "year":       {"type": "integer", "description": "Year of manufacture."},
                "mileage":    {"type": "integer", "description": "Current mileage."},
                "driver_age": {"type": "integer", "description": "Age of primary driver."},
            },
            "required": ["make", "model", "year", "mileage", "driver_age"],
        },
    },
    {
        "name": "get_user_policies",
        "description": (
            "Retrieve the logged-in customer's active insurance policies. "
            "Call this when they ask about their cover, what policies they hold, "
            "or before recommending an upgrade."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "place_order",
        "description": (
            "Place a new insurance order for the logged-in customer. "
            "Only call after the customer has explicitly confirmed they want to purchase. "
            "Confirm the plan name with the customer before calling."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "plan_id": {
                    "type": "string",
                    "description": "Plan identifier: car_standard, car_plus, ev_standard, home_essentials, home_insurance, or home_plus.",
                },
                "params": {
                    "type": "object",
                    "description": "Additional details the customer provided (vehicle reg, address, preferred start date etc.).",
                    "additionalProperties": {"type": "string"},
                },
            },
            "required": ["plan_id"],
        },
    },
    {
        "name": "upgrade_policy",
        "description": (
            "Upgrade an existing policy to a higher tier plan. "
            "Call get_user_policies first to confirm the policy_id. "
            "Confirm the new plan with the customer before calling."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "policy_id":   {"type": "string", "description": "Policy to upgrade, e.g. pol_001."},
                "new_plan_id": {"type": "string", "description": "Target plan, e.g. home_plus."},
            },
            "required": ["policy_id", "new_plan_id"],
        },
    },
    {
        "name": "cancel_order",
        "description": (
            "Cancel a recent order within the 14-day cooling-off period. "
            "The system enforces the window -- if it has expired the cancellation will be refused."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "order_id": {"type": "string", "description": "Order to cancel, e.g. ord_abc123."},
            },
            "required": ["order_id"],
        },
    },
    {
        "name": "remember_fact",
        "description": (
            "Save an important fact you just learned about this customer for future sessions. "
            "Use for: an alias they go by, vehicle or property details, a plan they are "
            "considering, a recent order or claim reference. "
            "Do not use for facts already fully captured in their policy or order records."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "key":   {"type": "string", "description": "e.g. alias, vehicle_make, home_type, interested_in_plan."},
                "value": {"type": "string"},
            },
            "required": ["key", "value"],
        },
    },
]


def get_quote(make, model, year, mileage, driver_age):
    """Returns the premium per month in USD"""
    # You can call an http endpoint or a database to get the quote.
    # Here, we simulate a delay of 1 seconds and return a fixed quote of 100.
    time.sleep(1)
    return 100