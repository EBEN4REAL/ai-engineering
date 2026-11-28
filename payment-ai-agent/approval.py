
from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import uuid4

from agent_tools import MANDATES


# Demo-only, in-memory approval storage.
PENDING_APPROVALS = {}
APPROVAL_LOCK = Lock()


def utc_now():
    return datetime.now(timezone.utc)


def request_mandate_cancellation(mandate_id, user_id):
    mandate = MANDATES.get(mandate_id)

    if not mandate or mandate["owner_id"] != user_id:
        return {"error": "not_found"}

    if mandate["status"] != "active":
        return {"error": "mandate_not_active"}

    approval_id = str(uuid4())

    # ensures only one thread at a time can be inside a with APPROVAL_LOCK: block
    with APPROVAL_LOCK:
        PENDING_APPROVALS[approval_id] = {
            "mandate_id": mandate_id,
            "user_id": user_id,
            "status": "pending",
            "expires_at": utc_now() + timedelta(minutes=10),
        }

    return {
        "status": "pending_approval",
        "approval_id": approval_id,
        "mandate_id": mandate_id,
        "message": (
            "Cancellation has not been executed. "
            "Explicit approval is required."
        ),
    }


def decide_approval(approval_id, user_id, approve):
    with APPROVAL_LOCK:
        request = PENDING_APPROVALS.get(approval_id)

        if not request or request["user_id"] != user_id:
            return {"error": "approval_not_found"}

        if request["status"] != "pending":
            return {"error": "approval_already_resolved"}

        if utc_now() >= request["expires_at"]:
            request["status"] = "expired"
            return {"error": "approval_expired"}

        if not approve:
            request["status"] = "rejected"
            return {"status": "rejected"}

        mandate_id = request["mandate_id"]
        mandate = MANDATES.get(mandate_id)

        # Recheck authorization and current state
        # at the actual execution boundary.
        if not mandate or mandate["owner_id"] != user_id:
            request["status"] = "denied"
            return {"error": "not_authorized"}

        if mandate["status"] != "active":
            request["status"] = "conflict"
            return {"error": "mandate_state_changed"}

        # Simulated state change. No actual bank API.
        mandate["status"] = "cancelled"
        request["status"] = "executed"

        return {
            "status": "executed",
            "mandate_id": mandate_id,
            "mandate_status": "cancelled",
        }
