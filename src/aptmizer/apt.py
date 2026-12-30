
from __future__ import annotations

import subprocess
from typing import Sequence


APT_GET = "/usr/bin/apt-get"


def run_apt(command: Sequence[str]) -> int:
    """Execute an apt-get command without changing configured repositories."""
    if not command:
        raise ValueError("An APT command is required.")

    apt_command = [APT_GET, *command]

    try:
        result = subprocess.run(apt_command, check=False)
        return result.returncode
    except FileNotFoundError as exc:
        raise RuntimeError("apt-get was not found on this system.") from exc