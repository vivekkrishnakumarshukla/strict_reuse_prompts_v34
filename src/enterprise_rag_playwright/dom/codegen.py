from __future__ import annotations

import subprocess
from typing import Optional

def launch_codegen(url: str, storage_state: Optional[str] = None) -> int:
    cmd = ["npx", "playwright", "codegen", url]
    if storage_state:
        cmd.extend(["--load-storage", storage_state])
    return subprocess.call(cmd)
