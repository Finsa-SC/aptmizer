from __future__ import annotations

import platform
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Distribution:
    """Information about the detected Linux distribution."""

    id: str
    id_like: tuple[str, ...]
    version_id: str
    codename: str
    family: str
    architecture: str
    base_id: str
    base_codename: str


def read_os_release(path: Path = Path("/etc/os-release")) -> dict[str, str]:
    """Read and parse an os-release file."""

    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"Cannot read operating system information: {path}") from exc

    data: dict[str, str] = {}

    for line in content.splitlines():
        line = line.strip()

        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)

        try:
            parsed = shlex.split(value, comments=False, posix=True)
        except ValueError as exc:
            raise RuntimeError(
                f"Invalid value in os-release field {key}"
            ) from exc

        data[key] = parsed[0] if parsed else ""

    return data


def detect_architecture() -> str:
    """Detect the Debian package architecture."""

    try:
        result = subprocess.run(
            ["dpkg", "--print-architecture"],
            capture_output=True,
            text=True,
            check=True,
            timeout=2,
        )

        architecture = result.stdout.strip()

        if architecture:
            return architecture

    except (OSError, subprocess.SubprocessError):
        pass

    # Fallback for systems where dpkg is unavailable.
    machine = platform.machine().lower()

    architecture_map = {
        "x86_64": "amd64",
        "amd64": "amd64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "i386": "i386",
        "i486": "i386",
        "i586": "i386",
        "i686": "i386",
        "armv7l": "armhf",
        "armv6l": "armhf",
        "riscv64": "riscv64",
    }

    return architecture_map.get(machine, machine)


def detect_distribution(
    os_release_path: Path = Path("/etc/os-release"),
    architecture: str | None = None,
) -> Distribution:
    """Detect the distribution and its repository family."""

    data = read_os_release(os_release_path)

    distro_id = data.get("ID", "").lower()
    id_like = tuple(data.get("ID_LIKE", "").lower().split())

    version_id = data.get("VERSION_ID", "")
    codename = data.get("VERSION_CODENAME", "")

    # Identify the repository family.
    if distro_id in {"ubuntu", "linuxmint", "pop"}:
        family = "ubuntu"
        base_id = "ubuntu"

    elif distro_id in {"debian", "proxmox"}:
        family = "debian"
        base_id = "debian"

    elif "ubuntu" in id_like:
        family = "ubuntu"
        base_id = "ubuntu"

    elif "debian" in id_like:
        family = "debian"
        base_id = "debian"

    else:
        family = "unknown"
        base_id = ""

    # Derivatives may expose their upstream codename separately.
    base_codename = (
        data.get("UBUNTU_CODENAME", "")
        if base_id == "ubuntu"
        else data.get("DEBIAN_CODENAME", "")
    )

    if not base_codename and base_id:
        base_codename = codename

    return Distribution(
        id=distro_id,
        id_like=id_like,
        version_id=version_id,
        codename=codename,
        family=family,
        architecture=architecture or detect_architecture(),
        base_id=base_id,
        base_codename=base_codename,
    )
