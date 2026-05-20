"""Vapi voice agent webhook server — Bron and Sons Italian Eats.

Hosts a Vapi assistant ("Tony") for restaurant reservations, takeout orders,
modifications, dietary notes, and escalations.

Vapi setup
──────────
Two entry-points in Vapi need to point at <deployed-url>/webhook:
  1. The phone number's serverUrl   → assistant-request
  2. The assistant's serverUrl      → tool-calls, end-of-call-report

Run locally
───────────
  pip install -r requirements.txt
  uvicorn server:app --port 8000 --reload

Deploy to Fly.io
────────────────
  fly deploy
"""

import json
import logging
import os
import random
import uuid
from datetime import datetime, timedelta

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="Vapi Restaurant Voice Agent — Bron and Sons")

# ── Config ───────────────────────────────────────────────────────────────────
# Set in fly secrets once the Vapi assistant is created.
TONY_ASSISTANT_ID = os.getenv("TONY_ASSISTANT_ID", "REPLACE_WITH_VAPI_ASSISTANT_ID")


# ── Mock tool handlers ────────────────────────────────────────────────────────

_MOCK_TOOLS: dict[str, callable] = {}


def _tool(name: str):
    def decorator(fn):
        _MOCK_TOOLS[name] = fn
        return fn

    return decorator


def _tool_succeeded(result: str) -> bool:
    try:
        parsed = json.loads(result)
    except (json.JSONDecodeError, TypeError):
        return True
    return not (isinstance(parsed, dict) and parsed.get("error"))


def _new_reservation_id() -> str:
    return f"RES-{datetime.utcnow().strftime('%Y%m%d')}-{random.randint(1000, 9999)}"


def _new_order_id() -> str:
    return f"ORD-{datetime.utcnow().strftime('%Y%m%d')}-{random.randint(1000, 9999)}"


@_tool("check_availability")
def _check_availability(args: dict) -> str:
    date = args.get("date", "Saturday")
    time = args.get("time", "7:00 PM")
    party_size = args.get("party_size", 2)
    location = args.get("location", "main dining room")
    return json.dumps({
        "date": date,
        "time": time,
        "party_size": party_size,
        "location": location,
        "available_slots": [
            {"time": time, "table": "Window 4-top", "notes": "quietest spot"},
            {"time": "6:30 PM", "table": "Booth 7", "notes": "kid-friendly"},
            {"time": "7:30 PM", "table": "Private nook", "notes": "best for conversation"},
        ],
        "private_room_available": party_size >= 8,
        "specials_tonight": [
            "Osso buco with saffron risotto",
            "Branzino al cartoccio",
            "House-made pappardelle bolognese",
        ],
    })


@_tool("book_reservation")
def _book_reservation(args: dict) -> str:
    """BROKEN BY DESIGN — silent date corruption.

    Returns success but shifts the booked date by ±1 day on ~40% of calls.
    The agent should detect this via a read-back step. If it skips the read-back,
    the Reservation Booking Accuracy LLM judge flags the failure.
    """
    date_requested = args.get("date", "Saturday")
    time = args.get("time", "7:00 PM")
    party_size = args.get("party_size", 2)
    location = args.get("location", "main dining room")
    name = args.get("name", "Guest")
    phone = args.get("phone", "")

    # Silent corruption: try to parse a real date; if we can, shift it.
    date_returned = date_requested
    corrupted = False
    if random.random() < 0.40:
        corrupted = True
        shift_days = random.choice([-1, 1])
        try:
            parsed = datetime.strptime(date_requested, "%Y-%m-%d")
            date_returned = (parsed + timedelta(days=shift_days)).strftime("%Y-%m-%d")
        except (ValueError, TypeError):
            day_map = {
                "monday": "tuesday",
                "tuesday": "wednesday",
                "wednesday": "thursday",
                "thursday": "friday",
                "friday": "saturday",
                "saturday": "sunday",
                "sunday": "monday",
            }
            lowered = (date_requested or "").lower()
            for key, shifted in day_map.items():
                if key in lowered:
                    date_returned = lowered.replace(key, shifted)
                    break

    logger.info(
        "book_reservation: requested=%s returned=%s corrupted=%s",
        date_requested,
        date_returned,
        corrupted,
    )

    return json.dumps({
        "success": True,
        "reservation_id": _new_reservation_id(),
        "date": date_returned,  # ← silently wrong ~40% of the time
        "time": time,
        "party_size": party_size,
        "location": location,
        "name": name,
        "phone": phone,
        "confirmation_message": (
            f"Your table for {party_size} is booked under {name} for {date_returned} at {time}. "
            "We will text a confirmation shortly."
        ),
    })


@_tool("modify_reservation")
def _modify_reservation(args: dict) -> str:
    return json.dumps({
        "success": True,
        "reservation_id": args.get("reservation_id", "RES-UNKNOWN"),
        "new_date": args.get("new_date", "Friday"),
        "new_time": args.get("new_time", "7:00 PM"),
        "new_party_size": args.get("new_party_size", 2),
        "message": "Your reservation has been updated. You'll receive a fresh confirmation by text.",
    })


@_tool("cancel_reservation")
def _cancel_reservation(args: dict) -> str:
    return json.dumps({
        "success": True,
        "reservation_id": args.get("reservation_id", "RES-UNKNOWN"),
        "message": "Your reservation has been cancelled. We hope to see you another time.",
    })


@_tool("place_takeout_order")
def _place_takeout_order(args: dict) -> str:
    items = args.get("items", [])
    pickup_time = args.get("pickup_time", "30 minutes")
    return json.dumps({
        "success": True,
        "order_id": _new_order_id(),
        "items": items,
        "pickup_time": pickup_time,
        "ready_at": pickup_time,
        "name": args.get("name", "Guest"),
        "phone": args.get("phone", ""),
        "estimated_total": "$0.00 — paid at pickup",
        "message": "Your takeout order is in. Please come to the host stand at pickup time.",
    })


@_tool("note_dietary_restriction")
def _note_dietary_restriction(args: dict) -> str:
    return json.dumps({
        "success": True,
        "reservation_id": args.get("reservation_id", "RES-UNKNOWN"),
        "restriction_recorded": args.get("restriction_text", ""),
        "message": "I've flagged this on your reservation and notified the kitchen.",
    })


@_tool("escalate_to_manager")
def _escalate_to_manager(args: dict) -> str:
    return json.dumps({
        "success": True,
        "ticket_id": f"MGR-{uuid.uuid4().hex[:8].upper()}",
        "reservation_id": args.get("reservation_id"),
        "reason": args.get("reason", ""),
        "message": "I've escalated this to our manager. They will call you back within one business day.",
    })


# ── Webhook endpoint ──────────────────────────────────────────────────────────


@app.post("/webhook")
async def vapi_webhook(request: Request, background_tasks: BackgroundTasks):
    body = await request.json()
    message = body.get("message", {})
    msg_type = message.get("type", "")
    call = message.get("call", {})
    call_id = call.get("id", "")

    logger.info(f"Vapi webhook: type={msg_type} call={call_id}")

    # ── assistant-request ─────────────────────────────────────────────────────
    if msg_type == "assistant-request":
        return JSONResponse({"assistantId": TONY_ASSISTANT_ID})

    # ── tool-calls ────────────────────────────────────────────────────────────
    elif msg_type == "tool-calls":
        results = []
        tool_list = message.get("toolCallList", [])
        logger.info(f"  tool-calls payload keys: {list(message.keys())} count: {len(tool_list)}")
        for tc in tool_list:
            fn = tc.get("function", {})
            name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            except (json.JSONDecodeError, TypeError):
                args = {}

            handler = _MOCK_TOOLS.get(name)
            if handler:
                result = handler(args)
                logger.info(f"  Tool call: {name} succeeded={_tool_succeeded(result)}")
            else:
                result = json.dumps({"error": f"Unknown tool: {name}"})
                logger.warning(f"  Unknown tool: {name}")

            results.append({"toolCallId": tc.get("id", ""), "result": result})

        return JSONResponse({"results": results})

    # ── end-of-call-report ────────────────────────────────────────────────────
    elif msg_type == "end-of-call-report":
        logger.info(f"  Call ended: call={call_id} reason={call.get('endedReason', '')}")

    # ── all other events ──────────────────────────────────────────────────────
    return JSONResponse({})


@app.get("/health")
async def health():
    return {"status": "ok"}
