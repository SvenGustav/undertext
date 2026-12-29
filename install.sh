#!/usr/bin/env bash
# undertext installer for Linux and macOS. Installs or updates everything, and can be run again at any time.
#
# From the web (installs to ~/undertext, or $UNDERTEXT_DIR):
#   curl -fsSL https://raw.githubusercontent.com/SvenGustav/undertext/main/install.sh | bash
# From a downloaded copy:  bash install.sh
#
# Options: --update (get the newest version first), --yes (take the defaults, ask nothing),
#          --no-models, --no-autostart, --no-start, --port N
set -euo pipefail

REPO="SvenGustav/undertext"
YES=0; MODELS=1; AUTOSTART=1; START=1; UPDATE=0; PORT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y) YES=1 ;;
    --no-models) MODELS=0 ;;
    --no-autostart) AUTOSTART=0 ;;
    --no-start) START=0 ;;
    --update) UPDATE=1 ;;
    --port) PORT="$2"; shift ;;
    *) echo "Unknown option: $1"; exit 2 ;;
  esac
  shift
done

say() { printf '%s\n' "$*"; }
step() { printf '\n\033[36m== %s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*"; }
ask() {  # ask "question" [default y|n]
  local def="${2:-y}" a
  if [ "$YES" = 1 ] || { [ ! -t 0 ] && [ ! -e /dev/tty ]; }; then [ "$def" = y ]; return; fi
  if [ "$def" = y ]; then printf '%s [Y/n] ' "$1"; else printf '%s [y/N] ' "$1"; fi
  read -r a </dev/tty || a=""
  [ -z "$a" ] && a="$def"
  case "$a" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

pass_args() {
  local out=()
  [ "$YES" = 1 ] && out+=(--yes)
  [ "$MODELS" = 0 ] && out+=(--no-models)
  [ "$AUTOSTART" = 0 ] && out+=(--no-autostart)
  [ "$START" = 0 ] && out+=(--no-start)
  [ -n "$PORT" ] && out+=(--port "$PORT")
  printf '%s\n' "${out[@]+"${out[@]}"}"
}

fetch() {  # newest release (or main) unpacked over $1; .env, data/ and .venv are not in it, so they stay
  local dest="$1" tmp
  tmp="$(mktemp -d)"
  if ! curl -fsSL "https://github.com/$REPO/releases/latest/download/undertext-linux-macos.tar.gz" -o "$tmp/u.tgz"; then
    curl -fsSL "https://github.com/$REPO/archive/refs/heads/main.tar.gz" -o "$tmp/u.tgz"
  fi
  mkdir -p "$tmp/x" "$dest"
  tar -xzf "$tmp/u.tgz" -C "$tmp/x"
  local src
  src="$(dirname "$(dirname "$(find "$tmp/x" -path '*/app/main.py' | head -n1)")")"
  cp -R "$src/." "$dest/"
  rm -rf "$tmp"
}

HERE=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "$(dirname "${BASH_SOURCE[0]}")/app/main.py" ]; then
  HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -z "$HERE" ] || [ "$UPDATE" = 1 ]; then
  TARGET="${HERE:-${UNDERTEXT_DIR:-$HOME/undertext}}"
  say "Getting undertext into $TARGET ..."
  fetch "$TARGET"
  ARGS=()
  while IFS= read -r a; do [ -n "$a" ] && ARGS+=("$a"); done < <(pass_args)
  exec bash "$TARGET/install.sh" "${ARGS[@]+"${ARGS[@]}"}"
fi
cd "$HERE"
OS="$(uname -s)"
# Files that moved to scripts/ (or went) in 1.0.1: remove the copies an update left in the folder
if [ -d scripts ]; then
  rm -f start.ps1 start.sh install-autostart.ps1 setup-subtitles.ps1 setup-subsource.ps1 setup-tmdb.ps1 get-hymt.ps1 get-translation-model.ps1
fi
say "undertext in $HERE"

step "Python and ffmpeg"
PY=""
for c in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$c" >/dev/null 2>&1 &&
     "$c" -c 'import sys, venv, ensurepip; sys.exit(not ((3, 11) <= sys.version_info[:2] < (3, 15)))' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
MISSING=()
[ -z "$PY" ] && MISSING+=("Python 3.11-3.13 with venv")
command -v ffmpeg >/dev/null 2>&1 || MISSING+=("ffmpeg")
if [ ${#MISSING[@]} -gt 0 ]; then
  LIST="$(printf '%s, ' "${MISSING[@]}")"
  warn "Missing: ${LIST%, }. Install them, then run this again:"
  if [ "$OS" = Darwin ]; then say "  brew install python@3.13 ffmpeg"
  elif command -v apt-get >/dev/null; then say "  sudo apt install python3 python3-venv ffmpeg"
  elif command -v dnf >/dev/null; then say "  sudo dnf install python3 ffmpeg   (ffmpeg needs RPM Fusion on Fedora)"
  elif command -v pacman >/dev/null; then say "  sudo pacman -S python ffmpeg"
  else say "  Python 3.11+ (with venv) and ffmpeg from your package manager"; fi
  exit 1
fi
say "Using $PY ($("$PY" --version)) and $(command -v ffmpeg)"

GPU=""
if command -v nvidia-smi >/dev/null 2>&1; then GPU="$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null | head -n1 || true)"; fi

step "Python packages (a few minutes the first time)"
if [ -d .venv ] && ! .venv/bin/python -c 'print(1)' >/dev/null 2>&1; then
  warn "The old .venv no longer works: making it again."; rm -rf .venv
fi
[ -d .venv ] || "$PY" -m venv .venv
REQ=requirements.txt
[ -n "$GPU" ] && [ "$OS" = Linux ] && REQ=requirements-gpu.txt
.venv/bin/python -m pip install --quiet --disable-pip-version-check --upgrade pip
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r "$REQ"
say "Installed ($REQ)"

step "Settings (.env)"
setenv() {  # setenv NAME value
  if grep -qE "^[[:space:]]*$1[[:space:]]*=" .env; then
    local tmp; tmp="$(mktemp)"; sed -E "s|^[[:space:]]*$1[[:space:]]*=.*|$1=$2|" .env > "$tmp" && cat "$tmp" > .env && rm -f "$tmp"
  else printf '%s=%s\n' "$1" "$2" >> .env; fi
}
if [ ! -f .env ]; then
  cp .env.example .env
  if [ -z "$GPU" ] || [ "$OS" != Linux ]; then setenv WHISPER_DEVICE cpu; setenv WHISPER_COMPUTE_TYPE int8; fi
  say "Created .env"
else say "Kept your .env"; fi
[ -n "$PORT" ] && setenv PORT "$PORT"
PORT="$(sed -nE 's/^[[:space:]]*PORT[[:space:]]*=[[:space:]]*([0-9]+).*/\1/p' .env | head -n1)"; PORT="${PORT:-8000}"
if [ -n "$GPU" ] && [ "$OS" = Linux ]; then say "NVIDIA card: $GPU (Whisper runs on it)"
else warn "No NVIDIA card: light settings are on (a small Whisper model on the processor). Real subtitles and SVT's own still work as usual."; fi

if [ "$YES" != 1 ] && [ -e /dev/tty ]; then
  step "Subtitle sites and ratings"
  .venv/bin/python tools/settings.py --install < /dev/tty || true
fi

if [ "$MODELS" = 1 ]; then
  step "Models"
  WANT=()
  ask "Get the translation models, Swedish to English and back (opus-mt, ~600 MB)?" && WANT+=(opus)
  command -v llama-server >/dev/null 2>&1 && ask "Get Hy-MT3, the better translator (1.9 GB, runs under your llama-server)?" && WANT+=(hymt)
  ask "Get the Whisper model now rather than at the first programme that needs it ($([ -n "$GPU" ] && [ "$OS" = Linux ] && echo "~3 GB" || echo "~500 MB"))?" && WANT+=(whisper)
  [ ${#WANT[@]} -gt 0 ] && { .venv/bin/python tools/setup_models.py "${WANT[@]}" || warn "Some models failed; run .venv/bin/python tools/setup_models.py later."; }
fi

SERVICE=0
if [ "$AUTOSTART" = 1 ] && [ "$OS" = Linux ] && command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  step "Start automatically"
  if ask "Run the server in the background (a systemd user service, from when you sign in)?"; then
    mkdir -p "$HOME/.config/systemd/user"
    cat > "$HOME/.config/systemd/user/undertext.service" <<UNIT
[Unit]
Description=undertext: English subtitles for SVT Play and IPTV
After=network-online.target

[Service]
WorkingDirectory=$HERE
ExecStart=$HERE/.venv/bin/python -m app.serve
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable undertext.service >/dev/null
    say "Installed. To keep it running when nobody is signed in: sudo loginctl enable-linger $USER"
    SERVICE=1
  fi
fi

if [ "$START" = 1 ] && [ "$SERVICE" = 1 ]; then
  step "Starting"
  systemctl --user restart undertext.service
  INFO=""
  for _ in $(seq 1 60); do
    sleep 2
    INFO="$(curl -fs "http://localhost:$PORT/api/info" 2>/dev/null || true)"
    [ -n "$INFO" ] && break
  done
  if [ -n "$INFO" ]; then
    URL="$(printf '%s' "$INFO" | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["lan_url"])')"
    printf '\n\033[32mundertext is running. Open this in any browser on your home network:  %s\033[0m\n' "$URL"
  else warn "The server didn't answer yet; see $HERE/data/server.log"; fi
else
  printf '\n\033[32mReady. Start it with:  %s/scripts/start.sh\033[0m\n' "$HERE"
fi
say ""
say "Change the subtitle-site keys later with: .venv/bin/python tools/settings.py"
say "Update later with: bash install.sh --update"
