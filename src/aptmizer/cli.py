import argparse
import asyncio
import warnings
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from aptmizer.cache import (
    load_cache,
    is_cache_valid,
    save_cache,
)
from aptmizer.engine import do_test, humanize_bytes
from aptmizer.mirror import get_mirror_list, get_config
from aptmizer.summarize import summarize_results
from aptmizer.validate import positive_float
from aptmizer.apt import run_apt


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
            "Discover, benchmark, and compare APT mirrors "
            "to find the fastest repositories."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        epilog="""Examples:
  Benchmarking:
    aptmizer
    aptmizer -c indonesia
    aptmizer -r southeast_asia
    aptmizer -c japan -i 5
    aptmizer --max-download-time 30 --request-timeout 8

  Sorting and output:
    aptmizer --sort rate
    aptmizer --sort country --top 10
    aptmizer --sort delay --verbose
    aptmizer --sort score -n 5

  Mirror catalog:
    aptmizer --config ~/my-mirrors.toml
    aptmizer -l
    aptmizer -l indonesia
    aptmizer -l southeast_asia
    aptmizer --config custom.toml -l japan

Sort methods:
  rate       Download throughput, highest first
  country    Country name, alphabetical order
  score      Overall performance score, highest first
  delay      Network latency, lowest first

Mirror locations:
  Use country or region identifiers defined in your TOML catalog.
  Run 'aptmizer -l' to inspect available mirrors.
""",
    )

    # Mirror selection
    location = parser.add_argument_group("Mirror selection")

    selection = location.add_mutually_exclusive_group()

    selection.add_argument(
        "-c",
        "--country",
        metavar="COUNTRY",
        help="benchmark mirrors from a specific country",
    )

    selection.add_argument(
        "-r",
        "--region",
        metavar="REGION",
        help="benchmark mirrors from a specific region",
    )

    location.add_argument(
        "-l",
        "--mirror-list",
        nargs="?",
        const="all",
        default=None,
        metavar="LOCATION",
        help=(
            "list mirrors from the catalog; optionally filter "
            "by country or region"
        ),
    )

    # Benchmark configuration
    benchmark = parser.add_argument_group("Benchmark configuration")

    benchmark.add_argument(
        "-i",
        "--iteration",
        type=positive_int,
        default=DEFAULT_ITERATIONS,
        metavar="N",
        help="number of benchmark iterations per mirror",
    )

    benchmark.add_argument(
        "--max-download-time",
        type=positive_float,
        default=15.0,
        metavar="SECONDS",
        help="maximum duration allowed for one mirror download",
    )

    benchmark.add_argument(
        "--request-timeout",
        type=positive_float,
        default=5.0,
        metavar="SECONDS",
        help="HTTP request timeout in seconds",
    )

    # Result configuration
    output = parser.add_argument_group("Result configuration")

    output.add_argument(
        "--sort",
        choices=("rate", "country", "score", "delay"),
        default="rate",
        metavar="METHOD",
        help="sorting method for benchmark results",
    )

    output.add_argument(
        "-n",
        "--top",
        type=positive_int,
        default=None,
        metavar="N",
        help="display only the top N mirrors",
    )

    output.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="stream detailed results as each mirror test completes",
    )

    # APT
    subparsers = parser.add_subparsers(dest="command")

    for command in (
            "update",
            "install",
            "upgrade",
            "full-upgrade",
            "remove",
            "purge",
            "autoremove",
    ):
        apt_parser = subparsers.add_parser(
            command,
            help=f"Run apt-get {command}",
        )

        apt_parser.add_argument(
            "packages",
            nargs="*",
            help="Package names or additional APT arguments",
        )

    # Catalog configuration
    catalog = parser.add_argument_group("Catalog configuration")

    catalog.add_argument(
        "--config",
        type=Path,
        metavar="PATH",
        help="path to a custom TOML mirror catalog",
    )

    # General
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {get_version()}",
    )

    benchmark.add_argument(
        "--fresh",
        action="store_true",
        help="force a fresh benchmark, bypassing the cache",
    )

    benchmark.add_argument(
        "--cache-ttl",
        type=positive_int,
        default=24,
        metavar="HOURS",
        help="cache expiration time in hours (default: 24)",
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
        if args.command:
            exit_code = run_apt(
                [args.command, *args.packages]
            )
            raise SystemExit(exit_code)

        if args.mirror_list:
            display_mirror_list(
                location=args.mirror_list,
                config_path=args.config,
            )
            return

        # Load catalog and resolve selected mirrors.
        config = get_config(args.config)

        mirrors = get_mirror_list(
            country=args.country,
            region=args.region,
            config_path=args.config,
        )

        benchmark_config = config.get("benchmark", {})

        # Build a cache key from all settings that affect benchmark results.
        cache_config = {
            "country": args.country,
            "region": args.region,
            "iterations": args.iteration,
            "max_download_time": args.max_download_time,
            "request_timeout": args.request_timeout,
            "distribution": benchmark_config.get("distribution"),
            "architecture": benchmark_config.get("architecture"),
            "test_file": benchmark_config.get("test_file"),
            "mirrors": [
                {
                    "name": mirror["name"],
                    "url": mirror["url"],
                }
                for mirror in mirrors
            ],
        }

        # Check cache unless --fresh was supplied.
        cache = None if args.fresh else load_cache()

        if is_cache_valid(cache, cache_config):
            print("Using cached benchmark results.")
            results = cache["results"]

        else:
            results = asyncio.run(
                do_test(
                    country=args.country,
                    region=args.region,
                    iterations=args.iteration,
                    max_download_time=args.max_download_time,
                    request_timeout=args.request_timeout,
                    config_path=args.config,
                    on_result=display_live_result if args.verbose else None,
                )
            )

            # Save only after the benchmark completes successfully.
            try:
                save_cache(
                    results=results,
                    configuration=cache_config,
                    ttl=args.cache_ttl,
                )
                print("Benchmark results cached.")
            except OSError as error:
                warnings.warn(f"Could not save benchmark cache: {error}")

        display_results(
            results,
            verbose=False,
            top=args.top,
        )

    except (ValueError, FileNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()