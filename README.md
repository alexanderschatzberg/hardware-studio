# hardware-studio

One script that turns a Linux or macOS machine into a place where Claude Code can design hardware: boards in KiCad,
mechanics in SolidCraft, firmware in PlatformIO, and simulation, on projects versioned with hardrev.

## New machine

```sh
curl -fsSL https://hardrev.dev/studio.sh | sh    # asks before using sudo; about 20 minutes and 10 GB, mostly KiCad and the solvers
hr login
hr config set --global user.name "Your Name" && hr config set --global user.email you@example.com
hstudio clone <repo-url> && cd <repo>
claude                           # approve the project's MCP servers once
```

On a Mac: Apple silicon, macOS 13 or newer. The script installs Homebrew if it is missing, KiCad, and Docker (through
Colima, unless you have Docker Desktop, OrbStack or Podman), and adds `~/.local/bin` to your PATH in `~/.zprofile`.
After a restart, run `colima start` before using the solvers.

`hstudio clone` is `hr clone` followed by `hstudio init`. Commit what `init` adds and collaborators get it with the clone.
In an existing project run `hstudio init`; it keeps your files and replaces only its own section of `CLAUDE.md`.

Options go after `sh -s --`, as in `curl -fsSL https://hardrev.dev/studio.sh | sh -s -- --no-solvers`: run it again to
update or repair, `--help` for options, `--uninstall` to remove it. `studio.sh` installs the version of this repository
that hardrev.dev pins (`apps/web/hardware-studio.json` in hardrev), after checking its SHA-256. From a checkout,
`./install.sh` takes the same options and installs that checkout instead.

## What you get

| | Installed | How |
|---|---|---|
| Claude Code, `hr` | natively, if missing | their own install scripts |
| KiCad 10 | natively | pacman, Ubuntu PPA, Fedora COPR, Homebrew, else Flatpak |
| SolidCraft, KiCad MCP, build123d, trimesh, CoACD, MuJoCo, PlatformIO | `~/.local/share/hardware-studio` | `uv.lock`: exact versions and hashes |
| ngspice, gmsh, CalculiX, OpenFOAM, openEMS, Renode, FreeRouting | one container image | Debian 12 packages, two pinned downloads |

| Command | |
|---|---|
| `hstudio doctor` | runs every tool and starts every MCP server |
| `hstudio check` | the gate: interfaces, ERC/DRC, outlines, interference, mass, firmware, simulations |
| `hstudio run ngspice -b x.cir` | a solver, in a container with no network that sees only this project |
| `hstudio kicad` | opens the board, which makes the KiCad MCP's live PCB tools available |
| `hstudio pcb x.py`, `python x.py`, `pio run` | pcbnew scripting, the Python tools, PlatformIO |

## In a project

`init` adds `.mcp.json` (no absolute paths, so it works for everyone), `interfaces.yaml`, agents in `.claude/agents`,
a `CLAUDE.md` section and `.revignore` lines. `interfaces.yaml` is the contract between the parts, and `hstudio check`
enforces it. A check that has something to look at but cannot run fails; it is never skipped quietly.

Parallel work: a SolidCraft server holds one design and agents in a session share servers, so there are four numbered
CAD agents with a server each. KiCad gets one agent at a time.

## Limits

- Headless KiCad covers schematics, ERC/DRC and exports. Live layout needs the PCB editor open on a desktop.
- The first time KiCad opens it shows a welcome dialog; its API does not answer until that is closed.
- `install.sh` turns on KiCad's API and adds its default library tables if absent (`--no-kicad-config` to skip). Close
  KiCad first. Programs running as you can then control it.
- On Arch, Debian and Ubuntu the script adds you to the `docker` group, which is equivalent to root. Podman works too.
- On a Mac, keep projects in your home folder: Colima shares only that with the solvers. It gets half the Mac's CPUs and
  memory (4 to 16 GB); change that with `colima stop` and `colima start --cpu N --memory GB`.
- No Intel Macs: CoACD, for one, has no build for them.
- OpenFOAM is 1912 and openEMS 0.0.35, Debian 12's versions.
- `hstudio check` runs what the project says to run. Read a stranger's `platformio.ini` first.
- Isaac Sim and Isaac Lab are not installed: they need an RTX GPU with 16 GB. `./install.sh --rl` adds MuJoCo Warp.
- Passing checks is not sign-off. A person reviews before fabrication.

## Tested

2026-11-30. Arch (x86_64) with everything; clean Ubuntu 24.04 and Fedora 43 containers without the solver image. Debian 13:
everything but KiCad, whose Flatpak needs a system D-Bus that a container lacks.

macOS 15 on Apple silicon (GitHub's, by the `mac` workflow): the installer twice, every tool and MCP server, without the
solvers, as those Macs cannot run virtual machines. Colima's setup is only tested against stand-ins (`tests/test_mac.py`),
and the arm64 solver image only under emulation on Linux.

Not run: the steps that install Docker, the interactive sudo prompts, a Linux desktop with KiCad open on it (live editing
was tested under a virtual display).

## Cloud later

Solvers start in one place, `hstudio/solvers.py`. A cloud backend is another function in `BACKENDS`, chosen with
`HSTUDIO_BACKEND`, and `docker/Dockerfile` is its image.

## Development

```sh
uv sync && uv run pytest
```
