from pathlib import Path

from aptmizer.engine import humanize_bytes
from aptmizer.mirror import get_config, get_mirror_list
from aptmizer.summarize import summarize_results


def display_live_result(result: dict) -> None:
    """Display one benchmark result as soon as it completes."""
    speed = (
        f"{humanize_bytes(result['speed'])}/s"
        if result["speed"] is not None
        else "-"
    )

    print(
        f"[{result['iteration']}] "
        f"{result['url']:<45} "
        f"{result['status']:<10} "
        f"{speed}",
        flush=True,
    )

    if result["error"]:
        print(f"    Error: {result['error']}", flush=True)


def display_results(
    results: list[dict],
    summary: list[dict] | None = None,
    verbose: bool = False,
    top: int | None = None,
) -> None:
    """Display benchmark results and their summary."""

    if verbose:
        print("\nDetailed benchmark results")
        print("=" * 70)

        for result in results:
            speed = (
                f"{humanize_bytes(result['speed'])}/s"
                if result["speed"] is not None
                else "-"
            )

            print(
                f"[{result['iteration']}] "
                f"{result['domain']:<25} "
                f"{result['status']:<10} "
                f"{speed}"
            )

            if result["error"]:
                print(f"    Error: {result['error']}")

    if summary is None:
        summary = summarize_results(results)

    displayed_summary = summary[:top] if top is not None else summary

    successful = sum(
        result["status"] == "success"
        for result in results
    )
    failed = len(results) - successful

    print("\nBenchmark summary")
    print("=" * 60)
    print(f"Successful tests : {successful}")
    print(f"Failed tests     : {failed}")

    if not summary:
        print("\nNo mirrors produced a successful benchmark.")
        return

    print("\nFastest mirrors")
    print("-" * 60)

    for rank, mirror in enumerate(displayed_summary, start=1):
        print(
            f"{rank:>2}. "
            f"{mirror['url']:<45} "
            f"{humanize_bytes(mirror['average'])}/s"
        )


def display_mirror_list(
    location: str | None = None,
    config_path: Path | None = None,
) -> None:
    """Display mirrors from the selected catalog."""
    config = get_config(config_path)

    if location is None or location == "all":
        mirrors = get_mirror_list(config_path=config_path)

    else:
        location = location.strip().lower()

        if location in config.get("countries", {}):
            mirrors = get_mirror_list(
                country=location,
                config_path=config_path,
            )

        elif location in config.get("regions", {}):
            mirrors = get_mirror_list(
                region=location,
                config_path=config_path,
            )

        else:
            raise ValueError(
                f"Unknown country or region: {location}"
            )

    print(f"\nAvailable mirrors: {len(mirrors)}")
    print("=" * 90)

    for index, mirror in enumerate(mirrors, start=1):
        print(
            f"{index:>3}. "
            f"{mirror.get('country_name', 'Global'):<22} "
            f"{mirror['name']:<30} "
            f"{mirror['url']}"
        )