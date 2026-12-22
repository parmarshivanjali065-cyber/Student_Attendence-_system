"""Cosine similarity and face embedding matching utilities."""

from __future__ import annotations

from src.biometrics import (
    average_embeddings,
    cosine_similarity,
    find_duplicate_profile_owner as find_duplicate_face_owner,
    l2_normalize,
    match_student_embedding,
)


def match_registered_student(
    live_embedding: list[float],
    enrolled_embedding: list[float],
    all_face_profiles: list[dict],
    student_id: str | int,
    verify_threshold: float,
) -> dict:
    """Compare live face embedding against the signed-in student and all face profiles."""
    return match_student_embedding(
        live_embedding=live_embedding,
        enrolled_embedding=enrolled_embedding,
        all_profiles=all_face_profiles,
        student_id=student_id,
        verify_threshold=verify_threshold,
    )


__all__ = [
    "average_embeddings",
    "cosine_similarity",
    "find_duplicate_face_owner",
    "l2_normalize",
    "match_registered_student",
]
