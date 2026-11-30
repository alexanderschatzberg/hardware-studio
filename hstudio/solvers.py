"""Runs batch solvers. The only place that knows where they run.

Today there is one backend: a local container, no network, with only the project mounted. A cloud
backend (Modal, say) would be another function with the same signature, chosen by HSTUDIO_BACKEND.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__

IMAGE = os.environ.get("HSTUDIO_IMAGE", f"hardware-studio/solvers:{__version__}")
TOOLS = ["ngspice", "gmsh", "ccx", "blockMesh", "snappyHexMesh", "simpleFoam", "icoFoam", "buoyantSimpleFoam",
         "openEMS", "renode", "freerouting", "python3", "bash"]


def engine() -> str | None:
    return next((e for e in ("docker", "podman") if shutil.which(e)), None)


def _down(eng: str) -> str:
    if sys.platform != "darwin":
        return f"the {eng} service is not running"
    if eng == "podman":
        return "podman is not running; run: podman machine start"
    if shutil.which("colima"):
        return "Docker is not running; run: colima start"
    return "Docker is not running; open Docker Desktop (or OrbStack)"


def image_ready() -> tuple[bool, str]:
    eng = engine()
    if not eng:
        return False, "no docker or podman"
    r = subprocess.run([eng, "image", "inspect", IMAGE], capture_output=True, text=True)
    if r.returncode == 0:
        return True, f"{eng} {IMAGE}"
    if "permission denied" in r.stderr.lower():
        return False, "docker refuses this user; log out and in again after joining the docker group"
    if any(x in r.stderr.lower() for x in ("cannot connect", "failed to connect")):  # Docker 29 says the second
        return False, _down(eng)
    return False, f"image {IMAGE} is not built; run: hstudio build-solvers"


def local_argv(argv: list[str], root: Path, cwd: Path) -> list[str]:
    eng = engine()
    if not eng:
        raise RuntimeError("no docker or podman")
    rel = cwd.resolve().relative_to(root.resolve())
    cmd = [eng, "run", "--rm", "-i", "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "-v", f"{root.resolve()}:/work", "-w", str(Path("/work") / rel)]
    if eng == "docker":  # files it writes belong to the caller; rootless podman already maps that way
        cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
    elif eng == "podman":
        cmd += ["--userns=keep-id"]
    return [*cmd, IMAGE, *argv]


BACKENDS = {"local": local_argv}


def argv_for(argv: list[str], root: Path, cwd: Path) -> list[str]:
    name = os.environ.get("HSTUDIO_BACKEND", "local")
    if name not in BACKENDS:
        raise RuntimeError(f"unknown HSTUDIO_BACKEND {name!r}; available: {', '.join(BACKENDS)}")
    return BACKENDS[name](argv, root, cwd)
