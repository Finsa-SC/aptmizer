import asyncio
import math
import time

import tldextract

from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit
from curl_cffi import AsyncSession
from curl_cffi.requests.exceptions import RequestException

from aptmizer.mirror import get_config, get_mirror_list, get_test_url, set_url_protocol

# Use the bundled Public Suffix List.
# Do not fetch it from the internet during a benchmark.
_domain_extractor = tldextract.TLDExtract(suffix_list_urls=())


def humanize_bytes(value: int | float) -> str:
    """Format a byte count using 1024-based units."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError("value must be an int or float")

    if not math.isfinite(value):
        raise ValueError("value must be finite")

    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB", "ZiB", "YiB")
    number = value
    unit_index = 0

    while abs(number) >= 1024 and unit_index < len(units) - 1:
        number /= 1024
        unit_index += 1

    if unit_index == 0:
        return f"{number:g} B"

    formatted = f"{number:.1f}".rstrip("0").rstrip(".")
    return f"{formatted} {units[unit_index]}"


def get_domain(url: str) -> str:
    """Extract a readable domain or fall back to the hostname."""
    hostname = urlsplit(url).hostname

    if not hostname:
        return "unknown"

    extracted = _domain_extractor(hostname)

    if extracted.domain and extracted.suffix:
        return f"{extracted.domain}.{extracted.suffix}"

    # Handles IP addresses, localhost, and hosts without a public suffix.
    return hostname


def validate_benchmark_options(
    iterations: int,
    max_clients: int,
    max_download_time: float,
    request_timeout: float,
) -> None:
    """Validate benchmark options before opening network connections."""

    if isinstance(iterations, bool) or not isinstance(iterations, int):
        raise TypeError("iterations must be an integer")

    if iterations < 1:
        raise ValueError("iterations must be at least 1")

    if isinstance(max_clients, bool) or not isinstance(max_clients, int):
        raise TypeError("max_clients must be an integer")

    if max_clients < 1:
        raise ValueError("max_clients must be at least 1")

    for name, value in (
        ("max_download_time", max_download_time),
        ("request_timeout", request_timeout),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError(f"{name} must be a number")

        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a positive finite number")


async def test_speed(session: AsyncSession, url: str) -> float:
    """Download a file and return its measured throughput in bytes/second."""
    start_time = time.perf_counter()
    download_bytes = 0

    async with session.stream("GET", url) as response:
        response.raise_for_status()

        async for chunk in response.aiter_content():
            download_bytes += len(chunk)

    elapsed = time.perf_counter() - start_time

    if download_bytes == 0:
        raise ValueError("download returned no data")

    if elapsed <= 0:
        raise RuntimeError("download completed with an invalid elapsed time")

    return download_bytes / elapsed


async def benchmark_one(
    session: AsyncSession,
    mirror: dict,
    test_file: str,
    iteration: int,
    max_download_time: float,
    protocol: str = "http",
) -> dict:
    """Benchmark one mirror once and return its result."""
    mirror_url = set_url_protocol(
        mirror.get("url", ""),
        protocol,
    )

    result = {
        "domain": get_domain(mirror_url),
        "url": mirror_url,
        "iteration": iteration,
        "speed": None,
        "status": "failed",
        "error": None,
    }

    try:
        test_url = get_test_url(mirror, test_file, protocol)

        speed = await asyncio.wait_for(
            test_speed(session, test_url),
            timeout=max_download_time,
        )

        result["speed"] = speed
        result["status"] = "success"

    except (asyncio.TimeoutError, RequestException, ValueError) as error:
        result["error"] = f"{type(error).__name__}: {error}"

    return result


async def do_test(
    country: str | None = None,
    region: str | None = None,
    iterations: int = 3,
    max_clients: int = 10,
    max_download_time: float = 15,
    request_timeout: float = 5,
    on_result: Callable[[dict], None] | None = None,
    config_path: str | Path | None = None,
    protocol: str = "http"
) -> list[dict]:
    """Benchmark configured mirrors concurrently, one iteration at a time."""
    validate_benchmark_options(
        iterations=iterations,
        max_clients=max_clients,
        max_download_time=max_download_time,
        request_timeout=request_timeout,
    )

    if protocol not in {"http", "https", "both"}:
        raise ValueError("protocol must be 'http', 'https', or 'both'")

    protocols = ("http", "https") if protocol == "both" else (protocol,)

    config = get_config(config_path)
    test_file = config["benchmark"]["test_file"]

    mirrors = get_mirror_list(
        country=country,
        region=region,
        config=config,
    )

    results = []

    async with AsyncSession(
        max_clients=max_clients,
        timeout=request_timeout,
    ) as session:

        for iteration in range(1, iterations + 1):
            tasks = [
                benchmark_one(
                    session,
                    mirror,
                    test_file,
                    iteration,
                    max_download_time,
                    selected_protocol,
                )
                for mirror in mirrors
                for selected_protocol in protocols
            ]

            for completed in asyncio.as_completed(tasks):
                result = await completed
                results.append(result)

                if on_result is not None:
                    on_result(result)

    return results