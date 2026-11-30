#!/bin/sh
# Sets up hardware-studio on Linux or macOS. Run it from a checkout, as yourself (not with sudo):
#
#   ./install.sh                     everything
#   ./install.sh --clone <repo-url>  ... then clone a hardrev repository and set it up
#
# Run it again to update or repair; steps already done are skipped. Options:
#   -y, --yes       do not ask before installing system packages
#   --no-solvers    skip Docker and the solver image (about 3 GB)
#   --no-sudo       install no system packages; say what is missing instead
#   --no-kicad-config  leave KiCad's settings alone
#   --no-path       do not add the hstudio command to your shell's PATH (macOS)
#   --rl            also install MuJoCo Warp for GPU reinforcement learning (NVIDIA)
#   --dry-run       say what would happen
#   --uninstall     remove what this script put in your home folder (not system packages)
#
#   HSTUDIO_HOME    where it goes               (default ~/.local/share/hardware-studio)
#   HSTUDIO_BIN     where the hstudio command goes (default ~/.local/bin)
set -eu
{ # read whole before running, so that updating this checkout meanwhile cannot break it

UV_VERSION=0.13.1
SRC=$(CDPATH="" cd -- "$(dirname -- "$0")" && pwd)
HOME_DIR=${HSTUDIO_HOME:-$HOME/.local/share/hardware-studio}
BIN=${HSTUDIO_BIN:-$HOME/.local/bin}
YES=0 SOLVERS=1 SUDO=1 KICAD_CFG=1 SETPATH=1 RL=0 DRY=0 UNINSTALL=0 CLONE=
TODO=

say() { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; TODO="$TODO
  - $*"; }
die() { printf 'install: %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
run() { if [ "$DRY" = 1 ]; then say "would run: $*"; else "$@"; fi; }

APPS=${HSTUDIO_TEST_APPS:-/Applications} BREW=${HSTUDIO_TEST_BREW:-/opt/homebrew} # only the tests set these
ORIG_PATH=$PATH
MARK='# added by hardware-studio install.sh'
RC=${ZDOTDIR:-$HOME}/.zprofile

while [ $# -gt 0 ]; do
  case "$1" in
    -y | --yes) YES=1 ;;
    --no-solvers) SOLVERS=0 ;;
    --no-sudo) SUDO=0 ;;
    --no-kicad-config) KICAD_CFG=0 ;;
    --no-path) SETPATH=0 ;;
    --rl) RL=1 ;;
    --dry-run) DRY=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --clone) [ $# -ge 2 ] || die "--clone needs a repository URL"; CLONE=$2; shift ;;
    -h | --help) sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
  shift
done

if [ "$UNINSTALL" = 1 ]; then
  [ -f "$HOME_DIR/.hardware-studio" ] || die "$HOME_DIR was not made by this script; nothing removed"
  run rm -rf "$HOME_DIR"
  [ ! -L "$BIN/hstudio" ] || run rm -f "$BIN/hstudio"
  if [ -f "$RC" ] && grep -qF "$MARK" "$RC" && [ "$DRY" = 0 ]; then
    tmp=$(mktemp)
    grep -vF "$MARK" "$RC" >"$tmp" || true
    cat "$tmp" >"$RC" # keeps the file's permissions, and the link if it is one
    rm -f "$tmp"
  fi
  say "Removed $HOME_DIR and $BIN/hstudio."
  say "Left alone: system packages, KiCad's settings, Claude Code, hr, and the solver image"
  say "(docker image ls hardware-studio/solvers)."
  exit 0
fi

[ "$(id -u)" != 0 ] || [ "${HSTUDIO_ALLOW_ROOT:-0}" = 1 ] || die "run this as yourself, not root; it asks for sudo when it needs it"
[ -f "$SRC/uv.lock" ] || die "run install.sh from a hardware-studio checkout"

OS=$(uname -s) ARCH=$(uname -m)
case "$OS" in Linux | Darwin) ;; *) die "Linux and macOS only (on Windows, use WSL 2)" ;; esac
case "$ARCH" in x86_64 | amd64) ARCH=x86_64 ;; aarch64 | arm64) ARCH=aarch64 ;; *) die "no tools for $ARCH" ;; esac
PM=none ID=""
if [ "$OS" = Darwin ]; then
  PM=brew
  # a terminal running under Rosetta says x86_64 on an Apple silicon Mac
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" != 1 ] || ARCH=aarch64
  [ "$ARCH" = aarch64 ] || die "needs a Mac with Apple silicon; some of the tools have no Intel Mac build"
  v=$(sw_vers -productVersion | cut -d. -f1)
  [ "$v" -ge 13 ] || die "needs macOS 13 or newer"
  PATH="$PATH:$BREW/bin" # a new Homebrew is not on PATH yet
elif have pacman; then PM=pacman
elif have apt-get; then PM=apt
elif have dnf; then PM=dnf
fi
if [ "$OS" = Linux ] && [ -r /etc/os-release ]; then . /etc/os-release; fi

as_root() {
  if [ "$(id -u)" = 0 ]; then run "$@"
  elif [ "$SUDO" = 0 ] || ! have sudo; then return 1
  else run sudo "$@"; fi
}

agree() {
  [ "$YES" = 0 ] || return 0
  [ "$DRY" = 0 ] || return 0
  [ -r /dev/tty ] && [ -t 1 ] || die "needs to install: $*. Run again with --yes to allow it, or --no-sudo to skip."
  printf 'Install with your system package manager: %s? [Y/n] ' "$*"
  read -r a </dev/tty || a=n
  case "$a" in '' | y | Y | yes) return 0 ;; *) return 1 ;; esac
}

kicad_ok() {
  for c in "$APPS"/KiCad/KiCad.app/Contents/MacOS/kicad-cli kicad-cli; do
    if have "$c"; then
      v=$("$c" version 2>/dev/null | sed -n 's/^\([0-9][0-9]*\)\..*/\1/p' | head -1)
      [ "${v:-0}" -ge 10 ] && return 0
    fi
  done
  have flatpak && flatpak info org.kicad.KiCad >/dev/null 2>&1
}

docker_up() { docker info >/dev/null 2>&1; }

# Starts whichever Docker this Mac has. Leaves Docker Desktop and OrbStack to people who already use them.
mac_docker_start() {
  if [ "$DRY" = 1 ]; then say "would start Docker"; return 0; fi
  docker_up && return 0
  if have colima; then
    if [ -f "$HOME/.colima/default/colima.yaml" ]; then colima start
    else # its default of 2 CPUs and 2 GB is too small for CFD: half the Mac, 4 to 16 GB
      cpu=$(($(sysctl -n hw.ncpu) / 2)) mem=$(($(sysctl -n hw.memsize) / 1073741824 / 2))
      [ "$cpu" -ge 2 ] || cpu=2
      [ "$mem" -ge 4 ] || mem=4
      [ "$mem" -le 16 ] || mem=16
      colima start --vm-type vz --mount-type virtiofs --cpu "$cpu" --memory "$mem" --disk 60
    fi
    return
  fi
  for app in OrbStack Docker; do
    [ -d "$APPS/$app.app" ] || continue
    say "opening $app; accept its prompts if it shows any"
    open -a "$APPS/$app.app" || return 1
    n=0
    while ! docker_up; do
      n=$((n + 1))
      [ "$n" -le 60 ] || return 1
      sleep 2
    done
    return 0
  done
  return 1
}

mac_docker_install() {
  run brew install colima docker docker-buildx || return 1
  # docker finds buildx here
  if [ "$DRY" = 0 ] && [ ! -e "$HOME/.docker/cli-plugins/docker-buildx" ]; then
    mkdir -p "$HOME/.docker/cli-plugins"
    ln -sf "$(brew --prefix)/opt/docker-buildx/bin/docker-buildx" "$HOME/.docker/cli-plugins/docker-buildx"
  fi
}

mac_kicad_install() {
  if brew list --cask kicad >/dev/null 2>&1; then run brew upgrade --cask kicad
  else run brew install --cask kicad; fi
}

mac_brew() {
  have brew && return 0
  if [ "$DRY" = 1 ]; then say "would install Homebrew"; return 0; fi
  tmp3=$(mktemp)
  curl -fsSL -o "$tmp3" https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh && { if [ "$YES" = 1 ]; then NONINTERACTIVE=1 /bin/bash "$tmp3"; else /bin/bash "$tmp3"; fi; } || true
  rm -f "$tmp3"
  have brew
}

flatpak_kicad() {
  have flatpak || return 1
  run flatpak remote-add --user --if-not-exists flathub https://flathub.org/repo/flathub.flatpakrepo &&
    run flatpak install --user -y --noninteractive flathub org.kicad.KiCad
}

step "System packages"
need=
kicad_ok || need="$need kicad"
have curl || need="$need curl"
# build123d's geometry kernel needs OpenGL's libraries, which a minimal system lacks
if [ "$OS" = Linux ]; then
  for lib in libGL.so.1 libXrender.so.1; do
    find /usr/lib /usr/lib64 /lib -name "$lib" 2>/dev/null | grep -q . || { need="$need opengl"; break; }
  done
fi
if [ "$SOLVERS" = 1 ]; then
  if [ "$OS" = Darwin ]; then # the docker command alone, left by brew, has nothing to talk to
    have podman || { have docker && docker_up; } || have colima || [ -d "$APPS/OrbStack.app" ] || [ -d "$APPS/Docker.app" ] || need="$need docker"
  else
    have docker || have podman || need="$need docker"
  fi
fi
if [ -z "$need" ]; then
  say "nothing to install"
elif [ "$PM" = none ]; then
  warn "no known package manager; install these yourself:$need"
elif [ "$SUDO" = 0 ]; then
  warn "not installed (--no-sudo):$need"
elif [ "$PM" = brew ]; then
  what=$need
  have brew || what="$need, and Homebrew itself"
  if agree "$what"; then
    if mac_brew; then
      for p in $need; do
        case "$p" in
          kicad) mac_kicad_install || warn "could not install KiCad 10; get it from https://www.kicad.org/download/macos" ;;
          docker) mac_docker_install || warn "could not install Docker" ;;
        esac
      done
    else
      warn "could not install Homebrew (https://brew.sh); install it, then run this again"
    fi
  else
    warn "you chose not to install:$need"
  fi
elif agree "$need"; then
  case " $need " in *" curl "* ) as_root sh -c "case $PM in apt) apt-get update -qq && apt-get install -y curl ca-certificates ;; pacman) pacman -S --needed --noconfirm curl ;; dnf) dnf install -y curl ;; esac" ;; esac
  case " $need " in *" opengl "*)
    case "$PM" in
      pacman) as_root pacman -S --needed --noconfirm libglvnd libxrender ;;
      apt) as_root apt-get update -qq && as_root apt-get install -y libgl1 libxrender1 libxext6 ;;
      dnf) as_root dnf install -y mesa-libGL libXrender libXext ;;
    esac || warn "could not install OpenGL's libraries" ;;
  esac
  case " $need " in *" docker "*)
    case "$PM" in
      pacman) as_root pacman -S --needed --noconfirm docker ;;
      apt) as_root apt-get update -qq && as_root apt-get install -y docker.io ;;
      dnf) as_root dnf install -y podman ;;
    esac || warn "could not install a container engine"
    if [ "$PM" != dnf ]; then
      as_root systemctl enable --now docker || warn "start the Docker service yourself"
      [ "$(id -u)" = 0 ] || as_root usermod -aG docker "$(id -un)" || true
    fi ;;
  esac
  case " $need " in *" kicad "*)
    case "$PM" in
      pacman) as_root pacman -S --needed --noconfirm kicad kicad-library ;;
      dnf) { as_root dnf install -y dnf-plugins-core && as_root dnf copr enable -y @kicad/kicad-stable && as_root dnf install -y kicad; } ;;
      apt)
        if [ "$ID" = ubuntu ]; then
          as_root apt-get update -qq && as_root apt-get install -y software-properties-common &&
            as_root add-apt-repository -y ppa:kicad/kicad-10.0-releases && as_root apt-get update -qq &&
            as_root apt-get install -y --install-recommends kicad
        else # Debian's own package is older than 10
          as_root apt-get update -qq && as_root apt-get install -y flatpak && flatpak_kicad
        fi ;;
    esac || warn "could not install KiCad 10"
    kicad_ok || [ "$DRY" = 1 ] || { have flatpak && flatpak_kicad; } || warn "KiCad 10 is not available from this system's packages" ;;
  esac
else
  warn "you chose not to install:$need"
fi
have curl || [ "$DRY" = 1 ] || die "needs curl"

sum_of() { if have sha256sum; then sha256sum <"$1"; else shasum -a 256 <"$1"; fi | cut -d' ' -f1; }

step "uv (Python manager)"
UV=$HOME_DIR/bin/uv
case "$OS-$ARCH" in
  Linux-x86_64) t=x86_64-unknown-linux-gnu h=eadd9d27c134ab5ac1ffd4473b97a741407f3ea238288f03121fc4deddf90220 ;;
  Linux-aarch64) t=aarch64-unknown-linux-gnu h=9041c73c99fdc5892cf128140beb354eca9231d502068cc36e6cb53a8e59ad14 ;;
  Darwin-aarch64) t=aarch64-apple-darwin h=cfe454573412ff7380d15fc7dae5997ab53ffce72fce0a78e91ddbc84001acd2 ;;
  Darwin-x86_64) t=x86_64-apple-darwin h=bb7b805bdcf3d0bc8c74ceb94569e6b3e8aa35bd492acdbb9d46bf46d9d4ff6b ;;
esac
if [ "$DRY" = 1 ]; then
  say "would install uv $UV_VERSION in $HOME_DIR/bin"
elif [ -x "$UV" ] && "$UV" --version 2>/dev/null | grep -q " $UV_VERSION"; then
  say "already $UV_VERSION"
else
  mkdir -p "$HOME_DIR/bin"
  : >"$HOME_DIR/.hardware-studio"
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  curl -fsSL --retry 3 -o "$tmp/uv.tgz" "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$t.tar.gz" || die "could not download uv"
  [ "$(sum_of "$tmp/uv.tgz")" = "$h" ] || die "uv's checksum is wrong; nothing was installed"
  tar xzf "$tmp/uv.tgz" -C "$tmp"
  mv "$tmp/uv-$t/uv" "$UV"
  "$UV" --version
fi

step "Claude Code and hr"
if have claude || [ -x "$HOME/.local/bin/claude" ]; then say "claude: already installed"
elif [ "$DRY" = 1 ]; then say "would run: curl -fsSL https://claude.ai/install.sh | bash"
else
  tmp2=$(mktemp); curl -fsSL -o "$tmp2" https://claude.ai/install.sh && bash "$tmp2" || true
  [ -x "$HOME/.local/bin/claude" ] || warn "could not install Claude Code; see https://code.claude.com/docs/en/setup"
  rm -f "$tmp2"
fi
if have hr || [ -x "$HOME/.local/bin/hr" ]; then say "hr: already installed"
elif [ "$DRY" = 1 ]; then say "would run: curl -fsSL https://hardrev.dev/install.sh | sh"
else
  tmp2=$(mktemp); curl -fsSL -o "$tmp2" https://hardrev.dev/install.sh && LC_ALL=C sh "$tmp2" || true # in UTF-8, a Mac's sh reads the three dots after a variable as part of its name
  # looked for, because a Mac's sh can report success for a script that stopped halfway
  [ -x "$HOME/.local/bin/hr" ] || warn "could not install hr; see https://hardrev.dev"
  rm -f "$tmp2"
fi

step "Python tools: SolidCraft, KiCad MCP, build123d, MuJoCo, PlatformIO"
if [ "$DRY" = 1 ]; then
  say "would copy this checkout to $HOME_DIR/app and install its locked packages"
else
  mkdir -p "$HOME_DIR/app" "$BIN"
  : >"$HOME_DIR/.hardware-studio"
  for f in pyproject.toml uv.lock README.md hstudio templates docker; do
    rm -rf "$HOME_DIR/app/$f"
    cp -R "$SRC/$f" "$HOME_DIR/app/$f"
  done
  extra=
  [ "$RL" = 0 ] || [ "$OS" != Darwin ] || say "note: on a Mac, MuJoCo Warp runs on the CPU"
  [ "$RL" = 0 ] || extra="--extra rl"
  # shellcheck disable=SC2086
  (cd "$HOME_DIR/app" && UV_PYTHON_INSTALL_DIR="$HOME_DIR/python" UV_PROJECT_ENVIRONMENT="$HOME_DIR/env" \
    "$UV" sync --frozen --no-dev --python 3.13 --managed-python $extra) || die "could not install the Python tools"
  ln -sf "$HOME_DIR/env/bin/hstudio" "$BIN/hstudio"
  # SolidCraft's package downloads its program on first use; do it now, so Claude Code does not time out.
  "$HOME_DIR/env/bin/solidcraft" --version || warn "could not download SolidCraft"
fi

if [ "$KICAD_CFG" = 1 ] && [ "$DRY" = 0 ] && kicad_ok; then
  step "KiCad settings"
  "$BIN/hstudio" setup-kicad || warn "could not set up KiCad; open it once, then run: hstudio setup-kicad"
fi

if [ "$SOLVERS" = 1 ]; then
  step "Solver image: ngspice, gmsh, CalculiX, OpenFOAM, openEMS, Renode, FreeRouting"
  if [ "$OS" = Darwin ] && ! have podman; then mac_docker_start || true; fi
  if [ "$DRY" = 1 ]; then say "would build the solver image"
  elif have docker && ! docker_up && ! have podman; then
    warn "Docker is not usable yet (start it; on Linux you may need to log out and in), then run: hstudio build-solvers"
  elif have docker || have podman; then
    "$BIN/hstudio" build-solvers || warn "could not build the solver image; try: hstudio build-solvers"
  fi
fi

if [ -n "$CLONE" ] && [ "$DRY" = 0 ]; then
  step "Cloning $CLONE"
  PATH="$BIN:$HOME/.local/bin:$PATH" "$BIN/hstudio" clone "$CLONE" || warn "could not clone; run hr login first, then: hstudio clone $CLONE"
fi

step "Checking"
status=0
if [ "$DRY" = 0 ]; then PATH="$BIN:$HOME/.local/bin:$PATH" "$BIN/hstudio" doctor || status=1; fi
if [ "$OS" = Darwin ] && [ "$SETPATH" = 1 ] && [ "$DRY" = 0 ] && [ "${SHELL##*/}" = zsh ]; then
  add=
  case ":$ORIG_PATH:" in *":$BIN:"*) ;; *) add=$BIN: ;; esac
  case ":$ORIG_PATH:" in *":$BREW/bin:"*) ;; *) [ ! -x "$BREW/bin/brew" ] || add=$add$BREW/bin: ;; esac
  if [ -n "$add" ]; then
    if ! grep -qsF "$MARK" "$RC"; then # one line, so that --uninstall can take it out
      [ ! -s "$RC" ] || [ -z "$(tail -c 1 "$RC")" ] || echo >>"$RC" # the file's last line may lack its newline
      printf 'export PATH="%s$PATH" %s\n' "$add" "$MARK" >>"$RC"
    fi
    warn "open a new terminal before going on (PATH was set in $RC)"
  fi
else
  case ":$ORIG_PATH:" in *":$BIN:"*) ;; *) warn "add $BIN to your PATH: export PATH=\"$BIN:\$PATH\"" ;; esac
fi
if [ -n "$TODO" ]; then printf '\nLeft to do:%s\n' "$TODO"; fi
if [ "$status" = 0 ]; then
  say ""
  say "Ready. Next:  hr login  &&  hstudio clone <repo-url>  &&  cd <repo>  &&  claude"
else
  say ""
  say "Some required tools are not working (FAIL above)."
fi
exit "$status"
}
