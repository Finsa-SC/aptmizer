import argparse
import asyncio
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from aptmizer.engine import do_test, humanize_bytes
from aptmizer.mirror import get_mirror_list, get_config
from aptmizer.summarize import summarize_results
from aptmizer.validate import positive_float

DEFAULT_ITERATIONS = 3


def positive_int(value: str) -> int:
    """Accept positive integers only."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid integer value: {value!r}"
        )

    if number < 1:
        raise argparse.ArgumentTypeError(
            "value must be greater than zero"
        )

    return number


def get_version() -> str:
    """Return the installed package version."""
    try:
        return version("aptmizer")
    except PackageNotFoundError:
        return "unknown"



def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aptmizer",
        description=(
            "Discover and benchmark Debian mirrors "
            "to find the fastest repositories."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        epilog="""Examples:
  aptmizer
  aptmizer --country indonesia
  aptmizer -r southeast_asia
  aptmizer -c japan -i 5
  aptmizer --max-download-time 30
  aptmizer --request-timeout 10
  aptmizer --sort rate
  aptmizer --sort country
  aptmizer --verbose --sort delay
""",
    )

    location = parser.add_mutually_exclusive_group()

    location.add_argument(
        "-c",
        "--country",
        metavar="COUNTRY",
        help="benchmark mirrors from a specific country",
    )

    location.add_argument(
        "-r",
        "--region",
        metavar="REGION",
        help="benchmark mirrors from a specific region",
    )

    parser.add_argument(
        "-i",
        "--iteration",
        type=positive_int,
        default=DEFAULT_ITERATIONS,
        metavar="N",
        help="number of benchmark iterations per mirror",
    )

    parser.add_argument(
        "--max-download-time",
        type=positive_float,
        default=15.0,
        metavar="SECONDS",
        help="maximum duration allowed for one mirror download",
    )

    parser.add_argument(
        "--request-timeout",
        type=positive_float,
        default=5.0,
        metavar="SECONDS",
        help="HTTP request timeout in seconds",
    )

    parser.add_argument(
        "--sort",
        choices=("rate", "country", "score", "delay"),
        default="rate",
        metavar="METHOD",
        help="sort benchmark results by the selected method",
    )

    parser.add_argument(
        "-n",
        "--top",
        type=positive_int,
        default=None,
        metavar="N",
        help="show only the top N mirrors in the summary",
    )

    parser.add_argument(
        "--config",
        type=Path,
        metavar="PATH",
        help="path to a custom TOML mirror catalog",
    )

    parser.add_argument(
        "-l",
        "--mirror-list",
        nargs="?",
        const="all",
        default=None,
        metavar="LOCATION",
        help="list mirrors from the catalog, optionally filtered by country or region",
    )

    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="display detailed results for every mirror test",
    )

    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {get_version()}",
    )

    return parser



def display_live_result(result: dict) -> None:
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
    verbose: bool = False,
    top: int | None = None,
) -> None:
    """Display benchmark results."""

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

    summary = summarize_results(results)
    if top is not None:
        summary = summary[:top]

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

    for rank, mirror in enumerate(summary, start=1):
        print(
            f"{rank:>2}. "
            f"{mirror['url']:<45} "
            f"{humanize_bytes(mirror['average'])}/s"
        )



def display_mirror_list(
    location: str | None = None,
    config_path: Path | None = None,
) -> None:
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
            raise ValueError(f"Unknown country or region: {location}")

    print(f"\nAvailable mirrors: {len(mirrors)}")
    print("=" * 90)

    for index, mirror in enumerate(mirrors, start=1):
        print(
            f"{index:>3}. "
            f"{mirror.get('country_name', 'Global'):<22} "
            f"{mirror['name']:<30} "
            f"{mirror['url']}"
        )


def main() -> None:
    parser = create_parser()
    args = parser.parse_args()

    try:
        ## Get Mirror List
        if args.mirror_list:
            display_mirror_list(
                location=args.mirror_list,
                config_path=args.config
            )
            return

        ## Test Mirror List
        results = asyncio.run(
            do_test(
                country=args.country,
                region=args.region,
                iterations=args.iteration,
                on_result=display_live_result if args.verbose else None,
            )
        )

        ## Show Result
        display_results(
            results,
            verbose=args.verbose,
            top=args.top,
        )

    except (ValueError, FileNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
