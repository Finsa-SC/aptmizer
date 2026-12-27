
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


APT_ROOT = Path("/etc/apt")
APT_SOURCE_DIR = APT_ROOT / "sources.list.d"
BACKUP_DIR = Path("/var/backups/aptmizer")

DEBIAN_ARCHIVE = "deb.debian.org"
DEBIAN_ARCHIVE_PATH = "/debian"


def require_root(apt_root: Path = APT_ROOT) -> None:
    """Require root only when modifying the real system APT directory."""
    if apt_root.resolve() == APT_ROOT.resolve() and os.geteuid() != 0:
        raise PermissionError(
            "Modifying system APT configuration requires root. "
            "Run with sudo."
        )


def discover_sources(apt_root: Path = APT_ROOT) -> list[Path]:
    """Find supported APT source files under an APT root."""
    source_dir = apt_root / "sources.list.d"

    sources = []

    if source_dir.is_dir():
        sources.extend(source_dir.glob("*.sources"))
        sources.extend(source_dir.glob("*.list"))

    legacy_file = apt_root / "sources.list"

    if legacy_file.is_file():
        sources.append(legacy_file)

    return sorted(path for path in set(sources) if path.is_file())


def normalize_url(url: str) -> str:
    """Normalize a mirror URL to exactly one trailing slash."""
    return url.strip().rstrip("/") + "/"


def sha256_file(path: Path) -> str:
    """Calculate a file's SHA-256 digest."""
    digest = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)

    return digest.hexdigest()


def is_debian_archive(uri: str) -> bool:
    """Check whether a URI points to Debian's main archive."""
    try:
        parsed = urlsplit(uri.strip())

        return (
            parsed.scheme in {"http", "https"}
            and parsed.hostname == DEBIAN_ARCHIVE
            and parsed.path.rstrip("/") == DEBIAN_ARCHIVE_PATH
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def parse_stanzas(content: str) -> list[str]:
    """Split Deb822 content into stanzas while preserving formatting."""
    stanzas: list[str] = []
    current: list[str] = []

    for line in content.splitlines(keepends=True):
        if not line.strip() and current:
            current.append(line)
            stanzas.append("".join(current))
            current = []
        else:
            current.append(line)

    if current:
        stanzas.append("".join(current))

    return stanzas


def replace_archive_uri(
    content: str,
    mirror_url: str,
) -> tuple[str, int]:
    """
    Replace official Debian main archive URIs.

    Other repositories, including security repositories, remain unchanged.
    """
    mirror_url = normalize_url(mirror_url)
    stanzas = parse_stanzas(content)

    updated_stanzas: list[str] = []
    replacements = 0

    for stanza in stanzas:
        lines = stanza.splitlines(keepends=True)
        uri_line_index: int | None = None
        uri_values: list[str] = []
        uri_is_folded = False

        for index, line in enumerate(lines):
            field = re.match(
                r"^([A-Za-z][A-Za-z0-9-]*):[ \t]*(.*?)(?:\r?\n)?$",
                line,
            )

            if field:
                if field.group(1).lower() == "uris":
                    uri_line_index = index
                    uri_values.extend(field.group(2).split())
            elif (
                uri_line_index is not None
                and line.strip()
                and line[0] in (" ", "\t")
            ):
                uri_is_folded = True
                uri_values.extend(line.split())

        matching_uris = [
            uri for uri in uri_values
            if is_debian_archive(uri)
        ]

        if not matching_uris:
            updated_stanzas.append(stanza)
            continue

        if uri_is_folded:
            raise ValueError(
                "A Debian archive URIs field uses folded lines. "
                "Refusing to modify it automatically."
            )

        if uri_line_index is None:
            updated_stanzas.append(stanza)
            continue

        original_line = lines[uri_line_index]

        field = re.match(
            r"^([A-Za-z][A-Za-z0-9-]*:[ \t]*)(.*?)(\r?\n)?$",
            original_line,
        )

        if field is None:
            raise ValueError("Could not safely parse URIs field.")

        prefix, value, newline = field.groups()

        new_values = [
            mirror_url.rstrip("/") if is_debian_archive(uri) else uri
            for uri in value.split()
        ]

        lines[uri_line_index] = (
            prefix
            + " ".join(new_values)
            + (newline or "")
        )

        replacements += len(matching_uris)
        updated_stanzas.append("".join(lines))

    return "".join(updated_stanzas), replacements


def replace_list_archive_uri(
    content: str,
    mirror_url: str,
) -> tuple[str, int]:
    """Replace official Debian archive URIs in legacy .list files."""
    mirror_url = normalize_url(mirror_url).rstrip("/")

    pattern = re.compile(
        r"^(\s*(?:deb|deb-src)\s+(?:\[[^\]]*\]\s+)?)(\S+)(.*)$"
    )

    updated_lines = []
    replacements = 0

    for line in content.splitlines(keepends=True):
        stripped = line.lstrip()

        if not stripped or stripped.startswith("#"):
            updated_lines.append(line)
            continue

        match = pattern.match(line)

        if not match:
            updated_lines.append(line)
            continue

        prefix, uri, suffix = match.groups()

        if is_debian_archive(uri):
            uri = mirror_url
            replacements += 1

        updated_lines.append(prefix + uri + suffix)

    return "".join(updated_lines), replacements


def atomic_write(path: Path, content: bytes) -> None:
    """Write a file atomically while preserving its permissions and owner."""
    stat = path.stat()
    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            delete=False,
        ) as file:
            temp_path = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.chmod(temp_path, stat.st_mode & 0o7777)
        os.chown(temp_path, stat.st_uid, stat.st_gid)
        os.replace(temp_path, path)

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def create_backup(
    files: list[Path],
    apt_root: Path = APT_ROOT,
    backup_root: Path | None = None,
) -> Path:
    """Back up source files relative to the selected APT root."""

    if backup_root is None:
        backup_root = (
            BACKUP_DIR
            if apt_root.resolve() == APT_ROOT.resolve()
            else apt_root / ".aptmizer-backups"
        )

    timestamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )

    backup_path = backup_root / timestamp
    backup_path.mkdir(parents=True, exist_ok=False)

    manifest: dict[str, Any] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "files": [],
    }

    try:
        for source in files:
            relative = source.relative_to(apt_root)
            destination = backup_path / relative

            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

            manifest["files"].append({
                "path": str(relative),
                "backup": str(relative),
                "original_sha256": sha256_file(source),
            })

        (backup_path / "manifest.json").write_text(
            json.dumps(manifest, indent=2),
            encoding="utf-8",
        )

        return backup_path

    except Exception:
        shutil.rmtree(backup_path, ignore_errors=True)
        raise


def apply_mirror(
    mirror_url: str,
    apt_root: Path = APT_ROOT,
    backup_root: Path | None = None,
) -> dict[str, Any]:
    """Apply a mirror to supported Debian archive repositories."""

    require_root(apt_root)
    mirror_url = normalize_url(mirror_url)

    parsed = urlsplit(mirror_url)

    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Invalid mirror URL.")

    if parsed.query or parsed.fragment or parsed.username:
        raise ValueError("Mirror URL contains unsupported components.")

    changes: dict[Path, bytes] = {}

    for source in discover_sources(apt_root):
        original = source.read_bytes()
        content = original.decode("utf-8")

        if source.suffix == ".sources":
            updated, count = replace_archive_uri(content, mirror_url)

        elif source.suffix == ".list" or source.name == "sources.list":
            updated, count = replace_list_archive_uri(content, mirror_url)

        else:
            continue

        if count:
            changes[source] = updated.encode("utf-8")

    if not changes:
        raise RuntimeError(
            "No supported Debian archive repositories were found."
        )

    backup_path = create_backup(
        list(changes),
        apt_root=apt_root,
        backup_root=backup_root,
    )

    applied: list[Path] = []

    try:
        for source, content in changes.items():
            atomic_write(source, content)
            applied.append(source)

    except Exception:
        for source in applied:
            relative = source.relative_to(apt_root)
            original = backup_path / relative
            atomic_write(source, original.read_bytes())

        raise

    manifest_path = backup_path / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for entry in manifest["files"]:
        source = apt_root / entry["path"]
        entry["applied_sha256"] = sha256_file(source)

    manifest_path.write_text(
        json.dumps(manifest, indent=2),
        encoding="utf-8",
    )

    return {
        "mirror": mirror_url,
        "changed_files": [str(path) for path in changes],
        "backup": str(backup_path),
    }


def restore_backup(
    apt_root: Path = APT_ROOT,
    backup_root: Path | None = None,
) -> dict[str, Any]:
    """Restore the latest backup without overwriting external changes."""

    require_root(apt_root)

    if backup_root is None:
        backup_root = (
            BACKUP_DIR
            if apt_root.resolve() == APT_ROOT.resolve()
            else apt_root / ".aptmizer-backups"
        )

    backups = sorted(
        path
        for path in backup_root.iterdir()
        if path.is_dir() and (path / "manifest.json").is_file()
    ) if backup_root.exists() else []

    if not backups:
        raise FileNotFoundError("No APTmizer backup was found.")

    backup_path = backups[-1]

    manifest = json.loads(
        (backup_path / "manifest.json").read_text(encoding="utf-8")
    )

    restore_items = []

    for entry in manifest["files"]:
        target = apt_root / entry["path"]
        original = backup_path / entry["backup"]

        if not target.is_file() or not original.is_file():
            raise RuntimeError(
                f"Cannot safely restore missing file: {target}"
            )

        if sha256_file(target) != entry.get("applied_sha256"):
            raise RuntimeError(
                f"{target} changed after APTmizer applied its mirror. "
                "Refusing to overwrite external changes."
            )

        restore_items.append((target, original))

    for target, original in restore_items:
        atomic_write(target, original.read_bytes())

    return {
        "restored_files": [
            str(target) for target, _ in restore_items
        ],
        "backup": str(backup_path),
    }


def get_active_mirror(
    apt_root: Path = APT_ROOT,
) -> list[dict[str, str]]:
    """Return configured active repository URIs."""

    active: list[dict[str, str]] = []

    for source in discover_sources(apt_root):
        content = source.read_text(encoding="utf-8")

        if source.suffix == ".sources":
            for stanza in parse_stanzas(content):
                if re.search(
                    r"(?im)^Enabled:[ \t]*no[ \t]*$",
                    stanza,
                ):
                    continue

                lines = stanza.splitlines()
                reading_uris = False

                for line in lines:
                    if re.match(r"^[A-Za-z][A-Za-z0-9-]*:", line):
                        reading_uris = line.split(":", 1)[0].lower() == "uris"
                        if reading_uris:
                            value = line.split(":", 1)[1]
                            for uri in value.split():
                                active.append({
                                    "file": str(source),
                                    "uri": uri,
                                })

                    elif reading_uris and line[:1] in (" ", "\t"):
                        for uri in line.split():
                            active.append({
                                "file": str(source),
                                "uri": uri,
                            })

        elif source.suffix == ".list" or source.name == "sources.list":
            pattern = re.compile(
                r"^\s*(?:deb|deb-src)\s+(?:\[[^\]]*\]\s+)?(\S+)"
            )

            for line in content.splitlines():
                stripped = line.lstrip()

                if not stripped or stripped.startswith("#"):
                    continue

                match = pattern.match(line)

                if match:
                    active.append({
                        "file": str(source),
                        "uri": match.group(1),
                    })

    return active


def validate_source_config(source_config: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize the repository-generation configuration."""

    if not isinstance(source_config, dict):
        raise ValueError("Missing [sources] configuration in mirrors.toml.")

    types = source_config.get("types", ["deb"])
    suites = source_config.get("suites")
    components = source_config.get("components")
    security_uri = source_config.get("security_uri")
    security_suite = source_config.get("security_suite")
    signed_by = source_config.get("signed_by")

    if not isinstance(types, list) or not types:
        raise ValueError("'sources.types' must be a non-empty list.")

    if any(item not in {"deb", "deb-src"} for item in types):
        raise ValueError("Repository types must be 'deb' or 'deb-src'.")

    if not isinstance(suites, list) or not suites:
        raise ValueError("'sources.suites' must be a non-empty list.")

    if not isinstance(components, list) or not components:
        raise ValueError("'sources.components' must be a non-empty list.")

    token_pattern = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+:_-]*$")

    for field_name, values in (
        ("suites", suites),
        ("components", components),
    ):
        if any(
            not isinstance(value, str)
            or not token_pattern.fullmatch(value)
            for value in values
        ):
            raise ValueError(
                f"Invalid value in 'sources.{field_name}'."
            )

    if bool(security_uri) != bool(security_suite):
        raise ValueError(
            "'security_uri' and 'security_suite' must be configured together."
        )

    if security_suite is not None:
        if (
            not isinstance(security_suite, str)
            or not token_pattern.fullmatch(security_suite)
        ):
            raise ValueError("Invalid 'sources.security_suite'.")

    if signed_by is not None:
        if (
            not isinstance(signed_by, str)
            or not signed_by.strip()
            or any(char.isspace() for char in signed_by)
        ):
            raise ValueError("Invalid 'sources.signed_by'.")

    return {
        "types": types,
        "suites": suites,
        "components": components,
        "security_uri": security_uri,
        "security_suite": security_suite,
        "signed_by": signed_by,
    }


def validate_repository_uri(uri: str) -> str:
    """Validate a repository URI and remove its trailing slash."""

    if not isinstance(uri, str):
        raise ValueError("Repository URI must be a string.")

    try:
        parsed = urlsplit(uri.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid repository URI: {uri}") from exc

    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"Invalid repository URI: {uri}")

    return uri.strip().rstrip("/")


def generate_sources(
    mirror_url: str,
    source_config: dict[str, Any],
    extension: str = ".sources",
) -> str:
    """Generate a standalone APT source configuration."""

    extension = extension.lower()

    if extension not in {".list", ".sources"}:
        raise ValueError(
            "Unsupported output format. Use .list or .sources."
        )

    settings = validate_source_config(source_config)

    mirror_url = validate_repository_uri(mirror_url)

    security_uri = settings["security_uri"]
    if security_uri:
        security_uri = validate_repository_uri(security_uri)

    types = settings["types"]
    suites = settings["suites"]
    components = settings["components"]
    security_suite = settings["security_suite"]
    signed_by = settings["signed_by"]

    if extension == ".sources":
        stanzas = []

        def create_stanza(uri: str, repository_suites: list[str]) -> str:
            lines = [
                f"Types: {' '.join(types)}",
                f"URIs: {uri}",
                f"Suites: {' '.join(repository_suites)}",
                f"Components: {' '.join(components)}",
            ]

            if signed_by:
                lines.append(f"Signed-By: {signed_by}")

            return "\n".join(lines)

        stanzas.append(create_stanza(mirror_url, suites))

        if security_uri:
            stanzas.append(
                create_stanza(security_uri, [security_suite])
            )

        return "\n\n".join(stanzas) + "\n"

    # Legacy one-line .list format.
    lines = []

    options = (
        f"[signed-by={signed_by}] "
        if signed_by
        else ""
    )

    for repository_type in types:
        for suite in suites:
            lines.append(
                f"{repository_type} {options}{mirror_url} "
                f"{suite} {' '.join(components)}"
            )

    if security_uri:
        for repository_type in types:
            lines.append(
                f"{repository_type} {options}{security_uri} "
                f"{security_suite} {' '.join(components)}"
            )

    return "\n".join(lines) + "\n"


def save_sources(
    mirror_url: str,
    output_path: str | Path,
    source_config: dict[str, Any],
    force: bool = False,
) -> Path:
    """Generate and atomically save an APT source configuration."""

    output_path = Path(output_path).expanduser()

    if output_path.suffix.lower() not in {".list", ".sources"}:
        raise ValueError(
            "Output path must have a .list or .sources extension."
        )

    if output_path.is_symlink():
        raise ValueError("Refusing to write to a symbolic link.")

    if output_path.exists():
        if output_path.is_dir():
            raise ValueError("Output path must be a file, not a directory.")

        if not force:
            raise FileExistsError(
                f"{output_path} already exists. Use --force to overwrite it."
            )

    content = generate_sources(
        mirror_url=mirror_url,
        source_config=source_config,
        extension=output_path.suffix,
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            delete=False,
        ) as file:
            temp_path = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.chmod(temp_path, 0o644)
        os.replace(temp_path, output_path)

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    return output_path