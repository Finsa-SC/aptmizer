
from __future__ import annotations

import re
import tomllib

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit


def get_mirror_path() -> Path:
    """Return the path to the project's mirrors.toml file."""
    return Path(__file__).resolve().parent / "mirrors.toml"


def validate_url(url: str) -> str:
    """Validate an HTTP or HTTPS URL without embedded credentials."""
    if not isinstance(url, str) or not url:
        raise ValueError("Mirror URL must be a non-empty string.")

    if url != url.strip() or any(char.isspace() or ord(char) < 32 for char in url):
        raise ValueError(f"Invalid whitespace in URL: {url!r}")

    try:
        parsed = urlsplit(url)
        # Accessing port validates its numeric range.
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid URL: {url!r}") from exc

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"Invalid HTTP/HTTPS mirror URL: {url!r}")

    return urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc,
            parsed.path,
            "",
            "",
        )
    )


def normalize_mirror_url(url: str) -> str:
    """Validate a mirror URL and ensure it ends with exactly one slash."""
    normalized = validate_url(url).rstrip("/")
    return normalized + "/"


def set_url_protocol(url: str, protocol: str) -> str:
    """Replace the URL scheme while preserving the remaining URL."""
    if protocol not in {"http", "https"}:
        raise ValueError("Protocol must be 'http' or 'https'.")

    parsed = urlsplit(validate_url(url))

    return urlunsplit(
        (
            protocol,
            parsed.netloc,
            parsed.path,
            "",
            "",
        )
    )


def get_test_url(
    mirror: dict[str, Any],
    test_file: str,
    protocol: str = "http",
) -> str:
    """Build a benchmark URL from a mirror URL and relative repository path."""
    if not isinstance(mirror, dict) or "url" not in mirror:
        raise ValueError("Invalid mirror record: missing URL.")

    if not isinstance(test_file, str) or not test_file:
        raise ValueError("Benchmark test file must be a non-empty string.")

    if (
        test_file.startswith("/")
        or "\\" in test_file
        or any(char.isspace() or ord(char) < 32 for char in test_file)
    ):
        raise ValueError(f"Invalid benchmark file path: {test_file!r}")

    parts = test_file.split("/")

    if any(part in {".", "..", ""} for part in parts):
        raise ValueError(f"Invalid benchmark file path: {test_file!r}")

    if any(not re.fullmatch(r"[A-Za-z0-9._+~-]+", part) for part in parts):
        raise ValueError(f"Invalid benchmark file path: {test_file!r}")

    base_url = normalize_mirror_url(mirror["url"])
    base_url = set_url_protocol(base_url, protocol)

    return base_url + test_file


def validate_catalog(config: dict[str, Any]) -> None:
    """Validate the required structure of a mirror catalog."""
    if not isinstance(config, dict):
        raise ValueError("Mirror catalog must contain a TOML table.")

    countries = config.get("countries")
    regions = config.get("regions", {})
    benchmark = config.get("benchmark")

    if not isinstance(countries, dict) or not countries:
        raise ValueError(
            "Mirror catalog must contain a non-empty [countries] section."
        )

    if not isinstance(regions, dict):
        raise ValueError("'regions' must be a TOML table.")

    if not isinstance(benchmark, dict):
        raise ValueError("Mirror catalog must contain a [benchmark] section.")

    for field in ("distribution", "architecture", "test_file"):
        if not isinstance(benchmark.get(field), str) or not benchmark[field].strip():
            raise ValueError(f"Missing or invalid benchmark.{field}.")

    seen_urls: dict[str, str] = {}

    for country_code, country_data in countries.items():
        if not isinstance(country_code, str) or not country_code.strip():
            raise ValueError("Invalid country identifier in mirror catalog.")

        if not isinstance(country_data, dict):
            raise ValueError(f"Invalid country configuration: {country_code}")

        if not isinstance(country_data.get("name"), str) or not country_data["name"].strip():
            raise ValueError(f"Missing country name: {country_code}")

        mirrors = country_data.get("mirrors")

        if not isinstance(mirrors, list) or not mirrors:
            raise ValueError(
                f"Country '{country_code}' must contain a non-empty mirrors list."
            )

        for index, mirror in enumerate(mirrors):
            if not isinstance(mirror, dict):
                raise ValueError(
                    f"Invalid mirror entry #{index + 1} in '{country_code}'."
                )

            name = mirror.get("name")
            url = mirror.get("url")

            if not isinstance(name, str) or not name.strip():
                raise ValueError(
                    f"Mirror #{index + 1} in '{country_code}' has no valid name."
                )

            normalized_url = normalize_mirror_url(url)

            if normalized_url in seen_urls:
                raise ValueError(
                    f"Duplicate mirror URL: {normalized_url}\n"
                    f"Already defined as: {seen_urls[normalized_url]}"
                )

            seen_urls[normalized_url] = f"{country_code}/{name}"

    for region_name, region_data in regions.items():
        if not isinstance(region_data, dict):
            raise ValueError(f"Invalid region configuration: {region_name}")

        selected_countries = region_data.get("countries")

        if not isinstance(selected_countries, list) or not selected_countries:
            raise ValueError(
                f"Region '{region_name}' must contain a non-empty countries list."
            )

        if any(not isinstance(item, str) for item in selected_countries):
            raise ValueError(
                f"Region '{region_name}' contains an invalid country identifier."
            )

        unknown = [
            item for item in selected_countries
            if item not in countries
        ]

        if unknown:
            raise ValueError(
                f"Region '{region_name}' references unknown countries: "
                + ", ".join(unknown)
            )

    global_mirrors = config.get("global", {})

    if not isinstance(global_mirrors, dict):
        raise ValueError("'global' must be a TOML table.")

    for key, mirror in global_mirrors.items():
        if not isinstance(mirror, dict):
            raise ValueError(f"Invalid global mirror: {key}")

        if not isinstance(mirror.get("name"), str) or not mirror["name"].strip():
            raise ValueError(f"Global mirror '{key}' has no valid name.")

        normalized_url = normalize_mirror_url(mirror.get("url"))

        if normalized_url in seen_urls:
            raise ValueError(
                f"Duplicate mirror URL: {normalized_url}\n"
                f"Already defined as: {seen_urls[normalized_url]}"
            )

        seen_urls[normalized_url] = f"global/{key}"


def get_config(
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load and validate the TOML mirror catalog."""
    path = (
        Path(config_path).expanduser()
        if config_path is not None
        else get_mirror_path()
    )

    try:
        with path.open("rb") as file:
            config = tomllib.load(file)

    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"Mirror catalog not found: {path}"
        ) from exc

    except tomllib.TOMLDecodeError as exc:
        raise ValueError(
            f"Invalid TOML syntax in mirror catalog: {path}"
        ) from exc

    validate_catalog(config)
    return config


def get_countries(
    config: dict[str, Any],
    country: str | None = None,
    region: str | None = None,
) -> list[str]:
    """Resolve a country or region selection into country identifiers."""
    countries = config["countries"]
    regions = config.get("regions", {})

    if country is not None and region is not None:
        raise ValueError("Choose either a country or a region, not both.")

    if country is not None:
        country = country.strip().lower()

        if not country:
            raise ValueError("Country identifier cannot be empty.")

        if country not in countries:
            raise ValueError(f"Unknown country: {country}")

        return [country]

    if region is not None:
        region = region.strip().lower()

        if not region:
            raise ValueError("Region identifier cannot be empty.")

        if region not in regions:
            raise ValueError(f"Unknown region: {region}")

        return list(regions[region]["countries"])

    return list(countries.keys())


def get_mirror_list(
    country: str | None = None,
    region: str | None = None,
    include_global: bool = True,
    config_path: str | Path | None = None,
    *,
    config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """
    Return mirror records selected by country or region.

    An existing configuration can be supplied to avoid loading
    and parsing the TOML catalog more than once.
    """
    if config is None:
        config = get_config(config_path)
    else:
        validate_catalog(config)

    selected_countries = get_countries(config, country, region)

    mirrors: list[dict[str, Any]] = []

    for country_code in selected_countries:
        country_data = config["countries"][country_code]

        for mirror in country_data["mirrors"]:
            mirrors.append(
                {
                    **mirror,
                    "url": normalize_mirror_url(mirror["url"]),
                    "country": country_code,
                    "country_name": country_data["name"],
                }
            )

    if include_global and country is None and region is None:
        for key, mirror in config.get("global", {}).items():
            mirrors.append(
                {
                    **mirror,
                    "url": normalize_mirror_url(mirror["url"]),
                    "country": None,
                    "country_name": "Global",
                    "catalog_key": key,
                }
            )

    return mirrors