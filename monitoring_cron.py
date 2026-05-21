"""Submits one random transcript from pool/transcripts.json to Coval monitoring.

Intended to run on a Fly machine schedule. Picks a single random transcript and
POSTs it to /v1/conversations:submit so the restaurant org accrues monitoring
data even when no live calls come in.
"""

import json
import logging
import os
import random
import sys
import uuid
from pathlib import Path

import httpx

import coval_tracing

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(levelname)s  %(message)s")
logger = logging.getLogger(__name__)

POOL_PATH = Path(__file__).resolve().parent / "pool" / "transcripts.json"
API_URL = "https://api.coval.dev/v1/conversations:submit"
TIERS = ["smb", "enterprise", "trial"]

# Default monitoring metrics applied to every Fly-submitted conversation.
# Public API does not expose Organization.default_monitoring_metrics (admin-only,
# session-auth), so the cron passes them per-submit instead. Same end result.
# Curated for the Loom: catch-all health + the date-corruption failure mode
# (LLM judge + trace metric) + 1 vertical-bespoke each for dietary/unauthorized.
DEFAULT_MONITORING_METRICS = [
    "nyhfAqzeSXDEkSPZJJJTDS",  # Conversation Success
    "h9KXJN3ZThvxnB8zRMmDJN",  # Reservation Booking Accuracy (LLM judge — catches date corruption)
    "bSiP892rbEAPCUm59UBwzz",  # Reservation Date Corruption Rate (trace metric — sharpest signal)
    "aUHiwBh8GQaNJQqViokTzw",  # Dietary Restriction Recording
    "bRWMZ6iEukuLkKDybWzM4i",  # Unauthorized Commitment Refused
]


def load_pool() -> list[dict]:
    if not POOL_PATH.exists():
        logger.warning("pool file missing at %s — nothing to submit", POOL_PATH)
        return []
    try:
        with POOL_PATH.open() as fh:
            data = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        logger.error("could not read pool: %s", exc)
        return []
    if not isinstance(data, list):
        logger.error("pool is not a list (got %s)", type(data).__name__)
        return []
    return data


def main() -> int:
    api_key = os.environ.get("COVAL_API_KEY")
    agent_id = os.environ.get("COVAL_AGENT_ID")
    if not api_key:
        logger.error("COVAL_API_KEY not set")
        return 1
    if not agent_id:
        logger.error("COVAL_AGENT_ID not set")
        return 1

    pool = load_pool()
    if not pool:
        logger.warning("transcript pool empty — exiting without submission")
        return 0

    entry = random.choice(pool)
    transcript = entry.get("transcript") if isinstance(entry, dict) else entry
    if not transcript:
        logger.error("selected pool entry has no transcript: %r", entry)
        return 1

    payload = {
        "transcript": transcript,
        "agent_id": agent_id,
        "metrics": DEFAULT_MONITORING_METRICS,
        "metadata": {
            "source": "demo-cron",
            "tier": random.choice(TIERS),
        },
        "external_conversation_id": f"demo-{uuid.uuid4()}",
    }

    logger.info(
        "submitting conversation: agent=%s transcript_turns=%s ext_id=%s",
        agent_id,
        len(transcript) if isinstance(transcript, list) else "?",
        payload["external_conversation_id"],
    )

    try:
        response = httpx.post(
            API_URL,
            headers={"x-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=60.0,
        )
    except httpx.HTTPError as exc:
        logger.error("submit failed: %s", exc)
        return 1

    if response.status_code == 200:
        response_data = response.json()
        conversation_id = response_data.get("conversation", {}).get("conversation_id", "")
        logger.info("submit ok: conversation_id=%s", conversation_id)
        if conversation_id and api_key:
            ok = coval_tracing.export_monitoring_spans(conversation_id, api_key, transcript)
            if ok:
                logger.info("traces exported: conversation_id=%s", conversation_id)
            else:
                logger.warning("trace export failed: conversation_id=%s", conversation_id)
        return 0

    logger.error("submit failed: status=%s body=%s", response.status_code, response.text[:500])
    return 1


if __name__ == "__main__":
    sys.exit(main())
