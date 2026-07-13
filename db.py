"""
db.py -- DynamoDB client for Eva (Phase 4).

All DynamoDB reads and writes go through here.
Nothing else in the app touches DynamoDB directly.

Public API
----------
User:
    get_user(user_id)                                              -> dict

Session:
    get_or_create_session(user_id)                                 -> dict
    compression_checkpoint(user_id, session_id, all_msgs, summary) -> str (new summary)
    durability_checkpoint(user_id, session_id, summary, recent)

Tool backends (one per Claude tool):
    get_user_policies(user_id)                                     -> list
    place_order(user_id, session_id, plan_id, params)              -> dict
    upgrade_policy(user_id, session_id, policy_id, new_plan_id)   -> dict
    cancel_order(user_id, session_id, order_id)                    -> dict
    remember_fact(user_id, key, value)
"""

import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

PREFIX  = os.environ.get("DYNAMODB_TABLE_PREFIX", "acme_")
REGION  = os.environ["AWS_REGION"]

SESSION_GAP_HOURS     = int(os.environ.get("SESSION_GAP_HOURS", "2"))
COMPRESSION_THRESHOLD = int(os.environ.get("COMPRESSION_THRESHOLD", "5"))
COMPRESSION_KEEP_RAW  = 2   # messages kept uncompressed after each compression write

_dynamo    = boto3.resource(
    "dynamodb",
    region_name=REGION,
    aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
)
_anthropic = Anthropic()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _t(name: str):
    return _dynamo.Table(f"{PREFIX}{name}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_session_id() -> str:
    # Timestamp prefix keeps DynamoDB SK sort order == chronological order.
    # ScanIndexForward=False then gives the most recent session with Limit=1.
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"sess_{ts}_{uuid.uuid4().hex[:8]}"


def _new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


def _decimal_to_float(obj):
    """Recursively convert Decimal to float for JSON-safe output."""
    if isinstance(obj, list):
        return [_decimal_to_float(i) for i in obj]
    if isinstance(obj, dict):
        return {k: _decimal_to_float(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        return float(obj)
    return obj


def _serialize_messages(messages: list) -> list:
    """
    Convert any Anthropic SDK content blocks (ToolUseBlock etc.) to plain dicts
    before writing to DynamoDB. String content passes through unchanged.
    """
    result = []
    for m in messages:
        content = m["content"]
        if isinstance(content, list):
            blocks = []
            for block in content:
                if isinstance(block, dict):
                    blocks.append(block)
                else:
                    # Pydantic SDK model -- serialize to dict
                    try:
                        blocks.append(block.model_dump())
                    except AttributeError:
                        blocks.append({"type": "unknown", "text": str(block)})
            result.append({"role": m["role"], "content": blocks})
        else:
            result.append({"role": m["role"], "content": content})
    return result


def _format_for_compression(messages: list) -> str:
    """Flatten messages to plain text for Haiku summarisation."""
    lines = []
    for m in messages:
        role    = m["role"].upper()
        content = m["content"]
        if isinstance(content, str):
            lines.append(f"{role}: {content}")
        elif isinstance(content, list):
            for block in content:
                b = block if isinstance(block, dict) else (block.model_dump() if hasattr(block, "model_dump") else {})
                btype = b.get("type", "")
                if btype == "tool_use":
                    lines.append(f"{role}: [called tool: {b.get('name')}]")
                elif btype == "tool_result":
                    snippet = str(b.get("content", ""))[:120]
                    lines.append(f"{role}: [tool result: {snippet}]")
                elif btype == "text":
                    lines.append(f"{role}: {b.get('text', '')}")
                else:
                    lines.append(f"{role}: [tool interaction]")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Internal -- compression (calls Claude Haiku, not Sonnet)
# ---------------------------------------------------------------------------

def _compress(prior_summary: str, messages: list) -> str:
    body = _format_for_compression(messages)
    if prior_summary:
        body = f"Prior summary:\n{prior_summary}\n\nNew turns:\n{body}"

    resp = _anthropic.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=512,
        system=(
            "Summarise this insurance support conversation concisely. "
            "Capture: what policies or plans the user holds, what they asked or decided, "
            "any facts they shared (vehicle, property, alias, contact preferences). "
            "Do not invent details not present in the conversation."
        ),
        messages=[{"role": "user", "content": body}],
    )
    return resp.content[0].text


# ---------------------------------------------------------------------------
# Internal -- audit log
# ---------------------------------------------------------------------------

def _write_audit(user_id: str, session_id: str, action: str, details: dict):
    _t("audit_log").put_item(Item={
        "log_id":     _new_id("log_"),
        "user_id":    user_id,
        "session_id": session_id,
        "action":     action,
        "timestamp":  _now(),
        "details":    details,
    })


# ---------------------------------------------------------------------------
# User
# ---------------------------------------------------------------------------

def get_user(user_id: str) -> dict:
    resp = _t("users").get_item(Key={"user_id": user_id})
    return _decimal_to_float(resp.get("Item", {}))


# ---------------------------------------------------------------------------
# Session management
# ---------------------------------------------------------------------------

def _get_latest_session(user_id: str) -> dict | None:
    resp = _t("conversations").query(
        KeyConditionExpression=Key("user_id").eq(user_id),
        ScanIndexForward=False,
        Limit=1,
    )
    items = resp.get("Items", [])
    return items[0] if items else None


def _create_session_record(user_id: str) -> str:
    session_id = _new_session_id()
    _t("conversations").put_item(Item={
        "user_id":        user_id,
        "session_id":     session_id,
        "messages":       [],
        "summary":        None,
        "started_at":     _now(),
        "last_active_at": _now(),
    })
    return session_id


def get_or_create_session(user_id: str) -> dict:
    """
    Called when a user selects their name in the Streamlit sidebar.

    Session detection is by TIME GAP (last_active_at), not message count.
    Message count only determines whether the expired session gets compressed
    before it is archived.

    Returns:
        session_id       -- use for all checkpoint writes this session
        prior_context    -- compressed summary to inject before conversation starts
        prior_messages   -- recent raw messages from prior session (if short, no compression)
        is_new           -- True when a new session was created
        current_messages -- existing messages to restore (resume path only)
    """
    last = _get_latest_session(user_id)

    # New user -- no sessions exist yet
    if last is None:
        return {
            "session_id":       _create_session_record(user_id),
            "prior_context":    "",
            "prior_messages":   [],
            "is_new":           True,
            "current_messages": [],
            "current_summary":  "",
        }

    # Parse last_active_at (guard against both tz-aware and naive ISO strings)
    last_active = datetime.fromisoformat(last["last_active_at"])
    if last_active.tzinfo is None:
        last_active = last_active.replace(tzinfo=timezone.utc)
    gap = datetime.now(timezone.utc) - last_active

    # Resume -- session still within gap threshold
    if gap < timedelta(hours=SESSION_GAP_HOURS):
        _t("conversations").update_item(
            Key={"user_id": user_id, "session_id": last["session_id"]},
            UpdateExpression="SET last_active_at = :t",
            ExpressionAttributeValues={":t": _now()},
        )
        return {
            "session_id":       last["session_id"],
            "prior_context":    "",
            "prior_messages":   [],
            "is_new":           False,
            "current_messages": last.get("messages", []),
            "current_summary":  last.get("summary") or "",
        }

    # Session expired -- compress if long enough, then start fresh
    messages      = last.get("messages", [])
    prior_summary = last.get("summary") or ""

    if len(messages) >= COMPRESSION_THRESHOLD:
        new_summary = _compress(prior_summary, messages)
        _t("conversations").update_item(
            Key={"user_id": user_id, "session_id": last["session_id"]},
            UpdateExpression="SET summary = :s",
            ExpressionAttributeValues={":s": new_summary},
        )
        prior_context  = new_summary
        prior_messages = []
    else:
        # Short expired session -- carry raw messages forward, no compression cost
        prior_context  = prior_summary
        prior_messages = messages

    return {
        "session_id":       _create_session_record(user_id),
        "prior_context":    prior_context,
        "prior_messages":   prior_messages,
        "is_new":           True,
        "current_messages": [],
        "current_summary":  "",
    }


# ---------------------------------------------------------------------------
# Checkpoint writes -- two triggers for an active session
# ---------------------------------------------------------------------------

def compression_checkpoint(
    user_id: str,
    session_id: str,
    uncompressed_messages: list,
    current_summary: str,
) -> str:
    """
    Fires when turns_since_last_compression >= COMPRESSION_THRESHOLD.

    uncompressed_messages must be st.session_state.messages[compression_offset:]
    -- messages since the LAST compression write, NOT all session messages from index 0.
    Re-passing messages already captured in current_summary would double-compress them.

    Caller responsibility:
        After this call, update compression_offset = len(st.session_state.messages) - COMPRESSION_KEEP_RAW

    Compresses all but the last COMPRESSION_KEEP_RAW messages; writes bounded
    summary + recent tail to DynamoDB.
    Returns the new summary string for the caller to store in session state.
    """
    to_compress = uncompressed_messages[:-COMPRESSION_KEEP_RAW]
    to_keep     = uncompressed_messages[-COMPRESSION_KEEP_RAW:]
    new_summary = _compress(current_summary, to_compress)

    _t("conversations").update_item(
        Key={"user_id": user_id, "session_id": session_id},
        UpdateExpression="SET summary = :s, messages = :m, last_active_at = :t",
        ExpressionAttributeValues={
            ":s": new_summary,
            ":m": _serialize_messages(to_keep),
            ":t": _now(),
        },
    )
    return new_summary


def durability_checkpoint(
    user_id: str,
    session_id: str,
    current_summary: str,
    recent_messages: list,
):
    """
    Fires before an irreversible action (place_order, upgrade_policy).
    Writes current session state to DynamoDB without compressing,
    so state is durable before Eva executes something that cannot be undone.
    """
    _t("conversations").update_item(
        Key={"user_id": user_id, "session_id": session_id},
        UpdateExpression="SET summary = :s, messages = :m, last_active_at = :t",
        ExpressionAttributeValues={
            ":s": current_summary or "",
            ":m": _serialize_messages(recent_messages),
            ":t": _now(),
        },
    )


# ---------------------------------------------------------------------------
# Tool backends
# ---------------------------------------------------------------------------

def get_user_policies(user_id: str) -> list:
    """Returns user's policies enriched with plan display_name."""
    resp     = _t("policies").query(
        IndexName="user_id-index",
        KeyConditionExpression=Key("user_id").eq(user_id),
    )
    policies = _decimal_to_float(resp.get("Items", []))

    for policy in policies:
        plan_resp          = _t("plans").get_item(Key={"plan_id": policy["plan_id"]})
        plan               = plan_resp.get("Item", {})
        policy["plan_name"] = plan.get("display_name", policy["plan_id"])

    return policies


def place_order(
    user_id: str,
    session_id: str,
    plan_id: str,
    params: dict,
) -> dict:
    """
    Creates an order record in acme_orders.
    product_type is derived from the plan -- Eva supplies plan_id only.
    """
    plan_resp = _t("plans").get_item(Key={"plan_id": plan_id})
    plan      = plan_resp.get("Item", {})
    if not plan:
        raise ValueError(f"Plan '{plan_id}' not found")

    order_id = _new_id("ord_")
    order = {
        "order_id":               order_id,
        "user_id":                user_id,
        "plan_id":                plan_id,
        "product_type":           plan["product_type"],
        "params":                 params,
        "status":                 "placed",
        "placed_at":              _now(),
        "cooling_off_expires_at": (datetime.now(timezone.utc) + timedelta(days=14)).isoformat(),
        "policy_id":              None,
        "cancelled_at":           None,
    }
    _t("orders").put_item(Item=order)
    _write_audit(user_id, session_id, "place_order", {
        "order_id": order_id,
        "plan_id":  plan_id,
    })
    return _decimal_to_float(order)


def upgrade_policy(
    user_id: str,
    session_id: str,
    policy_id: str,
    new_plan_id: str,
) -> dict:
    """Updates an existing policy to a new plan. Records audit entry."""
    plan_resp = _t("plans").get_item(Key={"plan_id": new_plan_id})
    plan      = plan_resp.get("Item", {})
    if not plan:
        raise ValueError(f"Plan '{new_plan_id}' not found")

    _t("policies").update_item(
        Key={"policy_id": policy_id},
        UpdateExpression="SET plan_id = :p, premium = :pr",
        ExpressionAttributeValues={
            ":p":  new_plan_id,
            ":pr": plan.get("base_premium", Decimal("0")),
        },
    )
    _write_audit(user_id, session_id, "upgrade_policy", {
        "policy_id":   policy_id,
        "new_plan_id": new_plan_id,
    })
    updated = _t("policies").get_item(Key={"policy_id": policy_id}).get("Item", {})
    return _decimal_to_float(updated)


def cancel_order(
    user_id: str,
    session_id: str,
    order_id: str,
) -> dict:
    """
    Cancels an order. Enforces 14-day cooling-off window at the DB layer --
    Eva checks this via tool rather than having the window hardcoded in her prompt.
    """
    order_resp = _t("orders").get_item(Key={"order_id": order_id})
    order      = order_resp.get("Item", {})
    if not order:
        raise ValueError(f"Order '{order_id}' not found")

    expires = datetime.fromisoformat(order["cooling_off_expires_at"])
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) > expires:
        raise ValueError(
            f"Cooling-off period expired on {expires.date().isoformat()}. "
            "This order can no longer be cancelled."
        )

    _t("orders").update_item(
        Key={"order_id": order_id},
        UpdateExpression="SET #s = :s, cancelled_at = :t",
        ExpressionAttributeNames={"#s": "status"},   # 'status' is a DynamoDB reserved word
        ExpressionAttributeValues={
            ":s": "cancelled",
            ":t": _now(),
        },
    )
    _write_audit(user_id, session_id, "cancel_order", {"order_id": order_id})

    updated = _t("orders").get_item(Key={"order_id": order_id}).get("Item", {})
    return _decimal_to_float(updated)


def remember_fact(user_id: str, key: str, value: str):
    """Persists a fact Eva learned during conversation to acme_users.facts Map."""
    _t("users").update_item(
        Key={"user_id": user_id},
        UpdateExpression="SET facts.#k = :v",
        ExpressionAttributeNames={"#k": key},   # guard against DynamoDB reserved word collisions
        ExpressionAttributeValues={":v": value},
    )
