"""Shared L2-normalized vector math and biometric embedding comparison helpers."""

from __future__ import annotations

import math
from typing import Any


def l2_normalize(vector: list[float]) -> list[float]:
    """Return L2-normalized unit vector."""
    norm = math.sqrt(sum(v * v for v in vector))
    if norm <= 1e-12:
        return [0.0 for _ in vector]
    return [float(v / norm) for v in vector]


def average_embeddings(vectors: list[list[float]]) -> list[float]:
    """Average multiple embeddings and L2-normalize the resulting centroid."""
    if not vectors:
        raise ValueError("At least one embedding vector is required.")
    dim = len(vectors[0])
    summed = [0.0] * dim
    for vec in vectors:
        if len(vec) != dim:
            raise ValueError("All embedding vectors must have identical dimensions.")
        for idx, val in enumerate(vec):
            summed[idx] += float(val)
    return l2_normalize([val / len(vectors) for val in summed])


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute cosine similarity in [-1.0, 1.0] between two vectors."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    return max(-1.0, min(1.0, dot / (norm_a * norm_b)))


def find_duplicate_profile_owner(
    candidate_embedding: list[float],
    registered_profiles: list[dict[str, Any]],
    current_student_id: str | int,
    duplicate_threshold: float,
) -> dict[str, Any] | None:
    """Check whether another student already registered a matching biometric embedding."""
    best_match: dict[str, Any] | None = None
    best_score = -1.0

    for profile in registered_profiles:
        owner_id = str(profile.get("student_id"))
        if owner_id == str(current_student_id):
            continue
        score = cosine_similarity(candidate_embedding, profile.get("embedding") or [])
        if score >= duplicate_threshold and score > best_score:
            best_score = score
            best_match = {"student_id": owner_id, "similarity": round(score, 4)}

    return best_match


def match_student_embedding(
    live_embedding: list[float],
    enrolled_embedding: list[float],
    all_profiles: list[dict[str, Any]],
    student_id: str | int,
    verify_threshold: float,
) -> dict[str, Any]:
    """Compare live embedding against the signed-in student and all registered profiles."""
    self_score = cosine_similarity(live_embedding, enrolled_embedding)

    best_other_id = None
    best_other_score = -1.0
    for profile in all_profiles:
        pid = str(profile.get("student_id"))
        if pid == str(student_id):
            continue
        score = cosine_similarity(live_embedding, profile.get("embedding") or [])
        if score > best_other_score:
            best_other_score = score
            best_other_id = pid

    matched = self_score >= verify_threshold and self_score >= best_other_score
    return {
        "matched": matched,
        "confidence": round(self_score, 4),
        "threshold": verify_threshold,
        "best_other_student_id": best_other_id if best_other_score > self_score else None,
    }
