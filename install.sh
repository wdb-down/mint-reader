#!/usr/bin/env bash
#
# install.sh — pasang Mint Reader ke sistem (butuh sudo).
#
#   sudo ./install.sh              pasang (build otomatis bila belum ada)
#   sudo ./install.sh --uninstall  copot aplikasi
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

APP_NAME="Mint Reader"
BIN_NAME="mint-reader"
INSTALL_DIR="/opt/$BIN_NAME"
DIST_DIR="$SCRIPT_DIR/dist/$BIN_NAME"

say()  { printf '%s\n' "$*"; }
warn() { printf '⚠️  %s\n' "$*" >&2; }
fail() { printf '❌ %s\n' "$*" >&2; exit 1; }

if [ "$EUID" -ne 0 ]; then
    say "⚠️  Jalankan dengan sudo:"
    say "   sudo ./install.sh              (memasang)"
    say "   sudo ./install.sh --uninstall  (mencopot)"
    exit 1
fi

REAL_USER="${SUDO_USER:-${USER:-root}}"
USER_HOME="$(getent passwd "$REAL_USER" 2>/dev/null | cut -d: -f6 || true)"
[ -n "$USER_HOME" ] || USER_HOME="$HOME"

# ---------------------------------------------------------------------------
# Copot aplikasi
# ---------------------------------------------------------------------------
if [ "${1:-}" = "--uninstall" ]; then
    say "🗑️  Mencopot $APP_NAME dari sistem..."
    rm -rf "$INSTALL_DIR"
    rm -f "/usr/local/bin/$BIN_NAME"
    rm -f "/usr/share/applications/$BIN_NAME.desktop"
    rm -f "/usr/share/pixmaps/$BIN_NAME.png"
    for size in 16 24 32 48 64 128 256 512; do
        rm -f "/usr/share/icons/hicolor/${size}x${size}/apps/$BIN_NAME.png"
    done
    update-desktop-database 2>/dev/null || true
    update-mime-database /usr/share/mime 2>/dev/null || true
    gtk-update-icon-cache -f /usr/share/icons/hicolor 2>/dev/null || true
    say "✅ $APP_NAME berhasil dicopot."
    say "   Pustaka & posisi bacaan di ~/.config/$BIN_NAME tetap disimpan."
    exit 0
fi

say "🌿 Memasang $APP_NAME..."

# ---------------------------------------------------------------------------
# 1. Dependensi sistem (QtWebEngine + mesin PDF)
# ---------------------------------------------------------------------------
PM=""
if command -v pacman >/dev/null; then
    PM="pacman"
elif command -v apt-get >/dev/null; then
    PM="apt"
elif command -v dnf >/dev/null; then
    PM="dnf"
elif command -v zypper >/dev/null; then
    PM="zypper"
fi

if [ -z "$PM" ]; then
    warn "Package manager tidak dikenali. Pastikan library Qt6/WebEngine, poppler-utils,"
    warn "ghostscript, desktop-file-utils, dan hicolor-icon-theme sudah terpasang."
elif [ "${MINT_SKIP_DEPS:-0}" = "1" ]; then
    say "⏭️  Pemasangan dependensi dilewati (MINT_SKIP_DEPS=1)."
else
    say "📦 Sistem terdeteksi: $PM"
    case "$PM" in
        apt)
            export DEBIAN_FRONTEND=noninteractive
            apt-get update -qq >/dev/null 2>&1 || warn "apt-get update gagal; melanjutkan."
            PKGS=(
                libgl1 libegl1 libxkbcommon-x11-0 libnss3 libxcomposite1 libxdamage1
                libxrandr2 libxtst6 libxkbfile1 libgbm1 libxcb-cursor0 libxcb-icccm4
                libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0
                libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libdbus-1-3
                libasound2 poppler-utils ghostscript
                desktop-file-utils hicolor-icon-theme fontconfig fonts-dejavu-core
            )
            ;;
        pacman)
            PKGS=(
                nss libxcomposite libxdamage libxrandr libxtst libxkbcommon
                libxkbcommon-x11 libgbm libxcb xcb-util-cursor xcb-util-image
                xcb-util-keysyms xcb-util-renderutil xcb-util-wm dbus alsa-lib
                poppler ghostscript desktop-file-utils hicolor-icon-theme
                fontconfig ttf-dejavu
            )
            ;;
        dnf)
            PKGS=(
                nss libXcomposite libXdamage libXrandr libXtst libxkbcommon-x11
                mesa-libgbm xcb-util-cursor xcb-util-image xcb-util-keysyms
                xcb-util-renderutil xcb-util-wm dbus-libs alsa-lib
                poppler-utils ghostscript desktop-file-utils hicolor-icon-theme
                fontconfig dejavu-sans-fonts
            )
            ;;
        zypper)
            PKGS=(
                mozilla-nss libXcomposite1 libXdamage1 libXrandr2 libXtst6
                libxkbcommon-x11-0 libgbm1 libxcb-cursor0 libxcb-icccm4
                libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-shape0
                libxcb-xkb1 dbus-1 alsa-lib
                poppler-tools ghostscript desktop-file-utils hicolor-icon-theme
                fontconfig dejavu-fonts
            )
            ;;
    esac

    MISSING=()
    for pkg in "${PKGS[@]}"; do
        ok=0
        case "$PM" in
            apt)    apt-get install -y -qq "$pkg" >/dev/null 2>&1 && ok=1 ;;
            pacman) pacman -S --needed --noconfirm "$pkg" >/dev/null 2>&1 && ok=1 ;;
            dnf)    dnf install -y "$pkg" >/dev/null 2>&1 && ok=1 ;;
            zypper) zypper --non-interactive install -y "$pkg" >/dev/null 2>&1 && ok=1 ;;
        esac
        if [ "$ok" -eq 0 ]; then
            MISSING+=("$pkg")
        fi
    done

    # libasound2 (Debian 12) kadang bernama libasound2t64 (Ubuntu 24.04).
    if [ "$PM" = "apt" ] && [ "${#MISSING[@]}" -gt 0 ]; then
        STILL_MISSING=()
        for pkg in "${MISSING[@]}"; do
            if [ "$pkg" = "libasound2" ] && apt-get install -y -qq libasound2t64 >/dev/null 2>&1; then
                continue
            fi
            STILL_MISSING+=("$pkg")
        done
        MISSING=("${STILL_MISSING[@]}")
    fi

    if [ "${#MISSING[@]}" -gt 0 ]; then
        warn "Paket berikut tidak tersedia di repo dan dilewati:"
        warn "  ${MISSING[*]}"
        warn "Aplikasi biasanya tetap jalan; pasang manual bila ada masalah tampilan."
    else
        say "✅ Dependensi sistem lengkap."
    fi
fi

# ---------------------------------------------------------------------------
# 2. Build bila biner belum tersedia
# ---------------------------------------------------------------------------
if [ ! -x "$DIST_DIR/$BIN_NAME" ]; then
    say "⚙️  Biner belum ada; menjalankan ./build.sh sebagai $REAL_USER..."
    [ -f "$SCRIPT_DIR/build.sh" ] || fail "build.sh tidak ditemukan."
    chmod +x "$SCRIPT_DIR/build.sh"
    if [ "$REAL_USER" = "root" ]; then
        "$SCRIPT_DIR/build.sh"
    else
        sudo -u "$REAL_USER" env HOME="$USER_HOME" "$SCRIPT_DIR/build.sh"
    fi
fi

[ -x "$DIST_DIR/$BIN_NAME" ] || fail "Biner $DIST_DIR/$BIN_NAME tidak ditemukan. Build gagal?"

# ---------------------------------------------------------------------------
# 3. Salin aplikasi
# ---------------------------------------------------------------------------
say "🚀 Memasang ke $INSTALL_DIR..."
rm -rf "$INSTALL_DIR"
cp -a "$DIST_DIR" "$INSTALL_DIR"
chmod -R u+rwX,go+rX,go-w "$INSTALL_DIR"
chmod +x "$INSTALL_DIR/$BIN_NAME"
if [ -f "$INSTALL_DIR/PyQt6/Qt6/libexec/QtWebEngineProcess" ]; then
    chmod +x "$INSTALL_DIR/PyQt6/Qt6/libexec/QtWebEngineProcess"
fi
ln -sfn "$INSTALL_DIR/$BIN_NAME" "/usr/local/bin/$BIN_NAME"

# ---------------------------------------------------------------------------
# 4. Ikon
# ---------------------------------------------------------------------------
if [ -f "$SCRIPT_DIR/icon.png" ]; then
    install -Dm644 "$SCRIPT_DIR/icon.png" "/usr/share/pixmaps/$BIN_NAME.png"
    for size in 16 24 32 48 64 128 256 512; do
        src="$SCRIPT_DIR/icons/$BIN_NAME-$size.png"
        [ -f "$src" ] || src="$SCRIPT_DIR/icon.png"
        install -Dm644 "$src" "/usr/share/icons/hicolor/${size}x${size}/apps/$BIN_NAME.png"
    done
    gtk-update-icon-cache -f /usr/share/icons/hicolor 2>/dev/null || true
fi

# ---------------------------------------------------------------------------
# 5. Entri menu aplikasi
# ---------------------------------------------------------------------------
say "🖥️  Membuat entri menu aplikasi..."
cat > "/usr/share/applications/$BIN_NAME.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=$APP_NAME
GenericName=Pembaca Buku Elektronik
Comment=Baca EPUB, PDF, MOBI, FB2, komik, TXT, dan dokumen lain dengan nyaman
Exec=$INSTALL_DIR/$BIN_NAME %F
TryExec=$INSTALL_DIR/$BIN_NAME
Icon=$BIN_NAME
Terminal=false
Categories=Office;Viewer;Qt;
MimeType=application/epub+zip;application/pdf;application/x-mobipocket-ebook;application/vnd.amazon.ebook;application/x-fictionbook+xml;application/vnd.comicbook+zip;application/vnd.comicbook-rar;application/x-cbz;application/x-cbr;text/markdown;text/x-markdown;application/vnd.openxmlformats-officedocument.wordprocessingml.document;
Keywords=ebook;epub;pdf;mobi;fb2;reader;buku;komik;
StartupNotify=true
StartupWMClass=$BIN_NAME
EOF
chmod 644 "/usr/share/applications/$BIN_NAME.desktop"
update-desktop-database 2>/dev/null || true

# ---------------------------------------------------------------------------
# 6. Rapikan kepemilikan konfigurasi pengguna
# ---------------------------------------------------------------------------
if [ -n "$USER_HOME" ] && [ -d "$USER_HOME/.config/$BIN_NAME" ] && [ "$REAL_USER" != "root" ]; then
    chown -R "$REAL_USER":"$REAL_USER" "$USER_HOME/.config/$BIN_NAME" 2>/dev/null || true
fi

say ""
say "==========================================================="
say "🎉 $APP_NAME berhasil dipasang!"
say "   Jalankan dari menu aplikasi atau ketik: $BIN_NAME"
say "   Membuka berkas: $BIN_NAME buku.epub"
say "   Copot: sudo ./install.sh --uninstall"
say "==========================================================="
