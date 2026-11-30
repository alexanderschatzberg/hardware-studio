import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hstudio import check, cli, kicad_setup, paths, solvers


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_init_twice_changes_nothing_the_second_time(root):
    assert cli.init_project(root)
    before = {p: p.read_text() for p in root.rglob("*") if p.is_file()}
    assert cli.init_project(root) == []
    assert before == {p: p.read_text() for p in root.rglob("*") if p.is_file()}


def test_init_keeps_what_is_there(root):
    (root / ".mcp.json").write_text('{"mcpServers": {"kicad": {"command": "mine"}, "x": {"command": "y"}}}')
    (root / "CLAUDE.md").write_text("# My notes\n")
    (root / "interfaces.yaml").write_text("power: []\n")
    (root / ".revignore").write_text("secret/\n")
    cli.init_project(root)
    servers = json.loads((root / ".mcp.json").read_text())["mcpServers"]
    assert servers["kicad"] == {"command": "mine"} and servers["x"] and servers["solidcraft"]
    assert (root / "CLAUDE.md").read_text().startswith("# My notes\n")
    assert (root / "interfaces.yaml").read_text() == "power: []\n"
    assert "secret/" in (root / ".revignore").read_text()


def test_init_refuses_broken_mcp_json(root):
    (root / ".mcp.json").write_text("{oops")
    with pytest.raises(SystemExit):
        cli.init_project(root)
    assert (root / ".mcp.json").read_text() == "{oops"


def test_claude_section_is_replaced_not_repeated(root):
    (root / "CLAUDE.md").write_text(f"top\n\n{cli.BEGIN}\nold\n{cli.END}\nbottom\n")
    cli.init_project(root)
    text = (root / "CLAUDE.md").read_text()
    assert text.count(cli.BEGIN) == 1 and "old\n" not in text.split(cli.END)[0].split(cli.BEGIN)[1][:5]
    assert text.startswith("top\n") and text.endswith("bottom\n")


def test_power():
    rail = lambda ma: {"power": [{"rail": "3V3", "supply_ma": 100, "margin": 0.2, "loads": [{"name": "a", "ma": ma}]}]}
    assert check.check_power(rail(80)).status == "pass"
    assert check.check_power(rail(81)).status == "fail"
    assert check.check_power({}).status == "n/a"
    with pytest.raises(ValueError):
        check.check_power(rail("80mA"))


def test_pins():
    pin = lambda s: {"device": "U1", "pin": 3, "signal": s}
    assert check.check_pins({"pins": [pin("A"), pin("A")]}).status == "pass"
    assert check.check_pins({"pins": [pin("A"), pin("B")]}).status == "fail"


def test_missing_interfaces_is_a_failure(root):
    assert any(r.status == "fail" and r.name == "interfaces.yaml" for r in check.run_all(root))


def test_fresh_project_passes(root):
    cli.init_project(root)
    assert not [r for r in check.run_all(root) if r.status == "fail"]


@pytest.mark.parametrize("bad", ["- a\n", "power: {rail: x}\n", "assembly: [{name: a}]\n", "a: [\n", "pins: 3\n"])
def test_malformed_interfaces_fail_and_do_not_crash(root, bad):
    (root / "interfaces.yaml").write_text(bad)
    assert any(r.status == "fail" for r in check.run_all(root))


def _box(path: Path, x=10.0):
    from build123d import Box, export_step

    export_step(Box(x, 10, 10), str(path))


@pytest.mark.parametrize("dx,status", [(10.5, "pass"), (10.0, "pass"), (9.0, "fail"), (0.0, "fail")])
def test_interference(root, dx, status):
    _box(root / "a.step"), _box(root / "b.step")
    spec = {"assembly": [{"name": "a", "step": "a.step"}, {"name": "b", "step": "b.step", "at": [dx, 0, 0]}]}
    r = check.check_geometry(root, spec)[0]
    assert r.status == status, r.detail
    spec["allow_overlap"] = [["b", "a"]]
    assert check.check_geometry(root, spec)[0].status == "pass"


def test_mass_and_missing_step(root):
    _box(root / "a.step")
    spec = {"assembly": [{"name": "a", "step": "a.step", "density_g_cm3": 2.0}], "mass": {"max_g": 2.5}}
    assert [r.status for r in check.check_geometry(root, spec)] == ["pass", "pass"]  # 1 cm³ at 2 g/cm³
    spec["mass"]["extra_g"] = 1
    assert check.check_geometry(root, spec)[1].status == "fail"
    del spec["assembly"][0]["density_g_cm3"]
    assert check.check_geometry(root, spec)[1].status == "fail"
    spec["assembly"][0]["step"] = "nope.step"
    assert check.check_geometry(root, spec)[0].status == "fail"
    spec["assembly"][0]["step"] = "../outside.step"
    assert "outside" in check.check_geometry(root, spec)[0].detail


def test_mujoco(root):
    (root / "m.xml").write_text('<mujoco><worldbody><body><freejoint/><geom size=".1"/></body></worldbody></mujoco>')
    assert check.check_simulations(root, {"mujoco": [{"model": "m.xml", "seconds": 0.1}]})[0].status == "pass"
    assert check.check_simulations(root, {"mujoco": [{"model": "none.xml"}]})[0].status == "fail"


def test_solver_command_is_isolated(root, monkeypatch):
    monkeypatch.setattr(solvers, "engine", lambda: "docker")
    argv = solvers.local_argv(["ngspice"], root, root)
    assert argv[argv.index("--network") + 1] == "none" and argv.count("-v") == 1
    with pytest.raises(ValueError):
        solvers.local_argv(["x"], root / "in", root)


def test_solver_check_without_an_image_fails(root, monkeypatch):
    monkeypatch.setattr(solvers, "engine", lambda: None)
    r = check.check_simulations(root, {"solver_checks": [{"name": "x", "run": ["true"]}]})
    assert r[0].status == "fail" and "could not run" in r[0].detail


def test_kicad_setup_keeps_settings(root, monkeypatch):
    if not paths.kicad_version():
        pytest.skip("no KiCad")
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(root))
    (root / "kicad_common.json").write_text('{"keep": 1, "api": {"interpreter_path": "/x"}}')
    (root / "sym-lib-table").write_text("mine")
    kicad_setup.setup()
    d = json.loads((root / "kicad_common.json").read_text())
    assert d["keep"] == 1 and d["api"] == {"interpreter_path": "/x", "enable_server": True}
    assert (root / "sym-lib-table").read_text() == "mine" and (root / "kicad_common.json.before-hstudio").exists()
    assert kicad_setup.setup() == ["KiCad was already set up"]


def test_run_passes_options_through(root, monkeypatch):
    seen = []
    monkeypatch.setattr(solvers, "image_ready", lambda: (True, ""))
    monkeypatch.setattr(solvers, "engine", lambda: "docker")
    monkeypatch.setattr(cli.subprocess, "run", lambda argv, **k: seen.append(argv) or type("R", (), {"returncode": 0})())
    with pytest.raises(SystemExit):
        cli.main(["run", "ngspice", "-b", "x.cir", "--help"])
    assert seen[0][-4:] == ["ngspice", "-b", "x.cir", "--help"]


BOARD = """
import pcbnew, sys
b = pcbnew.NewBoard(sys.argv[1])
for (x0, y0, x1, y1) in ((0,0,50,0),(50,0,50,30),(50,30,0,30),(0,30,0,0)):
    s = pcbnew.PCB_SHAPE(b); s.SetShape(pcbnew.SHAPE_T_SEGMENT); s.SetLayer(pcbnew.Edge_Cuts); s.SetWidth(pcbnew.FromMM(0.05))
    s.SetStart(pcbnew.VECTOR2I_MM(x0+50, y0+50)); s.SetEnd(pcbnew.VECTOR2I_MM(x1+50, y1+50)); b.Add(s)
if len(sys.argv) > 2:
    nets = [pcbnew.NETINFO_ITEM(b, "A"), pcbnew.NETINFO_ITEM(b, "B")]
    for n in nets: b.Add(n)
    tracks = []
    for n, y in zip(nets, (60, 60.25)):
        t = pcbnew.PCB_TRACK(b); t.SetStart(pcbnew.VECTOR2I_MM(55, y)); t.SetEnd(pcbnew.VECTOR2I_MM(65, y))
        t.SetLayer(pcbnew.F_Cu); t.SetWidth(pcbnew.FromMM(0.2)); b.Add(t); t.SetNet(b.FindNet(n.GetNetname())); tracks.append(t)
pcbnew.SaveBoard(sys.argv[1], b)
"""


@pytest.mark.skipif(not paths.kicad_command("python"), reason="no pcbnew")
@pytest.mark.parametrize("short,status", [(False, "pass"), (True, "fail")])
def test_headless_board_outline_and_drc(root, short, status):
    (root / "mk.py").write_text(BOARD)
    pcb = root / "b.kicad_pcb"
    with pytest.raises(SystemExit) as e:
        cli.main(["pcb", "mk.py", str(pcb), *(["short"] if short else [])])
    assert e.value.code == 0
    if not pcb.with_suffix(".kicad_pro").exists():
        pcb.with_suffix(".kicad_pro").write_text("{}")
    drc = [r for r in check.check_kicad(root) if r.name.startswith("DRC")][0]
    assert drc.status == status, drc.detail
    out = lambda w: check.check_boards(root, {"boards": [{"pcb": "b.kicad_pcb", "width": w, "height": 30}]})[0]
    assert out(50).status == "pass", out(50).detail
    assert out(60).status == "fail"


def test_parallel_cad_agents_have_their_own_servers(root):
    cli.init_project(root)
    servers = json.loads((root / ".mcp.json").read_text())["mcpServers"]
    for i in (1, 2, 3, 4):
        assert f"mcp__solidcraft-{i}__" in (root / f".claude/agents/mechanical-{i}.md").read_text()
        assert servers[f"solidcraft-{i}"]["args"] == ["mcp", "solidcraft"]
    assert not any("@N@" in p.read_text() for p in (root / ".claude/agents").iterdir())
