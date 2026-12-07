<div align="center">

<img src="icon.png" width="128" alt="Mint Reader">

# Mint Reader

**Pembaca eBook serbaguna untuk Linux** — PyQt6 + QtWebEngine, satu berkas Python.

EPUB · PDF · MOBI/AZW3 · FB2 · CBZ/CBR/CBT · TXT · Markdown · HTML · DOCX

[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![PyQt6](https://img.shields.io/badge/PyQt6-6.4%2B-green)](https://pypi.org/project/PyQt6/)
[![License](https://img.shields.io/badge/license-MIT-brightgreen)](LICENSE)

</div>

---

## ✨ Fitur

### Format yang dibuka langsung

| Format | Ekstensi | Mesin |
|---|---|---|
| EPUB | `.epub` | native, EPUB2/EPUB3 (NCX & nav) |
| Kindle | `.mobi` `.azw` `.azw3` `.prc` | parser bawaan MOBI6 + paket `mobi`/Calibre |
| FictionBook | `.fb2` `.fbz` `.fb2.zip` | parser bawaan, termasuk gambar inline |
| PDF | `.pdf` | PyMuPDF → Poppler → Ghostscript |
| Komik | `.cbz` `.cbr` `.cb7` `.cbt` | arsip gambar, dibaca per halaman |
| Teks | `.txt` `.md` `.markdown` | teks polos + Markdown |
| Web | `.html` `.htm` `.xhtml` | halaman lokal beserta asetnya |
| Word | `.docx` | dokumen dengan judul & gambar |

### Pengalaman membaca

- **Perpustakaan + riwayat** dengan sampul, progres, dan lanjut-baca satu klik
- **Posisi baca tersimpan per buku** (bagian + rasio gulir), melanjutkan otomatis
- **Daftar isi bertingkat** dengan anchor, plus **pencarian seluruh buku**
- **Pencarian di halaman** dan **lompat ke persen** tertentu
- **Riwayat navigasi**, **bookmark bernote**, dan **tema** (terang, gelap, sepia, malam)
- **Pengaturan tampilan**: keluarga font, ukuran, spasi baris, lebar kolom, rata teks
- Gambar redup, **gulir otomatis**, **layar penuh**, **tarik-lepas berkas**
- **Pintasan keyboard** lengkap + panel bantuan (`F1`)
- Pengaturan dan posisi terakhir disimpan di `~/.config/mint-reader/`

### Khusus PDF

Halaman dirender PyMuPDF bila ada, atau **poppler-utils / Ghostscript** bila tidak —
jadi PDF tetap terbuka tanpa paket Python tambahan. Ukuran halaman mengikuti ukuran
huruf (zoom), dan teksnya tetap bisa **dicari, dipilih, dan disalin** lewat lapisan
teks tak terlihat di atas gambar.

---

## 🚀 Menjalankan

```bash
git clone https://github.com/wdb-down/mint-reader.git
cd mint-reader

# dependensi inti
pip install -r requirements.txt
# atau
pip install PyQt6 PyQt6-WebEngine EbookLib beautifulsoup4 lxml chardet

python3 mint_epub_reader.py
python3 mint_epub_reader.py buku.epub
```

Paket opsional yang menambah format/fitur:

```bash
pip install pymupdf       # PDF paling cepat (tanpa ini pakai poppler / ghostscript)
pip install mobi          # MOBI/AZW3 lewat KindleUnpack
pip install markdown      # berkas Markdown
pip install rarfile       # CBR (butuh unrar atau bsdtar di sistem)
```

Calibre (`ebook-convert`) juga dipakai sebagai cadangan untuk MOBI/AZW3.
Berkas yang butuh modul opsional tetap bisa dibuka, lengkap dengan petunjuk pemasangan.

---

## 📦 Build &amp; Install

### Build mandiri dengan Nuitka

```bash
./build.sh          # hasil: dist/mint-reader/mint-reader
./build.sh --check  # hanya cek prasyarat & tampilkan perintah Nuitka
```

`build.sh` memasang dependensi kompilasi bila perlu (`gcc`, `patchelf`, `ccache`),
membuat `venv_build`, mengompilasi dengan Nuitka `--standalone`, lalu membundel
QtWebEngine (`resources`, `qtwebengine_locales`, `QtWebEngineProcess`) sehingga
hasilnya tidak butuh Python maupun PyQt6 di komputer tujuan.

### Pasang ke sistem

```bash
sudo ./install.sh              # pasang (build otomatis bila dist/ belum ada)
sudo ./install.sh --uninstall  # copot aplikasi
```

Installer memasang ke `/opt/mint-reader`, membuat symlink `/usr/local/bin/mint-reader`,
entri menu aplikasi (MIME: epub, pdf, mobi, azw, fb2, cbz, cbr, markdown, docx), dan
ikon hicolor 16–512 px. Data pustaka di `~/.config/mint-reader` tidak dihapus saat copot.

---

## ⌨️ Pintasan

| Tombol | Aksi |
|---|---|
| `Ctrl+O` | Buka buku |
| `Ctrl+L` | Perpustakaan |
| `Ctrl+W` | Tutup buku |
| `PgDown` / `PgUp` | Bab berikutnya / sebelumnya |
| `Spasi` | Gulir satu layar |
| `Ctrl+G` | Lompat ke persen tertentu |
| `Ctrl+F` | Cari di halaman |
| `Ctrl+Shift+F` | Cari di seluruh buku |
| `Ctrl+D` | Tambah bookmark |
| `Ctrl+B` | Daftar bookmark |
| `Ctrl+=` / `Ctrl+-` | Perbesar / perkecil teks |
| `Ctrl+0` | Ukuran teks normal |
| `Ctrl+T` | Ganti tema |
| `F9` | Sembunyikan / tampilkan panel samping |
| `F11` | Layar penuh |
| `Ctrl+,` | Pengaturan tampilan |
| `Alt+←` / `Alt+↑` | Kembali ke lokasi sebelumnya |
| `F1` | Pintasan keyboard |

---

## 🗂️ Struktur

```
mint_epub_reader.py   aplikasi (single-file)
build.sh              kompilasi Nuitka standalone
install.sh            pasang / copot ke sistem
icon.png              ikon 512 px
icons/                ikon hicolor 16–512 px
requirements.txt      dependensi inti
```

---

## 📄 Lisensi

MIT © [wdb-down](https://github.com/wdb-down)

