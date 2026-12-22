"""Randomized anti-replay spoken challenge generator and validator."""

from __future__ import annotations

import secrets
import time
from typing import Any

from flask import session

CHALLENGE_WORDS = (
    "alpha",
    "beacon",
    "campus",
    "delta",
    "echo",
    "falcon",
    "harbor",
    "matrix",
    "nebula",
    "orbit",
    "prism",
    "quantum",
    "river",
    "signal",
    "summit",
    "vector",
)

CHALLENGE_TTL_SECONDS = 120


def issue_voice_challenge() -> dict[str, Any]:
    """Generate and bind a single-use randomized spoken challenge to the session."""
    word_one = secrets.choice(CHALLENGE_WORDS)
    word_two = secrets.choice([w for w in CHALLENGE_WORDS if w != word_one])
    digits = 100 + secrets.randbelow(900)

    challenge_id = secrets.token_urlsafe(16)
    phrase = f"SnapClass verify {word_one} {word_two} {digits}"
    expires_at = time.time() + CHALLENGE_TTL_SECONDS

    session["voice_challenge"] = {
        "challenge_id": challenge_id,
        "phrase": phrase,
        "expires_at": expires_at,
        "used": False,
    }
    session.modified = True

    return {
        "challenge_id": challenge_id,
        "phrase": phrase,
        "expires_in_seconds": CHALLENGE_TTL_SECONDS,
    }


def consume_voice_challenge(challenge_id: str) -> tuple[bool, str]:
    """Validate and consume the session's active challenge (prevents replay)."""
    if not challenge_id or not isinstance(challenge_id, str):
        return False, "A valid spoken challenge ID is required."

    stored = session.get("voice_challenge")
    if not isinstance(stored, dict):
        return False, "No active spoken challenge found. Please generate a new phrase."

    if stored.get("used"):
        return False, "This spoken challenge was already used. Request a new phrase."

    if stored.get("challenge_id") != challenge_id.strip():
        return False, "Spoken challenge mismatch. Request a fresh phrase and try again."

    if time.time() > float(stored.get("expires_at", 0)):
        session.pop("voice_challenge", None)
        return False, "Spoken challenge expired. Please generate a new phrase."

    stored["used"] = True
    session["voice_challenge"] = stored
    session.modified = True
    return True, "Challenge accepted."
