#!/usr/bin/env bash
#
# build.sh — kompilasi Mint Reader menjadi biner mandiri dengan Nuitka.
#
#   ./build.sh            kompilasi ke dist/mint-reader/
#   ./build.sh --check    hanya cek prasyarat & tampilkan perintah Nuitka
#
# Hasil build tidak membutuhkan Python, PyQt6, maupun paket pip di komputer
# tujuan. QtWebEngine (mesin tampilan EPUB/HTML) ikut dibundel.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

APP_NAME="Mint Reader"
BIN_NAME="mint-reader"
SRC="mint_epub_reader.py"
VENV="venv_build"
DIST="dist/$BIN_NAME"
MODE="build"
[ "${1:-}" = "--check" ] && MODE="check"

say()  { printf '%s\n' "$*"; }
warn() { printf '⚠️  %s\n' "$*" >&2; }
fail() { printf '❌ %s\n' "$*" >&2; exit 1; }

say "🌿 Menyiapkan build $APP_NAME..."

# ---------------------------------------------------------------------------
# 1. Berkas sumber
# ---------------------------------------------------------------------------
[ -f "$SRC" ]        || fail "Berkas '$SRC' tidak ditemukan di $SCRIPT_DIR"
[ -f "icon.png" ]    || fail "Berkas 'icon.png' tidak ditemukan di $SCRIPT_DIR"
[ -d "icons" ]       || fail "Folder 'icons/' tidak ditemukan di $SCRIPT_DIR"
command -v python3 >/dev/null || fail "python3 tidak ditemukan"

PY_OK=1
python3 -c 'import ensurepip, venv' >/dev/null 2>&1 || PY_OK=0
for tool in gcc g++ patchelf ccache make; do
    command -v "$tool" >/dev/null || PY_OK=0
done

if [ "$PY_OK" -eq 0 ]; then
    say "🔍 Memasang paket kompilator yang belum lengkap..."
    SUDO=""
    [ "$EUID" -ne 0 ] && SUDO="sudo"
    if command -v pacman >/dev/null; then
        $SUDO pacman -S --needed --noconfirm base-devel patchelf ccache python
    elif command -v apt-get >/dev/null; then
        $SUDO apt-get update
        $SUDO apt-get install -y build-essential patchelf ccache python3-dev python3-venv
    elif command -v dnf >/dev/null; then
        $SUDO dnf install -y gcc gcc-c++ patchelf ccache python3-devel python3-pip
    elif command -v zypper >/dev/null; then
        $SUDO zypper install -y gcc gcc-c++ patchelf ccache python3-devel python3-pip
    else
        warn "Package manager tidak dikenali; pastikan gcc, patchelf, ccache, python3-venv terpasang."
    fi
    for tool in gcc g++ patchelf ccache make python3; do
        command -v "$tool" >/dev/null || fail "'$tool' masih belum tersedia."
    done
fi

# ---------------------------------------------------------------------------
# 2. venv_build + Nuitka (dibuat sekali, dipakai ulang)
# ---------------------------------------------------------------------------
NEED_VENV=1
if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import nuitka, PyQt6.QtWebEngineWidgets' >/dev/null 2>&1; then
    NEED_VENV=0
fi

if [ "$NEED_VENV" -eq 1 ]; then
    say "⚙️  Membuat venv build & memasang Nuitka + PyQt6 (sekali saja)..."
    rm -rf "$VENV"
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install --quiet --upgrade pip wheel
    "$VENV/bin/pip" install --quiet \
        nuitka ordered-set zstandard \
        PyQt6 PyQt6-WebEngine \
        EbookLib beautifulsoup4 lxml chardet Markdown
else
    say "⚡ Memakai venv_build yang sudah ada."
fi

# ---------------------------------------------------------------------------
# 3. Deteksi berkas data QtWebEngine (Chromium) yang wajib ikut dibundel
# ---------------------------------------------------------------------------
QT_PATHS="$("$VENV/bin/python" - <<'PY'
import os
import PyQt6

base = os.path.dirname(os.path.abspath(PyQt6.__file__))
root = os.path.join(base, 'Qt6')
res = os.path.join(root, 'resources')
proc = os.path.join(root, 'libexec', 'QtWebEngineProcess')
loc = os.path.join(root, 'translations', 'qtwebengine_locales')

if not os.path.isdir(res):
    from PyQt6.QtCore import QLibraryInfo
    data = QLibraryInfo.path(QLibraryInfo.LibraryPath.DataPath)
    exe = QLibraryInfo.path(QLibraryInfo.LibraryPath.LibraryExecutablesPath)
    trans = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    res = os.path.join(data, 'resources')
    proc = os.path.join(exe, 'QtWebEngineProcess')
    loc = os.path.join(trans, 'qtwebengine_locales')

print(res)
print(proc)
print(loc)
PY
)"

RES_DIR="$(printf '%s\n' "$QT_PATHS" | sed -n 1p)"
PROC_BIN="$(printf '%s\n' "$QT_PATHS" | sed -n 2p)"
LOC_DIR="$(printf '%s\n' "$QT_PATHS" | sed -n 3p)"

[ -d "$RES_DIR" ]   || fail "Folder resource QtWebEngine tidak ditemukan ($RES_DIR)."
[ -f "$PROC_BIN" ]  || fail "QtWebEngineProcess tidak ditemukan ($PROC_BIN)."
[ -d "$LOC_DIR" ] || warn "Locale QtWebEngine tidak ditemukan ($LOC_DIR); dilewati."

say "📦 Resource WebEngine: $RES_DIR"

# Paket Python opsional yang sudah terpasang ikut disertakan bila ada.
OPTIONAL_ARGS=()
for pkg in ebooklib bs4 lxml chardet markdown; do
    if "$VENV/bin/python" -c "import $pkg" >/dev/null 2>&1; then
        OPTIONAL_ARGS+=(--include-package="$pkg")
    fi
done

# ---------------------------------------------------------------------------
# 4. Perintah Nuitka
# ---------------------------------------------------------------------------
NUITKA_ARGS=(
    --standalone
    --assume-yes-for-downloads
    --enable-plugin=pyqt6
    --include-data-files="icon.png=icon.png"
    --include-data-dir="icons=icons"
    --include-data-dir="$RES_DIR=PyQt6/Qt6/resources"
    --include-data-file="$PROC_BIN=PyQt6/Qt6/libexec/QtWebEngineProcess"
    --lto=no
    --jobs="$(nproc)"
    --output-dir=dist
    --output-filename="$BIN_NAME"
)
if [ -d "$LOC_DIR" ]; then
    NUITKA_ARGS+=(--include-data-dir="$LOC_DIR=PyQt6/Qt6/translations/qtwebengine_locales")
fi
NUITKA_ARGS+=("${OPTIONAL_ARGS[@]}")

if [ "$MODE" = "check" ]; then
    say "🔎 Mode cek: tidak mengompilasi."
    printf '   %q' "$VENV/bin/python" -m nuitka
    printf ' %q' "${NUITKA_ARGS[@]}"
    printf ' %q\n' "$SRC"
    exit 0
fi

rm -rf build "$DIST" dist/mint_epub_reader.dist dist/mint-reader.dist
say "🚀 Mengompilasi $APP_NAME dengan Nuitka (standalone, ccache, $(nproc) job)..."
"$VENV/bin/python" -m nuitka "${NUITKA_ARGS[@]}" "$SRC"

# ---------------------------------------------------------------------------
# 5. Rapikan hasil build
# ---------------------------------------------------------------------------
if [ -d "dist/mint_epub_reader.dist" ]; then
    mv dist/mint_epub_reader.dist "$DIST"
elif [ -d "dist/mint-reader.dist" ]; then
    mv dist/mint-reader.dist "$DIST"
fi

[ -x "$DIST/$BIN_NAME" ] || fail "Biner $DIST/$BIN_NAME tidak ditemukan; kompilasi gagal."

# Pastikan data WebEngine ada di lokasi yang dibaca Qt.
mkdir -p "$DIST/PyQt6/Qt6/resources"
cp -a "$RES_DIR"/. "$DIST/PyQt6/Qt6/resources/"
mkdir -p "$DIST/PyQt6/Qt6/libexec"
cp -a "$PROC_BIN" "$DIST/PyQt6/Qt6/libexec/QtWebEngineProcess"
if [ -d "$LOC_DIR" ]; then
    mkdir -p "$DIST/PyQt6/Qt6/translations"
    cp -a "$LOC_DIR" "$DIST/PyQt6/Qt6/translations/"
fi
chmod +x "$DIST/$BIN_NAME" "$DIST/PyQt6/Qt6/libexec/QtWebEngineProcess"

# QtWebEngineProcess dari wheel mencari library di 'PyQt6/Qt6/lib', sedangkan
# Nuitka menaruh library Qt di akar folder dist. Tanpa RUNPATH yang benar proses
# anak memuat Qt sistem (versi lain) dan halaman EPUB/PDF menjadi kosong.
WEB_PROC="$DIST/PyQt6/Qt6/libexec/QtWebEngineProcess"
if [ -f "$WEB_PROC" ] && [ -f "$DIST/libQt6Core.so.6" ]; then
    patchelf --set-rpath '$ORIGIN/../../..' "$WEB_PROC"
fi

rm -rf build dist/mint_epub_reader.build dist/mint-reader.build

say ""
say "✅ Build selesai: $DIST/$BIN_NAME"
say "   Uji cepat: ./$DIST/$BIN_NAME"
say "   Pasang ke sistem: sudo ./install.sh"
