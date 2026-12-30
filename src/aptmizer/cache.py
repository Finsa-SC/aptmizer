
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from platformdirs import user_cache_path


APP_NAME = "aptmizer"
CACHE_VERSION = 1
DEFAULT_TTL = 24  # hours


def get_cache_path() -> Path:
    """Return the platform-specific cache file path."""
    return user_cache_path(APP_NAME) / "benchmark-v1.json"


def load_cache() -> dict[str, Any] | None:
    """Load cached benchmark data if the cache file exists."""
    cache_path = get_cache_path()

    try:
        with cache_path.open("r", encoding="utf-8") as file:
            cache = json.load(file)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None

    if not isinstance(cache, dict):
        return None

    if (
        isinstance(cache.get("version"), bool)
        or cache.get("version") != CACHE_VERSION
        or not isinstance(cache.get("configuration"), dict)
        or not isinstance(cache.get("results"), list)
    ):
        return None

    return cache


def is_cache_valid(
    cache: dict[str, Any] | None,
    configuration: dict[str, Any],
) -> bool:
    """Check whether cached results match the configuration and have not expired."""
    if not isinstance(cache, dict):
        return False

    if not isinstance(configuration, dict):
        return False

    if cache.get("configuration") != configuration:
        return False

    if not isinstance(cache.get("results"), list):
        return False

    try:
        expires_at = datetime.fromisoformat(cache["expires_at"])
    except (KeyError, TypeError, ValueError):
        return False

    if expires_at.tzinfo is None:
        return False

    return datetime.now(timezone.utc) < expires_at


def save_cache(
    results: list[dict[str, Any]],
    configuration: dict[str, Any],
    ttl: int = DEFAULT_TTL,
) -> None:
    """Save benchmark results with an expiration timestamp."""
    if (
        isinstance(ttl, bool)
        or not isinstance(ttl, int)
        or ttl <= 0
    ):
        raise ValueError("Cache TTL must be a positive integer number of hours.")

    if not isinstance(results, list):
        raise TypeError("Cache results must be a list.")

    if not isinstance(configuration, dict):
        raise TypeError("Cache configuration must be a dictionary.")

    now = datetime.now(timezone.utc)

    cache = {
        "version": CACHE_VERSION,
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=ttl)).isoformat(),
        "configuration": configuration,
        "results": results,
    }

    cache_path = get_cache_path()
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    # Write to a temporary file first, then atomically replace the cache.
    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=cache_path.parent,
            delete=False,
        ) as file:
            temp_path = Path(file.name)
            json.dump(cache, file, indent=2)

        os.replace(temp_path, cache_path)

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def clear_cache() -> bool:
    """Delete the cache file. Return True if a file was removed."""
    cache_path = get_cache_path()

    try:
        cache_path.unlink()
    except FileNotFoundError:
        return False

    return True
