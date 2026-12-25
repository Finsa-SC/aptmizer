
from __future__ import annotations

import argparse
import asyncio
from importlib.metadata import PackageNotFoundError, version

from aptmizer.engine import do_test, humanize_bytes
from aptmizer.summarize import summarize_results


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
  aptmizer --iteration 10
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
        "--version",
        action="version",
        version=f"%(prog)s {get_version()}",
    )

    return parser


def display_results(results: list[dict]) -> None:
    """Display the benchmark summary."""
    summary = summarize_results(results)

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


def main() -> None:
    parser = create_parser()
    args = parser.parse_args()

    try:
        results = asyncio.run(
            do_test(
                country=args.country,
                region=args.region,
                iterations=args.iteration,
            )
        )

        display_results(results)

    except (ValueError, FileNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
