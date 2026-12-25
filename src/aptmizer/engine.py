import curl_cffi, time, tldextract
from curl_cffi import AsyncSession
import asyncio

from aptmizer.mirror import get_mirror_list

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


async def benchmark_one(session: AsyncSession, mirror: dict):
    extracted = tldextract.extract(mirror["url"])
    domain = f"{extracted.domain}.{extracted.suffix}"

    speed = await test_speed(session, mirror["url"])

    return domain, speed


async def test_speed(session: AsyncSession, url: str) -> float:
    start_time = time.perf_counter()
    download_bytes = 0

    async with session.stream("GET", url) as response:
        response.raise_for_status()

        async for chunk in response.aiter_content():
            download_bytes += len(chunk)

        elapsed = time.perf_counter() - start_time

        return download_bytes / elapsed


async def do_test() -> None:
    mirrors = get_mirror_list()

    async with AsyncSession(max_clients=10) as session:
        tasks = [
            benchmark_one(session, mirror)
            for mirror in mirrors
        ]

        for completed in asyncio.as_completed(tasks):
            try:
                domain, speed = await completed
                print(f"{domain:<20}: {humanize_bytes(speed)}/s")

            except Exception as error:
                print(f"Benchmark failed: {error}")

def main() -> None:
    asyncio.run(do_test())