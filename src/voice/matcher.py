"""Speaker embedding similarity and duplicate-voice protection utilities."""

from __future__ import annotations

from src.biometrics import (
    average_embeddings,
    cosine_similarity,
    find_duplicate_profile_owner as find_duplicate_voice_owner,
    l2_normalize,
    match_student_embedding,
)


def match_registered_speaker(
    live_embedding: list[float],
    enrolled_embedding: list[float],
    all_voice_profiles: list[dict],
    student_id: str | int,
    verify_threshold: float,
) -> dict:
    """Verify live speaker embedding against the signed-in student and other voice profiles."""
    return match_student_embedding(
        live_embedding=live_embedding,
        enrolled_embedding=enrolled_embedding,
        all_profiles=all_voice_profiles,
        student_id=student_id,
        verify_threshold=verify_threshold,
    )


__all__ = [
    "average_embeddings",
    "cosine_similarity",
    "find_duplicate_voice_owner",
    "l2_normalize",
    "match_registered_speaker",
]
