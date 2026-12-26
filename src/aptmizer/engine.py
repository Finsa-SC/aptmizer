import time, tldextract, asyncio
from collections.abc import Callable
from pathlib import Path

from curl_cffi import AsyncSession, CurlOpt
from aptmizer.mirror import get_mirror_list, get_test_url, get_config


def humanize_bytes(value: int | float) -> str:
    """Format a byte count using 1024-based units (KiB, MiB, GiB…)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise TypeError("value must be an int or float")

    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB", "ZiB", "YiB")
    n = value
    i = 0

    while abs(n) >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1

    if i == 0:
        return f"{n:g} B"

    formatted = f"{n:.1f}".rstrip("0").rstrip(".")
    return f"{formatted} {units[i]}"


async def benchmark_one(
    session: AsyncSession,
    mirror: dict,
    test_file: str,
    iteration: int,
    max_download_time: float,
) -> dict:

    extracted = tldextract.extract(mirror["url"])
    domain = f"{extracted.domain}.{extracted.suffix}"

    result = {
        "domain": domain,
        "url": mirror["url"],
        "iteration": iteration,
        "speed": None,
        "status": "failed",
        "error": None,
    }

    try:
        test_url = get_test_url(mirror, test_file)

        speed = await asyncio.wait_for(
            test_speed(session, test_url),
            timeout=max_download_time,
        )

        result["speed"] = speed
        result["status"] = "success"


    except Exception as error:

        result["error"] = (
            f"{type(error).__name__}: {error!r}"
        )

    return result


async def test_speed(session: AsyncSession, url: str) -> float:
    start_time = time.perf_counter()
    download_bytes = 0

    async with session.stream("GET", url) as response:
        response.raise_for_status()

        async for chunk in response.aiter_content():
            download_bytes += len(chunk)

    elapsed = time.perf_counter() - start_time
    return download_bytes / elapsed


async def do_test(
    country: str | None = None,
    region: str | None = None,
    iterations: int = 3,
    max_download_time: float = 15,
    request_timeout: float = 5,
    on_result: Callable[[dict], None] | None = None,
    config_path: str | Path | None = None,
) -> list[dict]:
    config = get_config(config_path)
    test_file = config["benchmark"]["test_file"]

    mirrors = get_mirror_list(
        country=country,
        region=region,
        config_path=config_path,
    )

    results = []

    async with AsyncSession(
            max_clients=10,
            timeout=request_timeout,
            curl_options={
                CurlOpt.LOW_SPEED_LIMIT: 1,
                CurlOpt.LOW_SPEED_TIME: 20,
            },
    ) as session:

        for iteration in range(1, iterations + 1):
            tasks = [
                benchmark_one(
                    session,
                    mirror,
                    test_file,
                    iteration,
                    max_download_time,
                )
                for mirror in mirrors
            ]

            for completed in asyncio.as_completed(tasks):
                result = await completed
                results.append(result)

                if on_result is not None:
                    on_result(result)

    return results