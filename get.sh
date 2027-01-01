#!/bin/sh
# Manthan installer for macOS and Linux. Installs for the current user (no sudo, except Ollama on Linux).
#
#   curl -fsSL https://raw.githubusercontent.com/Utsav16/-Manthan_Ai/main/get.sh | sh
#
# What it does: finds Python 3.10-3.13, installs Manthan into ~/.manthan/app, installs Ollama if missing,
# downloads the models that suit this computer, adds an app launcher and a `manthan` command, then opens it.
# Options (environment variables): MANTHAN_SKIP_OLLAMA=1, MANTHAN_SKIP_MODELS=1, MANTHAN_NO_LAUNCH=1,
# MANTHAN_NO_SHORTCUTS=1, MANTHAN_NO_GUI=1 (terminal only), MANTHAN_SOURCE=<path or URL>, MANTHAN_BRANCH=<branch>.
set -eu

REPO="Utsav16/-Manthan_Ai"
BRANCH="${MANTHAN_BRANCH:-main}"
APP="$HOME/.manthan/app"
OS="$(uname -s)"

say() { printf '    %s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nError: %s\n' "$*" >&2; exit 1; }

printf '\n  Manthan - your data, churned into answers\n  Everything is installed for you only and runs on this computer.\n'

step "Finding Python 3.10 - 3.13"
PY=""
for c in python3.12 python3.13 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] <= (3, 13) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"
    break
  fi
done
if [ -z "$PY" ] && [ "$OS" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
  say "Installing Python 3.12 with Homebrew (one time)..."
  brew install python@3.12 >/dev/null
  PY="$(brew --prefix)/bin/python3.12"
fi
[ -n "$PY" ] || fail "Python 3.10-3.13 was not found. Install Python 3.12 (python.org, Homebrew, or: sudo apt install python3 python3-venv) and run this again."
say "Using $PY"

step "Installing Manthan"
mkdir -p "$APP"
if [ ! -x "$APP/venv/bin/python" ]; then
  "$PY" -m venv "$APP/venv" || fail "Could not create a virtual environment. On Debian/Ubuntu: sudo apt install python3-venv"
fi
VPY="$APP/venv/bin/python"
"$VPY" -m pip install --upgrade --quiet --disable-pip-version-check pip
SRC="${MANTHAN_SOURCE:-https://github.com/$REPO/archive/refs/heads/$BRANCH.zip}"
EXTRA=""
if [ "$OS" = "Linux" ] && [ -z "${MANTHAN_NO_GUI:-}" ]; then
  EXTRA="[qt]"   # the window uses Qt on Linux (PyQt6 + WebEngine, about 150 MB)
fi
if [ -d "$SRC" ]; then
  "$VPY" -m pip install --upgrade --quiet --disable-pip-version-check "$SRC$EXTRA"
  "$VPY" -m pip install --force-reinstall --no-deps --quiet --disable-pip-version-check "$SRC"
else
  "$VPY" -m pip install --upgrade --quiet --disable-pip-version-check "manthan$EXTRA @ $SRC"
  # always replace Manthan's own code with the newest (pip may skip a download it thinks it already has)
  "$VPY" -m pip install --force-reinstall --no-deps --quiet --disable-pip-version-check "manthan @ $SRC"
fi
say "Installed $("$VPY" -m manthan --version)"

step "Checking Ollama (it runs the AI model on this computer)"
have_ollama() {
  command -v ollama >/dev/null 2>&1 || [ -x /Applications/Ollama.app/Contents/Resources/ollama ] \
    || [ -x "$HOME/Applications/Ollama.app/Contents/Resources/ollama" ]
}
if have_ollama; then
  say "Ollama is already installed."
elif [ -n "${MANTHAN_SKIP_OLLAMA:-}" ]; then
  say "Skipped (MANTHAN_SKIP_OLLAMA is set). Get it later from https://ollama.com/download"
elif [ "$OS" = "Darwin" ]; then
  if command -v brew >/dev/null 2>&1; then
    say "Installing Ollama with Homebrew..."
    brew install ollama >/dev/null
  else
    say "Downloading Ollama.app into ~/Applications..."
    mkdir -p "$HOME/Applications"
    curl -fsSL -o /tmp/Ollama-darwin.zip https://ollama.com/download/Ollama-darwin.zip
    unzip -q -o /tmp/Ollama-darwin.zip -d "$HOME/Applications"
    rm -f /tmp/Ollama-darwin.zip
  fi
else
  say "Installing Ollama with its official script (it may ask for your password)..."
  curl -fsSL https://ollama.com/install.sh | sh || say "Ollama could not be installed automatically. See https://ollama.com/download"
fi

step "Downloading the AI models (one time, about 3 GB)"
if [ -n "${MANTHAN_SKIP_MODELS:-}" ]; then
  say "Skipped (MANTHAN_SKIP_MODELS is set). Manthan offers the download when it opens."
else
  "$VPY" -m manthan models --pull-recommended || say "Not downloaded now. Manthan offers the download in Settings > Model."
fi

if [ -z "${MANTHAN_NO_SHORTCUTS:-}" ]; then
  step "Adding a launcher and the manthan command"
  ICON_PNG="$("$VPY" -c 'import manthan, os; print(os.path.join(os.path.dirname(manthan.__file__), "assets", "manthan.png"))')"
  mkdir -p "$HOME/.local/bin"
  cat > "$HOME/.local/bin/manthan" <<EOF
#!/bin/sh
exec "$VPY" -m manthan "\$@"
EOF
  chmod +x "$HOME/.local/bin/manthan"
  if [ "$OS" = "Darwin" ]; then
    BUNDLE="$HOME/Applications/Manthan.app"
    mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources"
    cat > "$BUNDLE/Contents/MacOS/Manthan" <<EOF
#!/bin/sh
exec "$VPY" -m manthan
EOF
    chmod +x "$BUNDLE/Contents/MacOS/Manthan"
    ICON_KEY=""
    if command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
      SET="$(mktemp -d)/manthan.iconset"
      mkdir -p "$SET"
      for s in 16 32 128 256; do
        sips -z $s $s "$ICON_PNG" --out "$SET/icon_${s}x${s}.png" >/dev/null 2>&1 || true
      done
      iconutil -c icns "$SET" -o "$BUNDLE/Contents/Resources/manthan.icns" >/dev/null 2>&1 && ICON_KEY="<key>CFBundleIconFile</key><string>manthan</string>"
    fi
    cat > "$BUNDLE/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Manthan</string>
  <key>CFBundleDisplayName</key><string>Manthan</string>
  <key>CFBundleIdentifier</key><string>app.manthan.local</string>
  <key>CFBundleExecutable</key><string>Manthan</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.1</string>
  <key>NSHighResolutionCapable</key><true/>
  $ICON_KEY
</dict></plist>
EOF
    say "Added ~/Applications/Manthan.app (find it with Spotlight: Manthan)."
  else
    mkdir -p "$HOME/.local/share/applications"
    cat > "$HOME/.local/share/applications/manthan.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Manthan
Comment=Your data, churned into answers
Exec="$VPY" -m manthan
Icon=$ICON_PNG
Terminal=false
Categories=Office;Utility;
EOF
    say "Added Manthan to your applications menu."
  fi
  case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) say "Add ~/.local/bin to your PATH to use the manthan command in new terminals." ;;
  esac
fi

step "Done"
say "Open Manthan from your applications, or run: $HOME/.local/bin/manthan"
say "Uninstall: rm -rf ~/.manthan ~/.local/bin/manthan (and the Manthan launcher)"
if [ -z "${MANTHAN_NO_LAUNCH:-}" ] && [ -z "${MANTHAN_NO_GUI:-}" ]; then
  nohup "$VPY" -m manthan >/dev/null 2>&1 &
fi
