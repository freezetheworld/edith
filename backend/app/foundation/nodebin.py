"""Where node is. The backend runs as a systemd service whose PATH does not include nvm, so a bare "node" is not found there
(tools that shell out to node failed with "No such file or directory"). Look on PATH first, then in the nvm folders, newest version first."""

import os
import re
import shutil
from pathlib import Path

from app.foundation.config import settings


def _version(path: Path) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", path.parts[-3]))


def node_bin() -> str | None:
    """The node executable to run, or None if there is none. settings.node_bin overrides everything."""
    if settings.node_bin and Path(settings.node_bin).is_file():
        return settings.node_bin
    if found := shutil.which("node"):
        return found
    nvm = Path(os.environ.get("NVM_DIR") or Path.home() / ".nvm") / "versions" / "node"
    candidates = [p for p in nvm.glob("v*/bin/node") if p.is_file()]
    return str(max(candidates, key=_version)) if candidates else None


def node_env() -> dict[str, str]:
    """os.environ with node's folder on PATH, for programs that start node themselves."""
    env = dict(os.environ)
    if node := node_bin():
        env["PATH"] = f"{Path(node).parent}{os.pathsep}{env.get('PATH', '')}"
    return env
