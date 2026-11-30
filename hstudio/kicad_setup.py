"""Gives a fresh KiCad its library tables and turns on its API, without overwriting anything."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .paths import FLATPAK_ID, MAC_KICAD, kicad_command, kicad_version


def config_dir(version: tuple[int, ...]) -> Path:
    v = f"{version[0]}.{version[1]}"
    if env := os.environ.get("KICAD_CONFIG_HOME"):
        return Path(env)
    if sys.platform == "darwin":
        return Path.home() / "Library/Preferences/kicad" / v
    cmd = kicad_command("kicad-cli") or []
    if cmd[:1] == ["flatpak"]:
        return Path.home() / ".var/app" / FLATPAK_ID / "config/kicad" / v
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kicad" / v


def template_dir() -> Path | None:
    for d in (Path("/usr/share/kicad/template"), MAC_KICAD / "SharedSupport/template"):
        if (d / "sym-lib-table").exists():
            return d
    if shutil.which("flatpak"):
        r = subprocess.run(["flatpak", "info", "--show-location", FLATPAK_ID], capture_output=True, text=True)
        if r.returncode == 0:
            base = Path(r.stdout.strip())
            for d in (base / "files/share/kicad/template", base / "files/extensions/Library/template"):
                if (d / "sym-lib-table").exists():
                    return d
    return None


def setup() -> list[str]:
    version = kicad_version()
    if not version:
        raise RuntimeError("KiCad is not installed")
    cfg, notes = config_dir(version), []
    cfg.mkdir(parents=True, exist_ok=True)
    tmpl = template_dir()
    for name in ("sym-lib-table", "fp-lib-table"):
        if (cfg / name).exists():
            continue
        if tmpl and (tmpl / name).exists():
            shutil.copyfile(tmpl / name, cfg / name)
            notes.append(f"added {cfg / name}")
        else:
            notes.append(f"could not find KiCad's default {name}; open KiCad once to create it")
    common = cfg / "kicad_common.json"
    data = {}
    if common.exists():
        data = json.loads(common.read_text())
    if not data.get("api", {}).get("enable_server"):
        if common.exists():
            shutil.copyfile(common, common.with_suffix(".json.before-hstudio"))
        data.setdefault("api", {})["enable_server"] = True
        common.write_text(json.dumps(data, indent=2) + "\n")
        notes.append(f"turned on KiCad's API in {common}")
    return notes or ["KiCad was already set up"]
