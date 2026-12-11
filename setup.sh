#!/bin/sh
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
HOME_DIR="${PROCODEWAVE_HOME:-$HOME/.pro-codewave}"
INSTALL_HOOKS=0
INSTALL_REPO_HOOKS=""
SKIP_JOERN=0
SKIP_VENV=0
JDK_URL=""
OFFLINE=0
DEFAULT_JOERN_URL="https://github.com/joernio/joern/releases/latest/download/joern-cli.zip"
JOERN_URL="$DEFAULT_JOERN_URL"

while [ $# -gt 0 ]; do
    case "$1" in
        --home) HOME_DIR="$2"; shift 2 ;;
        --install-hooks) INSTALL_HOOKS=1; shift ;;
        --install-repo-hooks) INSTALL_REPO_HOOKS="$2"; shift 2 ;;
        --install-joern) SKIP_JOERN=0; shift ;;
        --skip-joern) SKIP_JOERN=1; shift ;;
        --jdk-url) JDK_URL="$2"; shift 2 ;;
        --joern-url) JOERN_URL="$2"; shift 2 ;;
        --skip-venv) SKIP_VENV=1; shift ;;
        --offline) OFFLINE=1; shift ;;
        *) echo "Unknown option: $1" >&2; exit 1 ;;
    esac
done

mkdir -p "$HOME_DIR/bin" "$HOME_DIR/hooks" "$HOME_DIR/cache"
printf '%s\n' "$SCRIPT_DIR" > "$HOME_DIR/pkg_dir.txt"

cp "$SCRIPT_DIR"/bin/* "$HOME_DIR/bin/"
cp "$SCRIPT_DIR"/hooks/* "$HOME_DIR/hooks/"
chmod +x "$HOME_DIR/bin/pro-codewave" "$HOME_DIR"/hooks/*

if [ "$SKIP_VENV" -eq 0 ]; then
    PY_SYS="$(command -v python3 || command -v python)"
    [ -n "$PY_SYS" ] || { echo "[!] python3/python not found." >&2; exit 1; }
    if [ ! -d "$HOME_DIR/venv" ]; then
        echo "[*] Creating Python venv..."
        "$PY_SYS" -m venv "$HOME_DIR/venv"
    fi
    if [ -f "$HOME_DIR/venv/Scripts/python.exe" ]; then
        VENV_PY="$HOME_DIR/venv/Scripts/python.exe"
    else
        VENV_PY="$HOME_DIR/venv/bin/python"
    fi
    echo "[*] Installing Python dependencies..."
    if [ "$OFFLINE" -eq 1 ]; then
        [ -d "$SCRIPT_DIR/wheels" ] || { echo "[!] --offline requires $SCRIPT_DIR/wheels" >&2; exit 1; }
        "$VENV_PY" -m pip install --no-index --find-links "$SCRIPT_DIR/wheels" -r "$SCRIPT_DIR/requirements.txt" -q
    else
        "$VENV_PY" -m pip install --upgrade pip -q
        "$VENV_PY" -m pip install -r "$SCRIPT_DIR/requirements.txt" -q
    fi
    # YAML 프로파일용 (선택): 못 받으면 .pro-codewave.json 사용
    if [ "$OFFLINE" -eq 1 ]; then
        "$VENV_PY" -m pip install --no-index --find-links "$SCRIPT_DIR/wheels" pyyaml -q 2>/dev/null || echo "[!] pyyaml unavailable: use .pro-codewave.json"
    else
        "$VENV_PY" -m pip install pyyaml -q || echo "[!] pyyaml unavailable: use .pro-codewave.json"
    fi
fi

download_tool() {
    curl -fsSL "$1" -o "$2"
}

detect_jdk_url() {
    case "$(uname -s)" in
        Darwin) _os=mac ;;
        Linux) _os=linux ;;
        *) echo "[!] Unsupported OS for JDK download: $(uname -s) (use --jdk-url)" >&2; return 1 ;;
    esac
    case "$(uname -m)" in
        x86_64|amd64) _arch=x64 ;;
        arm64|aarch64) _arch=aarch64 ;;
        *) echo "[!] Unsupported arch for JDK download: $(uname -m) (use --jdk-url)" >&2; return 1 ;;
    esac
    echo "https://api.adoptium.net/v3/binary/latest/21/ga/$_os/$_arch/jdk/hotspot/normal/eclipse?project=jdk"
}

# 내부망(--offline): 미러 주소를 직접 준 경우에만 JDK/Joern 다운로드
if [ "$OFFLINE" -eq 1 ] && { [ -z "$JDK_URL" ] || [ "$JOERN_URL" = "$DEFAULT_JOERN_URL" ]; }; then
    echo "[*] Offline: skipping JDK/Joern download (pass --jdk-url and --joern-url to use a mirror)"
    SKIP_JOERN=1
fi

if [ "$SKIP_JOERN" -eq 0 ]; then
    mkdir -p "$HOME_DIR/tools"
    if ! ls "$HOME_DIR/tools"/jdk-* >/dev/null 2>&1; then
        [ -n "$JDK_URL" ] || JDK_URL="$(detect_jdk_url)"
        echo "[*] Downloading JDK 21..."
        download_tool "$JDK_URL" "$HOME_DIR/tools/jdk21.tar.gz"
        tar -xzf "$HOME_DIR/tools/jdk21.tar.gz" -C "$HOME_DIR/tools"
        rm -f "$HOME_DIR/tools/jdk21.tar.gz"
        # macOS: jdk-*/Contents/Home/bin/java -> expose as jdk-*-home so resolve_java_home finds it
        for _d in "$HOME_DIR"/tools/jdk-*; do
            if [ -x "$_d/Contents/Home/bin/java" ] && [ ! -e "$_d/bin/java" ]; then
                ln -sfn "$_d/Contents/Home" "$HOME_DIR/tools/jdk-21-home"
                break
            fi
        done
    fi
    if [ ! -f "$HOME_DIR/tools/joern-cli/joern" ]; then
        echo "[*] Downloading Joern CLI..."
        download_tool "$JOERN_URL" "$HOME_DIR/tools/joern-cli.zip"
        unzip -oq "$HOME_DIR/tools/joern-cli.zip" -d "$HOME_DIR/tools"
        rm -f "$HOME_DIR/tools/joern-cli.zip"
    fi
fi

if [ "$INSTALL_HOOKS" -eq 1 ]; then
    EXISTING_HOOKS="$(git config --global core.hooksPath 2>/dev/null || true)"
    if [ -n "$EXISTING_HOOKS" ] && [ "$EXISTING_HOOKS" != "$HOME_DIR/hooks" ]; then
        echo "[!] Replacing existing global core.hooksPath ($EXISTING_HOOKS) -> $HOME_DIR/hooks"
    fi
    git config --global core.hooksPath "$HOME_DIR/hooks"
    echo "[+] Global core.hooksPath set to: $HOME_DIR/hooks"
fi

if [ -n "$INSTALL_REPO_HOOKS" ]; then
    REPO_TOP="$(git -C "$INSTALL_REPO_HOOKS" rev-parse --show-toplevel)"
    mkdir -p "$REPO_TOP/.git/hooks"
    cp "$SCRIPT_DIR/hooks/post-merge" "$SCRIPT_DIR/hooks/post-rewrite" "$REPO_TOP/.git/hooks/"
    chmod +x "$REPO_TOP/.git/hooks/post-merge" "$REPO_TOP/.git/hooks/post-rewrite"
    echo "[+] Repo hooks installed to: $REPO_TOP/.git/hooks"
fi

PROCODEWAVE_HOME="$HOME_DIR" PROCODEWAVE_PKG_DIR="$SCRIPT_DIR" "$HOME_DIR/bin/pro-codewave" doctor --repo-path "$SCRIPT_DIR"
