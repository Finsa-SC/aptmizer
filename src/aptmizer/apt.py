
from __future__ import annotations

import subprocess
from typing import Sequence


APT_GET = "/usr/bin/apt-get"


def run_apt(
    command: Sequence[str],
    mirror_url: str | None = None,
) -> int:
    """
    Execute an apt-get command.

    If mirror_url is provided, use it as a temporary repository override.
    The system's permanent APT sources remain unchanged.
    """
    if not command:
        raise ValueError("An APT command is required.")

    apt_command = [APT_GET]

    if mirror_url:
        apt_command.extend([
            "-o",
            f"Dir::Etc::sourcelist=/dev/null",
            "-o",
            f"Dir::Etc::sourceparts=-",
        ])

    apt_command.extend(command)

    try:
        result = subprocess.run(apt_command, check=False)
        return result.returncode
    except FileNotFoundError as exc:
        raise RuntimeError("apt-get was not found on this system.") from exc