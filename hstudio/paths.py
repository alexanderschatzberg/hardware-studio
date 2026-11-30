"""Where things are: the project root, KiCad, and the tools installed next to this interpreter."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

MARKERS = (".rev", "interfaces.yaml", ".mcp.json", ".git")
MAC_KICAD = Path("/Applications/KiCad/KiCad.app/Contents")
FLATPAK_ID = "org.kicad.KiCad"


def extend_path():
    """Apps started from a Mac's Dock or an editor get a bare PATH; add where the tools are."""
    have = os.environ.get("PATH", "").split(os.pathsep)
    extra = [str(Path.home() / ".local/bin")]
    if sys.platform == "darwin":
        extra += ["/opt/homebrew/bin", "/usr/local/bin"]
    os.environ["PATH"] = os.pathsep.join([*have, *(p for p in extra if p not in have)])


def project_root(start: Path | None = None) -> Path:
    """The repository: CLAUDE_PROJECT_DIR, else the nearest parent with a marker, else here."""
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and start is None:
        return Path(env).resolve()
    here = (start or Path.cwd()).resolve()
    for d in (here, *here.parents):
        if any((d / m).exists() for m in MARKERS):
            return d
    return here


def env_bin(name: str) -> str | None:
    """A program from our own locked environment, then PATH."""
    own = Path(sys.executable).parent / name
    return str(own) if own.exists() else shutil.which(name)


def _flatpak_kicad() -> bool:
    if not shutil.which("flatpak"):
        return False
    return subprocess.run(["flatpak", "info", FLATPAK_ID], capture_output=True).returncode == 0


def kicad_command(tool: str) -> list[str] | None:
    """argv prefix for kicad-cli, pcbnew, kicad or python (the one that can import pcbnew)."""
    mac = {
        "kicad-cli": MAC_KICAD / "MacOS/kicad-cli",
        "kicad": MAC_KICAD / "MacOS/kicad",
        "pcbnew": MAC_KICAD / "Applications/pcbnew.app/Contents/MacOS/pcbnew",
        "python": MAC_KICAD / "Frameworks/Python.framework/Versions/Current/bin/python3",
    }[tool]
    if mac.exists():
        return [str(mac)]
    if tool != "python" and (found := shutil.which(tool)):
        return [found]
    if tool == "python":
        for py in ("/usr/bin/python3", shutil.which("python3") or ""):
            if py and os.path.exists(py) and subprocess.run(
                [py, "-c", "import pcbnew"], capture_output=True, cwd="/"
            ).returncode == 0:
                return [py]
    if _flatpak_kicad():
        return ["flatpak", "run", f"--command={'python3' if tool == 'python' else tool}", FLATPAK_ID]
    return None


def kicad_version() -> tuple[int, ...] | None:
    cmd = kicad_command("kicad-cli")
    if not cmd:
        return None
    r = subprocess.run([*cmd, "version"], capture_output=True, text=True)
    m = re.search(r"^(\d+)\.(\d+)\.(\d+)", r.stdout, re.M)
    return tuple(map(int, m.groups())) if m else None


def find(root: Path, *patterns: str) -> list[Path]:
    """Files under root by glob, skipping hidden, dependency and backup folders."""
    skip = {"build", "node_modules", ".pio", ".rev", ".git", ".venv", ".claude"}
    out = []
    for pat in patterns:
        for p in root.rglob(pat):
            parts = p.relative_to(root).parts
            if any(x in skip or x.startswith(".") or x.endswith("-backups") for x in parts[:-1]):
                continue
            out.append(p)
    return sorted(set(out))
