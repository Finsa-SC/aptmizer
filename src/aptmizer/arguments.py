import argparse
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from aptmizer.validate import positive_float, positive_int
from aptmizer.config import APT_ROOT

DEFAULT_ITERATIONS = 3
DEFAULT_MAX_CLIENTS = 10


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

  Mirror catalog:
    aptmizer --config ~/my-mirrors.toml
    aptmizer -l
    aptmizer --config custom.toml -l japan

  System APT configuration:
    aptmizer config
    sudo aptmizer apply https://mirror.example.com/debian
    sudo aptmizer restore

  APT commands:
    aptmizer update
    aptmizer install nginx
    aptmizer upgrade
    aptmizer remove nginx

Sort methods:
  rate       Download throughput, highest first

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
        help="list mirrors from the catalog",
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

    benchmark.add_argument(
        "--max-clients",
        type=positive_int,
        default=DEFAULT_MAX_CLIENTS,
        metavar="N",
        help="maximum number of concurrent HTTP clients",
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
        help="cache expiration time in hours",
    )

    benchmark.add_argument(
        "--protocol",
        choices=("http", "https", "both"),
        default="http",
        metavar="PROTOCOL",
        help="protocol to use when benchmarking mirrors",
    )


    # Result configuration
    output = parser.add_argument_group("Result configuration")

    output.add_argument(
        "--sort",
        choices=("rate",),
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

    parser.add_argument(
        "-s",
        "--save",
        type=Path,
        metavar="PATH",
        help="Save the best mirror as an APT source configuration (.list or .sources).",
    )

    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing output file when using --save",
    )

    parser.add_argument(
        "--apt-root",
        type=Path,
        default=APT_ROOT,
        help="APT configuration root (default: /etc/apt)",
    )


    # Custom TOML catalog
    catalog = parser.add_argument_group("Catalog configuration")

    catalog.add_argument(
        "--config",
        type=Path,
        metavar="PATH",
        help="path to a custom TOML mirror catalog",
    )

    # Commands
    subparsers = parser.add_subparsers(dest="command")

    # APT configuration management
    config_parser = subparsers.add_parser(
        "config",
        help="Show configured APT repositories",
    )
    config_parser.add_argument(
        "--apt-root",
        type=Path,
        default=APT_ROOT,
        help="APT configuration root (default: /etc/apt)",
    )

    apply_parser = subparsers.add_parser(
        "apply",
        help="Apply a Debian mirror to APT sources",
    )
    apply_parser.add_argument(
        "url",
        help="Mirror URL",
    )
    apply_parser.add_argument(
        "--apt-root",
        type=Path,
        default=APT_ROOT,
        help="APT configuration root (default: /etc/apt)",
    )

    restore_parser = subparsers.add_parser(
        "restore",
        help="Restore the latest APT configuration backup",
    )
    restore_parser.add_argument(
        "--apt-root",
        type=Path,
        default=APT_ROOT,
        help="APT configuration root (default: /etc/apt)",
    )

    # APT package manager commands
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

    # General
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {get_version()}",
    )

    return parser