"""hstudio: the hardware-studio command."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__, solvers
from .paths import env_bin, extend_path, find, kicad_command, kicad_version, project_root

APP = Path(__file__).resolve().parent.parent
TEMPLATES = APP / "templates"
BEGIN, END = "<!-- hardware-studio:begin -->", "<!-- hardware-studio:end -->"
SERVERS = ("kicad", "solidcraft", "hardrev")
CAD_SLOTS = range(1, 5)  # a SolidCraft server holds one design, so each parallel CAD agent has its own
MCP = {n: {"command": "hstudio", "args": ["mcp", n]} for n in SERVERS}
MCP |= {f"solidcraft-{i}": {"command": "hstudio", "args": ["mcp", "solidcraft"]} for i in CAD_SLOTS}


def die(msg: str, code: int = 1):
    print(f"hstudio: {msg}", file=sys.stderr)
    raise SystemExit(code)


# --- init -----------------------------------------------------------------------------------

def init_project(root: Path) -> list[str]:
    """Adds what a project needs. Existing files are kept; only our own block in CLAUDE.md is replaced."""
    did = []
    mcp = root / ".mcp.json"
    data = {}
    if mcp.exists():
        try:
            data = json.loads(mcp.read_text())
        except ValueError as e:
            die(f".mcp.json is not valid JSON ({e}); fix it first")
    servers = data.setdefault("mcpServers", {})
    new = [n for n in MCP if n not in servers]
    if new:
        servers.update({n: MCP[n] for n in new})
        mcp.write_text(json.dumps(data, indent=2) + "\n")
        did.append(f".mcp.json: added {', '.join(new)}")
    block = f"{BEGIN}\n{(TEMPLATES / 'CLAUDE.md').read_text().strip()}\n{END}\n"
    md = root / "CLAUDE.md"
    old = md.read_text() if md.exists() else ""
    if BEGIN in old and END in old:
        text = old[: old.index(BEGIN)] + block + old[old.index(END) + len(END):].lstrip("\n")
    else:
        text = (old.rstrip() + "\n\n" if old.strip() else "") + block
    if text != old:
        md.write_text(text)
        did.append("CLAUDE.md: wrote the hardware-studio section")
    for src in sorted((TEMPLATES / "agents").glob("*.md")):
        text = src.read_text()
        slots = CAD_SLOTS if "@N@" in text else [None]
        for n in slots:
            dst = root / ".claude/agents" / (src.name if n is None else f"{src.stem}-{n}.md")
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(text.replace("@N@", str(n)))
                did.append(f".claude/agents/{dst.name}")
    if not (root / "interfaces.yaml").exists():
        shutil.copyfile(TEMPLATES / "interfaces.yaml", root / "interfaces.yaml")
        did.append("interfaces.yaml")
    ignore = root / ".revignore"
    have = ignore.read_text().splitlines() if ignore.exists() else []
    want = [x for x in (TEMPLATES / "revignore").read_text().splitlines() if x and x not in have]
    if want:
        ignore.write_text("\n".join([*have, *want]) + "\n")
        did.append(f".revignore: added {len(want)} lines")
    return did


def identity_note():
    hr = shutil.which("hr")
    if hr and not os.environ.get("REV_AUTHOR_NAME"):
        r = subprocess.run([hr, "config", "get", "user.name"], capture_output=True, text=True)
        if r.returncode != 0 or not r.stdout.strip():
            print('note: hr does not know who you are yet, so commits will fail. Set it once:\n'
                  '  hr config set --global user.name "Your Name"\n  hr config set --global user.email you@example.com')


def cmd_init(a):
    root = Path(a.dir).resolve()
    did = init_project(root)
    print("\n".join(f"  {x}" for x in did) or "  already set up")
    identity_note()
    if not (root / ".rev").exists():
        print("note: this is not a hardrev repository yet (hr init, or hr clone), so the hardrev tools will not start")
    print("Next: claude")


def cmd_clone(a):
    hr = shutil.which("hr") or die("the hr command is not installed")
    argv = [hr, "clone", a.url, *([a.dir] if a.dir else [])]
    if subprocess.run(argv).returncode != 0:
        raise SystemExit(1)
    root = Path(a.dir or a.url.rstrip("/").split("/")[-1]).resolve()
    print("\n".join(f"  {x}" for x in init_project(root)))
    identity_note()
    print(f"Next: cd {root.name} && claude")


# --- MCP ------------------------------------------------------------------------------------

def mcp_argv(name: str, root: Path) -> tuple[list[str], dict[str, str]]:
    env: dict[str, str] = {}
    if name == "solidcraft":
        exe = env_bin("solidcraft") or die("SolidCraft is not installed; run install.sh")
        return [exe, "mcp", "--headless", "--allow-path", str(root)], env
    if name == "hardrev":
        exe = shutil.which("hr") or die("the hr command is not installed; run install.sh")
        if not (root / ".rev").exists():
            die(f"{root} is not a hardrev repository; run: hr init")
        return [exe, "mcp", "--repo", str(root)], env
    exe = env_bin("kicad-mcp-pro") or die("the KiCad MCP server is not installed; run install.sh")
    cli = kicad_command("kicad-cli") or die("KiCad is not installed; run install.sh")
    if len(cli) == 1:
        env["KICAD_MCP_KICAD_CLI"] = cli[0]
    env["KICAD_MCP_WORKSPACE_ROOT"] = str(root)
    pros = find(root, "*.kicad_pro")
    project = pros[0].parent if len(pros) == 1 else root
    return [exe, "--transport", "stdio", "--project-dir", str(project), "--profile", "agent_full", "--mode", "write"], env


def cmd_mcp(a):
    argv, env = mcp_argv(a.server, project_root())
    os.environ.update(env)
    os.execv(argv[0], argv)


# --- tools ----------------------------------------------------------------------------------

def cmd_run(a):
    if not a.argv:
        die("nothing to run; for example: hstudio run ngspice -b sim.cir")
    ok, why = solvers.image_ready()
    if not ok:
        die(why)
    root, cwd = project_root(), Path.cwd()
    try:
        argv = solvers.argv_for(a.argv, root, cwd)
    except (RuntimeError, ValueError) as e:
        die(str(e))
    raise SystemExit(subprocess.run(argv).returncode)


def cmd_build_solvers(a):
    eng = solvers.engine() or die("needs docker or podman")
    raise SystemExit(subprocess.run([eng, "build", "-t", solvers.IMAGE, str(APP / "docker")]).returncode)


def cmd_kicad(a):
    """Open the board in KiCad's PCB editor, so the KiCad MCP's live editing tools become available."""
    boards = find(project_root(), "*.kicad_pcb")
    board = Path(a.board) if a.board else (boards[0] if len(boards) == 1 else None)
    if board is None:
        die("no board found" if not boards else "several boards; name one: " + ", ".join(map(str, boards)))
    cmd = kicad_command("pcbnew") or die("KiCad is not installed")
    if sys.platform == "linux" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        die("no display; use headless scripts instead: hstudio pcb <script.py>")
    if sys.platform == "darwin" and ".app/" in cmd[0]:  # through Launch Services, so that its window gets focus
        cmd = ["open", "-a", cmd[0].split(".app/Contents/MacOS/")[0] + ".app"]
    subprocess.Popen([*cmd, str(board.resolve())], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"opening {board}")


def cmd_pcb(a):
    """Run a Python script with KiCad's pcbnew module."""
    cmd = kicad_command("python") or die("no Python with KiCad's pcbnew module found")
    raise SystemExit(subprocess.run([*cmd, a.script, *a.args]).returncode)


def cmd_python(a):
    raise SystemExit(subprocess.run([sys.executable, *a.args]).returncode)


def cmd_pio(a):
    raise SystemExit(subprocess.run([env_bin("pio") or die("PlatformIO is not installed"), *a.args]).returncode)


def cmd_setup_kicad(a):
    from .kicad_setup import setup

    try:
        print("\n".join(f"  {x}" for x in setup()))
    except (RuntimeError, ValueError, OSError) as e:
        die(str(e))


def cmd_check(a):
    from .check import run_all

    results = run_all(project_root())
    if a.json:
        print(json.dumps([r.__dict__ for r in results], indent=2))
    else:
        for r in results:
            print(f"{r.status.upper():5} {r.name}: {r.detail}")
    raise SystemExit(1 if any(r.status == "fail" for r in results) else 0)


# --- doctor ---------------------------------------------------------------------------------

def _out(argv, **kw) -> tuple[bool, str]:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, **kw)
        lines = (r.stdout.strip() or r.stderr.strip()).splitlines()
        return r.returncode == 0, next((x.strip() for x in lines if x.strip()), "")[:90]
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)[:90]


def _mcp_answers(argv: list[str], env: dict[str, str]) -> tuple[bool, str]:
    """Start a server the way Claude Code does and count its tools."""
    try:
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, env={**os.environ, **env})
    except OSError as e:
        return False, str(e)
    import threading

    timer = threading.Timer(60, p.kill)
    timer.start()
    try:
        def say(m):
            p.stdin.write(json.dumps(m) + "\n")
            p.stdin.flush()

        def hear(i):
            for line in p.stdout:
                m = json.loads(line)
                if m.get("id") == i and "method" not in m:
                    return m
            raise OSError("the server stopped or did not answer within 60 s")

        say({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "hstudio", "version": __version__}}})
        hear(1)
        say({"jsonrpc": "2.0", "method": "notifications/initialized"})
        say({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        return True, f"{len(hear(2)['result']['tools'])} tools"
    except (OSError, ValueError, KeyError) as e:
        return False, str(e)[:90]
    finally:
        timer.cancel()
        p.kill()
        p.wait()


def doctor() -> list[tuple[str, bool, str, bool]]:
    """(name, ok, detail, required)"""
    rows = []
    for name, req in (("claude", True), ("hr", True)):
        exe = shutil.which(name)
        ok, d = _out([exe, "--version"]) if exe else (False, "not on PATH")
        rows.append((name, ok, d, req))
    v = kicad_version()
    rows.append(("kicad", bool(v and v[0] >= 10), ".".join(map(str, v)) if v else "not installed", True))
    py = kicad_command("python")
    ok, d = _out([*py, "-c", "import pcbnew;print(pcbnew.Version())"], cwd="/") if py else (False, "no Python can import pcbnew")
    rows.append(("kicad scripting (pcbnew)", ok, d, False))
    for name in ("build123d", "mujoco", "trimesh", "coacd"):
        ok, d = _out([sys.executable, "-c", f"import {name};print(getattr({name},'__version__','ok'))"])
        rows.append((name, ok, d, True))
    ok, d = _out([env_bin("pio") or "pio", "--version"])
    rows.append(("platformio", ok, d, True))
    import tempfile

    # in the home folder, as projects are: a Mac's Docker does not always share its temporary folder
    cache = Path.home() / ".cache/hardware-studio"
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="doctor-", dir=cache) as t:
        root = Path(t).resolve()
        for name in ("kicad", "solidcraft"):
            try:
                rows.append((f"mcp {name}", *_mcp_answers(*mcp_argv(name, root)), True))
            except SystemExit:
                rows.append((f"mcp {name}", False, "not installed", True))
        if (hr := shutil.which("hr")) and subprocess.run([hr, "init"], cwd=root, capture_output=True).returncode == 0:
            rows.append(("mcp hardrev", *_mcp_answers(*mcp_argv("hardrev", root)), True))
        else:
            rows.append(("mcp hardrev", False, "hr init failed", True))
        ready, why = solvers.image_ready()
        rows.append(("solver image", ready, why, False))
        if ready:
            probes = {
                "ngspice": ["sh", "-c", "ngspice --version | grep -o 'ngspice-[0-9]*'"], "gmsh": ["gmsh", "--version"], "calculix": ["sh", "-c", "ccx -v | grep Version"],
                "openfoam": ["sh", "-c", "simpleFoam -help | grep -i usage"], "openems": ["python3", "-c", "from openEMS.openEMS import openEMS;from CSXCAD import ContinuousStructure as C;f=openEMS();c=C();f.SetCSX(c);"
                            "[c.GetGrid().AddLine(a,[0,1,2]) for a in 'xyz'];f.AddLumpedPort(1,50,[1,1,0],[1,1,2],'z',1);print('ok')"],
                "renode": ["sh", "-c", "HOME=/tmp renode --version"], "freerouting": ["sh", "-c", "freerouting --help 2>&1 | grep -o 'Freerouting CLI v[0-9.]*'"],
            }
            (root / "in.txt").write_text("shared\n")
            ok, d = _out(solvers.local_argv(["sh", "-c", "cp in.txt out.txt"], root, root))
            back = root / "out.txt"
            ok = ok and back.exists() and back.read_text() == "shared\n" and back.stat().st_uid == os.getuid()
            rows.append(("solver files", ok, "shared with the container" if ok else d or "the container cannot see this folder", False))
            for name, argv in probes.items():
                rows.append((name, *_out(solvers.local_argv(argv, root, root)), False))
    return rows


def cmd_doctor(a):
    rows = doctor()
    for name, ok, detail, req in rows:
        print(f"{'ok  ' if ok else ('FAIL' if req else 'miss')} {name}: {detail}")
    raise SystemExit(1 if any(req and not ok for _, ok, _, req in rows) else 0)


def main(argv=None):
    p = argparse.ArgumentParser(prog="hstudio", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    s = p.add_subparsers(dest="cmd", required=True)
    def add(name, fn, help):
        c = s.add_parser(name, help=help)
        c.set_defaults(fn=fn)
        return c
    add("init", cmd_init, "set up this project for Claude Code").add_argument("dir", nargs="?", default=".")
    c = add("clone", cmd_clone, "hr clone, then init"); c.add_argument("url"); c.add_argument("dir", nargs="?")
    add("check", cmd_check, "run every check on this project").add_argument("--json", action="store_true")
    add("doctor", cmd_doctor, "check that every tool works")
    add("run", cmd_run, "run a solver: hstudio run ngspice -b x.cir").add_argument("argv", nargs=argparse.REMAINDER)
    add("kicad", cmd_kicad, "open the board in KiCad, for live editing").add_argument("board", nargs="?")
    c = add("pcb", cmd_pcb, "run a pcbnew Python script"); c.add_argument("script"); c.add_argument("args", nargs=argparse.REMAINDER)
    add("python", cmd_python, "Python with build123d, trimesh and MuJoCo").add_argument("args", nargs=argparse.REMAINDER)
    add("pio", cmd_pio, "PlatformIO").add_argument("args", nargs=argparse.REMAINDER)
    add("mcp", cmd_mcp, "start an MCP server (used by .mcp.json)").add_argument("server", choices=SERVERS)
    add("setup-kicad", cmd_setup_kicad, "seed KiCad's library tables and turn on its API")
    add("build-solvers", cmd_build_solvers, "build the solver image")
    extend_path()
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("run", "python", "pio") and argv[1:2] not in (["-h"], ["--help"]):
        # everything after the name belongs to the tool, options included
        a = argparse.Namespace(argv=argv[1:], args=argv[1:], fn={"run": cmd_run, "python": cmd_python, "pio": cmd_pio}[argv[0]])
    else:
        a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
