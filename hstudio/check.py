"""The gate: does this project hold together? Every check is pass, fail or not applicable.

A check that has something to look at but cannot run is a failure, never a silent skip.
"""
from __future__ import annotations

import itertools
import json
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from . import solvers
from .paths import env_bin, find, kicad_command


@dataclass
class Result:
    name: str
    status: str  # pass | fail | n/a
    detail: str = ""


def _num(v, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"{what} must be a number, got {v!r}")
    return float(v)


def _run(cmd: list[str], cwd: Path, timeout: int = 900) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, f"took longer than {timeout} s"


def load_interfaces(root: Path) -> dict | None:
    p = root / "interfaces.yaml"
    if not p.exists():
        return None
    data = yaml.safe_load(p.read_text()) or {}
    if not isinstance(data, dict):
        raise ValueError("interfaces.yaml must be a mapping")
    return data


# --- interface file -------------------------------------------------------------------------

def check_power(spec: dict) -> Result:
    rails = spec.get("power") or []
    if not rails:
        return Result("power budget", "n/a", "no power rails in interfaces.yaml")
    bad, ok = [], []
    for r in rails:
        name = r.get("rail", "?")
        supply = _num(r.get("supply_ma"), f"{name}.supply_ma")
        margin = _num(r.get("margin", 0.2), f"{name}.margin")
        used = sum(_num(x.get("ma"), f"{name} load {x.get('name')}") for x in r.get("loads") or [])
        line = f"{name}: {used:g} of {supply:g} mA, {margin:.0%} margin required"
        (bad if used > supply * (1 - margin) else ok).append(line)
    return Result("power budget", "fail" if bad else "pass", "; ".join(bad or ok))


def check_pins(spec: dict) -> Result:
    pins = spec.get("pins") or []
    if not pins:
        return Result("pin map", "n/a", "no pins in interfaces.yaml")
    seen: dict[tuple[str, str], str] = {}
    bad = []
    for p in pins:
        key, sig = (str(p.get("device")), str(p.get("pin"))), str(p.get("signal"))
        if key in seen and seen[key] != sig:
            bad.append(f"{key[0]} pin {key[1]} is both {seen[key]} and {sig}")
        seen[key] = sig
    return Result("pin map", "fail" if bad else "pass", "; ".join(bad) or f"{len(pins)} pins, no conflicts")


# --- KiCad ----------------------------------------------------------------------------------

def _kicad_report(name: str, cmd: list[str], cwd: Path) -> Result:
    with tempfile.TemporaryDirectory() as t:
        out = Path(t) / "r.json"
        # flatpak KiCad cannot see /tmp, so ask for the report beside the project when it is used
        if cmd[0] == "flatpak":
            (cwd / "build").mkdir(exist_ok=True)
            out = cwd / "build" / "hstudio-report.json"
        code, text = _run([*cmd[:-1], "--format", "json", "--severity-error", "--exit-code-violations", "-o", str(out), cmd[-1]], cwd)
        if not out.exists():
            return Result(name, "fail", f"could not run: {text[-400:]}")
        data = json.loads(out.read_text())
    found = [v for k in ("violations", "unconnected_items", "schematic_parity") for v in data.get(k) or []]
    found += [v for s in data.get("sheets") or [] for v in s.get("violations") or []]
    found = [v for v in found if v.get("severity", "error") == "error"]
    if found:
        kinds = [f"{len(list(g))}x {k}" for k, g in itertools.groupby(sorted(v.get("type", "?") for v in found))]
        return Result(name, "fail", ", ".join(kinds))
    if code != 0:
        return Result(name, "fail", f"exit {code}: {text[-300:]}")
    return Result(name, "pass", "no errors")


def check_kicad(root: Path) -> list[Result]:
    projects = find(root, "*.kicad_pro")
    if not projects:
        return [Result("ERC/DRC", "n/a", "no KiCad project")]
    cli = kicad_command("kicad-cli")
    if not cli:
        return [Result("ERC/DRC", "fail", "could not run: KiCad is not installed")]
    out = []
    for pro in projects:
        rel = pro.relative_to(root).with_suffix("")
        sch, pcb = pro.with_suffix(".kicad_sch"), pro.with_suffix(".kicad_pcb")
        if sch.exists():
            out.append(_kicad_report(f"ERC {rel}", [*cli, "sch", "erc", str(sch)], pro.parent))
        if pcb.exists():
            extra = ["--schematic-parity"] if sch.exists() else []
            out.append(_kicad_report(f"DRC {rel}", [*cli, "pcb", "drc", *extra, str(pcb)], pro.parent))
    return out


def check_boards(root: Path, spec: dict) -> list[Result]:
    out = []
    for b in spec.get("boards") or []:
        name, pcb = f"outline {b['pcb']}", (root / b["pcb"]).resolve()
        cli = kicad_command("kicad-cli")
        if not cli or not pcb.exists():
            out.append(Result(name, "fail", "could not run: " + ("no such board" if cli else "KiCad is not installed")))
            continue
        (root / "build").mkdir(exist_ok=True)
        rep = root / "build/board-stats.json"
        rep.unlink(missing_ok=True)
        _, text = _run([*cli, "pcb", "export", "stats", "--format", "json", "-o", str(rep), str(pcb)], root)
        if not rep.exists():
            out.append(Result(name, "fail", f"could not run: {text[-300:]}"))
            continue
        board = json.loads(rep.read_text())["board"]
        if not board.get("has_outline"):
            out.append(Result(name, "fail", "the board has no closed outline"))
            continue
        tol, bad, got = _num(b.get("tolerance", 0.1), "tolerance"), False, {}
        for k in ("width", "height"):
            got[k] = float(str(board[k]).split()[0])
            bad |= abs(got[k] - _num(b[k], k)) > tol
        out.append(Result(name, "fail" if bad else "pass", f"{got['width']:g} x {got['height']:g} mm, expected {b['width']:g} x {b['height']:g}"))
    return out


# --- geometry -------------------------------------------------------------------------------

def _load_parts(root: Path, spec: dict):
    from build123d import Location, import_step  # slow import, only when needed

    parts = []
    for p in spec.get("assembly") or []:
        path = (root / p["step"]).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError(f"{p['step']} is outside the project")
        if not path.exists():
            raise FileNotFoundError(f"{p['step']} does not exist; export it first")
        shape = import_step(str(path))
        if not shape.solids():
            raise ValueError(f"{p['step']} has no solids")
        at, rot = p.get("at", [0, 0, 0]), p.get("rotate", [0, 0, 0])
        parts.append((p, shape.moved(Location(tuple(at), tuple(rot)))))
    return parts


def check_geometry(root: Path, spec: dict) -> list[Result]:
    if not spec.get("assembly"):
        return [Result("interference", "n/a", "no assembly in interfaces.yaml")]
    try:
        parts = _load_parts(root, spec)
    except Exception as e:  # noqa: BLE001 - whatever OCCT or the file raises is the answer
        return [Result("interference", "fail", f"could not run: {e}")]
    limit = _num(spec.get("interference_mm3", 0.5), "interference_mm3")
    allowed = {frozenset(x) for x in spec.get("allow_overlap") or []}
    hits, pairs = [], 0
    for (a, sa), (b, sb) in itertools.combinations(parts, 2):
        if frozenset((a["name"], b["name"])) in allowed:
            continue
        pairs += 1
        vol = 0.0
        for x, y in itertools.product(sa.solids(), sb.solids()):
            ba, bb = x.bounding_box(), y.bounding_box()
            if any(getattr(ba.max, k) < getattr(bb.min, k) or getattr(bb.max, k) < getattr(ba.min, k) for k in "XYZ"):
                continue
            got = x & y
            if got is not None:
                items = got if isinstance(got, (list, tuple)) else [got]
                vol += sum(getattr(i, "volume", 0.0) for i in items)
        if vol > limit:
            hits.append(f"{a['name']} and {b['name']} overlap by {vol:.1f} mm³")
    out = [Result("interference", "fail" if hits else "pass", "; ".join(hits) or f"{pairs} pairs clear")]
    budget = spec.get("mass") or {}
    if budget.get("max_g") is not None:
        total = _num(budget.get("extra_g", 0), "mass.extra_g")
        missing = [p["name"] for p, _ in parts if p.get("density_g_cm3") is None and p.get("mass_g") is None]
        if missing:
            out.append(Result("mass budget", "fail", f"no density_g_cm3 or mass_g for: {', '.join(missing)}"))
        else:
            for p, s in parts:
                total += float(p["mass_g"]) if p.get("mass_g") is not None else s.volume / 1000 * float(p["density_g_cm3"])
            top = _num(budget["max_g"], "mass.max_g")
            out.append(Result("mass budget", "fail" if total > top else "pass", f"{total:.1f} of {top:g} g"))
    return out


# --- firmware, simulation -------------------------------------------------------------------

def check_firmware(root: Path) -> list[Result]:
    inis = find(root, "platformio.ini")
    if not inis:
        return [Result("firmware", "n/a", "no platformio.ini")]
    pio = env_bin("pio")
    if not pio:
        return [Result("firmware", "fail", "could not run: PlatformIO is not installed")]
    out = []
    for ini in inis:
        code, text = _run([pio, "run", "-d", str(ini.parent)], ini.parent, 1800)
        out.append(Result(f"firmware {ini.parent.relative_to(root)}", "pass" if code == 0 else "fail", "builds" if code == 0 else text[-600:]))
    return out


def check_simulations(root: Path, spec: dict) -> list[Result]:
    out = []
    for m in spec.get("mujoco") or []:
        path = root / m["model"]
        try:
            import mujoco
            import numpy as np

            model = mujoco.MjModel.from_xml_path(str(path))
            data = mujoco.MjData(model)
            while data.time < float(m.get("seconds", 1.0)):
                mujoco.mj_step(model, data)
            unstable = not np.isfinite(data.qpos).all() or any(w.number for w in data.warning)
            out.append(Result(f"mujoco {m['model']}", "fail" if unstable else "pass", "unstable" if unstable else f"stable for {data.time:.2f} s"))
        except Exception as e:  # noqa: BLE001
            out.append(Result(f"mujoco {m['model']}", "fail", f"could not run: {e}"))
    for s in spec.get("solver_checks") or []:
        name, ready = f"solver {s['name']}", solvers.image_ready()
        if not ready[0]:
            out.append(Result(name, "fail", f"could not run: {ready[1]}"))
            continue
        cwd = (root / s.get("dir", ".")).resolve()
        code, text = _run(solvers.argv_for([str(x) for x in s["run"]], root, cwd), root, int(s.get("timeout", 1800)))
        out.append(Result(name, "pass" if code == 0 else "fail", "ok" if code == 0 else text[-600:]))
    return out or [Result("simulation", "n/a", "none listed in interfaces.yaml")]


def run_all(root: Path) -> list[Result]:
    results: list[Result] = []
    try:
        spec = load_interfaces(root)
    except (ValueError, yaml.YAMLError) as e:
        spec, results = {}, [Result("interfaces.yaml", "fail", str(e))]
    if spec is None:
        spec, results = {}, [Result("interfaces.yaml", "fail", "missing; run: hstudio init")]
    for fn in (check_power, check_pins):
        try:
            results.append(fn(spec))
        except (ValueError, AttributeError, TypeError) as e:
            results.append(Result(fn.__name__[6:], "fail", f"interfaces.yaml: {e}"))
    results += check_kicad(root)
    for group in (lambda: check_boards(root, spec), lambda: check_geometry(root, spec), lambda: check_firmware(root), lambda: check_simulations(root, spec)):
        try:
            results += group()
        except Exception as e:  # noqa: BLE001 - one broken entry must not hide the other checks
            results.append(Result("interfaces.yaml", "fail", f"{type(e).__name__}: {e}"))
    out = root / "build"
    out.mkdir(exist_ok=True)
    (out / "check.json").write_text(json.dumps([asdict(r) for r in results], indent=2) + "\n")
    return results
