import asyncio, warnings

from aptmizer.arguments import create_parser
from aptmizer.apt import run_apt
from aptmizer.cache import (
    is_cache_valid,
    load_cache,
    save_cache,
)
from aptmizer.config import (
    apply_mirror,
    get_active_mirror,
    restore_backup,
    save_sources,
    validate_save_target,
)
from aptmizer.display import (
    display_live_result,
    display_mirror_list,
    display_results,
)
from aptmizer.distro import detect_distribution
from aptmizer.engine import do_test
from aptmizer.mirror import get_config, get_mirror_list
from aptmizer.summarize import summarize_results


def handle_config_command(args) -> None:
    if args.command == "config":
        sources = get_active_mirror(args.apt_root)

        if not sources:
            print("No active APT repositories found.")
            return

        for source in sources:
            print(f"File : {source['file']}")
            print(f"URI  : {source['uri']}")
            print()

        return

    if args.command == "apply":
        result = apply_mirror(
            args.url,
            apt_root=args.apt_root,
        )
        print(result)
        return

    if args.command == "restore":
        result = restore_backup(
            apt_root=args.apt_root,
        )
        print(result)
        return


def main() -> None:
    parser = create_parser()
    args = parser.parse_args()

    try:
        if args.force and not args.save:
            parser.error("--force can only be used with --save.")

        # APTmizer configuration commands.
        if args.command in {"config", "apply", "restore"}:
            handle_config_command(args)
            return

        # APT package manager commands.
        if args.command in {
            "update",
            "install",
            "upgrade",
            "full-upgrade",
            "remove",
            "purge",
            "autoremove",
        }:
            exit_code = run_apt([args.command, *args.packages])
            raise SystemExit(exit_code)

        # Mirror catalog listing.
        if args.mirror_list is not None:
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
            config=config,
        )

        benchmark_config = config.get("benchmark", {})

        # Detect host distribution.
        distribution = detect_distribution()

        # Validate distribution compatibility before benchmarking.
        catalog_distribution = benchmark_config.get(
            "distribution", ""
        ).lower()

        if args.save:
            if distribution.family == "unknown":
                raise RuntimeError(
                    f"Cannot save APT sources on unsupported distribution: "
                    f"{distribution.id}"
                )

            if catalog_distribution != distribution.family:
                raise RuntimeError(
                    f"Distribution mismatch: host uses {distribution.family}, "
                    f"but the selected catalog targets "
                    f"{catalog_distribution or 'unknown'}."
                )

            # Validate save destination before benchmarking.
            validate_save_target(
                output_path=args.save,
                force=args.force,
                apt_root=args.apt_root,
            )

        # Build a cache key from settings that affect benchmark results.
        cache_config = {
            "country": args.country,
            "region": args.region,
            "iterations": args.iteration,
            "protocol": args.protocol,
            "max_download_time": args.max_download_time,
            "max_clients": args.max_clients,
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
            # Run the asynchronous benchmark.
            results = asyncio.run(
                do_test(
                    country=args.country,
                    region=args.region,
                    iterations=args.iteration,
                    max_download_time=args.max_download_time,
                    max_clients=args.max_clients,
                    protocol=args.protocol,
                    request_timeout=args.request_timeout,
                    config_path=args.config,
                    on_result=(
                        display_live_result
                        if args.verbose
                        else None
                    ),
                )
            )

            # Save cache after successful benchmark.
            try:
                save_cache(
                    results=results,
                    configuration=cache_config,
                    ttl=args.cache_ttl,
                )
                print("Benchmark results cached.")

            except OSError as error:
                warnings.warn(
                    f"Could not save benchmark cache: {error}"
                )

        # Generate sorted benchmark summary.
        summary = summarize_results(
            results,
            sort_by=args.sort,
        )

        # Save the best successful mirror.
        if args.save:
            if not summary:
                raise RuntimeError(
                    "No successful mirror available to save."
                )

            best = summary[0]

            save_sources(
                mirror_url=best["url"],
                output_path=args.save,
                source_config=config.get("sources", {}),
                force=args.force,
                apt_root=args.apt_root,
            )

            print(f"Saved {best['url']} to {args.save}")

        # Display final results.
        display_results(
            results,
            summary=summary,
            verbose=False,
            top=args.top,
        )

    except (
        ValueError,
        FileNotFoundError,
        FileExistsError,
        PermissionError,
        RuntimeError,
    ) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()