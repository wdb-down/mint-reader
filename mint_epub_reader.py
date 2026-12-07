#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mint Reader — pembaca eBook serbaguna (PyQt6 + QtWebEngine).

Format yang didukung
--------------------
  EPUB   (.epub)                          native, EPUB2/EPUB3 (NCX & nav)
  Kindle (.mobi .azw .azw3 .prc)          parser bawaan MOBI6 + paket "mobi"/Calibre
  FB2    (.fb2 .fbz .fb2.zip)             FictionBook 2, termasuk gambar inline
  PDF    (.pdf)                           PyMuPDF, Poppler, atau Ghostscript
  Komik  (.cbz .cbr .cb7 .cbt)            arsip gambar, dibaca per halaman
  Teks   (.txt .md .markdown)             teks polos + Markdown
  Web    (.html .htm .xhtml)              halaman lokal beserta asetnya
  Word   (.docx)                          dokumen dengan judul & gambar

Fitur bacaan
------------
  perpustakaan + riwayat, posisi baca tersimpan per buku, daftar isi
  bertingkat + anchor, pencarian seluruh buku, cari di halaman, lompat
  persen, riwayat navigasi, bookmark bernote, 4 tema, pengaturan font
  (keluarga, ukuran, spasi, lebar kolom, rata teks), gambar redup, gulir
  otomatis, layar penuh, pintasan keyboard, tarik-lepas berkas, dan
  penyimpanan pengaturan/terakhir dibaca di ~/.config/mint-reader.

Khusus PDF: halaman dirender PyMuPDF bila tersedia, atau poppler-utils/
Ghostscript bila tidak, sehingga tetap terbuka tanpa paket Python tambahan.
Ukuran halaman mengikuti ukuran huruf (zoom), dan teksnya tetap bisa dicari,
dipilih, serta disalin lewat lapisan teks tak terlihat di atas gambar.
Berkas yang butuh modul opsional tetap dapat dibuka dengan pesan petunjuk
pemasangan bila modul belum ada.

Dependensi inti
---------------
    pip install PyQt6 PyQt6-WebEngine EbookLib beautifulsoup4 lxml chardet

Opsional (menambah format/fitur)
--------------------------------
    pip install pymupdf       # PDF (paling cepat; tanpa ini pakai poppler/gs)
    pip install mobi          # MOBI/AZW3 lewat KindleUnpack
    pip install markdown      # Markdown
    pip install rarfile       # CBR (butuh unrar/bsdtar di sistem)
    Calibre ("ebook-convert") juga dipakai sebagai cadangan untuk MOBI/AZW3.

PDF juga berjalan tanpa paket Python tambahan bila tersedia poppler-utils
(pdftoppm, pdfinfo, pdftotext) atau Ghostscript (gs) di sistem.

Menjalankan
-----------
    python3 mint_epub_reader.py [buku.epub]
"""

from __future__ import annotations

import base64
import copy
import hashlib
import html as html_lib
import json
import mimetypes
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

for _qt_module in ("PyQt6.QtCore", "PyQt6.QtWidgets", "PyQt6.QtWebEngineCore", "PyQt6.QtWebEngineWidgets"):
    try:
        __import__(_qt_module)
    except ImportError as _qt_error:  # pragma: no cover - lingkungan tanpa Qt
        sys.stderr.write(
            "Mint Reader membutuhkan PyQt6 dan PyQt6-WebEngine.\n\n"
            "  pip install PyQt6 PyQt6-WebEngine\n\n"
            f"Detail: {_qt_error}\n"
        )
        raise SystemExit(1)

from PyQt6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QThread,
    QTimer,
    QUrl,
    QUrlQuery,
    Qt,
    pyqtSignal,
)
from PyQt6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QIcon, QImage, QPixmap
from PyQt6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
    QWebEngineUrlRequestJob,
    QWebEngineUrlScheme,
    QWebEngineUrlSchemeHandler,
)
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

# ---------------------------------------------------------------------------
# Dependensi opsional
# ---------------------------------------------------------------------------

try:
    import ebooklib
    from ebooklib import epub
except Exception:  # pragma: no cover - EbookLib tidak terpasang
    ebooklib = None
    epub = None

try:
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover
    BeautifulSoup = None

try:
    from lxml import etree
except Exception:  # pragma: no cover
    etree = None

try:
    import pymupdf as _fitz
except Exception:  # pragma: no cover
    try:
        import fitz as _fitz
    except Exception:
        _fitz = None

try:
    import chardet
except Exception:  # pragma: no cover
    chardet = None

try:
    import markdown as markdown_lib
except Exception:  # pragma: no cover
    markdown_lib = None

try:
    import mobi as mobi_unpack
except Exception:  # pragma: no cover
    mobi_unpack = None

try:
    import rarfile
except Exception:  # pragma: no cover
    rarfile = None

# ---------------------------------------------------------------------------
# Konstanta
# ---------------------------------------------------------------------------

APP_NAME = "Mint Reader"
APP_VERSION = "2.0"
APP_ID = "mint-reader"

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / APP_ID
STATE_FILE = CONFIG_DIR / "state.json"
COVER_DIR = CONFIG_DIR / "covers"

APP_ICON = "icon.png"


def bundle_dir() -> str:
    """Folder berkas aplikasi: sumber Python atau hasil kompilasi Nuitka."""
    if "__compiled__" in globals() or getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.argv[0]))
    return os.path.dirname(os.path.abspath(__file__))


def app_icon() -> QIcon:
    """Ikon jendela/aplikasi, dicari di folder aplikasi lalu di sistem."""
    icon = QIcon()
    candidates = []
    icons_dir = os.path.join(bundle_dir(), "icons")
    if os.path.isdir(icons_dir):
        for name in sorted(os.listdir(icons_dir)):
            if name.startswith(APP_ID + "-") and name.endswith(".png"):
                candidates.append(os.path.join(icons_dir, name))
    candidates.append(os.path.join(bundle_dir(), APP_ICON))
    candidates.append(os.path.join("/usr/share/pixmaps", f"{APP_ID}.png"))
    for size in (256, 128, 64, 48):
        candidates.append(
            os.path.join("/usr/share/icons/hicolor", f"{size}x{size}", "apps", f"{APP_ID}.png")
        )
    for path in candidates:
        if os.path.isfile(path):
            icon.addFile(path)
    return icon

SCHEME = "mint"

FORMAT_LABELS = {
    ".epub": "EPUB",
    ".fb2": "FB2",
    ".fbz": "FB2",
    ".fb2.zip": "FB2",
    ".mobi": "MOBI",
    ".azw": "MOBI",
    ".azw3": "AZW3",
    ".prc": "MOBI",
    ".pdf": "PDF",
    ".cbz": "Komik",
    ".cbr": "Komik",
    ".cb7": "Komik",
    ".cbt": "Komik",
    ".txt": "Teks",
    ".text": "Teks",
    ".md": "Markdown",
    ".markdown": "Markdown",
    ".html": "HTML",
    ".htm": "HTML",
    ".xhtml": "HTML",
    ".docx": "DOCX",
}

SUPPORTED_EXTENSIONS = sorted(FORMAT_LABELS)

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif", ".svg")

THEMES = {
    "light": {
        "label": "Terang",
        "bg": "#fbfaf7",
        "fg": "#23272b",
        "link": "#1a5fb4",
        "soft": "#eae5da",
        "dark": False,
    },
    "sepia": {
        "label": "Sepia",
        "bg": "#f5ecd9",
        "fg": "#4a3d2f",
        "link": "#8a5a1e",
        "soft": "#e6d6b6",
        "dark": False,
    },
    "dark": {
        "label": "Gelap",
        "bg": "#1f2124",
        "fg": "#d7d8da",
        "link": "#7fb0ff",
        "soft": "#2c3035",
        "dark": True,
    },
    "night": {
        "label": "Malam",
        "bg": "#000000",
        "fg": "#9ba1a6",
        "link": "#6d9cd8",
        "soft": "#141414",
        "dark": True,
    },
}
THEME_ORDER = ["light", "sepia", "dark", "night"]

FONT_STACKS = {
    "book": "",
    "serif": "'Georgia', 'Noto Serif', 'Liberation Serif', 'Times New Roman', serif",
    "sans": "'Inter', 'Noto Sans', 'Segoe UI', 'DejaVu Sans', system-ui, sans-serif",
    "mono": "'JetBrains Mono', 'DejaVu Sans Mono', 'Consolas', monospace",
}
FONT_LABELS = {
    "book": "Sesuai buku",
    "serif": "Serif (klasik)",
    "sans": "Sans (modern)",
    "mono": "Monospace",
}

WIDTH_PRESETS = [("Sempit", 620), ("Sedang", 760), ("Lebar", 900), ("Penuh", 0)]

DEFAULT_STATE = {
    "theme": "light",
    "font_size": 18,
    "font_family": "serif",
    "line_height": 1.7,
    "max_width": 760,
    "justify": True,
    "dim_images": False,
    "sidebar_visible": True,
    "sidebar_width": 300,
    "window_geometry": "",
    "splitter": [],
    "reading_speed": 240,
    "auto_scroll_ms": 0,
    "library": {},
    "books": {},
    "recent": [],
}


# ---------------------------------------------------------------------------
# Utilitas umum
# ---------------------------------------------------------------------------


class BookError(Exception):
    """Kesalahan yang layak ditampilkan kepada pengguna."""


def format_label(path: str) -> str:
    name = os.path.basename(path).lower()
    for ext in sorted(FORMAT_LABELS, key=len, reverse=True):
        if name.endswith(ext):
            return FORMAT_LABELS[ext]
    return (os.path.splitext(path)[1].lstrip(".") or "Buku").upper()


def count_words(text: str) -> int:
    if not text:
        return 0
    return len(re.findall(r"\w+", text))


def shorten(text: str, limit: int = 64) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def natural_key(text: str):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text)]


def html_to_text(raw: str) -> str:
    if not raw:
        return ""
    if BeautifulSoup is not None:
        try:
            return BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
        except Exception:
            pass
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    return html_lib.unescape(re.sub(r"<[^>]+>", " ", cleaned))


def decode_bytes(data: bytes) -> str:
    if not data:
        return ""
    for encoding in ("utf-8-sig", "utf-8"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    guessed = None
    if chardet is not None:
        try:
            guessed = chardet.detect(data[:200000]).get("encoding")
        except Exception:
            guessed = None
    for encoding in (guessed, "cp1252", "latin-1"):
        if not encoding:
            continue
        try:
            return data.decode(encoding, errors="replace")
        except LookupError:
            continue
    return data.decode("utf-8", "replace")


def mime_for(name: str) -> str:
    mime, _ = mimetypes.guess_type(name)
    return mime or "application/octet-stream"


def human_minutes(seconds: float) -> str:
    minutes = int(round(seconds / 60.0))
    if minutes < 1:
        return "< 1 menit"
    if minutes < 60:
        return f"{minutes} menit"
    hours, rest = divmod(minutes, 60)
    if rest == 0:
        return f"{hours} jam"
    return f"{hours} jam {rest} mnt"


def timestamp_now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _parse_html_doc(raw: str) -> tuple[str, str]:
    """Kembalikan (judul, teks polos) dari potongan HTML."""
    title = ""
    text = ""
    if BeautifulSoup is not None:
        try:
            soup = BeautifulSoup(raw, "html.parser")
            text = soup.get_text(" ", strip=True)
            for tag in ("h1", "h2", "h3", "h4", "title"):
                node = soup.find(tag)
                if node is not None:
                    value = node.get_text(" ", strip=True)
                    if value:
                        title = value
                        break
            return shorten(title, 120), text
        except Exception:
            pass
    text = html_to_text(raw)
    match = re.search(r"<(h[1-4]|title)[^>]*>(.*?)</\1>", raw, flags=re.S | re.I)
    if match:
        title = html_to_text(match.group(2))
    return shorten(title, 120), text


def _local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def _first_child(el, name: str):
    for child in el:
        if _local(child.tag) == name:
            return child
    return None


def _element_text(el) -> str:
    if el is None:
        return ""
    return " ".join("".join(el.itertext()).split())


def build_document(section: "Section", css: str, head_extra: str = "") -> bytes:
    """Sajikan HTML bab dengan CSS/JS Mint Reader disuntikkan."""
    raw = re.sub(
        r"<meta[^>]+http-equiv\s*=\s*[\"']?content-security-policy[^>]*>",
        "",
        section.html or "<p></p>",
        flags=re.I,
    )
    raw = re.sub(r"<base[^>]*>", "", raw, flags=re.I)
    # XHTML memakai <a id="x"/> yang oleh parser HTML dianggap tag pembuka,
    # sehingga seluruh isi bab ikut terbungkus tautan.
    raw = re.sub(
        r"<((?:a|span|div|i|b|em|strong|sup|sub|small|cite|p|h[1-6]|section|article|figure|figcaption|blockquote|li|ul|ol|table|tr|td|th))([^<>]*?)/>",
        lambda match: f"<{match.group(1)}{match.group(2)}></{match.group(1)}>",
        raw,
        flags=re.I,
    )
    head = (
        '<meta charset="utf-8">'
        f'<style id="mint-style">{css}</style>'
        f"{head_extra}"
    )
    match = re.search(r"<head[^>]*>", raw, flags=re.I)
    if match:
        raw = raw[: match.end()] + head + raw[match.end():]
    else:
        match = re.search(r"<html[^>]*>", raw, flags=re.I)
        if match:
            raw = raw[: match.end()] + "<head>" + head + "</head>" + raw[match.end():]
        else:
            raw = head + raw
    if not raw.lstrip()[:15].lower().startswith("<!doctype"):
        raw = "<!DOCTYPE html>\n" + raw
    return raw.encode("utf-8", "replace")


# ---------------------------------------------------------------------------
# Penyimpanan status (pengaturan, perpustakaan, bookmark)
# ---------------------------------------------------------------------------


class StateStore:
    def __init__(self, path: Path = STATE_FILE):
        self.path = path
        self.data = copy.deepcopy(DEFAULT_STATE)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        try:
            loaded = json.loads(self.path.read_text("utf-8"))
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except (OSError, ValueError):
            pass
        if not isinstance(self.data.get("library"), dict):
            self.data["library"] = {}
        if not isinstance(self.data.get("books"), dict):
            self.data["books"] = {}
        if not isinstance(self.data.get("recent"), list):
            self.data["recent"] = []
        if self.data.get("theme") not in THEMES:
            self.data["theme"] = "light"
        if self.data.get("font_family") not in FONT_STACKS:
            self.data["font_family"] = "serif"

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")
            os.replace(tmp, self.path)
        except OSError:
            traceback.print_exc()

    def library_entry(self, path: str) -> dict:
        return self.data["library"].setdefault(path, {})

    def book_entry(self, path: str) -> dict:
        entry = self.data["books"].setdefault(path, {})
        if not isinstance(entry.get("bookmarks"), list):
            entry["bookmarks"] = []
        return entry

    def touch_recent(self, path: str) -> None:
        recent = [p for p in self.data["recent"] if p != path]
        recent.insert(0, path)
        self.data["recent"] = recent[:60]

    def forget(self, path: str) -> None:
        self.data["library"].pop(path, None)
        self.data["recent"] = [p for p in self.data["recent"] if p != path]
        cover = COVER_DIR / (hashlib.sha1(path.encode("utf-8")).hexdigest() + ".png")
        try:
            cover.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Model buku
# ---------------------------------------------------------------------------


@dataclass
class Section:
    path: str
    title: str = ""
    html: str = ""
    words: int = 0
    text: str = ""


@dataclass
class TocItem:
    title: str
    section: int
    anchor: str = ""
    level: int = 0


class Book:
    """Representasi netral sebuah buku: bagian, daftar isi, dan sumber daya."""

    is_pdf = False

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self.title = os.path.splitext(os.path.basename(path))[0]
        self.author = ""
        self.format = format_label(path)
        self.sections: list[Section] = []
        self.toc: list[TocItem] = []
        # path -> (mime, bytes) atau (mime, callable -> bytes)
        self.resources: dict[str, tuple[str, object]] = {}
        self.cover: Optional[bytes] = None
        self.cover_mime = "image/jpeg"
        self.description = ""
        self.total_words = 0
        self._lock = threading.RLock()
        self._lower: dict[str, str] = {}
        self._index_by_path: dict[str, int] = {}
        self._archive = None

    # -- penyiapan -----------------------------------------------------
    def finalize(self) -> None:
        for index, section in enumerate(self.sections):
            if not section.title or not section.title.strip():
                section.title = f"Bagian {index + 1}"
            if not section.words:
                section.words = count_words(section.text or html_to_text(section.html))
        self._tidy_toc()
        if not self.toc:
            self.toc = [TocItem(s.title, i) for i, s in enumerate(self.sections)]
        self.total_words = sum(max(1, section.words) for section in self.sections) or 1
        self._index_by_path = {section.path: i for i, section in enumerate(self.sections)}
        self._lower = {}
        for key in self.resources:
            self._lower.setdefault(key.lower(), key)

    def _tidy_toc(self) -> None:
        cleaned: list[TocItem] = []
        seen = set()
        for item in self.toc:
            if not (0 <= item.section < len(self.sections)):
                continue
            if not item.title.strip():
                item.title = self.sections[item.section].title
            key = (item.section, item.anchor, item.title)
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(item)
        self.toc = cleaned

    # -- akses ---------------------------------------------------------
    def index_for_path(self, path: str) -> Optional[int]:
        if not path:
            return None
        raw = path.lstrip("/")
        for candidate in (raw, urllib.parse.unquote(raw), posixpath.normpath(raw)):
            index = self._index_by_path.get(candidate)
            if index is not None:
                return index
        low = urllib.parse.unquote(raw).lower()
        for key, index in self._index_by_path.items():
            if key.lower() == low:
                return index
        return None

    def _resource_key(self, path: str) -> Optional[str]:
        decoded = urllib.parse.unquote(path or "")
        decoded = decoded.split("?", 1)[0].split("#", 1)[0]
        decoded = decoded.lstrip("/")
        if not decoded:
            return None
        normalized = posixpath.normpath(decoded)
        if normalized.startswith(".."):
            return None
        if normalized in self.resources:
            return normalized
        return self._lower.get(normalized.lower())

    def get_resource(self, path: str):
        with self._lock:
            key = self._resource_key(path)
            if key is None:
                return None
            mime, payload = self.resources[key]
            if callable(payload):
                try:
                    payload = payload()
                except Exception:
                    traceback.print_exc()
                    return None
                if payload is None:
                    return None
                self.resources[key] = (mime, payload)
            return mime, payload

    def document(self, index: int, css: str, head_extra: str = "") -> bytes:
        return build_document(self.sections[index], css, head_extra)

    def close(self) -> None:
        archive = getattr(self, "_archive", None)
        if archive is not None:
            try:
                archive.close()
            except Exception:
                pass
            self._archive = None


# ---------------------------------------------------------------------------
# Persiapan data XML pembantu
# ---------------------------------------------------------------------------


def _split_html_blocks(body: str, max_words: int = 2000) -> list[str]:
    parts = re.split(r"(?=<h[12][\s>])", body, flags=re.I)
    blocks: list[str] = []
    for part in parts:
        if not part.strip():
            continue
        if count_words(html_to_text(part)) > max_words:
            blocks.extend(_split_long_block(part, max_words))
        else:
            blocks.append(part)
    return blocks or [body.strip() or "<p></p>"]


def _split_long_block(block: str, max_words: int) -> list[str]:
    chunks = re.split(r"(?<=</p>)", block, flags=re.I)
    out: list[str] = []
    current: list[str] = []
    words = 0
    for chunk in chunks:
        if not chunk.strip():
            continue
        current.append(chunk)
        words += count_words(html_to_text(chunk))
        if words >= max_words:
            out.append("".join(current))
            current = []
            words = 0
    if current:
        out.append("".join(current))
    return out


def _book_from_html_body(path: str, body: str, title: str, fmt: str, prefix: str) -> Book:
    book = Book(path)
    book.format = fmt
    book.title = title
    for index, block in enumerate(_split_html_blocks(body)):
        head_title, text = _parse_html_doc(block)
        book.sections.append(
            Section(
                path=f"{prefix}/{index + 1:04d}.html",
                html=block,
                title=head_title,
                text=text,
                words=count_words(text),
            )
        )
    return book


def _html_section(path: str, index: int, raw: str, title: str = "") -> Section:
    head_title, text = _parse_html_doc(raw)
    return Section(
        path=path.format(index=index + 1),
        html=raw,
        title=title or head_title,
        text=text,
        words=count_words(text),
    )

# ---------------------------------------------------------------------------
# Pembaca format: EPUB
# ---------------------------------------------------------------------------


def _resolve_epub_href(href: str, bases: Iterable[str], by_path: dict[str, int]) -> Optional[int]:
    target = urllib.parse.unquote((href or "").split("#", 1)[0]).strip().replace("\\", "/")
    if not target:
        return None
    low = target.lower().lstrip("./")
    for base in bases:
        candidate = posixpath.normpath(posixpath.join(base, target)) if base else posixpath.normpath(target.lstrip("/"))
        index = by_path.get(candidate)
        if index is not None:
            return index
    for path_key, index in by_path.items():
        lowered = path_key.lower()
        if lowered == low or lowered.endswith("/" + low):
            return index
    base_name = posixpath.basename(low)
    for path_key, index in by_path.items():
        if posixpath.basename(path_key.lower()) == base_name:
            return index
    return None


def _epub_toc_walk(nodes, by_path: dict[str, int], bases: list[str], out: list[TocItem], level: int = 0) -> None:
    for node in nodes or []:
        children = []
        if isinstance(node, tuple):
            if not node:
                continue
            if len(node) > 1 and isinstance(node[1], (list, tuple)):
                children = list(node[1])
            node = node[0]
        href = getattr(node, "href", "") or ""
        title = (getattr(node, "title", "") or "").strip()
        if href:
            index = _resolve_epub_href(href, bases, by_path)
            if index is not None:
                anchor = urllib.parse.unquote(href.split("#", 1)[1]) if "#" in href else ""
                out.append(TocItem(shorten(title, 120), index, anchor, level))
        if children:
            _epub_toc_walk(children, by_path, bases, out, level + 1)


def load_epub(path: str) -> Book:
    if epub is None:
        return _load_epub_manual(path)
    try:
        raw_book = epub.read_epub(path, options={"ignore_ncx": False})
    except Exception as exc:
        try:
            return _load_epub_manual(path)
        except Exception:
            raise BookError(
                "Berkas EPUB tidak dapat dibaca. Arsipnya mungkin rusak atau "
                f"bukan EPUB yang valid.\n\nDetail: {exc}"
            ) from exc
    return _book_from_ebooklib(path, raw_book)


def _book_from_ebooklib(path: str, raw_book) -> Book:
    book = Book(path)
    book.format = "EPUB"
    item_document = getattr(ebooklib, "ITEM_DOCUMENT", 9)
    item_navigation = getattr(ebooklib, "ITEM_NAVIGATION", 4)
    item_image = getattr(ebooklib, "ITEM_IMAGE", 1)

    titles = raw_book.get_metadata("DC", "title")
    if titles and titles[0][0]:
        book.title = " ".join(str(value).strip() for value, _ in titles if value).strip() or book.title
    creators = raw_book.get_metadata("DC", "creator")
    if creators:
        book.author = ", ".join(str(value).strip() for value, _ in creators if value)
    descriptions = raw_book.get_metadata("DC", "description")
    if descriptions and descriptions[0][0]:
        book.description = shorten(html_to_text(str(descriptions[0][0])), 600)

    # Seluruh berkas di dalam EPUB dipakai sebagai sumber daya (gambar, CSS, font).
    for item in raw_book.get_items():
        name = item.get_name() or ""
        if not name or name in book.resources:
            continue
        try:
            content = item.get_content()
        except Exception:
            continue
        if content is None:
            continue
        book.resources[name] = (item.media_type or mime_for(name), bytes(content))

    documents = []
    for entry in raw_book.spine or []:
        try:
            item = raw_book.get_item_with_id(entry[0])
        except Exception:
            item = None
        if item is not None and item.get_type() == item_document:
            documents.append(item)
    if not documents:
        documents = sorted(
            (item for item in raw_book.get_items() if item.get_type() == item_document),
            key=lambda item: natural_key(item.get_name() or ""),
        )
    for item in documents:
        try:
            raw = decode_bytes(item.get_content())
        except Exception:
            continue
        title, text = _parse_html_doc(raw)
        book.sections.append(
            Section(
                path=item.get_name(),
                html=raw,
                title=title,
                text=text,
                words=count_words(text),
            )
        )
    if not book.sections:
        raise BookError("EPUB tidak memiliki dokumen teks yang bisa ditampilkan.")

    by_path = {section.path: i for i, section in enumerate(book.sections)}
    bases: list[str] = [""]
    try:
        for item in raw_book.get_items_of_type(item_navigation):
            folder = posixpath.dirname(item.get_name() or "")
            if folder not in bases:
                bases.append(folder)
    except Exception:
        pass
    _epub_toc_walk(raw_book.toc or [], by_path, bases, book.toc)

    # Sampul
    cover_item = None
    try:
        for identifier, _ in raw_book.get_metadata("OPF", "cover"):
            cover_item = raw_book.get_item_with_id(identifier) if identifier else None
            if cover_item is not None:
                break
    except Exception:
        cover_item = None
    if cover_item is None:
        for item in raw_book.get_items():
            if "cover-image" in (getattr(item, "properties", None) or []):
                cover_item = item
                break
    if cover_item is None:
        for item in raw_book.get_items():
            if item.get_type() == item_image and "cover" in (item.get_name() or "").lower():
                cover_item = item
                break
    if cover_item is not None:
        try:
            book.cover = bytes(cover_item.get_content())
            book.cover_mime = cover_item.media_type or mime_for(cover_item.get_name() or "")
        except Exception:
            book.cover = None

    return book

def _load_epub_manual(path: str) -> Book:
    """Cadangan bila EbookLib gagal (EPUB yang agak rusak / tidak standar)."""
    if etree is None:
        raise BookError("EbookLib/lxml tidak tersedia untuk membaca EPUB ini.")
    book = Book(path)
    book.format = "EPUB"
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
            container = etree.fromstring(archive.read("META-INF/container.xml"))
            rootfile = container.xpath('//*[local-name()="rootfile"]')
            if not rootfile:
                raise BookError("EPUB tidak memiliki berkas OPF.")
            opf_path = rootfile[0].get("full-path") or ""
            opf = etree.fromstring(archive.read(opf_path))
            opf_dir = posixpath.dirname(opf_path)

            manifest: dict[str, dict] = {}
            for item in opf.xpath('//*[local-name()="manifest"]/*[local-name()="item"]'):
                href = item.get("href") or ""
                if not href:
                    continue
                full = urllib.parse.unquote(href)
                full = posixpath.normpath(posixpath.join(opf_dir, full)) if opf_dir else posixpath.normpath(full)
                manifest[item.get("id") or ""] = {
                    "href": full,
                    "type": (item.get("media-type") or "").lower(),
                    "props": item.get("properties") or "",
                }

            spine_ids = [
                el.get("idref")
                for el in opf.xpath('//*[local-name()="spine"]/*[local-name()="itemref"]')
            ]
            docs = [manifest[i]["href"] for i in spine_ids if i in manifest and "html" in manifest[i]["type"]]
            if not docs:
                docs = sorted(
                    (entry["href"] for entry in manifest.values() if "html" in entry["type"]),
                    key=natural_key,
                )

            for entry in manifest.values():
                href = entry["href"]
                if "html" in entry["type"] or href not in names:
                    continue
                try:
                    book.resources[href] = (entry["type"] or mime_for(href), archive.read(href))
                except Exception:
                    continue

            for doc_path in docs:
                try:
                    raw = decode_bytes(archive.read(doc_path))
                except KeyError:
                    continue
                title, text = _parse_html_doc(raw)
                book.sections.append(
                    Section(path=doc_path, html=raw, title=title, text=text, words=count_words(text))
                )
            if not book.sections:
                raise BookError("EPUB tidak memiliki dokumen teks yang bisa ditampilkan.")

            metadata = opf.xpath('//*[local-name()="metadata"]')
            if metadata:
                meta = metadata[0]
                values = meta.xpath('./*[local-name()="title"]/text()')
                if values:
                    book.title = " ".join(v.strip() for v in values if v.strip()) or book.title
                authors = meta.xpath('./*[local-name()="creator"]/text()')
                if authors:
                    book.author = ", ".join(a.strip() for a in authors if a.strip())
                descriptions = meta.xpath('./*[local-name()="description"]/text()')
                if descriptions:
                    book.description = shorten(html_to_text(" ".join(descriptions)), 600)

            by_path = {section.path: i for i, section in enumerate(book.sections)}
            nav_href = next((m["href"] for m in manifest.values() if "nav" in m["props"].split()), None)
            if nav_href and nav_href in names:
                nav = etree.fromstring(archive.read(nav_href))
                base = posixpath.dirname(nav_href)
                for anchor in nav.xpath(
                    '//*[local-name()="nav"][@*[local-name()="type"]="toc"]//*[local-name()="a"]'
                ):
                    href = anchor.get("href") or ""
                    index = _resolve_epub_href(href, [base], by_path)
                    if index is None:
                        continue
                    label = " ".join("".join(anchor.itertext()).split())
                    frag = urllib.parse.unquote(href.split("#", 1)[1]) if "#" in href else ""
                    book.toc.append(TocItem(shorten(label, 120), index, frag, 0))
            if not book.toc:
                ncx_href = next(
                    (m["href"] for m in manifest.values() if "dtbncx" in m["type"]),
                    None,
                )
                if ncx_href and ncx_href in names:
                    ncx = etree.fromstring(archive.read(ncx_href))
                    base = posixpath.dirname(ncx_href)
                    for point in ncx.xpath('//*[local-name()="navPoint"]'):
                        content = point.xpath('./*[local-name()="content"]')
                        texts = point.xpath('./*[local-name()="navLabel"]/*[local-name()="text"]')
                        if not content:
                            continue
                        href = content[0].get("src") or ""
                        index = _resolve_epub_href(href, [base], by_path)
                        if index is None:
                            continue
                        label = _element_text(texts[0]) if texts else ""
                        frag = urllib.parse.unquote(href.split("#", 1)[1]) if "#" in href else ""
                        book.toc.append(TocItem(shorten(label, 120), index, frag, 0))

            cover_href = None
            for meta in opf.xpath('//*[local-name()="metadata"]/*[local-name()="meta"]'):
                if (meta.get("name") or "").lower() == "cover":
                    cover_href = manifest.get(meta.get("content") or "", {}).get("href")
            if not cover_href:
                cover_href = next((m["href"] for m in manifest.values() if "cover-image" in m["props"]), None)
            if not cover_href:
                cover_href = next(
                    (
                        m["href"]
                        for m in manifest.values()
                        if "image" in m["type"] and "cover" in posixpath.basename(m["href"]).lower()
                    ),
                    None,
                )
            if cover_href and cover_href in names:
                book.cover = archive.read(cover_href)
                book.cover_mime = next(
                    (m["type"] for m in manifest.values() if m["href"] == cover_href),
                    mime_for(cover_href),
                )
    except BookError:
        raise
    except Exception as exc:
        raise BookError(
            "Berkas EPUB tidak dapat dibaca. Arsipnya mungkin rusak atau "
            f"bukan EPUB yang valid.\n\nDetail: {exc}"
        ) from exc
    return book

class _Fb2Renderer:
    def __init__(self, book: Book):
        self.book = book
        self.counter = 0
        self.toc: list[tuple[int, str, str]] = []

    def children(self, el, level: int) -> str:
        parts = [html_lib.escape(el.text or "")]
        for child in el:
            parts.append(self.render(child, level))
            if child.tail:
                parts.append(html_lib.escape(child.tail))
        return "".join(parts)

    def section(self, el, level: int) -> str:
        parts: list[str] = []
        element_id = el.get("id")
        if element_id:
            parts.append(f'<a id="{html_lib.escape(element_id)}"></a>')
        title_el = _first_child(el, "title")
        heading = _element_text(title_el)
        if heading:
            anchor = f"fb2-sec-{self.counter}"
            self.counter += 1
            tag = "h1" if level == 0 else ("h2" if level == 1 else "h3")
            parts.append(f'<{tag} id="{anchor}">{html_lib.escape(heading)}</{tag}>')
            self.toc.append((level, heading, anchor))
        for child in el:
            if child is title_el:
                continue
            parts.append(self.render(child, level))
        return "".join(parts)

    def render(self, el, level: int) -> str:
        tag = _local(el.tag)
        if tag == "section":
            return self.section(el, level + 1)
        if tag == "binary":
            return ""
        inner = self.children(el, level)
        simple = {
            "emphasis": "em",
            "strong": "strong",
            "strikethrough": "s",
            "sub": "sub",
            "sup": "sup",
            "code": "code",
            "style": "span",
            "p": "p",
            "v": "p",
        }
        if tag in simple:
            cls = ' class="fb2-verse"' if tag == "v" else ""
            return f"<{simple[tag]}{cls}>{inner}</{simple[tag]}>"
        if tag == "title":
            return f'<div class="fb2-title">{inner}</div>'
        if tag == "subtitle":
            return f"<h3>{inner}</h3>"
        if tag == "empty-line":
            return '<div class="fb2-empty">&nbsp;</div>'
        if tag == "a":
            href = el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") or "#"
            return f'<a href="{html_lib.escape(href)}">{inner}</a>'
        if tag == "image":
            return self.image(el)
        if tag in ("epigraph", "cite"):
            return f"<blockquote>{inner}</blockquote>"
        if tag == "poem":
            return f'<div class="fb2-poem">{inner}</div>'
        if tag == "stanza":
            return f'<div class="fb2-stanza">{inner}</div>'
        if tag == "text-author":
            return f'<p class="fb2-author">{inner}</p>'
        if tag == "date":
            return f'<p class="fb2-date">{inner}</p>'
        if tag == "annotation":
            return f'<div class="fb2-annotation">{inner}</div>'
        if tag == "table":
            return f"<table>{inner}</table>"
        if tag in ("tr", "td", "th"):
            return f"<{tag}>{inner}</{tag}>"
        return inner

    def image(self, el) -> str:
        href = el.get("{http://www.w3.org/1999/xlink}href") or el.get("href") or ""
        key = href.lstrip("#")
        if not key or f"fb2img/{key}" not in self.book.resources:
            return ""
        alt = html_lib.escape(el.get("alt") or "")
        return f'<img src="fb2img/{html_lib.escape(key)}" alt="{alt}"/>'

def load_fb2(path: str) -> Book:
    if etree is None:
        raise BookError("Modul lxml diperlukan untuk membaca berkas FB2.")
    data = Path(path).read_bytes()
    if path.lower().endswith((".fbz", ".zip")):
        with zipfile.ZipFile(path) as archive:
            candidates = [n for n in archive.namelist() if n.lower().endswith(".fb2")]
            if not candidates:
                raise BookError("Arsip FBZ tidak berisi berkas .fb2.")
            data = archive.read(sorted(candidates, key=natural_key)[0])
    try:
        root = etree.fromstring(
            data,
            parser=etree.XMLParser(recover=True, huge_tree=True, resolve_entities=False),
        )
    except Exception as exc:
        raise BookError(f"FB2 tidak valid: {exc}") from exc
    if root is None or _local(root.tag) != "FictionBook":
        raise BookError("Berkas bukan FB2 (FictionBook) yang valid.")

    book = Book(path)
    book.format = "FB2"

    for binary in root.xpath('//*[local-name()="binary"]'):
        identifier = binary.get("id") or ""
        if not identifier:
            continue
        try:
            payload = base64.b64decode("".join((binary.text or "").split()))
        except Exception:
            continue
        mime = binary.get("content-type") or mime_for(identifier)
        book.resources[f"fb2img/{identifier}"] = (mime, payload)

    def first_text(tag: str) -> str:
        nodes = root.xpath(f'//*[local-name()="title-info"]//*[local-name()="{tag}"]')
        return _element_text(nodes[0]) if nodes else ""

    book.title = first_text("book-title") or book.title
    authors = []
    for author in root.xpath('//*[local-name()="title-info"]//*[local-name()="author"]'):
        parts = [
            _element_text(_first_child(author, part))
            for part in ("first-name", "middle-name", "last-name")
        ]
        name = " ".join(part for part in parts if part).strip()
        nickname = _element_text(_first_child(author, "nickname"))
        authors.append(name or nickname)
    book.author = ", ".join(a for a in authors if a)
    annotation = root.xpath('//*[local-name()="title-info"]/*[local-name()="annotation"]')
    if annotation:
        book.description = shorten(html_to_text(etree.tostring(annotation[0], encoding="unicode")), 600)

    cover_href = ""
    cover_nodes = root.xpath('//*[local-name()="coverpage"]//*[local-name()="image"]')
    if cover_nodes:
        cover_href = (cover_nodes[0].get("{http://www.w3.org/1999/xlink}href") or "").lstrip("#")
    if cover_href and f"fb2img/{cover_href}" in book.resources:
        mime, payload = book.resources[f"fb2img/{cover_href}"]
        book.cover = payload if isinstance(payload, bytes) else None
        book.cover_mime = mime

    renderer = _Fb2Renderer(book)
    section_payload: list[tuple[str, list[tuple[int, str, str]]]] = []
    for body in root.xpath('//*[local-name()="body"]'):
        top_sections = [child for child in body if _local(child.tag) == "section"]
        if top_sections:
            for section_el in top_sections:
                renderer.toc = []
                html_out = renderer.section(section_el, 0)
                section_payload.append((html_out, renderer.toc))
        else:
            renderer.toc = []
            html_out = "".join(renderer.render(child, 0) for child in body)
            section_payload.append((html_out, renderer.toc))

    for index, (html_out, toc_entries) in enumerate(section_payload):
        title = toc_entries[0][1] if toc_entries else ""
        text = html_to_text(html_out)
        book.sections.append(
            Section(
                path=f"fb2-{index + 1:04d}.html",
                html=html_out,
                title=shorten(title, 120),
                text=text,
                words=count_words(text),
            )
        )
        for position, (_level, heading, anchor) in enumerate(toc_entries):
            book.toc.append(TocItem(shorten(heading, 120), index, anchor, 0 if position == 0 else 1))

    if not book.sections:
        raise BookError("FB2 tidak memiliki bagian teks.")
    return book

HEADING_PATTERN = re.compile(
    r"^\s*(?:(?:bab|bagian|chapter|part|prolog|epilog|prologue|epilogue|kata pengantar|prakata)\b"
    r"|(?:[IVXLCivxlc]+\.|\d+[.)])\s+\S).*$",
    re.I,
)


def _paragraphs_to_html(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for block in re.split(r"\n[ \t]*\n+", text):
        block = block.strip()
        if not block:
            continue
        if "\n" not in block and len(block) <= 90 and HEADING_PATTERN.match(block):
            out.append(f"<h2>{html_lib.escape(block)}</h2>")
        else:
            paragraph = " ".join(line.strip() for line in block.split("\n") if line.strip())
            out.append(f"<p>{html_lib.escape(paragraph)}</p>")
    return "\n".join(out) or "<p>(berkas kosong)</p>"


def _mini_markdown(text: str) -> str:
    """Konverter Markdown sederhana bila paket markdown tidak terpasang."""
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_code = False
    in_list = False
    for line in lines:
        if line.strip().startswith("```"):
            out.append("<pre><code>" if not in_code else "</code></pre>")
            in_code = not in_code
            continue
        if in_code:
            out.append(html_lib.escape(line))
            continue
        if not line.strip():
            if in_list:
                out.append("</ul>")
                in_list = False
            continue
        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            if in_list:
                out.append("</ul>")
                in_list = False
            level = len(heading.group(1))
            out.append(f"<h{level}>{html_lib.escape(heading.group(2))}</h{level}>")
            continue
        if re.match(r"^\s*[-*+]\s+", line):
            if not in_list:
                out.append("<ul>")
                in_list = True
            item = re.sub(r"^\s*[-*+]\s+", "", line)
            out.append(f"<li>{html_lib.escape(item)}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        out.append(f"<p>{html_lib.escape(line)}</p>")
    if in_list:
        out.append("</ul>")
    if in_code:
        out.append("</code></pre>")
    return "\n".join(out)


def load_plain_text(path: str) -> Book:
    text = decode_bytes(Path(path).read_bytes())
    return _book_from_html_body(path, _paragraphs_to_html(text), Path(path).stem, "Teks", "txt")


def load_markdown(path: str) -> Book:
    text = decode_bytes(Path(path).read_bytes())
    if markdown_lib is not None:
        try:
            body = markdown_lib.markdown(text, extensions=["extra", "sane_lists", "tables"])
        except Exception:
            body = _mini_markdown(text)
    else:
        body = _mini_markdown(text)
    return _book_from_html_body(path, body, Path(path).stem, "Markdown", "md")

def _read_text_with_meta(path: str) -> tuple[str, str]:
    data = Path(path).read_bytes()
    head = data[:4096].decode("ascii", "ignore")
    match = re.search(r'charset\s*=\s*["\']?([\w-]+)', head, re.I)
    if match:
        try:
            return data.decode(match.group(1), errors="replace"), match.group(1)
        except LookupError:
            pass
    return decode_bytes(data), "utf-8"


def _collect_html_assets(book: Book, raw: str, base_dir: str) -> None:
    refs = re.findall(r'(?:src|href)\s*=\s*["\']([^"\']+)["\']', raw, re.I)
    css_files: list[str] = []
    for ref in refs:
        ref = html_lib.unescape(ref.strip())
        if not ref or re.match(r"^(?:[a-zA-Z][\w+.-]*:|//|#|data:)", ref):
            continue
        clean = urllib.parse.unquote(ref.split("#", 1)[0].split("?", 1)[0])
        full = os.path.normpath(os.path.join(base_dir, clean))
        if not os.path.isfile(full):
            continue
        rel = os.path.relpath(full, base_dir).replace("\\", "/")
        if rel.startswith("..") or rel in book.resources:
            continue
        try:
            payload = Path(full).read_bytes()
        except OSError:
            continue
        book.resources[rel] = (mime_for(full), payload)
        if full.lower().endswith(".css"):
            css_files.append(rel)
    for css_rel in css_files:
        mime, payload = book.resources[css_rel]
        css_text = decode_bytes(payload) if isinstance(payload, bytes) else ""
        css_base = os.path.dirname(os.path.join(base_dir, css_rel))
        for match in re.finditer(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)', css_text, re.I):
            ref = match.group(1).strip()
            if re.match(r"^(?:[a-zA-Z][\w+.-]*:|//|data:)", ref):
                continue
            clean = urllib.parse.unquote(ref.split("#", 1)[0].split("?", 1)[0])
            full = os.path.normpath(os.path.join(css_base, clean))
            if not os.path.isfile(full):
                continue
            rel = os.path.relpath(full, base_dir).replace("\\", "/")
            if rel.startswith("..") or rel in book.resources:
                continue
            try:
                book.resources[rel] = (mime_for(full), Path(full).read_bytes())
            except OSError:
                continue


def load_html_file(path: str) -> Book:
    raw, _charset = _read_text_with_meta(path)
    book = Book(path)
    book.format = "HTML"
    base_dir = os.path.dirname(book.path)
    _collect_html_assets(book, raw, base_dir)
    title_match = re.search(r"<title[^>]*>(.*?)</title>", raw, flags=re.S | re.I)
    book.title = (html_to_text(title_match.group(1)) if title_match else "") or Path(path).stem
    body_match = re.search(r"<body[^>]*>(.*)</body>", raw, flags=re.S | re.I)
    body = body_match.group(1) if body_match else raw
    for index, block in enumerate(_split_html_blocks(body)):
        title, text = _parse_html_doc(block)
        book.sections.append(
            Section(
                path=f"page-{index + 1:04d}.html",
                html=block,
                title=title,
                text=text,
                words=count_words(text),
            )
        )
    return book


def load_comic(path: str) -> Book:
    book = Book(path)
    book.format = "Komik"
    if path.lower().endswith(".cbr"):
        if rarfile is None:
            raise BookError("Membuka CBR membutuhkan paket 'rarfile' (pip install rarfile).")
        archive = rarfile.RarFile(path)
    else:
        archive = zipfile.ZipFile(path)
    book._archive = archive
    names = archive.namelist()
    lock = threading.Lock()

    def read(name: str) -> bytes:
        with lock:
            return archive.read(name)

    images = [
        name
        for name in names
        if name.lower().endswith(IMAGE_EXTENSIONS)
        and not name.startswith("__MACOSX")
        and not os.path.basename(name).startswith(".")
    ]
    images.sort(key=natural_key)
    if not images:
        raise BookError("Tidak ada gambar di dalam arsip komik.")
    for name in images:
        book.resources[name] = (mime_for(name), lambda name=name: read(name))
    per_section = 8
    for start in range(0, len(images), per_section):
        chunk = images[start:start + per_section]
        pages = "\n".join(
            f'<div class="mint-comic-page"><img src="{urllib.parse.quote(name, safe="/")}" loading="lazy" alt=""></div>'
            for name in chunk
        )
        if len(chunk) == 1:
            title = f"Halaman {start + 1}"
        else:
            title = f"Halaman {start + 1}–{start + len(chunk)}"
        book.sections.append(Section(path=f"comic-{start // per_section + 1:04d}.html", html=pages, title=title))
    book.title = Path(path).stem
    try:
        book.cover = read(images[0])
        book.cover_mime = mime_for(images[0])
    except Exception:
        pass
    return book

def load_docx(path: str) -> Book:
    if etree is None:
        raise BookError("Modul lxml diperlukan untuk membaca DOCX.")
    book = Book(path)
    book.format = "DOCX"
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise BookError(f"DOCX tidak valid: {exc}") from exc
    with archive:
        try:
            document_xml = archive.read("word/document.xml")
        except KeyError as exc:
            raise BookError("DOCX tidak memiliki word/document.xml.") from exc
        relationships: dict[str, str] = {}
        try:
            rels_root = etree.fromstring(archive.read("word/_rels/document.xml.rels"))
            for rel in rels_root:
                relationships[rel.get("Id") or ""] = rel.get("Target") or ""
        except Exception:
            relationships = {}
        media: dict[str, str] = {}
        for rel_id, target in relationships.items():
            if "image" not in target.lower():
                continue
            zip_name = posixpath.normpath(posixpath.join("word", target))
            if zip_name in archive.namelist():
                media[rel_id] = zip_name
                try:
                    book.resources[f"docx/{posixpath.basename(zip_name)}"] = (
                        mime_for(zip_name),
                        archive.read(zip_name),
                    )
                except Exception:
                    pass
        root = etree.fromstring(document_xml)
        body = root.xpath('//*[local-name()="body"]')
        paragraphs = body[0].xpath('.//*[local-name()="p"]') if body else []

        def paragraph_html(paragraph) -> tuple[str, int]:
            style = paragraph.xpath('./*[local-name()="pPr"]/*[local-name()="pStyle"]')
            level = 0
            if style:
                value = (
                    style[0].get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", "")
                    or ""
                ).lower()
                match = re.match(r"(?:heading|judul)\s*(\d)", value)
                if match:
                    level = int(match.group(1))
                elif value in ("title", "judul"):
                    level = 1
            pieces: list[str] = []
            for run in paragraph.xpath('.//*[local-name()="r"]'):
                texts = run.xpath('./*[local-name()="t"]/text()')
                if not texts:
                    continue
                fragment = html_lib.escape("".join(texts))
                props = run.xpath('./*[local-name()="rPr"]')
                if props:
                    if props[0].xpath('./*[local-name()="b"]'):
                        fragment = f"<strong>{fragment}</strong>"
                    if props[0].xpath('./*[local-name()="i"]'):
                        fragment = f"<em>{fragment}</em>"
                pieces.append(fragment)
            for blip in paragraph.xpath('.//*[local-name()="blip"]'):
                rel_id = blip.get(
                    "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
                ) or ""
                if rel_id in media:
                    name = posixpath.basename(media[rel_id])
                    pieces.append(f'<img src="docx/{html_lib.escape(name)}" alt="">')
            text = "".join(pieces)
            if not text.strip():
                return "", 0
            tag = f"h{min(level, 4)}" if level else "p"
            return f"<{tag}>{text}</{tag}>", level

        current: list[str] = []
        current_title = ""
        blocks: list[tuple[str, list[str]]] = []
        for paragraph in paragraphs:
            fragment, level = paragraph_html(paragraph)
            if not fragment:
                continue
            if level and level <= 2 and current:
                blocks.append((current_title, current))
                current, current_title = [], ""
            if level and not current_title:
                current_title = html_to_text(fragment)
            current.append(fragment)
        if current:
            blocks.append((current_title, current))
        if not blocks:
            raise BookError("DOCX tidak memiliki teks yang bisa ditampilkan.")
        for index, (title, fragments) in enumerate(blocks):
            html_out = "\n".join(fragments)
            text = html_to_text(html_out)
            book.sections.append(
                Section(
                    path=f"docx-{index + 1:04d}.html",
                    html=html_out,
                    title=shorten(title, 120),
                    text=text,
                    words=count_words(text),
                )
            )
        try:
            core = etree.fromstring(archive.read("docProps/core.xml"))
        except Exception:
            core = None
        if core is not None:
            titles = core.xpath('//*[local-name()="title"]/text()')
            if titles and titles[0].strip():
                book.title = titles[0].strip()
            creators = core.xpath('//*[local-name()="creator"]/text()')
            if creators and creators[0].strip():
                book.author = creators[0].strip()
        cover_names = sorted(
            (name for name in book.resources if name.startswith("docx/")),
            key=natural_key,
        )
        if cover_names:
            mime, payload = book.resources[cover_names[0]]
            if isinstance(payload, bytes):
                book.cover = payload
                book.cover_mime = mime
    return book

class _MobileUnsupported(Exception):
    """Berkas MOBI membutuhkan konverter tambahan (KF8, HuffDic, DRM)."""


def _palmdoc_decompress(data: bytes) -> bytes:
    out = bytearray()
    index = 0
    length = len(data)
    while index < length:
        byte = data[index]
        index += 1
        if byte == 0 or 0x09 <= byte <= 0x7F:
            out.append(byte)
        elif byte <= 0x08:
            out.extend(data[index:index + byte])
            index += byte
        elif byte >= 0xC0:
            out.append(0x20)
            out.append(byte ^ 0x80)
        else:
            if index >= length:
                break
            value = (byte << 8) | data[index]
            index += 1
            distance = (value >> 3) & 0x07FF
            copy_length = (value & 0x07) + 3
            if distance == 0 or distance > len(out):
                break
            for _ in range(copy_length):
                out.append(out[-distance])
    return bytes(out)


def _palm_records(data: bytes) -> list[bytes]:
    if len(data) < 86:
        raise _MobileUnsupported("bukan berkas PalmDB")
    count = int.from_bytes(data[76:78], "big")
    if count == 0 or len(data) < 78 + count * 8:
        raise _MobileUnsupported("header PalmDB rusak")
    offsets = [int.from_bytes(data[78 + i * 8: 82 + i * 8], "big") for i in range(count)]
    records = []
    for position, start in enumerate(offsets):
        end = offsets[position + 1] if position + 1 < count else len(data)
        if start >= len(data):
            break
        records.append(data[start:end])
    return records


def _sniff_image(data: bytes) -> Optional[tuple[str, str]]:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    if data.startswith(b"BM"):
        return "image/bmp", "bmp"
    return None


def _load_mobi_builtin(path: str) -> Book:
    data = Path(path).read_bytes()
    records = _palm_records(data)
    if not records:
        raise _MobileUnsupported("berkas kosong")
    record0 = records[0]
    if len(record0) < 24:
        raise _MobileUnsupported("header MOBI pendek")
    compression = int.from_bytes(record0[0:2], "big")
    text_length = int.from_bytes(record0[4:8], "big")
    text_records = int.from_bytes(record0[8:10], "big")
    encryption = int.from_bytes(record0[12:14], "big")
    if encryption:
        raise _MobileUnsupported("berkas dilindungi DRM")
    if record0[16:20] != b"MOBI":
        raise _MobileUnsupported("header MOBI tidak ditemukan")
    mobi_length = int.from_bytes(record0[20:24], "big")
    if mobi_length < 24 or 16 + mobi_length > len(record0):
        raise _MobileUnsupported("header MOBI rusak")
    header = record0[16:16 + mobi_length]
    file_version = int.from_bytes(header[20:24], "big")
    if file_version >= 8:
        raise _MobileUnsupported("format KF8/AZW3")
    if compression not in (1, 2):
        raise _MobileUnsupported("kompresi HuffDic")
    encoding = int.from_bytes(header[12:14], "big")
    codec = "utf-8" if encoding == 65001 else "cp1252"

    def decode_text(payload: bytes) -> str:
        # Sebagian berkas Kindle mencampur UTF-8 dengan bita cp1252 tunggal.
        text = payload.decode("utf-8", "surrogateescape")
        if not any(0xDC80 <= ord(char) <= 0xDCFF for char in text):
            return text
        pieces = []
        for char in text:
            code = ord(char)
            if 0xDC80 <= code <= 0xDCFF:
                pieces.append(bytes([code - 0xDC00]).decode(codec, "replace"))
            else:
                pieces.append(char)
        return "".join(pieces)

    name_offset = int.from_bytes(header[68:72], "big")
    name_length = int.from_bytes(header[72:76], "big")
    title = decode_text(record0[name_offset:name_offset + name_length]).strip()

    first_image = int.from_bytes(header[108:112], "big") if len(header) >= 112 else 0xFFFFFFFF
    exth: dict[int, bytes] = {}
    flags = int.from_bytes(header[128:132], "big") if len(header) >= 132 else 0
    exth_start = 16 + mobi_length
    if record0[exth_start:exth_start + 4] == b"EXTH":
        exth_data = record0[exth_start:]
        count = int.from_bytes(exth_data[8:12], "big")
        position = 12
        for _ in range(count):
            if position + 8 > len(exth_data):
                break
            entry_type = int.from_bytes(exth_data[position:position + 4], "big")
            entry_length = int.from_bytes(exth_data[position + 4:position + 8], "big")
            if entry_length < 8:
                break
            exth.setdefault(entry_type, exth_data[position + 8:position + entry_length])
            position += entry_length

    raw = bytearray()
    for record_index in range(1, min(text_records, len(records) - 1) + 1):
        chunk = records[record_index]
        raw.extend(chunk if compression == 1 else _palmdoc_decompress(chunk))
    if text_length:
        raw = raw[:text_length]
    markup = decode_text(bytes(raw))

    book = Book(path)
    book.format = format_label(path)
    book.title = title or book.title
    if 100 in exth:
        book.author = decode_text(exth[100]).strip()
    if 503 in exth:
        book.title = decode_text(exth[503]).strip() or book.title

    def image_ref(index_value: int) -> str:
        if index_value <= 0 or first_image in (0, 0xFFFFFFFF):
            return ""
        record_number = first_image + index_value - 1
        if not (0 <= record_number < len(records)):
            return ""
        payload = records[record_number]
        sniffed = _sniff_image(payload)
        if sniffed is None:
            return ""
        mime, extension = sniffed
        key = f"mobi/img-{record_number:05d}.{extension}"
        book.resources[key] = (mime, payload)
        return key

    def base32_value(text: str) -> int:
        value = 0
        for char in text.upper():
            if char.isdigit():
                value = value * 32 + int(char)
            elif "A" <= char <= "V":
                value = value * 32 + (ord(char) - ord("A") + 10)
            else:
                return 0
        return value

    def embed_src(match) -> str:
        key = image_ref(base32_value(match.group(1).upper()))
        return f'src="{key}"' if key else 'src="about:blank"'

    markup = re.sub(r'src\s*=\s*["\']?kindle:embed:([0-9A-Za-z]+)[^"\'>\s]*', embed_src, markup)
    markup = re.sub(
        r'<img([^>]*?)\brecindex\s*=\s*["\']?(\d+)',
        lambda m: f'<img{m.group(1)} src="{image_ref(int(m.group(2)))}"',
        markup,
    )
    markup = re.sub(r"<image[^>]*recindex\s*=\s*[\"']?(\d+)[^>]*>", "", markup, flags=re.I)

    if 201 in exth and first_image not in (0, 0xFFFFFFFF):
        key = image_ref(int.from_bytes(exth[201], "big") + 1)
        if key and key in book.resources:
            book.cover_mime, book.cover = book.resources[key]

    def part_heading(part: str) -> str:
        for pattern in (
            r"<h[1-4][^>]*>(.*?)</h[1-4]>",
            r"<b[^>]*>(.*?)</b>",
            r"<font[^>]*size\s*=\s*[\"']?[4-7][\"']?[^>]*>(.*?)</font>",
        ):
            match = re.search(pattern, part, re.I | re.S)
            if match:
                candidate = html_to_text(match.group(1)).strip()
                if 0 < len(candidate) <= 90 and "\n" not in candidate:
                    return candidate
        return ""

    parts = re.split(r"<mbp:pagebreak\s*/?>", markup, flags=re.I)
    for index, part in enumerate(parts):
        part_title, text = _parse_html_doc(part)
        part_title = part_title or part_heading(part)
        if not text.strip():
            continue
        book.sections.append(
            Section(
                path=f"mobi/{index + 1:04d}.html",
                html=f'<div class="mobi-part">{part}</div>',
                title=part_title,
                text=text,
                words=count_words(text),
            )
        )
    if not book.sections:
        raise _MobileUnsupported("tidak menemukan teks")
    return book


def _load_mobi_via_module(path: str) -> Book:
    if mobi_unpack is None:
        raise RuntimeError("paket 'mobi' tidak terpasang")
    directories = mobi_unpack.extract(path)
    try:
        for directory in directories:
            for root, _dirs, files in os.walk(directory):
                for name in files:
                    if name.lower().endswith(".epub"):
                        book = load_epub(os.path.join(root, name))
                        book.path = os.path.abspath(path)
                        book.format = format_label(path)
                        return book
    finally:
        for directory in directories:
            shutil.rmtree(directory, ignore_errors=True)
    raise RuntimeError("konversi tidak menghasilkan EPUB")


def _load_mobi_via_calibre(path: str) -> Book:
    executable = shutil.which("ebook-convert")
    if not executable:
        raise RuntimeError("Calibre (ebook-convert) tidak ditemukan")
    with tempfile.TemporaryDirectory(prefix="mint-calibre-") as folder:
        target = os.path.join(folder, "book.epub")
        subprocess.run(
            [executable, path, target],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=240,
        )
        book = load_epub(target)
        book.path = os.path.abspath(path)
        book.format = format_label(path)
        return book


def load_mobi(path: str) -> Book:
    errors: list[str] = []
    try:
        book = _load_mobi_builtin(path)
        if book.sections:
            return book
    except _MobileUnsupported as exc:
        errors.append(str(exc))
    except Exception as exc:
        errors.append(str(exc) or exc.__class__.__name__)
    for loader, label in ((_load_mobi_via_module, "paket 'mobi'"), (_load_mobi_via_calibre, "Calibre")):
        try:
            return loader(path)
        except Exception as exc:
            errors.append(f"{label}: {exc}")
    raise BookError(
        "Berkas Kindle ini membutuhkan konverter tambahan.\n\n"
        "Instal salah satu:\n"
        "  pip install mobi\n"
        "  atau Calibre (ebook-convert)\n\n"
        "Detail: " + " | ".join(errors)
    )

PDF_LAYER_JS = """<script>
(function () {
  function fit() {
    var page = document.querySelector('.mint-pdf-page');
    var layer = page && page.querySelector('.mint-pdf-text');
    if (!page || !layer) { return; }
    var width = page.clientWidth;
    if (!width) { return; }
    layer.style.fontSize = width + 'px';
    var spans = layer.children;
    for (var i = 0; i < spans.length; i++) {
      var span = spans[i];
      span.style.transform = '';
      var want = parseFloat(span.getAttribute('data-w') || '0') * width;
      var have = span.getBoundingClientRect().width;
      if (want > 2 && have > 1) {
        span.style.transform = 'scaleX(' + (want / have).toFixed(4) + ')';
      }
    }
  }
  fit();
  window.addEventListener('resize', fit);
  if (window.ResizeObserver) {
    var observer = new ResizeObserver(fit);
    var page = document.querySelector('.mint-pdf-page');
    if (page) { observer.observe(page); }
  }
  if (document.fonts && document.fonts.ready) { document.fonts.ready.then(fit); }
})();
</script>"""


# ---------------------------------------------------------------------------
# Mesin PDF: PyMuPDF, Poppler (poppler-utils), atau Ghostscript
# ---------------------------------------------------------------------------


class _PdfEngineError(Exception):
    """Kegagalan satu mesin PDF; pemanggil dapat mencoba mesin lain."""


def _run_tool(args: list[str], timeout: int = 180) -> bytes:
    try:
        result = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise _PdfEngineError(f"perkakas '{args[0]}' tidak ditemukan") from exc
    except subprocess.TimeoutExpired as exc:
        raise _PdfEngineError(f"'{args[0]}' melebihi batas waktu") from exc
    except OSError as exc:
        raise _PdfEngineError(f"'{args[0]}' gagal dijalankan: {exc}") from exc
    if result.returncode != 0:
        lines = (result.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        detail = lines[-1] if lines else f"kode keluar {result.returncode}"
        raise _PdfEngineError(detail)
    return result.stdout


def _run_text(args: list[str], timeout: int = 180) -> str:
    return _run_tool(args, timeout).decode("utf-8", "replace")


def _tool_available(name: str) -> bool:
    return shutil.which(name) is not None


_BBOX_PAGE = re.compile(r'<page\s+width="([0-9.]+)"\s+height="([0-9.]+)"')
_BBOX_LINE = re.compile(
    r'<line\s+xMin="([0-9.]+)"\s+yMin="([0-9.]+)"\s+xMax="([0-9.]+)"\s+yMax="([0-9.]+)"[^>]*>(.*?)</line>',
    re.S,
)
_BBOX_WORD = re.compile(r"<word[^>]*>(.*?)</word>", re.S)


def _poppler_page_lines(path: str, index: int):
    """Ambil ukuran halaman dan baris teks berposisi dari poppler."""
    raw = _run_text(
        [
            "pdftotext",
            "-bbox-layout",
            "-enc",
            "UTF-8",
            "-f",
            str(index + 1),
            "-l",
            str(index + 1),
            path,
            "-",
        ]
    )
    page_match = _BBOX_PAGE.search(raw)
    if not page_match:
        return (0.0, 0.0, [])
    width, height = float(page_match.group(1)), float(page_match.group(2))
    rows = []
    for match in _BBOX_LINE.finditer(raw):
        x0, y0, x1, y1 = (float(match.group(number)) for number in range(1, 5))
        words = [html_lib.unescape(word).strip() for word in _BBOX_WORD.findall(match.group(5))]
        text = " ".join(word for word in words if word)
        if text:
            rows.append((x0, y0, x1, y1, text))
    return (width, height, rows)



class _PdfEngine:
    """Antarmuka seragam untuk mesin render PDF."""

    name = "?"

    def __init__(self, path: str):
        self.path = path
        self.count = 0
        self.title = ""
        self.author = ""
        self._texts: list[str] = []
        self._outline: list[tuple[int, str, int]] = []
        self._layer_cache: dict[int, tuple[float, float, list]] = {}

    def texts(self) -> list[str]:
        return self._texts

    def outline(self) -> list[tuple[int, str, int]]:
        return self._outline

    def page_layer(self, index: int):
        return (0.0, 0.0, [])

    def layer(self, index: int):
        cached = self._layer_cache.get(index)
        if cached is not None:
            return cached
        try:
            result = self.page_layer(index)
        except Exception:
            result = (0.0, 0.0, [])
        if len(self._layer_cache) > 64:
            self._layer_cache.clear()
        self._layer_cache[index] = result
        return result

    def render(self, index: int, dpi: int) -> bytes:
        raise NotImplementedError

    def close(self) -> None:
        return None


class _FitzEngine(_PdfEngine):
    name = "PyMuPDF"

    def __init__(self, path: str):
        super().__init__(path)
        self._doc = _fitz.open(path)
        self.count = int(self._doc.page_count)
        metadata = self._doc.metadata or {}
        self.title = (metadata.get("title") or "").strip()
        self.author = (metadata.get("author") or "").strip()
        texts = []
        for number in range(self.count):
            try:
                texts.append(self._doc.load_page(number).get_text() or "")
            except Exception:
                texts.append("")
        self._texts = texts
        try:
            entries = self._doc.get_toc(simple=True)
        except Exception:
            entries = []
        for entry in entries:
            try:
                self._outline.append((int(entry[0]), str(entry[1]).strip(), int(entry[2])))
            except (TypeError, ValueError, IndexError):
                continue

    def page_layer(self, index: int):
        try:
            page = self._doc.load_page(index)
            data = page.get_text("dict") or {}
            rect = page.rect
        except Exception:
            return (0.0, 0.0, [])
        rows = []
        for block in data.get("blocks", []):
            for line in block.get("lines", []):
                text = "".join(span.get("text") or "" for span in line.get("spans", [])).strip()
                if not text:
                    continue
                bbox = line.get("bbox") or (0.0, 0.0, 0.0, 0.0)
                rows.append((float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]), text))
        return (float(rect.width), float(rect.height), rows)

    def render(self, index: int, dpi: int) -> bytes:
        pixmap = self._doc.load_page(index).get_pixmap(dpi=int(dpi), alpha=False)
        return pixmap.tobytes("png")

    def close(self) -> None:
        try:
            self._doc.close()
        except Exception:
            pass


class _PopplerEngine(_PdfEngine):
    name = "Poppler"

    def __init__(self, path: str):
        super().__init__(path)
        info = _run_text(["pdfinfo", path])
        for line in info.splitlines():
            key, _, value = line.partition(":")
            key, value = key.strip().lower(), value.strip()
            if key == "pages":
                try:
                    self.count = int(value)
                except ValueError:
                    self.count = 0
            elif key == "title":
                self.title = value
            elif key == "author":
                self.author = value
        if self.count <= 0:
            raise _PdfEngineError("jumlah halaman tidak terbaca dari pdfinfo")
        try:
            raw = _run_text(["pdftotext", "-layout", "-enc", "UTF-8", path, "-"])
        except _PdfEngineError:
            raw = ""
        parts = raw.replace("\r\n", "\n").split("\f")
        if len(parts) < self.count:
            parts.extend([""] * (self.count - len(parts)))
        self._texts = parts[: self.count]

    def page_layer(self, index: int):
        try:
            return _poppler_page_lines(self.path, index)
        except Exception:
            return (0.0, 0.0, [])

    def render(self, index: int, dpi: int) -> bytes:
        folder = tempfile.mkdtemp(prefix="mint-pdf-")
        target = os.path.join(folder, "page")
        try:
            _run_tool(
                [
                    "pdftoppm",
                    "-png",
                    "-r",
                    str(int(dpi)),
                    "-f",
                    str(index + 1),
                    "-l",
                    str(index + 1),
                    "-singlefile",
                    self.path,
                    target,
                ]
            )
            try:
                with open(target + ".png", "rb") as handle:
                    payload = handle.read()
            except OSError as exc:
                raise _PdfEngineError(f"hasil render tidak ditemukan: {exc}") from exc
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        if not payload.startswith(b"\x89PNG"):
            raise _PdfEngineError("pdftoppm tidak menghasilkan PNG")
        return payload


class _GhostscriptEngine(_PdfEngine):
    name = "Ghostscript"

    def __init__(self, path: str):
        super().__init__(path)
        if _tool_available("pdfinfo"):
            try:
                info = _run_text(["pdfinfo", path])
            except _PdfEngineError:
                info = ""
            for line in info.splitlines():
                key, _, value = line.partition(":")
                key, value = key.strip().lower(), value.strip()
                if key == "pages":
                    try:
                        self.count = int(value)
                    except ValueError:
                        self.count = 0
                elif key == "title":
                    self.title = value
                elif key == "author":
                    self.author = value
        if self.count <= 0:
            raw = _run_text(
                [
                    "gs",
                    "-q",
                    "-dNODISPLAY",
                    "-dNOSAFER",
                    f"-sFile={path}",
                    "-c",
                    "File (r) file runpdfbegin pdfpagecount = quit",
                ]
            )
            for token in reversed(raw.split()):
                if token.isdigit():
                    self.count = int(token)
                    break
        if self.count <= 0:
            raise _PdfEngineError("jumlah halaman tidak terbaca")
        if _tool_available("pdftotext"):
            try:
                raw_text = _run_text(["pdftotext", "-layout", "-enc", "UTF-8", path, "-"])
            except _PdfEngineError:
                raw_text = ""
            parts = raw_text.replace("\r\n", "\n").split("\f")
            if len(parts) < self.count:
                parts.extend([""] * (self.count - len(parts)))
            self._texts = parts[: self.count]

    def page_layer(self, index: int):
        if not _tool_available("pdftotext"):
            return (0.0, 0.0, [])
        try:
            return _poppler_page_lines(self.path, index)
        except Exception:
            return (0.0, 0.0, [])

    def render(self, index: int, dpi: int) -> bytes:
        payload = _run_tool(
            [
                "gs",
                "-q",
                "-dNOPAUSE",
                "-dBATCH",
                "-dSAFER",
                "-sDEVICE=png16m",
                f"-r{int(dpi)}",
                f"-dFirstPage={index + 1}",
                f"-dLastPage={index + 1}",
                "-sOutputFile=-",
                self.path,
            ]
        )
        if not payload.startswith(b"\x89PNG"):
            raise _PdfEngineError("Ghostscript tidak menghasilkan PNG")
        return payload


def pdf_engine_names() -> list[str]:
    names = []
    if _fitz is not None:
        names.append("PyMuPDF")
    if _tool_available("pdftoppm") and _tool_available("pdfinfo"):
        names.append("Poppler")
    if _tool_available("gs"):
        names.append("Ghostscript")
    return names


def pdf_engine_label() -> str:
    names = pdf_engine_names()
    return " + ".join(names) if names else "tidak tersedia"


def _make_pdf_engine(path: str) -> _PdfEngine:
    errors: list[str] = []
    if _fitz is not None:
        try:
            return _FitzEngine(path)
        except Exception as exc:
            errors.append(f"PyMuPDF: {exc}")
    if _tool_available("pdftoppm") and _tool_available("pdfinfo"):
        try:
            return _PopplerEngine(path)
        except Exception as exc:
            errors.append(f"Poppler: {exc}")
    if _tool_available("gs"):
        try:
            return _GhostscriptEngine(path)
        except Exception as exc:
            errors.append(f"Ghostscript: {exc}")
    if not errors:
        raise BookError(
            "Membaca PDF membutuhkan mesin PDF. Pilih salah satu:\n\n"
            "  pip install pymupdf            (disarankan, cepat)\n"
            "  sudo apt install poppler-utils  (pdftoppm + pdftotext)\n"
            "  sudo apt install ghostscript"
        )
    raise BookError("PDF tidak dapat dibaca.\n\nDetail: " + " | ".join(errors))


class PdfBook(Book):
    is_pdf = True

    def __init__(self, path: str):
        super().__init__(path)
        self.format = "PDF"
        self.zoom = 1.0
        self._render_cache: dict[tuple[int, int], bytes] = {}
        self.engine = _make_pdf_engine(path)
        self.page_count = int(self.engine.count)
        if self.engine.title:
            self.title = self.engine.title
        if self.engine.author:
            self.author = self.engine.author
        texts = self.engine.texts()
        for number in range(self.page_count):
            text = texts[number] if number < len(texts) else ""
            self.sections.append(
                Section(
                    path=f"pdf-view-{number + 1:05d}.html",
                    title=f"Halaman {number + 1}",
                    text=text,
                    words=count_words(text),
                )
            )
        for level, label, page in self.engine.outline():
            index = page - 1
            if 0 <= index < len(self.sections) and label:
                self.toc.append(TocItem(shorten(label, 120), index, "", max(0, level - 1)))
        if not self.toc:
            for number in range(self.page_count):
                self.toc.append(TocItem(f"Halaman {number + 1}", number))
        try:
            self.cover = self._render(0, dpi=42)
            self.cover_mime = "image/png"
        except Exception:
            self.cover = None

    def _render(self, index: int, dpi: Optional[int] = None) -> bytes:
        target_dpi = int(dpi or max(72, min(320, int(112 * self.zoom))))
        key = (index, target_dpi)
        with self._lock:
            cached = self._render_cache.get(key)
            if cached is not None:
                return cached
            payload = self.engine.render(index, target_dpi)
            if dpi is None:
                if len(self._render_cache) > 32:
                    self._render_cache.clear()
                self._render_cache[key] = payload
            return payload

    def get_resource(self, path: str):
        decoded = urllib.parse.unquote(path or "")
        match = re.search(r"pdf/p-(\d+)\.png$", decoded)
        if match:
            index = int(match.group(1)) - 1
            if 0 <= index < self.page_count:
                try:
                    return "image/png", self._render(index)
                except Exception:
                    traceback.print_exc()
                    return None
        return super().get_resource(path)

    def document(self, index: int, css: str, head_extra: str = "") -> bytes:
        zoom = self.zoom
        width = int(980 * zoom)
        source = f"pdf/p-{index + 1:05d}.png?z={zoom:.2f}"
        layer_css = (
            "<style>"
            ".mint-pdf-page{position:relative;line-height:0;}"
            ".mint-pdf-page img{display:block;width:100%;height:auto;user-select:none;"
            "-webkit-user-drag:none;}"
            ".mint-pdf-text{position:absolute;left:0;top:0;width:100%;height:100%;"
            "font-size:1000px;line-height:1;color:transparent;user-select:text;}"
            ".mint-pdf-text span{position:absolute;white-space:pre;transform-origin:0 0;}"
            ".mint-pdf-text span::selection{background:rgba(255,208,0,.45);}"
            "</style>"
        )
        try:
            with self._lock:
                page_w, page_h, rows = self.engine.layer(index)
        except Exception:
            page_w, page_h, rows = 0.0, 0.0, []
        layer = ""
        if rows and page_w > 0 and page_h > 0:
            parts = ['<div class="mint-pdf-text">']
            for x0, y0, x1, y1, text in rows:
                left = max(0.0, min(100.0, x0 / page_w * 100.0))
                top = max(0.0, min(100.0, y0 / page_h * 100.0))
                size = max(0.2, (y1 - y0) / page_w * 100.0)
                box_width = max(0.0, (x1 - x0) / page_w)
                parts.append(
                    f'<span data-w="{box_width:.5f}" style="left:{left:.3f}%;top:{top:.3f}%;'
                    f'font-size:{size:.3f}%">{html_lib.escape(text)}</span>'
                )
            parts.append("</div>")
            parts.append(PDF_LAYER_JS)
            layer = "".join(parts)
        html_out = (
            "<!DOCTYPE html><html><head>"
            '<meta charset="utf-8">'
            f'<style id="mint-style">{css}</style>{layer_css}{head_extra}'
            "</head><body class=\"mint-pdf\">"
            f'<div class="mint-pdf-wrap" style="width:{zoom * 100:.1f}%;max-width:{width}px;">'
            f'<div class="mint-pdf-page"><img src="{source}" alt="Halaman {index + 1}">'
            f"{layer}</div>"
            "</div></body></html>"
        )
        return html_out.encode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.engine.close()
        except Exception:
            pass
        super().close()


def load_pdf(path: str) -> Book:
    try:
        return PdfBook(path)
    except BookError:
        raise
    except _PdfEngineError as exc:
        raise BookError(f"PDF tidak dapat dibaca: {exc}") from exc
    except Exception as exc:
        raise BookError(f"PDF tidak dapat dibaca: {exc}") from exc


def load_book(path: str) -> Book:
    lowered = path.lower()
    if lowered.endswith(".epub"):
        book = load_epub(path)
    elif lowered.endswith((".fb2", ".fbz", ".fb2.zip")):
        book = load_fb2(path)
    elif lowered.endswith((".mobi", ".azw", ".azw3", ".prc", ".azw4")):
        book = load_mobi(path)
    elif lowered.endswith(".pdf"):
        book = load_pdf(path)
    elif lowered.endswith((".cbz", ".cbr", ".cb7", ".cbt")):
        book = load_comic(path)
    elif lowered.endswith((".txt", ".text", ".log")):
        book = load_plain_text(path)
    elif lowered.endswith((".md", ".markdown", ".mdown")):
        book = load_markdown(path)
    elif lowered.endswith((".html", ".htm", ".xhtml", ".xht")):
        book = load_html_file(path)
    elif lowered.endswith(".docx"):
        book = load_docx(path)
    else:
        extension = os.path.splitext(path)[1] or "(tanpa ekstensi)"
        raise BookError(f"Format {extension} belum didukung.")
    book.finalize()
    if not book.sections:
        raise BookError("Tidak ada teks yang bisa ditampilkan dari berkas ini.")
    return book

# ---------------------------------------------------------------------------
# Mesin tampilan: skema mint://, CSS pembaca, dan skrip halaman
# ---------------------------------------------------------------------------

READER_CSS = """
:root {
  --mint-bg: #fbfaf7;
  --mint-fg: #23272b;
  --mint-link: #1a5fb4;
  --mint-soft: #eae5da;
  --mint-fs: 18px;
  --mint-lh: 1.7;
  --mint-width: 760px;
  --mint-align: justify;
  --mint-img-filter: none;
  --mint-pdf-filter: none;
  color-scheme: light;
}
html { background: var(--mint-bg) !important; }
body:not(.mint-pdf) {
  background: var(--mint-bg) !important;
  color: var(--mint-fg) !important;
  font-size: var(--mint-fs) !important;
  line-height: var(--mint-lh) !important;
  text-align: var(--mint-align) !important;
  max-width: var(--mint-width) !important;
  margin: 0 auto !important;
  padding: 26px 34px 140px 34px !important;
  overflow-wrap: break-word !important;
  hyphens: auto;
}
:root[data-mint-font="serif"] body:not(.mint-pdf) {
  font-family: 'Georgia', 'Noto Serif', 'Liberation Serif', 'Times New Roman', serif !important;
}
:root[data-mint-font="sans"] body:not(.mint-pdf) {
  font-family: 'Inter', 'Noto Sans', 'Segoe UI', 'DejaVu Sans', system-ui, sans-serif !important;
}
:root[data-mint-font="mono"] body:not(.mint-pdf) {
  font-family: 'JetBrains Mono', 'DejaVu Sans Mono', 'Consolas', monospace !important;
}
body:not(.mint-pdf) :not(a):not(a *) { color: inherit !important; }
body a, body a * { color: var(--mint-link) !important; text-decoration: none; }
body a:hover, body a:hover * { text-decoration: underline; }
body img, body svg, body video { max-width: 100% !important; height: auto !important; }
body:not(.mint-pdf) img { filter: var(--mint-img-filter); }
body p { margin: 0 0 0.85em !important; }
body h1, body h2, body h3, body h4, body h5, body h6 {
  line-height: 1.25 !important;
  margin: 1.2em 0 0.6em !important;
}
body h1 { font-size: 1.65em !important; }
body h2 { font-size: 1.35em !important; }
body blockquote {
  border-left: 3px solid var(--mint-soft);
  margin: 1em 0 !important;
  padding: 0.2em 1em !important;
  opacity: 0.94;
}
body pre { white-space: pre-wrap !important; overflow-x: auto !important; }
body table { max-width: 100% !important; border-collapse: collapse; margin: 1em auto; }
body td, body th { border: 1px solid var(--mint-soft); padding: 4px 8px; }
body hr { border: 0; border-top: 1px solid var(--mint-soft); margin: 1.6em auto; width: 55%; }
body .fb2-empty { height: 0.7em !important; }
body .fb2-title { text-align: center !important; margin: 1em 0; }
body .fb2-epigraph, body .fb2-annotation { font-size: 0.95em; }
body .mint-comic-page { margin: 0 0 4px 0; }
body .mint-comic-page img { width: 100% !important; display: block; margin: 0 auto; }
body .mobi-part { display: block; }
::selection { background: rgba(120, 165, 255, 0.35) !important; }
body.mint-pdf {
  margin: 0 !important;
  padding: 8px 14px 18px 14px !important;
  background: var(--mint-bg) !important;
  overflow-x: auto;
}
body.mint-pdf .mint-pdf-wrap { margin: 0 auto; padding: 12px 0 24px 0; }
body.mint-pdf img {
  display: block;
  width: 100% !important;
  height: auto !important;
  filter: var(--mint-pdf-filter);
  box-shadow: 0 1px 10px rgba(0, 0, 0, 0.18);
  background: #ffffff;
}
"""

MINT_JS = """
(function () {
  if (window.__mintReady) { return; }
  window.__mintReady = true;

  function doc() { return document.documentElement; }
  function pageHeight() {
    var root = document.documentElement;
    var body = document.body;
    var height = root ? root.scrollHeight : 0;
    if (body && body.scrollHeight > height) { height = body.scrollHeight; }
    return height;
  }

  window.mintScrollInfo = function () {
    var height = pageHeight();
    var viewport = window.innerHeight || 1;
    var max = height - viewport;
    var ratio = max > 4 ? window.scrollY / max : 0;
    if (ratio < 0) { ratio = 0; }
    if (ratio > 1) { ratio = 1; }
    return [ratio, height, viewport];
  };

  window.mintScrollTo = function (ratio) {
    var height = pageHeight();
    var max = height - (window.innerHeight || 1);
    window.scrollTo(0, Math.max(0, max * (ratio || 0)));
  };

  window.mintRestore = function (ratio) {
    var cancelled = false;
    function apply() { if (!cancelled) { window.mintScrollTo(ratio); } }
    function stop() { cancelled = true; }
    apply();
    window.requestAnimationFrame(apply);
    [80, 220, 480, 900, 1500].forEach(function (delay) { setTimeout(apply, delay); });
    window.addEventListener('wheel', stop, { once: true, passive: true });
    window.addEventListener('touchstart', stop, { once: true, passive: true });
    window.addEventListener('keydown', stop);
    window.addEventListener('mousedown', stop, { once: true });
  };

  window.mintSetVars = function (vars) {
    var info = window.mintScrollInfo ? window.mintScrollInfo() : [0];
    var ratio = info[0];
    var root = doc();
    Object.keys(vars || {}).forEach(function (key) {
      var value = vars[key];
      if (key.indexOf('data-') === 0) {
        if (value === null || value === '') { root.removeAttribute(key); }
        else { root.setAttribute(key, value); }
      } else {
        root.style.setProperty(key, value);
      }
    });
    if (window.mintScrollInfo) {
      window.requestAnimationFrame(function () { window.mintScrollTo(ratio); });
    }
  };

  window.mintAutoScroll = function (delay) {
    if (window.__mintTimer) { clearInterval(window.__mintTimer); window.__mintTimer = null; }
    if (!delay || delay <= 0) { return; }
    window.__mintTimer = setInterval(function () {
      var height = pageHeight();
      if (window.scrollY + window.innerHeight >= height - 2) {
        clearInterval(window.__mintTimer);
        window.__mintTimer = null;
        return;
      }
      window.scrollBy(0, 1);
    }, delay);
  };

  window.mintScrollToAnchor = function (anchor) {
    if (!anchor) { return false; }
    var target = document.getElementById(anchor);
    if (!target) { target = document.querySelector('[name="' + anchor + '"]'); }
    if (!target) { return false; }
    target.scrollIntoView({ block: 'start' });
    return true;
  };
})();
"""

STYLE_VARIABLE_KEYS = (
    "--mint-bg",
    "--mint-fg",
    "--mint-link",
    "--mint-soft",
    "--mint-fs",
    "--mint-lh",
    "--mint-width",
    "--mint-align",
    "--mint-img-filter",
    "--mint-pdf-filter",
)


def reader_vars(data: dict) -> dict:
    """Nilai CSS variabel untuk tema & tipografi saat ini."""
    theme = THEMES.get(data.get("theme"), THEMES["light"])
    size = max(12, min(42, int(data.get("font_size") or 18)))
    line_height = float(data.get("line_height") or 1.7)
    width = int(data.get("max_width") or 0)
    justify = bool(data.get("justify"))
    dim = bool(data.get("dim_images"))
    dark = bool(theme["dark"])
    image_filter = "brightness(0.75) contrast(1.02)" if dark and dim else "none"
    pdf_filter = "invert(1) hue-rotate(180deg)" if dark else "none"
    return {
        "--mint-bg": theme["bg"],
        "--mint-fg": theme["fg"],
        "--mint-link": theme["link"],
        "--mint-soft": theme["soft"],
        "--mint-fs": f"{size}px",
        "--mint-lh": f"{line_height:.2f}",
        "--mint-width": f"{width}px" if width > 0 else "none",
        "--mint-align": "justify" if justify else "left",
        "--mint-img-filter": image_filter,
        "--mint-pdf-filter": pdf_filter,
        "data-mint-font": data.get("font_family") or "book",
    }


def reader_css(data: dict) -> str:
    variables = reader_vars(data)
    declarations = "\n".join(f"  {key}: {value};" for key, value in variables.items() if not key.startswith("data-"))
    declarations += f"\n  color-scheme: {'dark' if THEMES.get(data.get('theme'), THEMES['light'])['dark'] else 'light'};"
    return ":root {\n" + declarations + "\n}\n" + READER_CSS.split("}", 1)[1]


def head_injection() -> str:
    return f"<script>{MINT_JS}</script>"


def register_url_scheme() -> None:
    scheme = QWebEngineUrlScheme(SCHEME.encode("ascii"))
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(
        QWebEngineUrlScheme.Flag.SecureScheme
        | QWebEngineUrlScheme.Flag.LocalAccessAllowed
        | QWebEngineUrlScheme.Flag.CorsEnabled
    )
    QWebEngineUrlScheme.registerScheme(scheme)


class MintSchemeHandler(QWebEngineUrlSchemeHandler):
    """Melayani halaman bab, sumber daya buku, dan halaman bawaan aplikasi."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._book: Optional[Book] = None
        self._css = ""
        self._head = head_injection()
        self._app_page = b""

    def set_book(self, book: Optional[Book]) -> None:
        with self._lock:
            self._book = book

    def set_style(self, css: str, head: str) -> None:
        with self._lock:
            self._css = css
            self._head = head

    def set_app_page(self, payload: bytes) -> None:
        with self._lock:
            self._app_page = payload

    def requestStarted(self, job: QWebEngineUrlRequestJob) -> None:
        try:
            url = job.requestUrl()
            host = (url.host() or "").lower()
            if bytes(job.requestMethod()).strip().upper() == b"HEAD":
                self._reply(job, "text/html; charset=utf-8", b"")
                return
            if host == "app":
                with self._lock:
                    payload = self._app_page
                if not payload:
                    job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
                    return
                self._reply(job, "text/html; charset=utf-8", payload)
                return
            with self._lock:
                book = self._book
                css = self._css
                head = self._head
            if book is None:
                job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
                return
            relative = urllib.parse.unquote((url.path() or "/").lstrip("/"))
            index = book.index_for_path(relative)
            if index is not None:
                try:
                    payload = book.document(index, css, head)
                except Exception:
                    traceback.print_exc()
                    payload = build_document(
                        Section(path=relative, html="<p>Bagian tidak dapat ditampilkan.</p>"),
                        css,
                        head,
                    )
                self._reply(job, "text/html; charset=utf-8", payload)
                return
            resource = book.get_resource(relative)
            if resource:
                mime, payload = resource
                self._reply(job, mime or "application/octet-stream", payload)
                return
            job.fail(QWebEngineUrlRequestJob.Error.UrlNotFound)
        except Exception:
            traceback.print_exc()
            try:
                job.fail(QWebEngineUrlRequestJob.Error.RequestFailed)
            except Exception:
                pass

    @staticmethod
    def _reply(job: QWebEngineUrlRequestJob, mime: str, payload) -> None:
        buffer = QBuffer(job)
        buffer.setData(QByteArray(bytes(payload)))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        job.reply(QByteArray(mime.encode("ascii", "ignore")), buffer)


class MintPage(QWebEnginePage):
    def __init__(self, window, profile: QWebEngineProfile):
        super().__init__(profile, window)
        self.window = window

    def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:
        scheme = url.scheme().lower()
        if scheme == SCHEME:
            if (url.host() or "").lower() == "app":
                if self.window.consume_app_navigation(url):
                    return True
                # Jangan memuat halaman buku dari dalam acceptNavigationRequest:
                # mengganti URL saat navigasi masih berjalan membuat QtWebEngine
                # 6.12 abort (SIGTRAP). Tangani setelah navigasi dibatalkan.
                QTimer.singleShot(0, lambda target=QUrl(url): self.window.handle_app_url(target))
                return False
            return True
        if is_main_frame and nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            if scheme in ("http", "https", "mailto", "ftp", "tel", "file"):
                QDesktopServices.openUrl(url)
                return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    def javaScriptConsoleMessage(self, level, message, line, source):  # noqa: D401
        # Pesan konsol dari buku tidak perlu memenuhi terminal.
        return None


class LoaderThread(QThread):
    loaded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self) -> None:
        try:
            book = load_book(self.path)
        except BookError as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:
            traceback.print_exc()
            self.failed.emit(f"{exc.__class__.__name__}: {exc}")
            return
        self.loaded.emit(book)


class SearchThread(QThread):
    hit = pyqtSignal(int, int, str)
    done = pyqtSignal(int)

    def __init__(self, sections: list[Section], query: str, limit: int = 600, parent=None):
        super().__init__(parent)
        self.sections = sections
        self.query = query
        self.limit = limit
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(self) -> None:
        needle = self.query.lower()
        if not needle:
            self.done.emit(0)
            return
        count = 0
        for index, section in enumerate(self.sections):
            if self._cancelled:
                break
            text = section.text or ""
            start = 0
            while count < self.limit:
                position = text.lower().find(needle, start)
                if position < 0:
                    break
                snippet = " ".join(text[max(0, position - 70): position + len(needle) + 90].split())
                self.hit.emit(index, position, snippet)
                count += 1
                start = position + max(1, len(needle))
            if count >= self.limit:
                break
        self.done.emit(count)

# ---------------------------------------------------------------------------
# Antarmuka utama
# ---------------------------------------------------------------------------

OPEN_FILTER = (
    "Buku Elektronik (*.epub *.fb2 *.fbz *.mobi *.azw *.azw3 *.prc *.pdf "
    "*.cbz *.cbr *.cb7 *.cbt *.txt *.md *.markdown *.html *.htm *.xhtml *.docx);;"
    "EPUB (*.epub);;"
    "Kindle (*.mobi *.azw *.azw3 *.prc);;"
    "FictionBook (*.fb2 *.fbz);;"
    "PDF (*.pdf);;"
    "Komik (*.cbz *.cbr *.cb7 *.cbt);;"
    "Teks & Markdown (*.txt *.md *.markdown);;"
    "Halaman web (*.html *.htm *.xhtml);;"
    "Word (*.docx);;"
    "Semua berkas (*)"
)

AUTO_SCROLL_CHOICES = [("Mati", 0), ("Lambat", 45), ("Normal", 28), ("Cepat", 16)]


def is_supported_file(path: str) -> bool:
    lowered = path.lower()
    return any(lowered.endswith(ext) for ext in SUPPORTED_EXTENSIONS) or lowered.endswith(".fb2.zip")


def _cover_data_uri(path: str) -> str:
    try:
        payload = Path(path).read_bytes()
    except OSError:
        return ""
    return "data:image/png;base64," + base64.b64encode(payload).decode("ascii")


class MintWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.setAcceptDrops(True)
        self.resize(1180, 840)

        self.state = StateStore()
        self.book: Optional[Book] = None
        self.current_index = -1
        self.section_positions: dict[int, float] = {}
        self.history: list[tuple[int, float]] = []
        self._scroll_ratio = 0.0
        self._pending_restore: Optional[tuple[int, float, str]] = None
        self._pending_find: Optional[str] = None
        self._loader: Optional[LoaderThread] = None
        self._search: Optional[SearchThread] = None
        self._search_query = ""
        self._search_section_nodes: dict[int, QTreeWidgetItem] = {}
        self._toc_nodes: dict[int, QTreeWidgetItem] = {}
        self._loading_token = 0
        self._last_save = time.monotonic()
        self._active_seconds = 0.0
        self._url_version = 0
        self._allowed_app_url: Optional[str] = None
        self._theme_actions: dict[str, QAction] = {}
        self._font_actions: dict[str, QAction] = {}
        self._autoscroll_actions: dict[QAction, int] = {}
        self._book_actions: list[QAction] = []

        self._build_actions()
        self._build_ui()
        self._restore_geometry()
        self.apply_preferences()
        self._start_timers()
        self._update_actions()
        self._update_status()
        self.show_welcome()

    # -- pembuatan aksi --------------------------------------------------
    def _act(self, text: str, slot, shortcuts=None, checkable: bool = False) -> QAction:
        action = QAction(text, self)
        if shortcuts:
            if isinstance(shortcuts, str):
                shortcuts = [shortcuts]
            action.setShortcuts(shortcuts)
        if checkable:
            action.setCheckable(True)
        action.triggered.connect(lambda _checked=False, fn=slot: fn())
        return action

    def _build_actions(self) -> None:
        self.act_open = self._act("Buka Buku…", self.open_dialog, "Ctrl+O")
        self.act_library = self._act("Perpustakaan", self.show_welcome, "Ctrl+L")
        self.act_resume = self._act("Lanjutkan Membaca", self.resume_reading, "Ctrl+Shift+R")
        self.act_close_book = self._act("Tutup Buku", self.close_book, "Ctrl+W")
        self.act_quit = self._act("Keluar", self.close, "Ctrl+Q")

        self.act_prev = self._act("◀  Sebelumnya", self.go_prev, ["PgUp", "Alt+Left"])
        self.act_next = self._act("Berikutnya  ▶", self.go_next, ["PgDown", "Alt+Right"])
        self.act_first = self._act("Bagian Awal", self.go_first, "Ctrl+Home")
        self.act_last = self._act("Bagian Akhir", self.go_last, "Ctrl+End")
        self.act_goto = self._act("Lompat ke…", self.jump_dialog, "Ctrl+G")
        self.act_back = self._act("Kembali (riwayat)", self.go_back, "Alt+Up")

        self.act_zoom_in = self._act("A+", lambda: self.change_font_size(2), ["Ctrl+=", "Ctrl++"])
        self.act_zoom_out = self._act("A−", lambda: self.change_font_size(-2), ["Ctrl+-"])
        self.act_zoom_reset = self._act("Ukuran normal", lambda: self.set_font_size(18), "Ctrl+0")
        self.act_theme_cycle = self._act("Tema", self.cycle_theme, "Ctrl+T")
        self.act_sidebar = self._act("Panel Samping", self.toggle_sidebar, "F9", checkable=True)
        self.act_fullscreen = self._act("Layar Penuh", self.toggle_fullscreen, "F11")
        self.act_settings = self._act("Pengaturan…", self.open_settings, "Ctrl+,")

        self.act_find_book = self._act("Cari di Buku", self.focus_search, "Ctrl+Shift+F")
        self.act_find_page = self._act("Cari di Halaman", self.show_find_bar, "Ctrl+F")
        self.act_bookmark_add = self._act("Tambah Bookmark", self.add_bookmark, "Ctrl+D")
        self.act_bookmark_show = self._act("Daftar Bookmark", self.show_bookmarks_tab, "Ctrl+B")

        self.act_shortcuts = self._act("Pintasan Keyboard", self.show_shortcuts, "F1")
        self.act_about = self._act("Tentang " + APP_NAME, self.show_about)

    # -- pembuatan widget ------------------------------------------------
    def _build_ui(self) -> None:
        self._build_toolbar()
        self._build_menus()

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)

        self.sidebar = QTabWidget(self)
        self.sidebar.setDocumentMode(True)
        self.sidebar.setMinimumWidth(190)

        # Tab daftar isi
        self.toc_tree = QTreeWidget(self)
        self.toc_tree.setHeaderHidden(True)
        self.toc_tree.setIndentation(14)
        self.toc_tree.setUniformRowHeights(True)
        self.toc_tree.itemClicked.connect(self._on_toc_item)
        self.toc_tree.itemActivated.connect(self._on_toc_item)
        self.sidebar.addTab(self.toc_tree, "Isi")

        # Tab bookmark
        bookmark_page = QWidget(self)
        bookmark_layout = QVBoxLayout(bookmark_page)
        bookmark_layout.setContentsMargins(6, 6, 6, 6)
        self.bookmark_list = QListWidget(self)
        self.bookmark_list.setWordWrap(True)
        self.bookmark_list.itemActivated.connect(self._on_bookmark_item)
        self.bookmark_list.itemClicked.connect(self._on_bookmark_item)
        self.bookmark_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.bookmark_list.customContextMenuRequested.connect(self._bookmark_menu)
        bookmark_layout.addWidget(self.bookmark_list)
        bookmark_hint = QLabel("Ctrl+D untuk menambah bookmark.", self)
        bookmark_hint.setStyleSheet("color: palette(mid); font-size: 11px;")
        bookmark_layout.addWidget(bookmark_hint)
        self.sidebar.addTab(bookmark_page, "Bookmark")

        # Tab pencarian
        search_page = QWidget(self)
        search_layout = QVBoxLayout(search_page)
        search_layout.setContentsMargins(6, 6, 6, 6)
        search_row = QHBoxLayout()
        self.search_input = QLineEdit(self)
        self.search_input.setPlaceholderText("Cari di seluruh buku…")
        self.search_input.returnPressed.connect(self.start_search)
        search_button = QPushButton("Cari", self)
        search_button.clicked.connect(self.start_search)
        search_row.addWidget(self.search_input)
        search_row.addWidget(search_button)
        search_layout.addLayout(search_row)
        self.search_status = QLabel("Ketik kata lalu tekan Enter.", self)
        self.search_status.setStyleSheet("color: palette(mid); font-size: 11px;")
        search_layout.addWidget(self.search_status)
        self.search_results = QTreeWidget(self)
        self.search_results.setHeaderHidden(True)
        self.search_results.setWordWrap(True)
        self.search_results.itemClicked.connect(self._on_search_item)
        self.search_results.itemActivated.connect(self._on_search_item)
        search_layout.addWidget(self.search_results, 1)
        self.sidebar.addTab(search_page, "Cari")

        self.splitter.addWidget(self.sidebar)

        viewer_container = QWidget(self)
        viewer_layout = QVBoxLayout(viewer_container)
        viewer_layout.setContentsMargins(0, 0, 0, 0)
        viewer_layout.setSpacing(0)

        self.find_bar = QWidget(viewer_container)
        find_layout = QHBoxLayout(self.find_bar)
        find_layout.setContentsMargins(10, 6, 10, 6)
        self.find_input = QLineEdit(self.find_bar)
        self.find_input.setPlaceholderText("Cari di halaman ini…")
        self.find_input.returnPressed.connect(lambda: self.find_next(False))
        self.find_input.textChanged.connect(self._on_find_text_changed)
        self.find_count = QLabel("", self.find_bar)
        self.find_count.setMinimumWidth(60)
        find_prev = QPushButton("↑", self.find_bar)
        find_prev.setFixedWidth(30)
        find_prev.clicked.connect(lambda: self.find_next(True))
        find_next_button = QPushButton("↓", self.find_bar)
        find_next_button.setFixedWidth(30)
        find_next_button.clicked.connect(lambda: self.find_next(False))
        find_close = QPushButton("✕", self.find_bar)
        find_close.setFixedWidth(30)
        find_close.clicked.connect(self.hide_find_bar)
        find_layout.addWidget(self.find_input, 1)
        find_layout.addWidget(self.find_count)
        find_layout.addWidget(find_prev)
        find_layout.addWidget(find_next_button)
        find_layout.addWidget(find_close)
        self.find_bar.setVisible(False)
        viewer_layout.addWidget(self.find_bar)

        self.viewer = QWebEngineView(viewer_container)
        self.profile = QWebEngineProfile(QApplication.instance())
        self.handler = MintSchemeHandler(self)
        self.profile.installUrlSchemeHandler(SCHEME.encode("ascii"), self.handler)
        self.page = MintPage(self, self.profile)
        self.viewer.setPage(self.page)

        settings = self.profile.settings()
        try:
            settings.setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, False)
            settings.setAttribute(QWebEngineSettings.WebAttribute.FocusOnNavigationEnabled, False)
        except Exception:
            pass

        self.page.urlChanged.connect(self._on_url_changed)
        self.page.loadFinished.connect(self._on_load_finished)
        try:
            self.page.findTextFinished.connect(self._on_find_finished)
        except AttributeError:
            pass

        viewer_layout.addWidget(self.viewer, 1)

        progress_row = QWidget(viewer_container)
        progress_layout = QHBoxLayout(progress_row)
        progress_layout.setContentsMargins(12, 4, 12, 4)
        self.progress_slider = QSlider(Qt.Orientation.Horizontal, progress_row)
        self.progress_slider.setRange(0, 1000)
        self.progress_slider.setPageStep(50)
        self.progress_slider.sliderReleased.connect(self._on_slider_released)
        self.progress_label = QLabel("0%", progress_row)
        self.progress_label.setMinimumWidth(48)
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        progress_layout.addWidget(self.progress_slider, 1)
        progress_layout.addWidget(self.progress_label)
        viewer_layout.addWidget(progress_row)

        self.splitter.addWidget(viewer_container)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setChildrenCollapsible(False)
        self.setCentralWidget(self.splitter)

        self.status_book = QLabel("Belum ada buku", self)
        self.status_info = QLabel("", self)
        self.statusBar().addWidget(self.status_book, 1)
        self.statusBar().addPermanentWidget(self.status_info)

        self.act_sidebar.setChecked(bool(self.state.data.get("sidebar_visible", True)))
        self.sidebar.setVisible(self.act_sidebar.isChecked())

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Utama", self)
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(toolbar)
        for action in (self.act_open, self.act_library):
            toolbar.addAction(action)
        toolbar.addSeparator()
        toolbar.addAction(self.act_prev)
        toolbar.addAction(self.act_next)
        toolbar.addSeparator()
        toolbar.addAction(self.act_sidebar)
        toolbar.addAction(self.act_find_book)
        toolbar.addAction(self.act_bookmark_add)
        toolbar.addSeparator()
        toolbar.addAction(self.act_zoom_out)
        toolbar.addAction(self.act_zoom_in)
        spacer = QWidget(toolbar)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)
        for action in (self.act_theme_cycle, self.act_find_page, self.act_settings, self.act_fullscreen):
            toolbar.addAction(action)

    def _build_menus(self) -> None:
        menubar = self.menuBar()

        file_menu = menubar.addMenu("&Berkas")
        file_menu.addAction(self.act_open)
        file_menu.addAction(self.act_library)
        file_menu.addAction(self.act_resume)
        file_menu.addSeparator()
        file_menu.addAction(self.act_close_book)
        file_menu.addSeparator()
        file_menu.addAction(self.act_quit)

        nav_menu = menubar.addMenu("&Navigasi")
        nav_menu.addAction(self.act_prev)
        nav_menu.addAction(self.act_next)
        nav_menu.addAction(self.act_first)
        nav_menu.addAction(self.act_last)
        nav_menu.addSeparator()
        nav_menu.addAction(self.act_goto)
        nav_menu.addAction(self.act_back)

        view_menu = menubar.addMenu("&Tampilan")
        theme_menu = view_menu.addMenu("Tema")
        group = QActionGroup(self)
        group.setExclusive(True)
        for key in THEME_ORDER:
            action = QAction(THEMES[key]["label"], self)
            action.setCheckable(True)
            action.setChecked(self.state.data.get("theme") == key)
            action.triggered.connect(lambda _checked=False, theme=key: self.set_theme(theme))
            group.addAction(action)
            theme_menu.addAction(action)
            self._theme_actions[key] = action
        view_menu.addAction(self.act_theme_cycle)

        font_menu = view_menu.addMenu("Jenis huruf")
        font_group = QActionGroup(self)
        font_group.setExclusive(True)
        for key, label in FONT_LABELS.items():
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(self.state.data.get("font_family") == key)
            action.triggered.connect(lambda _checked=False, family=key: self.set_font_family(family))
            font_group.addAction(action)
            font_menu.addAction(action)
            self._font_actions[key] = action

        view_menu.addAction(self.act_zoom_in)
        view_menu.addAction(self.act_zoom_out)
        view_menu.addAction(self.act_zoom_reset)

        scroll_menu = view_menu.addMenu("Gulir otomatis")
        scroll_group = QActionGroup(self)
        scroll_group.setExclusive(True)
        current_delay = int(self.state.data.get("auto_scroll_ms") or 0)
        for label, delay in AUTO_SCROLL_CHOICES:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(delay == current_delay)
            action.triggered.connect(lambda _checked=False, value=delay: self.set_auto_scroll(value))
            scroll_group.addAction(action)
            scroll_menu.addAction(action)
            self._autoscroll_actions[action] = delay

        view_menu.addSeparator()
        view_menu.addAction(self.act_sidebar)
        view_menu.addAction(self.act_fullscreen)
        view_menu.addSeparator()
        view_menu.addAction(self.act_settings)

        marks_menu = menubar.addMenu("&Bookmark")
        marks_menu.addAction(self.act_bookmark_add)
        marks_menu.addAction(self.act_bookmark_show)

        help_menu = menubar.addMenu("&Bantuan")
        help_menu.addAction(self.act_shortcuts)
        help_menu.addAction(self.act_about)

    # -- jendela, pengaturan tampilan -------------------------------------
    def _start_timers(self) -> None:
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_position)
        self._poll_timer.start(1000)

        self._save_timer = QTimer(self)
        self._save_timer.timeout.connect(self._autosave)
        self._save_timer.start(20000)

        self._session_timer = QTimer(self)
        self._session_timer.timeout.connect(self._tick_session)
        self._session_timer.start(60000)

    def _autosave(self) -> None:
        if self.book is not None and self.current_index >= 0:
            self._save_position()

    def _tick_session(self) -> None:
        if self.book is None or self.current_index < 0:
            return
        if not self.isActiveWindow() or self.isMinimized():
            return
        entry = self.state.library_entry(self.book.path)
        entry["minutes"] = round(float(entry.get("minutes") or 0) + 1.0, 2)
        self.state.save()

    def _restore_geometry(self) -> None:
        geometry = self.state.data.get("window_geometry") or ""
        if isinstance(geometry, str) and geometry:
            try:
                self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))
            except Exception:
                pass
        sizes = self.state.data.get("splitter") or []
        if isinstance(sizes, list) and len(sizes) == 2:
            try:
                self.splitter.setSizes([max(120, int(sizes[0])), max(200, int(sizes[1]))])
            except (TypeError, ValueError):
                pass
        elif self.sidebar.isVisible():
            width = int(self.state.data.get("sidebar_width") or 300)
            self.splitter.setSizes([width, max(400, self.width() - width)])

    def apply_preferences(self) -> None:
        data = self.state.data
        self.handler.set_style(reader_css(data), head_injection())
        theme = THEMES.get(data.get("theme"), THEMES["light"])
        self.page.setBackgroundColor(QColor(theme["bg"]))
        if self.book is not None:
            if self.book.is_pdf:
                zoom = max(12, min(42, int(data.get("font_size") or 18))) / 18.0
                if abs(zoom - self.book.zoom) > 0.001:
                    self.book.zoom = zoom
                    if self.current_index >= 0 and not self._is_app_page():
                        self._reload_section()
                elif not self._is_app_page():
                    self._apply_vars_live()
            elif not self._is_app_page():
                self._apply_vars_live()
        self.statusBar().setStyleSheet("")

    def _apply_vars_live(self) -> None:
        if self.book is None or self.current_index < 0:
            return
        payload = json.dumps(reader_vars(self.state.data))
        self.page.runJavaScript(f"window.mintSetVars && window.mintSetVars({payload});")

    def _reload_section(self) -> None:
        if self.book is None or self.current_index < 0:
            return
        ratio = 0.0 if self.book.is_pdf else self.section_positions.get(self.current_index, self._scroll_ratio)
        self.show_section(self.current_index, ratio)

    def _is_app_page(self) -> bool:
        return (self.viewer.url().host() or "").lower() == "app"

    # -- tema & tipografi ------------------------------------------------
    def set_theme(self, key: str) -> None:
        if key not in THEMES:
            return
        self.state.data["theme"] = key
        action = self._theme_actions.get(key)
        if action is not None:
            action.setChecked(True)
        self.state.save()
        self.apply_preferences()
        self.statusBar().showMessage(f"Tema: {THEMES[key]['label']}", 1500)
        if self._is_app_page():
            self.show_welcome()

    def cycle_theme(self) -> None:
        current = self.state.data.get("theme") or "light"
        try:
            position = THEME_ORDER.index(current)
        except ValueError:
            position = 0
        self.set_theme(THEME_ORDER[(position + 1) % len(THEME_ORDER)])

    def set_font_size(self, size: int) -> None:
        size = max(12, min(42, int(size)))
        if int(self.state.data.get("font_size") or 18) == size:
            return
        self.state.data["font_size"] = size
        self.state.save()
        self.apply_preferences()
        self.statusBar().showMessage(f"Ukuran teks: {size} px", 1200)

    def change_font_size(self, delta: int) -> None:
        self.set_font_size(int(self.state.data.get("font_size") or 18) + delta)

    def set_font_family(self, family: str) -> None:
        if family not in FONT_STACKS:
            return
        self.state.data["font_family"] = family
        action = self._font_actions.get(family)
        if action is not None:
            action.setChecked(True)
        self.state.save()
        self.apply_preferences()

    def toggle_sidebar(self) -> None:
        visible = not self.sidebar.isVisible()
        self.sidebar.setVisible(visible)
        self.act_sidebar.setChecked(visible)
        self.state.data["sidebar_visible"] = visible
        if visible:
            width = int(self.state.data.get("sidebar_width") or 300)
            sizes = self.splitter.sizes()
            total = sum(sizes) or self.width()
            self.splitter.setSizes([width, max(300, total - width)])
        self.state.save()

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def set_auto_scroll(self, delay_ms: int) -> None:
        self.state.data["auto_scroll_ms"] = int(delay_ms)
        for action, delay in self._autoscroll_actions.items():
            action.setChecked(delay == int(delay_ms))
        self.state.save()
        if self.book is not None and not self._is_app_page():
            self.page.runJavaScript(f"window.mintAutoScroll && window.mintAutoScroll({int(delay_ms)});")
        label = next((name for name, value in AUTO_SCROLL_CHOICES if value == int(delay_ms)), "Mati")
        self.statusBar().showMessage(f"Gulir otomatis: {label}", 1500)

    def open_settings(self) -> None:
        dialog = SettingsDialog(self)
        dialog.exec()

    # -- halaman bawaan aplikasi -----------------------------------------
    def _set_app_page(self, payload: str, name: str) -> None:
        self.handler.set_app_page(payload.encode("utf-8", "replace"))
        url = QUrl(f"{SCHEME}://app/{name}")
        self._allowed_app_url = url.toString()
        self.viewer.setUrl(url)

    def consume_app_navigation(self, url: QUrl) -> bool:
        """Izinkan navigasi mint://app yang diminta aplikasi sendiri."""
        allowed = self._allowed_app_url
        self._allowed_app_url = None
        return bool(allowed) and allowed == url.toString()

    def _loading_html(self, name: str) -> str:
        theme = THEMES.get(self.state.data.get("theme"), THEMES["light"])
        safe_name = html_lib.escape(name)
        return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
            html, body {{ height: 100%; margin: 0; }}
            body {{ background: {theme['bg']}; color: {theme['fg']};
                   font-family: system-ui, sans-serif; display: flex;
                   align-items: center; justify-content: center; }}
            .box {{ text-align: center; opacity: .9; }}
            .ring {{ width: 34px; height: 34px; margin: 0 auto 18px auto;
                     border: 3px solid {theme['soft']}; border-top-color: {theme['link']};
                     border-radius: 50%; animation: spin 0.9s linear infinite; }}
            @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
            p {{ margin: 0; font-size: 15px; }}
        </style></head><body><div class="box"><div class="ring"></div>
        <p>Membuka {safe_name}…</p></div></body></html>"""

    def show_welcome(self) -> None:
        self._set_app_page(self._welcome_html(), "welcome")
        self.setWindowTitle(APP_NAME)

    def _welcome_html(self) -> str:
        theme = THEMES.get(self.state.data.get("theme"), THEMES["light"])
        entries = [
            (entry.get("last_read") or "", path, entry)
            for path, entry in self.state.data["library"].items()
            if os.path.exists(path)
        ]
        entries.sort(key=lambda row: row[0], reverse=True)

        cards = []
        for _stamp, path, entry in entries[:24]:
            title = entry.get("title") or os.path.basename(path)
            author = entry.get("author") or ""
            progress = max(0, min(100, int(float(entry.get("progress") or 0) * 100)))
            minutes = float(entry.get("minutes") or 0)
            cover_path = entry.get("cover") or ""
            cover_html = ""
            if cover_path:
                uri = _cover_data_uri(cover_path)
                if uri:
                    cover_html = f'<img class="cover" src="{uri}" alt="">'
            if not cover_html:
                initial = html_lib.escape((title.strip()[:1] or "?").upper())
                cover_html = f'<div class="cover blank">{initial}</div>'
            extra = [entry.get("format") or ""]
            if minutes >= 1:
                extra.append(f"{int(minutes)} mnt dibaca")
            link = "mint://app/open?p=" + urllib.parse.quote(path, safe="")
            remove = "mint://app/remove?p=" + urllib.parse.quote(path, safe="")
            cards.append(
                '<div class="card">'
                f'<a class="hit" href="{html_lib.escape(link)}"></a>'
                f"{cover_html}"
                '<div class="info">'
                f'<div class="name">{html_lib.escape(shorten(title, 80))}</div>'
                f'<div class="author">{html_lib.escape(shorten(author, 60)) if author else "&nbsp;"}</div>'
                f'<div class="bar"><span style="width:{progress}%"></span></div>'
                f'<div class="foot">{progress}% · {html_lib.escape(" · ".join(x for x in extra if x))}</div>'
                "</div>"
                f'<a class="remove" href="{html_lib.escape(remove)}" title="Hapus dari daftar">×</a>'
                "</div>"
            )

        if cards:
            library_html = '<div class="grid">' + "".join(cards) + "</div>"
        else:
            library_html = (
                '<div class="empty">Belum ada buku.<br>'
                "Klik <b>Buka Buku</b> atau seret berkas ke jendela ini.</div>"
            )

        resume_html = ""
        if self.book is not None and self.current_index >= 0:
            progress = int(self._book_progress(self.current_index, self._scroll_ratio) * 100)
            resume_html = (
                '<a class="resume" href="mint://app/resume">'
                f'<span class="rlabel">Lanjutkan membaca · {progress}%</span>'
                f'<span class="rtitle">{html_lib.escape(shorten(self.book.title, 90))}</span></a>'
            )

        header_title = "Perpustakaan"
        if resume_html:
            subtitle = "Pilih buku lain atau lanjutkan yang sedang dibuka."
        else:
            subtitle = "Buka berkas buku elektronik dari komputer Anda."

        return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
            :root {{ color-scheme: {'dark' if theme['dark'] else 'light'}; }}
            html, body {{ margin: 0; background: {theme['bg']}; color: {theme['fg']};
                          font-family: system-ui, -apple-system, 'Segoe UI', sans-serif; }}
            .wrap {{ max-width: 1060px; margin: 0 auto; padding: 34px 28px 60px 28px; }}
            h1 {{ font-size: 25px; margin: 0 0 4px 0; letter-spacing: -0.3px; }}
            .sub {{ color: {theme['fg']}; opacity: .62; font-size: 13.5px; margin-bottom: 22px; }}
            .top {{ display: flex; align-items: center; gap: 10px; margin-bottom: 26px; }}
            .btn {{ display: inline-block; padding: 9px 16px; border-radius: 9px;
                    background: {theme['link']}; color: #fff !important; text-decoration: none;
                    font-size: 13.5px; font-weight: 600; }}
            .btn.ghost {{ background: transparent; color: {theme['fg']} !important;
                          border: 1px solid {theme['soft']}; font-weight: 500; }}
            .btn:hover {{ filter: brightness(1.08); text-decoration: none; }}
            .resume {{ display: block; text-decoration: none; color: inherit;
                       border: 1px solid {theme['soft']}; border-radius: 12px;
                       padding: 14px 18px; margin-bottom: 26px; }}
            .resume:hover {{ border-color: {theme['link']}; }}
            .rlabel {{ display: block; font-size: 11.5px; letter-spacing: .06em;
                       text-transform: uppercase; color: {theme['link']}; font-weight: 700; }}
            .rtitle {{ display: block; font-size: 17px; margin-top: 4px; }}
            .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
                     gap: 16px; }}
            .card {{ position: relative; display: flex; gap: 12px; padding: 12px;
                     border: 1px solid {theme['soft']}; border-radius: 12px;
                     background: rgba(255,255,255,0.03); }}
            .card:hover {{ border-color: {theme['link']}; }}
            .hit {{ position: absolute; inset: 0; z-index: 1; border-radius: 12px; }}
            .cover {{ width: 62px; height: 90px; object-fit: cover; border-radius: 5px;
                      flex: 0 0 auto; background: {theme['soft']}; }}
            .cover.blank {{ display: flex; align-items: center; justify-content: center;
                            font-size: 22px; font-weight: 700; color: {theme['fg']}; opacity: .5; }}
            .info {{ min-width: 0; flex: 1; display: flex; flex-direction: column; }}
            .name {{ font-size: 14px; font-weight: 620; line-height: 1.3;
                     display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
                     overflow: hidden; }}
            .author {{ font-size: 12px; opacity: .62; margin-top: 2px;
                       white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
            .bar {{ margin-top: auto; height: 4px; border-radius: 3px;
                    background: {theme['soft']}; overflow: hidden; }}
            .bar span {{ display: block; height: 100%; background: {theme['link']}; }}
            .foot {{ font-size: 11px; opacity: .58; margin-top: 6px; }}
            .remove {{ position: absolute; top: 4px; right: 8px; z-index: 2;
                       text-decoration: none; color: {theme['fg']} !important;
                       opacity: .35; font-size: 17px; line-height: 1; padding: 4px; }}
            .remove:hover {{ opacity: .9; text-decoration: none; }}
            .empty {{ border: 1px dashed {theme['soft']}; border-radius: 12px; padding: 44px;
                      text-align: center; opacity: .7; font-size: 14px; line-height: 1.7; }}
            .formats {{ margin-top: 30px; font-size: 12px; opacity: .55; line-height: 1.7; }}
            code {{ font-family: ui-monospace, monospace; }}
        </style></head><body><div class="wrap">
            <h1>{header_title}</h1>
            <div class="sub">{subtitle}</div>
            <div class="top">
                <a class="btn" href="mint://app/browse">Buka Buku…</a>
                <a class="btn ghost" href="mint://app/shortcuts">Pintasan</a>
            </div>
            {resume_html}
            {library_html}
            <div class="formats">Format: EPUB · MOBI/AZW · FB2 · PDF · CBZ/CBR · TXT · Markdown · HTML · DOCX<br>
            Tip: seret berkas ke jendela ini, atau tekan <code>Ctrl+O</code>.</div>
        </div></body></html>"""

    def handle_app_url(self, url: QUrl) -> None:
        if (url.host() or "").lower() != "app":
            return
        query = QUrlQuery(url)
        route = (url.path() or "/").strip("/").lower()
        path = query.queryItemValue("p", QUrl.ComponentFormattingOption.FullyDecoded) or ""
        if "%" in path:
            path = urllib.parse.unquote(path)
        if route in ("", "welcome", "library"):
            self.show_welcome()
        elif route == "browse":
            self.open_dialog()
        elif route == "open" and path:
            self.open_path(path)
        elif route == "resume":
            self.resume_reading()
        elif route == "remove" and path:
            if self.book is not None and self.book.path == path:
                self._close_book(save=True)
            self.state.forget(path)
            self.state.save()
            self.show_welcome()
        elif route == "clear":
            self.state.data["library"] = {}
            self.state.data["recent"] = []
            self.state.save()
            self.show_welcome()
        elif route == "shortcuts":
            self.show_shortcuts()

    def resume_reading(self) -> None:
        if self.book is None or self.current_index < 0:
            recent = [
                path
                for path in self.state.data.get("recent") or []
                if path in self.state.data["library"] and os.path.exists(path)
            ]
            if not recent:
                recent = [path for path in self.state.data["library"] if os.path.exists(path)]
            if recent:
                self.open_path(recent[0])
            return
        ratio = 0.0 if self.book.is_pdf else self.section_positions.get(self.current_index, self._scroll_ratio)
        self.show_section(self.current_index, ratio)

    # -- membuka berkas ---------------------------------------------------
    def open_dialog(self) -> None:
        start = self.state.data.get("last_dir") or ""
        if not os.path.isdir(start):
            start = str(Path.home())
        path, _selected = QFileDialog.getOpenFileName(self, "Buka buku elektronik", start, OPEN_FILTER)
        if path:
            self.open_path(path)

    def open_path(self, path: str) -> None:
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(path):
            QMessageBox.warning(self, APP_NAME, f"Berkas tidak ditemukan:\n{path}")
            return
        if not is_supported_file(path):
            QMessageBox.warning(
                self,
                "Format tidak didukung",
                "Format berkas ini belum didukung.\n\n"
                "Yang didukung: EPUB, MOBI/AZW/AZW3, FB2/FBZ, PDF, "
                "CBZ/CBR/CB7/CBT, TXT, Markdown, HTML, dan DOCX.",
            )
            return
        self.state.data["last_dir"] = os.path.dirname(path)
        if self.book is not None and self.book.path == path:
            if self.current_index >= 0 and not self._is_app_page():
                return
            self.resume_reading()
            return
        self._start_load(path)

    def _start_load(self, path: str) -> None:
        self._save_position()
        self._close_book(save=False)
        self._loading_token += 1
        token = self._loading_token
        self._set_app_page(self._loading_html(os.path.basename(path)), "loading")
        self.statusBar().showMessage(f"Membuka {os.path.basename(path)}…")
        worker = LoaderThread(path, self)
        worker.loaded.connect(lambda book, token=token: self._on_book_loaded(token, book))
        worker.failed.connect(lambda message, token=token: self._on_book_failed(token, message))
        worker.finished.connect(worker.deleteLater)
        self._loader = worker
        worker.start()

    def _on_book_loaded(self, token: int, book: Book) -> None:
        if token != self._loading_token:
            try:
                book.close()
            except Exception:
                pass
            return
        self._loader = None
        self.book = book
        self.handler.set_book(book)
        self.setWindowTitle(f"{book.title} — {APP_NAME}")

        entry = self.state.library_entry(book.path)
        entry["title"] = book.title
        entry["author"] = book.author
        entry["format"] = book.format
        entry["sections"] = len(book.sections)
        entry["last_read"] = timestamp_now()
        self.state.touch_recent(book.path)
        self._save_cover(book)
        self.state.save()

        self._fill_toc()
        self._fill_bookmarks()
        self._update_actions()

        index = entry.get("section") or 0
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = 0
        index = max(0, min(index, len(book.sections) - 1))
        try:
            ratio = float(entry.get("ratio") or 0.0)
        except (TypeError, ValueError):
            ratio = 0.0
        if book.is_pdf:
            ratio = 0.0
        resumed = index > 0 or ratio > 0.01
        self.show_section(index, ratio)
        if resumed:
            self.statusBar().showMessage(
                f"Melanjutkan “{shorten(book.title, 50)}” di bagian {index + 1}/{len(book.sections)}",
                4000,
            )
        else:
            self.statusBar().showMessage(
                f"{book.format} · {len(book.sections)} bagian · ~{human_minutes(book.total_words / max(80, int(self.state.data.get('reading_speed') or 240)) * 60)}",
                4000,
            )
        self._update_status()

    def _on_book_failed(self, token: int, message: str) -> None:
        if token != self._loading_token:
            return
        self._loader = None
        self.show_welcome()
        QMessageBox.warning(self, "Tidak dapat membuka buku", message)

    def _save_cover(self, book: Book) -> None:
        if not book.cover:
            return
        try:
            image = QImage.fromData(QByteArray(bytes(book.cover)))
            if image.isNull():
                return
            if image.width() > 220:
                image = image.scaledToWidth(220, Qt.TransformationMode.SmoothTransformation)
            COVER_DIR.mkdir(parents=True, exist_ok=True)
            target = COVER_DIR / (hashlib.sha1(book.path.encode("utf-8")).hexdigest() + ".png")
            if image.save(str(target), "PNG"):
                self.state.library_entry(book.path)["cover"] = str(target)
        except Exception:
            traceback.print_exc()

    def close_book(self) -> None:
        self._close_book(save=True)
        self.show_welcome()

    def _close_book(self, save: bool = True) -> None:
        if self.book is None:
            return
        if save:
            self._save_position()
        book = self.book
        self.book = None
        self.current_index = -1
        self.history.clear()
        self.section_positions.clear()
        self._scroll_ratio = 0.0
        self._pending_restore = None
        self._pending_find = None
        self.handler.set_book(None)
        try:
            book.close()
        except Exception:
            pass
        self.toc_tree.clear()
        self.bookmark_list.clear()
        self.search_results.clear()
        self._toc_nodes.clear()
        self.progress_slider.setValue(0)
        self.progress_label.setText("0%")
        self._update_actions()
        self._update_status()

    # -- posisi & progres --------------------------------------------------
    def _book_progress(self, index: int, ratio: float) -> float:
        if self.book is None or not self.book.sections:
            return 0.0
        total = len(self.book.sections)
        index = max(0, min(index, total - 1))
        ratio = max(0.0, min(1.0, float(ratio or 0.0)))
        return max(0.0, min(1.0, (index + ratio) / total))

    def _save_position(self) -> None:
        if self.book is None:
            return
        entry = self.state.library_entry(self.book.path)
        if self.current_index >= 0:
            entry["section"] = self.current_index
            entry["ratio"] = round(self._scroll_ratio, 4)
            entry["progress"] = round(self._book_progress(self.current_index, self._scroll_ratio), 4)
        entry["last_read"] = timestamp_now()
        self.state.save()
        self._last_save = time.monotonic()

    def show_section(self, index: int, ratio: float = 0.0, anchor: str = "") -> None:
        if self.book is None or not self.book.sections:
            return
        index = max(0, min(int(index), len(self.book.sections) - 1))
        if self.current_index >= 0:
            self.section_positions[self.current_index] = self._scroll_ratio
        if not self.book.is_pdf:
            self.section_positions[index] = max(0.0, min(1.0, float(ratio or 0.0)))
        self._pending_restore = (index, max(0.0, min(1.0, float(ratio or 0.0))), anchor or "")
        self._url_version += 1
        section = self.book.sections[index]
        url = QUrl()
        url.setScheme(SCHEME)
        url.setHost("book")
        url.setPath("/" + urllib.parse.quote(section.path, safe="/"))
        url.setQuery(f"v={self._url_version}")
        if anchor:
            url.setFragment(anchor)
        self.current_index = index
        self._select_toc(index)
        self.viewer.setUrl(url)
        self._update_actions()
        self._update_status()
        self._update_progress_widgets()

    def _on_url_changed(self, url: QUrl) -> None:
        if self.book is None:
            return
        if (url.host() or "").lower() != "book":
            return
        index = self.book.index_for_path(urllib.parse.unquote(url.path().lstrip("/")))
        if index is None or index == self.current_index:
            return
        if self.current_index >= 0:
            self.history.append((self.current_index, self._scroll_ratio))
            del self.history[:-80]
            self.section_positions[self.current_index] = self._scroll_ratio
        self.current_index = index
        self._pending_restore = None
        self._select_toc(index)
        self._update_actions()
        self._update_status()
        self._update_progress_widgets()

    def _on_load_finished(self, ok: bool) -> None:
        self._allowed_app_url = None
        if not ok or self.book is None:
            return
        url = self.viewer.url()
        if (url.host() or "").lower() != "book":
            return
        pending = self._pending_restore
        self._pending_restore = None
        if pending is not None:
            index, ratio, anchor = pending
            self.current_index = index
            if anchor:
                self.page.runJavaScript(
                    f"window.mintScrollToAnchor && window.mintScrollToAnchor({json.dumps(anchor)});"
                )
                self._scroll_ratio = 0.0
            elif ratio > 0.001 and not self.book.is_pdf:
                self.page.runJavaScript(f"window.mintRestore && window.mintRestore({ratio:.5f});")
                self._scroll_ratio = ratio
            else:
                self._scroll_ratio = 0.0
        else:
            self._scroll_ratio = 0.0 if self.book.is_pdf else self.section_positions.get(self.current_index, 0.0)
        delay = int(self.state.data.get("auto_scroll_ms") or 0)
        if delay:
            self.page.runJavaScript(f"window.mintAutoScroll && window.mintAutoScroll({delay});")
        self._apply_vars_live()
        self._apply_pending_find()
        if self.find_bar.isVisible() and self.find_input.text().strip():
            self.page.findText(self.find_input.text())
        self._update_progress_widgets()
        self._update_status()

    # -- navigasi ----------------------------------------------------------
    def go_prev(self) -> None:
        if self.book is None or self.current_index <= 0:
            return
        target = self.current_index - 1
        self.show_section(target, self.section_positions.get(target, 0.0))

    def go_next(self) -> None:
        if self.book is None or self.current_index < 0:
            return
        if self.current_index < len(self.book.sections) - 1:
            self.show_section(self.current_index + 1, 0.0)

    def go_first(self) -> None:
        if self.book is not None:
            self.show_section(0, 0.0)

    def go_last(self) -> None:
        if self.book is not None:
            self.show_section(len(self.book.sections) - 1, 0.0)

    def go_back(self) -> None:
        if not self.history:
            return
        index, ratio = self.history.pop()
        self.show_section(index, ratio)

    def jump_dialog(self) -> None:
        if self.book is None:
            return
        current = self._book_progress(self.current_index, self._scroll_ratio) * 100.0
        value, ok = QInputDialog.getDouble(
            self, "Lompat ke posisi", "Posisi dalam buku (%):", current, 0.0, 100.0, 1
        )
        if ok:
            self.jump_to_percent(value)

    def jump_to_percent(self, percent: float) -> None:
        if self.book is None or not self.book.sections:
            return
        target = max(0.0, min(1.0, percent / 100.0)) * self.book.total_words
        total = 0
        for index, section in enumerate(self.book.sections):
            words = max(1, section.words)
            if total + words >= target:
                self.show_section(index, (target - total) / words)
                return
            total += words
        self.show_section(len(self.book.sections) - 1, 1.0)

    def _poll_position(self) -> None:
        if self.book is None or self.current_index < 0 or self._is_app_page():
            return
        self.page.runJavaScript(
            "window.mintScrollInfo && window.mintScrollInfo()", self._on_scroll_info
        )

    def _on_scroll_info(self, value) -> None:
        if self.book is None or self.current_index < 0:
            return
        try:
            ratio = float(value[0])
        except (TypeError, ValueError, IndexError):
            return
        ratio = max(0.0, min(1.0, ratio))
        if abs(ratio - self._scroll_ratio) > 0.0004:
            self._scroll_ratio = ratio
            self.section_positions[self.current_index] = ratio
            self._update_progress_widgets()
            self._update_status()
        if time.monotonic() - self._last_save > 20:
            self._save_position()

    def _on_slider_released(self) -> None:
        if self.book is None:
            return
        self.jump_to_percent(self.progress_slider.value() / 10.0)

    def _update_progress_widgets(self) -> None:
        progress = self._book_progress(self.current_index, self._scroll_ratio)
        if not self.progress_slider.isSliderDown():
            self.progress_slider.blockSignals(True)
            self.progress_slider.setValue(int(progress * 1000))
            self.progress_slider.blockSignals(False)
        self.progress_label.setText(f"{progress * 100:.1f}%")

    def _update_status(self) -> None:
        if self.book is None:
            self.status_book.setText("Belum ada buku dibuka")
            self.status_info.setText("")
            return
        total = len(self.book.sections)
        index = self.current_index if self.current_index >= 0 else 0
        self.status_book.setText(f"{shorten(self.book.title, 60)}  ·  {self.book.format}")
        if self.book.sections:
            remaining = sum(max(1, s.words) for s in self.book.sections[index:])
            remaining -= int(self.book.sections[index].words * self._scroll_ratio)
            speed = max(80, int(self.state.data.get("reading_speed") or 240))
            left = human_minutes(max(0, remaining) / speed * 60)
            self.status_info.setText(f"Bagian {index + 1}/{total}  ·  ~{left} tersisa")

    def _update_actions(self) -> None:
        has_book = self.book is not None
        total = len(self.book.sections) if has_book else 0
        for action in (
            self.act_first,
            self.act_last,
            self.act_goto,
            self.act_find_book,
            self.act_find_page,
            self.act_bookmark_add,
            self.act_bookmark_show,
            self.act_resume,
            self.act_close_book,
        ):
            action.setEnabled(has_book)
        self.act_resume.setEnabled(
            has_book or any(os.path.exists(path) for path in self.state.data["library"])
        )
        self.act_prev.setEnabled(has_book and self.current_index > 0)
        self.act_next.setEnabled(has_book and 0 <= self.current_index < total - 1)
        self.act_back.setEnabled(has_book and bool(self.history))

    # -- daftar isi ---------------------------------------------------------
    def _fill_toc(self) -> None:
        self.toc_tree.clear()
        self._toc_nodes = {}
        if self.book is None:
            return
        stack: list[tuple[int, QTreeWidgetItem]] = []
        for entry in self.book.toc:
            node = QTreeWidgetItem([shorten(entry.title, 110)])
            node.setToolTip(0, entry.title)
            node.setData(0, Qt.ItemDataRole.UserRole, (entry.section, entry.anchor))
            while stack and stack[-1][0] >= entry.level:
                stack.pop()
            if stack:
                stack[-1][1].addChild(node)
            else:
                self.toc_tree.addTopLevelItem(node)
            stack.append((entry.level, node))
            self._toc_nodes.setdefault(entry.section, node)
        if not self.book.is_pdf:
            covered = {entry.section for entry in self.book.toc}
            for index, section in enumerate(self.book.sections):
                if index in covered:
                    continue
                node = QTreeWidgetItem([shorten(section.title, 110)])
                node.setToolTip(0, section.title)
                node.setData(0, Qt.ItemDataRole.UserRole, (index, ""))
                self.toc_tree.addTopLevelItem(node)
                self._toc_nodes.setdefault(index, node)
        if self.current_index >= 0:
            self._select_toc(self.current_index)

    def _select_toc(self, index: int) -> None:
        node = self._toc_nodes.get(index)
        if node is None:
            return
        parent = node.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        self.toc_tree.setCurrentItem(node)
        self.toc_tree.scrollToItem(node)

    def _on_toc_item(self, item: QTreeWidgetItem, _column: int = 0) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        section, anchor = data
        self.show_section(int(section), 0.0, anchor or "")

    # -- pencarian ---------------------------------------------------------
    def focus_search(self) -> None:
        if not self.sidebar.isVisible():
            self.toggle_sidebar()
        self.sidebar.setCurrentIndex(2)
        self.search_input.setFocus()
        self.search_input.selectAll()

    def start_search(self) -> None:
        if self.book is None:
            self.statusBar().showMessage("Buka buku terlebih dahulu.", 2500)
            return
        query = self.search_input.text().strip()
        if not query:
            return
        if self._search is not None:
            try:
                if self._search.isRunning():
                    self._search.cancel()
                    self._search.wait(300)
            except RuntimeError:
                pass
            self._search = None
        self.search_results.clear()
        self._search_section_nodes.clear()
        self._search_query = query
        self.search_status.setText(f"Mencari “{shorten(query, 30)}”…")
        if not self.sidebar.isVisible():
            self.toggle_sidebar()
        self.sidebar.setCurrentIndex(2)
        thread = SearchThread(self.book.sections, query, parent=self)
        thread.hit.connect(self._on_search_hit)
        thread.done.connect(self._on_search_done)
        thread.finished.connect(thread.deleteLater)
        self._search = thread
        thread.start()

    def _on_search_hit(self, section: int, offset: int, snippet: str) -> None:
        if self.book is None:
            return
        section = int(section)
        if not (0 <= section < len(self.book.sections)):
            return
        node = self._search_section_nodes.get(section)
        if node is None:
            node = QTreeWidgetItem([shorten(self.book.sections[section].title, 70)])
            node.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.search_results.addTopLevelItem(node)
            self._search_section_nodes[section] = node
        child = QTreeWidgetItem([shorten(snippet, 120) or "…"])
        child.setData(0, Qt.ItemDataRole.UserRole, (section, int(offset)))
        child.setToolTip(0, snippet)
        node.addChild(child)

    def _on_search_done(self, count: int) -> None:
        self._search = None
        groups = self.search_results.topLevelItemCount()
        if count <= 0:
            self.search_status.setText(f"Tidak ditemukan “{shorten(self._search_query, 30)}”.")
        else:
            self.search_status.setText(f"{count} hasil di {groups} bagian — klik untuk membuka.")
            self.search_results.expandAll()

    def _on_search_item(self, item: QTreeWidgetItem, _column: int = 0) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data or self.book is None:
            return
        section, offset = data
        section = int(section)
        text = self.book.sections[section].text or ""
        ratio = (int(offset) / len(text)) if text else 0.0
        self._pending_find = self._search_query
        self.show_section(section, ratio)
        self.find_bar.setVisible(True)

    # -- pencarian dalam halaman -------------------------------------------
    def show_find_bar(self) -> None:
        self.find_bar.setVisible(True)
        self.find_input.setFocus()
        self.find_input.selectAll()
        if self.find_input.text().strip() and self.book is not None and not self._is_app_page():
            self.find_next(False)

    def hide_find_bar(self) -> None:
        self.find_bar.setVisible(False)
        self.find_count.setText("")
        try:
            self.page.findText("")
        except Exception:
            pass
        self.viewer.setFocus()

    def _on_find_text_changed(self, text: str) -> None:
        if self.book is None or self._is_app_page():
            return
        if text.strip():
            self.page.findText(text)
        else:
            self.page.findText("")
            self.find_count.setText("")

    def find_next(self, backwards: bool = False) -> None:
        if self.book is None or self._is_app_page():
            return
        query = self.find_input.text()
        if not query.strip():
            return
        flags = QWebEnginePage.FindFlag.FindBackward if backwards else QWebEnginePage.FindFlag(0)
        self.page.findText(query, flags)

    def _on_find_finished(self, result) -> None:
        if not self.find_bar.isVisible():
            return
        number = result.numberOfMatches()
        if number <= 0:
            self.find_count.setText("0 hasil")
        else:
            self.find_count.setText(f"{result.activeMatch()}/{number}")

    def _apply_pending_find(self) -> None:
        query = self._pending_find
        self._pending_find = None
        if not query or self.book is None:
            return
        self.find_bar.setVisible(True)
        self.find_input.setText(query)
        self.page.findText(query)

    # -- bookmark -----------------------------------------------------------
    def show_bookmarks_tab(self) -> None:
        if not self.sidebar.isVisible():
            self.toggle_sidebar()
        self.sidebar.setCurrentIndex(1)

    def add_bookmark(self) -> None:
        if self.book is None or self.current_index < 0:
            return
        self._current_ratio_async(self._store_bookmark)

    def _current_ratio_async(self, callback) -> None:
        if self.book is None or self.current_index < 0 or self._is_app_page():
            callback(self._scroll_ratio)
            return

        def handler(value) -> None:
            ratio = self._scroll_ratio
            try:
                ratio = float(value[0])
            except (TypeError, ValueError, IndexError):
                pass
            callback(max(0.0, min(1.0, ratio)))

        self.page.runJavaScript("window.mintScrollInfo && window.mintScrollInfo()", handler)

    def _store_bookmark(self, ratio: float) -> None:
        if self.book is None or self.current_index < 0:
            return
        index = self.current_index
        title = self.book.sections[index].title or f"Bagian {index + 1}"
        progress = self._book_progress(index, ratio)
        entry = self.state.book_entry(self.book.path)
        entry["bookmarks"].insert(
            0,
            {
                "section": index,
                "ratio": round(float(ratio), 4),
                "label": shorten(title, 80),
                "note": "",
                "created": timestamp_now(),
                "progress": round(progress, 4),
            },
        )
        self.state.save()
        self._fill_bookmarks()
        self.show_bookmarks_tab()
        self.statusBar().showMessage(f"Bookmark disimpan di {progress * 100:.1f}%", 2500)

    def _fill_bookmarks(self) -> None:
        self.bookmark_list.clear()
        if self.book is None:
            return
        entry = self.state.book_entry(self.book.path)
        for bookmark in entry.get("bookmarks", []):
            if not isinstance(bookmark, dict):
                continue
            try:
                progress = float(bookmark.get("progress") or 0)
            except (TypeError, ValueError):
                progress = 0.0
            label = bookmark.get("label") or "Bagian"
            note = (bookmark.get("note") or "").strip()
            text = f"{progress * 100:.0f}%  ·  {shorten(label, 70)}"
            if note:
                text += f"\nCatatan: {shorten(note, 90)}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, bookmark)
            self.bookmark_list.addItem(item)

    def _on_bookmark_item(self, item: QListWidgetItem) -> None:
        bookmark = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(bookmark, dict) or self.book is None:
            return
        try:
            section = int(bookmark.get("section") or 0)
            ratio = float(bookmark.get("ratio") or 0.0)
        except (TypeError, ValueError):
            return
        self.show_section(section, ratio)

    def _bookmark_menu(self, position) -> None:
        item = self.bookmark_list.itemAt(position)
        if item is None:
            return
        menu = QMenu(self)
        open_action = menu.addAction("Buka bookmark")
        note_action = menu.addAction("Ubah catatan…")
        menu.addSeparator()
        delete_action = menu.addAction("Hapus bookmark")
        chosen = menu.exec(self.bookmark_list.mapToGlobal(position))
        if chosen is None:
            return
        if chosen is open_action:
            self._on_bookmark_item(item)
        elif chosen is note_action:
            self._edit_bookmark_note(item)
        elif chosen is delete_action:
            self._delete_bookmark(item)

    def _edit_bookmark_note(self, item: QListWidgetItem) -> None:
        bookmark = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(bookmark, dict):
            return
        text, ok = QInputDialog.getMultiLineText(
            self, "Catatan bookmark", "Catatan:", bookmark.get("note") or ""
        )
        if not ok:
            return
        bookmark["note"] = text.strip()
        self.state.save()
        self._fill_bookmarks()

    def _delete_bookmark(self, item: QListWidgetItem) -> None:
        bookmark = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(bookmark, dict) or self.book is None:
            return
        entry = self.state.book_entry(self.book.path)
        try:
            entry["bookmarks"].remove(bookmark)
        except ValueError:
            pass
        self.state.save()
        self._fill_bookmarks()

    # -- bantuan -------------------------------------------------------------
    def show_shortcuts(self) -> None:
        rows = [
            ("Ctrl+O", "Buka buku"),
            ("Ctrl+L", "Perpustakaan"),
            ("Ctrl+W", "Tutup buku"),
            ("PgDown / PgUp", "Bab berikutnya / sebelumnya"),
            ("Spasi", "Gulir satu layar"),
            ("Ctrl+G", "Lompat ke persen tertentu"),
            ("Ctrl+F", "Cari di halaman (tekstual)"),
            ("Ctrl+Shift+F", "Cari di seluruh buku"),
            ("Ctrl+D", "Tambah bookmark"),
            ("Ctrl+B", "Daftar bookmark"),
            ("Ctrl+= / Ctrl+-", "Perbesar / perkecil teks"),
            ("Ctrl+0", "Ukuran teks normal"),
            ("Ctrl+T", "Ganti tema"),
            ("F9", "Sembunyikan / tampilkan panel samping"),
            ("F11", "Layar penuh"),
            ("Ctrl+,", "Pengaturan tampilan"),
            ("Alt+← / Alt+↑", "Kembali ke lokasi sebelumnya"),
        ]
        body = "".join(
            f'<tr><td style="padding:2px 14px 2px 0; white-space:nowrap;"><b>{key}</b></td>'
            f"<td>{description}</td></tr>"
            for key, description in rows
        )
        box = QMessageBox(self)
        box.setWindowTitle("Pintasan Keyboard")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(f"<table>{body}</table>")
        box.exec()

    def show_about(self) -> None:
        def status(module) -> str:
            return "tersedia" if module is not None else "belum terpasang"

        text = (
            f"<h3>{APP_NAME} {APP_VERSION}</h3>"
            "<p>Pembaca buku elektronik ringan berbasis PyQt6 + QtWebEngine.</p>"
            "<p><b>Format:</b> EPUB, MOBI/AZW/AZW3, FB2/FBZ, PDF, CBZ/CBR/CB7/CBT, "
            "TXT, Markdown, HTML, DOCX.</p>"
            f"<p><b>Mesin PDF:</b> {html_lib.escape(pdf_engine_label())}</p>"
            "<p><b>Modul opsional:</b><br>"
            f"EbookLib (EPUB): {status(epub)}<br>"
            f"mobi (Kindle KF8): {status(mobi_unpack)}<br>"
            f"rarfile (CBR/CB7): {status(rarfile)}<br>"
            f"Markdown: {status(markdown_lib)}<br>"
            f"chardet (deteksi encoding): {status(chardet)}</p>"
            "<p style='color:#888;'>Posisi baca, bookmark, dan perpustakaan disimpan di "
            f"<code>{STATE_FILE}</code></p>"
        )
        box = QMessageBox(self)
        box.setWindowTitle("Tentang " + APP_NAME)
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(text)
        box.exec()

    # -- seret & lepas, tutup ------------------------------------------------
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile() and is_supported_file(url.toLocalFile()):
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and is_supported_file(path):
                self.open_path(path)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def closeEvent(self, event) -> None:
        try:
            self._save_position()
        except Exception:
            traceback.print_exc()
        sizes = self.splitter.sizes()
        if sizes:
            self.state.data["splitter"] = sizes
            if self.sidebar.isVisible():
                self.state.data["sidebar_width"] = sizes[0]
        self.state.data["sidebar_visible"] = self.sidebar.isVisible()
        try:
            geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.state.data["window_geometry"] = geometry
        except Exception:
            pass
        self.state.save()
        if self._search is not None:
            try:
                self._search.cancel()
                self._search.wait(500)
            except RuntimeError:
                pass
        if self._loader is not None:
            try:
                self._loader.wait(1500)
            except RuntimeError:
                pass
        self._close_book(save=False)
        event.accept()


# ---------------------------------------------------------------------------
# Dialog pengaturan
# ---------------------------------------------------------------------------


class SettingsDialog(QDialog):
    def __init__(self, window: MintWindow):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Pengaturan Tampilan")
        self.setMinimumWidth(400)
        data = window.state.data

        layout = QFormLayout(self)
        layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.theme = QComboBox(self)
        for key in THEME_ORDER:
            self.theme.addItem(THEMES[key]["label"], key)
        self.theme.setCurrentIndex(max(0, THEME_ORDER.index(data.get("theme", "light"))))

        self.font = QComboBox(self)
        for key, label in FONT_LABELS.items():
            self.font.addItem(label, key)
        self.font.setCurrentIndex(max(0, list(FONT_LABELS).index(data.get("font_family", "serif"))))

        self.size = QSpinBox(self)
        self.size.setRange(12, 42)
        self.size.setSuffix(" px")
        self.size.setValue(int(data.get("font_size") or 18))

        self.line_height = QComboBox(self)
        for label, value in (("Rapat", 1.4), ("Nyaman", 1.6), ("Normal", 1.75), ("Lega", 1.95), ("Sangat lega", 2.2)):
            self.line_height.addItem(f"{label} ({value})", value)
        current_lh = float(data.get("line_height") or 1.7)
        best = min(range(self.line_height.count()), key=lambda i: abs(float(self.line_height.itemData(i)) - current_lh))
        self.line_height.setCurrentIndex(best)

        self.width = QComboBox(self)
        for label, value in WIDTH_PRESETS:
            self.width.addItem(label, value)
        current_width = int(data.get("max_width") or 760)
        best = min(range(self.width.count()), key=lambda i: abs(int(self.width.itemData(i)) - current_width))
        self.width.setCurrentIndex(best)

        self.justify = QCheckBox("Rata kanan-kiri", self)
        self.justify.setChecked(bool(data.get("justify")))
        self.dim = QCheckBox("Redupkan gambar pada tema gelap", self)
        self.dim.setChecked(bool(data.get("dim_images")))

        self.speed = QSpinBox(self)
        self.speed.setRange(80, 800)
        self.speed.setSingleStep(10)
        self.speed.setSuffix(" kata/menit")
        self.speed.setValue(int(data.get("reading_speed") or 240))

        self.auto = QComboBox(self)
        for label, delay in AUTO_SCROLL_CHOICES:
            self.auto.addItem(label, delay)
        current_delay = int(data.get("auto_scroll_ms") or 0)
        best = min(range(self.auto.count()), key=lambda i: abs(int(self.auto.itemData(i)) - current_delay))
        self.auto.setCurrentIndex(best)

        layout.addRow("Tema", self.theme)
        layout.addRow("Jenis huruf", self.font)
        layout.addRow("Ukuran teks", self.size)
        layout.addRow("Jarak baris", self.line_height)
        layout.addRow("Lebar kolom", self.width)
        layout.addRow("", self.justify)
        layout.addRow("", self.dim)
        layout.addRow("Kecepatan baca", self.speed)
        layout.addRow("Gulir otomatis", self.auto)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.RestoreDefaults | QDialogButtonBox.StandardButton.Close, self)
        buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self._reset)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        for widget, signal in (
            (self.theme, self.theme.currentIndexChanged),
            (self.font, self.font.currentIndexChanged),
            (self.size, self.size.valueChanged),
            (self.line_height, self.line_height.currentIndexChanged),
            (self.width, self.width.currentIndexChanged),
            (self.justify, self.justify.toggled),
            (self.dim, self.dim.toggled),
            (self.speed, self.speed.valueChanged),
            (self.auto, self.auto.currentIndexChanged),
        ):
            signal.connect(self._sync)

    def _sync(self, *_args) -> None:
        data = self.window.state.data
        data["theme"] = self.theme.currentData()
        data["font_family"] = self.font.currentData()
        data["font_size"] = int(self.size.value())
        data["line_height"] = float(self.line_height.currentData())
        data["max_width"] = int(self.width.currentData())
        data["justify"] = self.justify.isChecked()
        data["dim_images"] = self.dim.isChecked()
        data["reading_speed"] = int(self.speed.value())
        data["auto_scroll_ms"] = int(self.auto.currentData())
        self.window.state.save()
        for key, action in self.window._theme_actions.items():
            action.setChecked(key == data["theme"])
        for key, action in self.window._font_actions.items():
            action.setChecked(key == data["font_family"])
        for action, delay in self.window._autoscroll_actions.items():
            action.setChecked(delay == data["auto_scroll_ms"])
        self.window.apply_preferences()
        if self.window._is_app_page():
            self.window.show_welcome()

    def _reset(self) -> None:
        data = self.window.state.data
        data.update(
            {
                "theme": DEFAULT_STATE["theme"],
                "font_family": DEFAULT_STATE["font_family"],
                "font_size": DEFAULT_STATE["font_size"],
                "line_height": DEFAULT_STATE["line_height"],
                "max_width": DEFAULT_STATE["max_width"],
                "justify": DEFAULT_STATE["justify"],
                "dim_images": DEFAULT_STATE["dim_images"],
                "reading_speed": DEFAULT_STATE["reading_speed"],
                "auto_scroll_ms": DEFAULT_STATE["auto_scroll_ms"],
            }
        )
        self.theme.setCurrentIndex(THEME_ORDER.index(data["theme"]))
        self.font.setCurrentIndex(list(FONT_LABELS).index(data["font_family"]))
        self.size.setValue(int(data["font_size"]))
        self.line_height.setCurrentIndex(
            min(range(self.line_height.count()), key=lambda i: abs(float(self.line_height.itemData(i)) - float(data["line_height"])))
        )
        self.width.setCurrentIndex(
            min(range(self.width.count()), key=lambda i: abs(int(self.width.itemData(i)) - int(data["max_width"])))
        )
        self.justify.setChecked(bool(data["justify"]))
        self.dim.setChecked(bool(data["dim_images"]))
        self.speed.setValue(int(data["reading_speed"]))
        self.auto.setCurrentIndex(
            min(range(self.auto.count()), key=lambda i: abs(int(self.auto.itemData(i)) - int(data["auto_scroll_ms"])))
        )
        self._sync()


# ---------------------------------------------------------------------------
# Titik masuk
# ---------------------------------------------------------------------------


def main() -> int:
    register_url_scheme()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("Mint")
    try:
        app.setDesktopFileName(APP_ID)
    except AttributeError:
        pass
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    window = MintWindow()
    window.show()
    for candidate in sys.argv[1:]:
        if candidate.startswith("-"):
            continue
        if os.path.isfile(candidate):
            QTimer.singleShot(150, lambda path=candidate: window.open_path(path))
            break
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
