from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

def get_mirror_path() -> Path:
    """Return the path to the project's mirrors.toml file."""
    return Path(__file__).resolve().parents[2] / "mirrors.toml"

def normalize_mirror_url(url: str) -> str:
    """Ensure a mirror URL ends with exactly one slash."""
    return url.rstrip("/") + "/"

def get_test_url(mirror: dict, test_file: str) -> str:
    """Build the full benchmark download URL."""
    return urljoin(mirror["url"], test_file)


def get_config(config_path: str | Path | None = None) -> dict[str, Any]:
    path = (
        Path(config_path).expanduser()
        if config_path is not None
        else get_mirror_path()
    )

    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"Mirror catalog not found: {path}"
        ) from exc
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(
            f"Invalid TOML syntax in mirror catalog: {path}"
        ) from exc


def get_countries(
    config: dict[str, Any],
    country: str | None = None,
    region: str | None = None,
) -> list[str]:
    """Resolve a country or region selection into country identifiers."""
    countries = config.get("countries", {})
    regions = config.get("regions", {})

    if country and region:
        raise ValueError("Choose either a country or a region, not both.")

    if country:
        country = country.strip().lower()
        if country not in countries:
            raise ValueError(f"Unknown country: {country}")
        return [country]

    if region:
        region = region.strip().lower()
        if region not in regions:
            raise ValueError(f"Unknown region: {region}")

        selected_countries = regions[region].get("countries", [])
        unknown = [name for name in selected_countries if name not in countries]
        if unknown:
            raise ValueError(
                f"Region '{region}' references unknown countries: "
                + ", ".join(unknown)
            )
        return list(selected_countries)

    return list(countries.keys())


def get_mirror_list(
    country: str | None = None,
    region: str | None = None,
    include_global: bool = True,
    config_path: str | Path | None = None,
) -> list[dict]:
    """
    Return mirror records selected by country or region.

    With no country or region filter, return all catalogued country mirrors
    and, by default, the global Debian CDN entry.
    """

    config = get_config(config_path)
    selected_countries = get_countries(config, country, region)

    mirrors: list[dict[str, Any]] = []

    for country_code in selected_countries:
        country_data = config["countries"][country_code]

        for mirror in country_data.get("mirrors", []):
            mirrors.append(
                {
                    **mirror,
                    "url": normalize_mirror_url(mirror["url"]),
                    "country": country_code,
                    "country_name": country_data.get("name", country_code),
                }
            )

    # The global CDN is not associated with an individual country or region.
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