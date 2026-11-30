"""macOS behaviour, tested on any system: the installer against stand-ins for the Mac's own commands."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hstudio import cli, paths, solvers

REPO = Path(__file__).resolve().parent.parent
SH = os.environ.get("TEST_SH", "bash --posix").split()  # a Mac's /bin/sh is bash 3.2 in this mode

UV = """#!/bin/sh
[ "$1" = --version ] && { echo "uv 0.13.1"; exit; }
echo "uv $*" >>"$LOG"
mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"
for c in hstudio solidcraft; do printf '#!/bin/sh\\necho "%s $*" >>"$LOG"\\n' $c >"$UV_PROJECT_ENVIRONMENT/bin/$c"; chmod +x "$UV_PROJECT_ENVIRONMENT/bin/$c"; done
"""


class Mac:
    """A home folder and a PATH holding only these commands and the basics."""

    def __init__(self, tmp: Path):
        self.home, self.bin, self.log = tmp / "home", tmp / "fake", tmp / "log"
        self.home.mkdir(), self.bin.mkdir()
        self.log.touch()
        for c in ("sh", "bash", "sed", "head", "cut", "grep", "mkdir", "cp", "rm", "ln", "cat", "id", "dirname", "mktemp", "tail", "chmod", "sleep"):
            os.symlink(subprocess.check_output(["sh", "-c", f"command -v {c}"], text=True).strip(), self.bin / c)
        self.add("uname", 'case "$1" in -s) echo Darwin ;; -m) echo ${FAKE_ARCH:-arm64} ;; esac')
        self.add("sysctl", 'case "$2" in hw.optional.arm64) echo ${FAKE_ARM:-1} ;; hw.ncpu) echo 10 ;; hw.memsize) echo 34359738368 ;; esac')
        self.add("sw_vers", "echo ${FAKE_MACOS:-15.2}")
        for c in ("curl", "claude", "hr"):
            self.add(c, "")
        (self.home / "app/bin").mkdir(parents=True)
        (self.home / "app/bin/uv").write_text(UV)
        (self.home / "app/bin/uv").chmod(0o755)

    def add(self, name: str, body: str):
        f = self.bin / name
        f.write_text(f'#!/bin/sh\n{body}\n')
        f.chmod(0o755)

    def brew(self):
        """brew install makes colima, docker and kicad-cli appear; colima start makes docker answer."""
        self.add("brew", f'''echo "brew $*" >>"$LOG"
case "$*" in
  "list --cask kicad") exit 1 ;;
  --prefix) echo /opt/homebrew ;;
  "install --cask kicad") printf '#!/bin/sh\\necho 10.0.8\\n' >{self.bin}/kicad-cli; chmod +x {self.bin}/kicad-cli ;;
  "install colima"*)
    printf '#!/bin/sh\\necho "colima $*" >>"$LOG"; : >{self.home}/up\\n' >{self.bin}/colima
    printf '#!/bin/sh\\n[ -f {self.home}/up ]\\n' >{self.bin}/docker
    chmod +x {self.bin}/colima {self.bin}/docker ;;
esac''')

    def install(self, *args, shell="/bin/zsh", **env):
        e = {"PATH": str(self.bin), "HOME": str(self.home), "SHELL": shell, "LOG": str(self.log), "HSTUDIO_ALLOW_ROOT": "1",
             # on a real Mac, keep away from its own apps and Homebrew
             "HSTUDIO_TEST_APPS": str(self.home / "Applications"), "HSTUDIO_TEST_BREW": str(self.home / "homebrew"),
             "HSTUDIO_HOME": str(self.home / "app"), **env}
        r = subprocess.run([*SH, str(REPO / "install.sh"), *args], env=e, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout + r.stderr, self.log.read_text()


@pytest.fixture
def mac(tmp_path):
    return Mac(tmp_path)


def test_new_mac(mac):
    mac.brew()
    code, out, log = mac.install("--yes")
    assert code == 0, out
    assert "brew install --cask kicad" in log and "brew install colima docker docker-buildx" in log
    assert "colima start --vm-type vz --mount-type virtiofs --cpu 5 --memory 16" in log
    assert log.index("colima start") < log.index("hstudio build-solvers") < log.index("hstudio doctor")
    assert "hstudio setup-kicad" in log
    rc = mac.home / ".zprofile"
    assert rc.read_text().count(".local/bin") == 1 and "open a new terminal" in out

    mac.log.write_text("")
    code, out, log = mac.install("--yes")  # again: nothing to install
    assert code == 0 and "brew install" not in log and "nothing to install" in out
    assert rc.read_text().count("\n") == 1


def test_stopped_colima_keeps_its_settings(mac):
    mac.brew()
    mac.install("--yes")
    (mac.home / "up").unlink()
    (mac.home / ".colima/default").mkdir(parents=True)
    (mac.home / ".colima/default/colima.yaml").touch()
    mac.log.write_text("")
    code, out, log = mac.install("--yes")
    assert code == 0 and "colima start\n" in log and "--cpu" not in log, out


def test_path_line_spares_the_rest_of_the_file(mac):
    mac.brew()
    rc = mac.home / ".zprofile"
    rc.write_text("export A=1")  # no newline at the end
    mac.install("--yes")
    assert rc.read_text().startswith("export A=1\nexport PATH=")
    (mac.home / "app/.hardware-studio").touch()
    assert mac.install("--uninstall")[0] == 0
    assert rc.read_text() == "export A=1\n" and not (mac.home / "app").exists()


@pytest.mark.parametrize("args,shell", [(("--no-path",), "/bin/zsh"), ((), "/opt/homebrew/bin/fish")])
def test_path_is_only_set_where_expected(mac, args, shell):
    mac.brew()
    code, out, _ = mac.install("--yes", *args, shell=shell)
    assert code == 0 and not (mac.home / ".zprofile").exists() and "to your PATH" in out


def test_no_sudo_and_dry_run_install_nothing(mac):
    mac.brew()
    code, out, log = mac.install("--no-sudo")
    assert "brew install" not in log and "not installed (--no-sudo): kicad docker" in out
    mac.log.write_text("")
    code, out, log = mac.install("--dry-run")
    assert code == 0 and "would run: brew install --cask kicad" in out and "install" not in log


@pytest.mark.parametrize("env,code,says", [
    ({"FAKE_ARCH": "x86_64", "FAKE_ARM": "1"}, 0, "would run"),  # Rosetta terminal
    ({"FAKE_ARCH": "x86_64", "FAKE_ARM": "0"}, 1, "Apple silicon"),
    ({"FAKE_MACOS": "12.7"}, 1, "macOS 13"),
])
def test_which_macs(mac, env, code, says):
    mac.brew()
    got, out, _ = mac.install("--dry-run", **env)
    assert got == code and says in out


def test_without_homebrew_the_rest_still_installs(mac):
    code, out, log = mac.install("--yes")
    assert "could not install Homebrew" in out and "uv sync" in log


def test_an_hr_installer_that_fails_quietly_is_noticed(mac):
    mac.brew()
    (mac.bin / "hr").unlink()
    code, out, _ = mac.install("--yes")  # the stand-in curl downloads an empty script, which succeeds
    assert "could not install hr" in out.split("Left to do")[1]


def test_the_installer_is_ascii():  # in UTF-8, a Mac's sh can read a letter's bytes as part of a variable's name
    (REPO / "install.sh").read_text(encoding="ascii")


@pytest.fixture
def darwin(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


def test_kicad_is_taken_from_its_app(darwin, monkeypatch, tmp_path):
    # paths as in kicad-unified-universal-10.0.8.dmg
    want = {"kicad-cli": "MacOS/kicad-cli", "pcbnew": "Applications/pcbnew.app/Contents/MacOS/pcbnew",
            "python": "Frameworks/Python.framework/Versions/Current/bin/python3"}
    monkeypatch.setattr(paths, "MAC_KICAD", tmp_path)
    for rel in want.values():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).touch()
    for tool, rel in want.items():
        assert paths.kicad_command(tool) == [str(tmp_path / rel)]


def test_kicad_opens_through_launch_services(darwin, monkeypatch, tmp_path):
    seen = []
    board = tmp_path / "b.kicad_pcb"
    board.touch()
    monkeypatch.setattr(cli, "kicad_command", lambda t: ["/Applications/KiCad/KiCad.app/Contents/Applications/pcbnew.app/Contents/MacOS/pcbnew"])
    monkeypatch.setattr(cli.subprocess, "Popen", lambda argv, **k: seen.append(argv))
    cli.main(["kicad", str(board)])
    assert seen == [["open", "-a", "/Applications/KiCad/KiCad.app/Contents/Applications/pcbnew.app", str(board.resolve())]]


def test_bare_path_gets_the_tools(darwin, monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    paths.extend_path()
    paths.extend_path()
    parts = os.environ["PATH"].split(":")
    assert parts[:2] == ["/usr/bin", "/bin"] and parts.count("/opt/homebrew/bin") == 1 and str(Path.home() / ".local/bin") in parts


@pytest.mark.parametrize("err", ["Cannot connect to the Docker daemon at unix:///x", "failed to connect to the docker API at unix:///x"])
def test_docker_not_running(darwin, monkeypatch, err):
    monkeypatch.setattr(solvers.shutil, "which", lambda n: f"/x/{n}" if n in ("docker", "colima") else None)
    monkeypatch.setattr(solvers.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", err))
    assert solvers.image_ready() == (False, "Docker is not running; run: colima start")
