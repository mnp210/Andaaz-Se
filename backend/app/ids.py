"""Prefixed unique identifier generators for videos, jobs, and recipes."""

import uuid


def generate_video_id() -> str:
    """Return a unique prefixed video identifier."""
    return f"vid_{uuid.uuid4().hex[:16]}"


def generate_job_id() -> str:
    """Return a unique prefixed job identifier."""
    return f"job_{uuid.uuid4().hex[:16]}"


def generate_recipe_id() -> str:
    """Return a unique prefixed recipe identifier."""
    return f"rcp_{uuid.uuid4().hex[:16]}"
