from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile

from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


APT_ROOT = Path("/etc/apt")
BACKUP_DIR = Path("/var/backups/aptmizer")


# ---------------------------------------------------------------------------
# General utilities
# ---------------------------------------------------------------------------

def require_root(apt_root: Path = APT_ROOT) -> None:
    """Require root only when modifying the real system APT directory."""
    if apt_root.resolve() == APT_ROOT.resolve() and os.geteuid() != 0:
        raise PermissionError(
            "Modifying system APT configuration requires root. "
            "Run with sudo."
        )


def discover_sources(apt_root: Path = APT_ROOT) -> list[Path]:
    """Find regular APT source files under an APT root."""
    source_dir = apt_root / "sources.list.d"
    sources: list[Path] = []

    if source_dir.is_dir() and not source_dir.is_symlink():
        sources.extend(source_dir.glob("*.sources"))
        sources.extend(source_dir.glob("*.list"))

    legacy_file = apt_root / "sources.list"

    if legacy_file.is_file() and not legacy_file.is_symlink():
        sources.append(legacy_file)

    return sorted(
        path
        for path in set(sources)
        if path.is_file() and not path.is_symlink()
    )


def validate_repository_uri(uri: str) -> str:
    """Validate an HTTP(S) repository URI and remove trailing slashes."""
    if not isinstance(uri, str) or not uri or uri != uri.strip():
        raise ValueError(
            "Repository URI must be a non-empty, trimmed string."
        )

    if any(char.isspace() or ord(char) < 32 for char in uri):
        raise ValueError(
            "Repository URI contains whitespace or control characters."
        )

    try:
        parsed = urlsplit(uri)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"Invalid repository URI: {uri!r}") from exc

    if (
        parsed.scheme.lower() not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"Invalid HTTP(S) repository URI: {uri!r}")

    return uri.rstrip("/")


def normalize_url(url: str) -> str:
    """Validate a mirror URL and ensure one trailing slash."""
    return validate_repository_uri(url) + "/"


def sha256_file(path: Path) -> str:
    """Calculate a file's SHA-256 digest."""
    digest = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)

    return digest.hexdigest()


def atomic_write(path: Path, content: bytes) -> None:
    """Atomically replace an existing regular file."""
    if path.is_symlink():
        raise ValueError(f"Refusing to modify symbolic link: {path}")

    if not path.is_file():
        raise FileNotFoundError(
            f"Expected an existing regular file: {path}"
        )

    stat = path.stat()
    temp_path: Path | None = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=".aptmizer-",
            delete=False,
        ) as file:
            temp_path = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.chmod(temp_path, stat.st_mode & 0o7777)

        if os.geteuid() == 0:
            os.chown(temp_path, stat.st_uid, stat.st_gid)

        os.replace(temp_path, path)

        directory_fd = os.open(
            path.parent,
            os.O_RDONLY | os.O_DIRECTORY,
        )

        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _safe_relative_path(value: Any) -> Path:
    """Validate a relative path supplied by a backup manifest."""
    if not isinstance(value, str) or not value:
        raise ValueError("Invalid path in backup manifest.")

    path = Path(value)

    if (
        path.is_absolute()
        or "\\" in value
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ValueError(
            f"Unsafe path in backup manifest: {value!r}"
        )

    return path


def _check_path_components(root: Path, relative: Path) -> Path:
    """Reject symlinks in any component beneath a trusted root."""
    root = root.resolve()
    current = root

    for part in relative.parts:
        current = current / part

        if current.is_symlink():
            raise RuntimeError(
                f"Refusing to follow symbolic link: {current}"
            )

    resolved = current.resolve(strict=False)

    if not resolved.is_relative_to(root):
        raise RuntimeError(
            f"Path escapes its permitted directory: {relative}"
        )

    return current


# ---------------------------------------------------------------------------
# Deb822 source parsing
# ---------------------------------------------------------------------------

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
    """Replace the first repository URI in Deb822 sources."""
    mirror_url = normalize_url(mirror_url).rstrip("/")
    stanzas = parse_stanzas(content)

    for index, stanza in enumerate(stanzas):
        if re.search(r"(?im)^Enabled:[ \t]*no[ \t]*$", stanza):
            continue

        lines = stanza.splitlines(keepends=True)

        for line_index, line in enumerate(lines):
            field = re.match(
                r"^([A-Za-z][A-Za-z0-9-]*):[ \t]*(.*?)(\r?\n)?$",
                line,
            )

            if not field or field.group(1).lower() != "uris":
                continue

            prefix, value, newline = field.groups()
            uris = value.split()

            if not uris:
                continue

            if len(uris) > 1:
                raise ValueError(
                    "Multiple URIs found in one repository stanza. "
                    "Refusing to modify it automatically."
                )

            lines[line_index] = (
                prefix + mirror_url + (newline or "")
            )

            stanzas[index] = "".join(lines)
            return "".join(stanzas), 1

    return "".join(stanzas), 0


# ---------------------------------------------------------------------------
# Legacy .list source parsing
# ---------------------------------------------------------------------------

def replace_list_archive_uri(
    content: str,
    mirror_url: str,
) -> tuple[str, int]:
    """Replace the first active repository URI in a .list file."""
    mirror_url = normalize_url(mirror_url).rstrip("/")

    pattern = re.compile(
        r"^(\s*(?:deb|deb-src)\s+(?:\[[^\]]*\]\s+)?)(\S+)(.*)$"
    )

    updated_lines: list[str] = []

    for line in content.splitlines(keepends=True):
        stripped = line.lstrip()

        if not stripped or stripped.startswith("#"):
            updated_lines.append(line)
            continue

        match = pattern.match(line)

        if not match:
            updated_lines.append(line)
            continue

        prefix, _, suffix = match.groups()

        updated_lines.append(prefix + mirror_url + suffix)

        updated_lines.extend(
            content.splitlines(keepends=True)[
                len(updated_lines):
            ]
        )

        return "".join(updated_lines), 1

    return "".join(updated_lines), 0



# ---------------------------------------------------------------------------
# Backup management
# ---------------------------------------------------------------------------

def create_backup(
    files: list[Path],
    apt_root: Path = APT_ROOT,
    backup_root: Path | None = None,
) -> Path:
    """Back up source files and record their original checksums."""
    apt_root = apt_root.resolve()

    if backup_root is None:
        backup_root = (
            BACKUP_DIR
            if apt_root == APT_ROOT.resolve()
            else apt_root / ".aptmizer-backups"
        )

    backup_root = Path(backup_root)

    if backup_root.is_symlink():
        raise ValueError("Backup directory cannot be a symbolic link.")

    backup_root.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime(
        "%Y%m%dT%H%M%S%fZ"
    )

    backup_path = backup_root / timestamp
    backup_path.mkdir(mode=0o700, parents=False, exist_ok=False)

    manifest: dict[str, Any] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "files": [],
    }

    try:
        for source in files:
            if source.is_symlink() or not source.is_file():
                raise ValueError(
                    f"Refusing to back up unsafe file: {source}"
                )

            relative = source.relative_to(apt_root)
            destination = backup_path / relative

            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)

            manifest["files"].append({
                "path": relative.as_posix(),
                "backup": relative.as_posix(),
                "original_sha256": sha256_file(source),
            })

        manifest_file = backup_path / "manifest.json"

        manifest_file.write_text(
            json.dumps(manifest, indent=2),
            encoding="utf-8",
        )

        os.chmod(manifest_file, 0o600)

        return backup_path

    except Exception:
        shutil.rmtree(backup_path, ignore_errors=True)
        raise


def _load_backup_manifest(
    backup_path: Path,
    apt_root: Path,
) -> dict[str, Any]:
    """Load and validate a backup manifest before using its paths."""
    manifest_path = backup_path / "manifest.json"

    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise RuntimeError("Backup manifest is missing or unsafe.")

    try:
        manifest = json.loads(
            manifest_path.read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            "Could not read backup manifest."
        ) from exc

    if (
        not isinstance(manifest, dict)
        or not isinstance(manifest.get("files"), list)
        or not manifest["files"]
    ):
        raise RuntimeError("Invalid backup manifest structure.")

    seen: set[Path] = set()

    for entry in manifest["files"]:
        if not isinstance(entry, dict):
            raise RuntimeError("Invalid backup manifest entry.")

        relative = _safe_relative_path(entry.get("path"))
        existed = entry.get("existed", True)

        if not isinstance(existed, bool):
            raise RuntimeError(
                f"Invalid original-file state: {relative}"
            )

        if relative in seen:
            raise RuntimeError(f"Duplicate backup path: {relative}")
        seen.add(relative)

        target = _check_path_components(apt_root, relative)

        if target.is_symlink() or not target.is_file():
            raise RuntimeError(f"Missing or unsafe target file: {relative}")

        backup_value = entry.get("backup")

        if existed:
            backup_relative = _safe_relative_path(backup_value)
            original = _check_path_components(
                backup_path,
                backup_relative,
            )

            if original.is_symlink() or not original.is_file():
                raise RuntimeError(
                    f"Missing or unsafe original backup: {relative}"
                )

            original_hash = entry.get("original_sha256")

            if (
                not isinstance(original_hash, str)
                or not re.fullmatch(r"[a-fA-F0-9]{64}", original_hash)
            ):
                raise RuntimeError(
                    f"Invalid original checksum: {relative}"
                )

            if sha256_file(original) != original_hash:
                raise RuntimeError(
                    f"Backup integrity check failed: {relative}"
                )
        else:
            if backup_value is not None or entry.get("original_sha256") is not None:
                raise RuntimeError(
                    f"Unexpected original backup for new file: {relative}"
                )

        applied_hash = entry.get("applied_sha256")

        if applied_hash is not None and (
            not isinstance(applied_hash, str)
            or not re.fullmatch(r"[a-fA-F0-9]{64}", applied_hash)
        ):
            raise RuntimeError(
                f"Invalid applied checksum: {relative}"
            )

    return manifest


# ---------------------------------------------------------------------------
# Apply mirror
# ---------------------------------------------------------------------------

def apply_mirror(
    mirror_url: str,
    apt_root: Path = APT_ROOT,
    backup_root: Path | None = None,
) -> dict[str, Any]:
    """Apply a mirror with backup and rollback protection."""
    require_root(apt_root)
    apt_root = apt_root.resolve()

    mirror_url = normalize_url(mirror_url).rstrip("/")

    changes: dict[Path, bytes] = {}
    originals: dict[Path, bytes] = {}

    for source in discover_sources(apt_root):
        if source.is_symlink():
            raise ValueError(
                f"Refusing to modify symbolic link: {source}"
            )

        try:
            original = source.read_bytes()
            content = original.decode("utf-8")

        except UnicodeDecodeError as exc:
            raise ValueError(
                f"APT source file is not valid UTF-8: {source}"
            ) from exc

        if source.suffix == ".sources":
            updated, count = replace_archive_uri(
                content,
                mirror_url,
            )

        elif source.suffix == ".list" or source.name == "sources.list":
            updated, count = replace_list_archive_uri(
                content,
                mirror_url,
            )
        else:
            continue

        if count:
            originals[source] = original
            changes[source] = updated.encode("utf-8")

    if not changes:
        raise RuntimeError(
            "No applicable repository entries were found."
        )

    backup_path = create_backup(
        list(changes),
        apt_root=apt_root,
        backup_root=backup_root,
    )

    manifest_path = backup_path / "manifest.json"
    attempted: list[Path] = []

    try:
        for source, content in changes.items():
            # Record before writing, in case the operation fails
            # after the replacement has already happened.
            attempted.append(source)
            atomic_write(source, content)

        manifest = json.loads(
            manifest_path.read_text(encoding="utf-8")
        )

        for entry in manifest["files"]:
            relative = _safe_relative_path(entry["path"])
            source = _check_path_components(apt_root, relative)

            entry["applied_sha256"] = sha256_file(source)

        atomic_write(
            manifest_path,
            json.dumps(manifest, indent=2).encode("utf-8"),
        )

    except Exception as exc:
        rollback_errors: list[str] = []

        for source in reversed(attempted):
            try:
                atomic_write(source, originals[source])

            except Exception as rollback_error:
                rollback_errors.append(
                    f"{source}: {rollback_error}"
                )

        if rollback_errors:
            raise RuntimeError(
                "Mirror application failed and rollback was incomplete: "
                + "; ".join(rollback_errors)
                + f". Backup retained at: {backup_path}"
            ) from exc

        shutil.rmtree(backup_path, ignore_errors=True)
        raise

    return {
        "mirror": mirror_url,
        "changed_files": [str(path) for path in changes],
        "backup": str(backup_path),
    }


# ---------------------------------------------------------------------------
# Restore backup
# ---------------------------------------------------------------------------

def _fsync_directory(directory: Path) -> None:
    """Persist directory-entry changes."""
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _restore_file_state(path: Path, content: bytes) -> None:
    """Atomically create or replace a regular file during rollback."""
    if path.is_symlink():
        raise ValueError(f"Refusing to modify symbolic link: {path}")

    if path.is_file():
        atomic_write(path, content)
        return

    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=".aptmizer-",
            delete=False,
        ) as file:
            temp_path = Path(file.name)
            file.write(content)
            file.flush()
            os.fsync(file.fileno())

        os.chmod(temp_path, 0o644)
        os.link(temp_path, path)
        _fsync_directory(path.parent)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def restore_backup(
    apt_root: Path = APT_ROOT,
    backup_root: Path | None = None,
) -> dict[str, Any]:
    """Restore the latest backup without overwriting external changes."""
    require_root(apt_root)
    apt_root = apt_root.resolve()

    if backup_root is None:
        backup_root = (
            BACKUP_DIR
            if apt_root == APT_ROOT.resolve()
            else apt_root / ".aptmizer-backups"
        )

    backup_root = Path(backup_root)

    if backup_root.is_symlink() or not backup_root.is_dir():
        raise FileNotFoundError(
            "No safe APTmizer backup directory was found."
        )

    backups = sorted(
        path
        for path in backup_root.iterdir()
        if (
            path.is_dir()
            and not path.is_symlink()
            and (path / "manifest.json").is_file()
            and not (path / "manifest.json").is_symlink()
        )
    )

    if not backups:
        raise FileNotFoundError("No APTmizer backup was found.")

    backup_path = backups[-1]
    manifest = _load_backup_manifest(backup_path, apt_root)

    restore_items: list[tuple[Path, Path | None, bool]] = []

    # Validate every file before modifying any file.
    for entry in manifest["files"]:
        relative = _safe_relative_path(entry["path"])
        target = _check_path_components(apt_root, relative)
        existed = entry.get("existed", True)

        original: Path | None = None
        if existed:
            backup_relative = _safe_relative_path(entry["backup"])
            original = _check_path_components(
                backup_path,
                backup_relative,
            )

        applied_hash = entry.get("applied_sha256")
        if not applied_hash:
            raise RuntimeError(
                f"Backup has no completed-application checksum: {relative}"
            )

        if sha256_file(target) != applied_hash:
            raise RuntimeError(
                f"{target} changed after APTmizer saved it. "
                "Refusing to overwrite external changes."
            )

        restore_items.append((target, original, existed))

    before_restore = {
        target: target.read_bytes()
        for target, _, _ in restore_items
    }

    try:
        for target, original, existed in restore_items:
            if existed:
                assert original is not None
                atomic_write(target, original.read_bytes())
            else:
                target.unlink()
                _fsync_directory(target.parent)

    except Exception as exc:
        rollback_errors: list[str] = []

        for target, content in reversed(list(before_restore.items())):
            try:
                _restore_file_state(target, content)
            except Exception as rollback_error:
                rollback_errors.append(
                    f"{target}: {rollback_error}"
                )

        if rollback_errors:
            raise RuntimeError(
                "Restore failed and rollback was incomplete: "
                + "; ".join(rollback_errors)
            ) from exc

        raise

    return {
        "restored_files": [str(target) for target, _, _ in restore_items],
        "removed_files": [
            str(target)
            for target, _, existed in restore_items
            if not existed
        ],
        "backup": str(backup_path),
    }


# ---------------------------------------------------------------------------
# Inspect active repositories
# ---------------------------------------------------------------------------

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
                    if re.match(
                        r"^[A-Za-z][A-Za-z0-9-]*:",
                        line,
                    ):
                        reading_uris = (
                            line.split(":", 1)[0].lower() == "uris"
                        )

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


# ---------------------------------------------------------------------------
# Source configuration validation
# ---------------------------------------------------------------------------

def validate_source_config(
    source_config: dict[str, Any],
) -> dict[str, Any]:
    """Validate and normalize repository-generation configuration."""
    if not isinstance(source_config, dict):
        raise ValueError(
            "Missing [sources] configuration."
        )

    types = source_config.get("types", ["deb"])
    suites = source_config.get("suites")
    components = source_config.get("components")
    security_uri = source_config.get("security_uri")
    security_suite = source_config.get("security_suite")
    signed_by = source_config.get("signed_by")

    if (
        not isinstance(types, list)
        or not types
        or any(not isinstance(item, str) for item in types)
        or any(item not in {"deb", "deb-src"} for item in types)
    ):
        raise ValueError(
            "'sources.types' must contain 'deb' or 'deb-src'."
        )

    if len(set(types)) != len(types):
        raise ValueError(
            "'sources.types' contains duplicate entries."
        )

    token_pattern = re.compile(
        r"^[A-Za-z0-9][A-Za-z0-9.+:_-]*$"
    )

    for field_name, values in (
        ("suites", suites),
        ("components", components),
    ):
        if not isinstance(values, list) or not values:
            raise ValueError(
                f"'sources.{field_name}' must be a non-empty list."
            )

        if any(
            not isinstance(value, str)
            or not token_pattern.fullmatch(value)
            for value in values
        ):
            raise ValueError(
                f"Invalid value in 'sources.{field_name}'."
            )

        if len(set(values)) != len(values):
            raise ValueError(
                f"'sources.{field_name}' contains duplicate entries."
            )

    if (security_uri is None) != (security_suite is None):
        raise ValueError(
            "'security_uri' and 'security_suite' "
            "must be configured together."
        )

    if security_uri is not None:
        security_uri = validate_repository_uri(security_uri)

        if (
            not isinstance(security_suite, str)
            or not token_pattern.fullmatch(security_suite)
        ):
            raise ValueError(
                "Invalid 'sources.security_suite'."
            )

    if signed_by is not None:
        if (
            not isinstance(signed_by, str)
            or not signed_by
            or signed_by != signed_by.strip()
            or any(
                char.isspace() or ord(char) < 32
                for char in signed_by
            )
        ):
            raise ValueError(
                "Invalid 'sources.signed_by'."
            )

    return {
        "types": types,
        "suites": suites,
        "components": components,
        "security_uri": security_uri,
        "security_suite": security_suite,
        "signed_by": signed_by,
    }


# ---------------------------------------------------------------------------
# Generate APT source configuration
# ---------------------------------------------------------------------------
def generate_sources(
    mirror_url: str,
    source_config: dict[str, Any],
    extension: str = ".sources",
) -> str:
    """Generate a standalone APT source configuration."""
    extension = extension.lower()
    signature = generate_signature()

    if extension not in {".list", ".sources"}:
        raise ValueError(
            "Unsupported output format. Use .list or .sources."
        )

    settings = validate_source_config(source_config)

    mirror_url = validate_repository_uri(mirror_url)

    security_uri = settings["security_uri"]
    types = settings["types"]
    suites = settings["suites"]
    components = settings["components"]
    security_suite = settings["security_suite"]
    signed_by = settings["signed_by"]

    if extension == ".sources":
        stanzas: list[str] = []

        def create_stanza(
            uri: str,
            repository_suites: list[str],
        ) -> str:
            lines = [
                f"Types: {' '.join(types)}",
                f"URIs: {uri}",
                f"Suites: {' '.join(repository_suites)}",
                f"Components: {' '.join(components)}",
            ]

            if signed_by:
                lines.append(f"Signed-By: {signed_by}")

            return "\n".join(lines)

        stanzas.append(
            create_stanza(mirror_url, suites)
        )

        if security_uri:
            stanzas.append(
                create_stanza(
                    security_uri,
                    [security_suite],
                )
            )

        return signature + "\n" + "\n\n".join(stanzas) + "\n"

    # Legacy one-line .list format.
    lines: list[str] = []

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

    return signature + "\n" + "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Save generated APT source configuration
# ---------------------------------------------------------------------------

def save_sources(
    mirror_url: str,
    output_path: str | Path,
    force: bool = False,
    apt_root: Path = APT_ROOT,
    backup_root: Path | None = None,
) -> Path:
    """Save a mirror by modifying an existing APT source configuration.

    If output_path exists, its content is used as the source.
    Otherwise, exactly one matching source file is required as a template.

    Files saved beneath apt_root are registered with restore_backup().
    Files saved elsewhere remain standalone exports.
    """

    mirror_url = normalize_url(mirror_url).rstrip("/")

    output_path = Path(output_path).expanduser()

    if not output_path.is_absolute():
        output_path = Path.cwd() / output_path

    output_path = Path(os.path.abspath(output_path))

    extension = output_path.suffix.lower()

    if extension not in {".list", ".sources"}:
        raise ValueError(
            "Output path must have a .list or .sources extension."
        )

    if output_path.is_symlink():
        raise ValueError(
            f"Refusing to write to a symbolic link: {output_path}"
        )

    existed = output_path.exists()

    if existed:
        if not output_path.is_file():
            raise ValueError("Output path must be a regular file.")

        if not force:
            raise FileExistsError(
                f"{output_path} already exists. "
                "Use --force to overwrite it."
            )

        source_file = output_path

    else:
        # Find an existing source file with the same format.
        candidates: list[Path] = []

        for candidate in discover_sources(Path(apt_root)):
            if candidate.suffix.lower() != extension:
                continue

            try:
                candidate_content = candidate.read_text(
                    encoding="utf-8"
                )
            except UnicodeDecodeError as exc:
                raise ValueError(
                    f"APT source file is not valid UTF-8: {candidate}"
                ) from exc

            if extension == ".sources":
                _, count = replace_archive_uri(
                    candidate_content,
                    mirror_url,
                )
            else:
                _, count = replace_list_archive_uri(
                    candidate_content,
                    mirror_url,
                )

            if count:
                candidates.append(candidate)

        if not candidates:
            raise RuntimeError(
                "No existing source file with a usable repository URI was found."
            )

        if len(candidates) > 1:
            paths = ", ".join(str(path) for path in candidates)
            raise RuntimeError(
                "Multiple matching source files were found. "
                "Specify an existing destination file to avoid ambiguity: "
                f"{paths}"
            )

        source_file = candidates[0]

    # Read the selected source configuration.
    try:
        original = source_file.read_bytes()
        content = original.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"APT source file is not valid UTF-8: {source_file}"
        ) from exc

    # Modify the first applicable repository URI.
    if extension == ".sources":
        updated, replacements = replace_archive_uri(
            content,
            mirror_url,
        )
    else:
        updated, replacements = replace_list_archive_uri(
            content,
            mirror_url,
        )

    if replacements == 0:
        raise RuntimeError(
            f"No usable repository URI found in {source_file}."
        )

    new_content = updated.encode("utf-8")

    apt_root = Path(apt_root).expanduser().resolve()
    managed_relative: Path | None = None

    try:
        managed_relative = output_path.relative_to(apt_root)
    except ValueError:
        pass

    if managed_relative is not None:
        if not managed_relative.parts:
            raise ValueError(
                "Output path must be a file beneath the APT root."
            )

        output_path = _check_path_components(
            apt_root,
            managed_relative,
        )

        require_root(apt_root)

    # Create the destination directory only after validation succeeds.
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.parent.is_symlink():
        raise ValueError(
            "Output directory cannot be a symbolic link."
        )

    # Preserve the destination's metadata when overwriting.
    # For a new destination, inherit metadata from the source file.
    metadata_source = output_path if existed else source_file
    source_stat = metadata_source.stat()

    original_content = output_path.read_bytes() if existed else None

    backup_path: Path | None = None
    manifest_path: Path | None = None

    if managed_relative is not None:
        if backup_root is None:
            backup_root = (
                BACKUP_DIR
                if apt_root == APT_ROOT.resolve()
                else apt_root / ".aptmizer-backups"
            )

        backup_root = Path(backup_root)

        if backup_root.is_symlink():
            raise ValueError(
                "Backup directory cannot be a symbolic link."
            )

        backup_root.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now(timezone.utc).strftime(
            "%Y%m%dT%H%M%S%fZ"
        )

        backup_path = backup_root / timestamp
        backup_path.mkdir(
            mode=0o700,
            parents=False,
            exist_ok=False,
        )

        manifest_path = backup_path / "manifest.json"

        try:
            backup_relative: str | None = None
            original_hash: str | None = None

            if existed:
                backup_relative = managed_relative.as_posix()
                backup_file = backup_path / managed_relative
                backup_file.parent.mkdir(
                    parents=True,
                    exist_ok=True,
                )

                shutil.copy2(output_path, backup_file)
                original_hash = sha256_file(output_path)

            manifest = {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "files": [{
                    "path": managed_relative.as_posix(),
                    "backup": backup_relative,
                    "original_sha256": original_hash,
                    "existed": existed,
                }],
            }

            manifest_path.write_text(
                json.dumps(manifest, indent=2),
                encoding="utf-8",
            )

            os.chmod(manifest_path, 0o600)

        except Exception:
            shutil.rmtree(backup_path, ignore_errors=True)
            raise

    temp_path: Path | None = None
    saved = False

    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=output_path.parent,
            prefix=".aptmizer-",
            delete=False,
        ) as file:
            temp_path = Path(file.name)
            file.write(new_content)
            file.flush()
            os.fsync(file.fileno())

        os.chmod(temp_path, source_stat.st_mode & 0o7777)

        if os.geteuid() == 0:
            os.chown(
                temp_path,
                source_stat.st_uid,
                source_stat.st_gid,
            )

        if existed:
            os.replace(temp_path, output_path)
            temp_path = None
        else:
            # Atomic creation that refuses to overwrite an existing file.
            os.link(temp_path, output_path)
            temp_path.unlink()
            temp_path = None

        _fsync_directory(output_path.parent)
        saved = True

        if manifest_path is not None:
            manifest = json.loads(
                manifest_path.read_text(encoding="utf-8")
            )

            manifest["files"][0]["applied_sha256"] = sha256_file(
                output_path
            )

            atomic_write(
                manifest_path,
                json.dumps(manifest, indent=2).encode("utf-8"),
            )

    except Exception as exc:
        rollback_error: Exception | None = None

        if saved:
            try:
                if existed:
                    assert original_content is not None
                    atomic_write(output_path, original_content)
                else:
                    output_path.unlink(missing_ok=True)
                    _fsync_directory(output_path.parent)

            except Exception as error:
                rollback_error = error

        if backup_path is not None and rollback_error is None:
            shutil.rmtree(backup_path, ignore_errors=True)

        if rollback_error is not None:
            raise RuntimeError(
                "Saving failed and rollback was incomplete: "
                f"{rollback_error}. Backup retained at: {backup_path}"
            ) from exc

        raise

    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    return output_path


## Generate Signature
def generate_signature() -> str:
    """Generate APTmizer ownership comments."""
    try:
        tool_version = version("aptmizer")
    except PackageNotFoundError:
        tool_version = "development"

    generated_at = datetime.now(timezone.utc).isoformat(
        timespec="seconds"
    )

    return (
        "# Managed by APTmizer\n"
        f"# Version: {tool_version}\n"
        f"# Generated: {generated_at}\n"
        "# https://github.com/Finsa-SC/aptmizer\n"
    )


def validate_save_target(
    output_path: str | Path,
    force: bool = False,
    apt_root: Path = APT_ROOT,
) -> Path:
    output_path = Path(output_path).expanduser()

    # Normalize the path without resolving symlinks.
    if not output_path.is_absolute():
        output_path = Path.cwd() / output_path

    output_path = Path(os.path.abspath(output_path))

    # Validate file extension.
    if output_path.suffix.lower() not in {".list", ".sources"}:
        raise ValueError(
            "Output file must use either .list or .sources extension."
        )

    # Reject a symlink at the destination.
    if output_path.is_symlink():
        raise ValueError(
            f"Output path cannot be a symbolic link: {output_path}"
        )

    # Validate an existing destination.
    if output_path.exists():
        if not output_path.is_file():
            raise ValueError(
                f"Output path is not a regular file: {output_path}"
            )

        if not force:
            raise FileExistsError(
                f"{output_path} already exists. Use --force to overwrite it."
            )

    # Validate the parent directory without creating it.
    parent = output_path.parent

    if parent.exists():
        if parent.is_symlink():
            raise ValueError(
                f"Parent directory cannot be a symbolic link: {parent}"
            )

        if not parent.is_dir():
            raise ValueError(
                f"Parent path is not a directory: {parent}"
            )

    else:
        # Walk upward until we find an existing ancestor.
        ancestor = parent

        while not ancestor.exists():
            if ancestor == ancestor.parent:
                raise ValueError(
                    f"Cannot find an existing parent directory for {output_path}"
                )

            ancestor = ancestor.parent

        if ancestor.is_symlink() or not ancestor.is_dir():
            raise ValueError(
                f"Invalid parent directory: {ancestor}"
            )

    # Determine whether this is a managed APT configuration path.
    apt_root = Path(apt_root).expanduser().resolve()

    try:
        relative_path = output_path.relative_to(apt_root)
    except ValueError:
        # Standalone exports do not require root privileges.
        return output_path

    # Check existing components under apt_root for symlinks.
    current = apt_root

    for part in relative_path.parts[:-1]:
        current = current / part

        if current.is_symlink():
            raise ValueError(
                f"APT path contains a symbolic link: {current}"
            )

        if current.exists() and not current.is_dir():
            raise ValueError(
                f"APT path component is not a directory: {current}"
            )

    # Managed APT configuration changes require root privileges.
    require_root(apt_root)

    return output_path