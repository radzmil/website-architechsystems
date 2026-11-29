# Architech Scraper di Website — Panduan Subsistem

Halaman jualan Architech Scraper di website Architech Systems.

---

## Apa yang dibina

| Route | Kaedah | Fungsi |
|---|---|---|
| `/scraper` | GET | Halaman jualan: hero, perbandingan, langkah, ciri, persona, harga, borang, muat turun, FAQ |
| `/scraper/subscribe` | POST | Hantar permintaan langganan → redirect ke WhatsApp |

Fail:

| Fail | Peranan |
|---|---|
| `templates/scraper.html` | Template halaman (dwibahasa `data-ms` / `data-en`) |
| `app.py` — `scraper()` | Data pakej + render |
| `app.py` — `scraper_subscribe()` | Validasi + redirect WhatsApp |
| `templates/base.html` | Pautan nav (desktop + mobile) |
| `test_scraper_page.py` | 25 ujian (seksyen, borang, muat turun) |
| `../architech-scraper/COPYWRITING.md` | Bahan copywriting & iklan |

---

## Ciri halaman

1. **Hero** — tajuk, ringkasan, butang muat turun, contoh output CSV
2. **Perbandingan** — jadual "Cara Lama vs Architech Scraper"
3. **Empat Langkah** — kata kunci -> mula -> semak log -> simpan CSV
4. **Ciri Utama** — 6 kad
5. **Untuk Siapa** — 6 persona
6. **Harga** — 4 kad pakej (Percubaan / Personal / Business / Agensi)
7. **Borang Daftar Minat** — nama, telefon, e-mel, pakej -> WhatsApp
8. **Video Demo** (`#demo`) — hanya jika `SCRAPER_DEMO_VIDEO_URL` ditetapkan
9. **Muat Turun** — butang ZIP + nota antivirus/SmartScreen
10. **FAQ** — 8 soalan
11. **Dwibahasa** — BM/EN mengikut togol bahasa sedia ada

### Pemilih pakej automatik

Setiap kad harga ada `data-package="personal"` dan pautan `#langgan`.
Skrip kecil di hujung templat mengisi `<select name="package">` dalam borang
apabila pengguna klik butang pakej — jadi mereka tidak perlu pilih dua kali.

---

## Video demo

Sama seperti Arrestruct — tetapkan `SCRAPER_DEMO_VIDEO_URL`:

| Bentuk | Contoh |
|---|---|
| YouTube | `https://youtu.be/XXXXXXXXXXX` |
| Vimeo | `https://vimeo.com/123456789` |
| Google Drive | `https://drive.google.com/file/d/<ID>/view` |
| Fail terus | `https://.../scraper-demo.mp4` |

Jika kosong atau tidak sah, seksyen video tidak dipaparkan dan halaman

---

## Pemboleh ubah persekitaran

Tetapkan dalam **Vercel → Project → Settings → Environment Variables**:

| Nama | Wajib | Lalai | Contoh |
|---|---|---|---|
| `SCRAPER_DOWNLOAD_URL` | Ya (untuk butang aktif) | kosong | `https://github.com/.../ArchitechScraper-Windows.zip` |
| `SCRAPER_WHATSAPP` | Tidak | `60183172114` | `60183172114` |
| `SCRAPER_VERSION` | Tidak | `1.0.0` | `1.0.0` |
| `SCRAPER_SIZE_MB` | Tidak | `78` | `78` |
| `SCRAPER_PRICE_FIRST_YEAR` | Tidak | `99` | `99` |
| `SCRAPER_PRICE_RENEWAL` | Tidak | `149` | `149` |
| `SCRAPER_DEMO_VIDEO_URL` | Tidak | kosong | `https://youtu.be/XXXX` |

Jika `SCRAPER_DOWNLOAD_URL` kosong, halaman papar **"Download coming soon"**
— tidak rosak, hanya belum aktif.

---

## Harga — satu pakej sahaja

| | Harga |
|---|---|
| Tahun pertama | **RM99** |
| Renew (tahun ke-2 dan seterusnya) | **RM149** |
| Percubaan | Percuma 14 hari |
| Had PC | 1 (boleh dipindah dengan reset) |
| Carian harian | Tanpa had |

Satu pakej dipilih dengan sengaja:

- **Keputusan beli lebih mudah** — tiada perbandingan tiga lajur.
- **Kurang soalan WhatsApp** — tiada "beza Personal dengan Business?"
- **Jualan berulang jelas** — RM99 masuk, RM149 renew setiap tahun.

Borangan hanya ada satu ringkasan harga, bukan dropdown. Medan
`<input type="hidden" name="package" value="standard">` dikekalkan supaya
mesej WhatsApp membawa nama pakej yang betul.

---

## Di mana letak ZIP — JANGAN dalam repo

`ArchitechScraper-Windows.zip` ialah **~78 MB**. Vercel had deployment **50 MB**.
Jangan simpan ZIP dalam repo.

**Gunakan GitHub Releases:**

1. Cipta repo **Public** baharu: `architech-scraper-releases`
2. Pergi ke **Releases** → **Draft a new release**
3. Tag: `v1.0.0`, Tajuk: `Architech Scraper 1.0.0`
4. Muat naik `dist/ArchitechScraper-Windows.zip` sebagai asset
5. **Publish release**
6. Klik kanan asset → **Copy link address**

URL akan berbentuk:

```
https://github.com/<user>/architech-scraper-releases/releases/download/v1.0.0/ArchitechScraper-Windows.zip
```

Tampal URL itu ke `SCRAPER_DOWNLOAD_URL` dalam Vercel.

> **Nota:** Jika repo Private, pautan muat turun memerlukan log masuk GitHub.
> Untuk muat turun awam, jadikan repo **Public** — simpan hanya ZIP di situ,
> bukan kod sumber.

---

## Bagaimana aliran jualan berfungsi

```
Pengunjung buka architechsystems.my/scraper
        |
        v
Klik "Muat Turun (Percubaan 14 Hari)" -> muat turun ZIP
        |
        v
Ekstrak, buka .exe, klik "Pasang Pelayar" (sekali)
        |
        v
Klik "CUBA PERCUMA 14 HARI" -> app berjalan tanpa kunci
        |
        v
Percubaan tamat / mahu naik taraf
        |
        v
Klik "Pilih Business" -> borang terisi pakej
        |
        v
Isi nama/telefon/e-mel -> "Hantar melalui WhatsApp"
        |
        v
WhatsApp terbuka dengan mesej sedia tulis
        |
        v
Anda terima mesej -> Admin-Panel Workspace 07
 -> jana kunci lesen -> hantar kepada pelanggan
        |
        v
Pelanggan masukkan kunci dalam .exe -> aktif
```

**Tiada gerbang pembayaran.** Pelanggan bayar melalui pindahan bank / DuitNow
dan anda sahkan secara manual.


---

## Ujian

```powershell
cd "D:\Architech Systems\website architech laboratory"
python -m pytest test_scraper_page.py -q
```

Ujian merangkumi:

- Halaman 200 dan semua 9 seksyen hadir
- 4 kad pakej dengan `data-package` unik
- Penanda "MOST POPULAR" dan "FREE"
- Dwibahasa (`data-en` hadir)
- Pautan nav di halaman utama
- Borang tolak nama/telefon/e-mel tidak sah
- Borang berjaya -> redirect `https://wa.me/...`
- Frasa produk betul mengikut pakej (`architech scraper business`)
- Pakej tidak sah -> fallback ke `personal`
- Butang muat turun aktif vs "coming soon"

---

## Senarai semak sebelum go-live

- [ ] Muat naik ZIP ke GitHub Releases
- [ ] Tetapkan `SCRAPER_DOWNLOAD_URL` dalam Vercel
- [ ] Tetapkan harga (`SCRAPER_PRICE_PERSONAL`, `BUSINESS`, `AGENCY`)
- [ ] Sahkan `SCRAPER_WHATSAPP` betul
- [ ] Rekod video demo dan tetapkan `SCRAPER_DEMO_VIDEO_URL`
- [ ] Deploy dan buka `https://architechsystems.my/scraper`
- [ ] Uji butang muat turun (ZIP benar-benar dimuat turun)
- [ ] Uji borang (WhatsApp terbuka dengan mesej betul)
- [ ] Jana satu lesen ujian di Admin-Panel dan aktifkan melalui `.exe`
- [ ] Padam lesen ujian selepas sahkan

---

## Perbezaan dengan halaman Arrestruct

| | Arrestruct | Architech Scraper |
|---|---|---|
| Fail | `.exe` (onefile, 36 MB) | `.zip` (foldered, 78 MB) |
| Bagaimana ia berjalan | Terus selepas muat turun | Ekstrak dahulu |
| Percubaan | Pakej `trial` dalam `.exe` | Butang "Cuba Percuma 14 Hari" dalam app |
| Kunci lesen | `ARR-XXXX-XXXX-XXXX` | `SCR-XXXX-XXXX-XXXX` |
| Pakej | 3 (trial, personal, business) | 4 (+agensi) |
| Warna aksen | Indigo | Emerald |
| Cooldown | — | 60 minit antara carian |

berfungsi seperti biasa.
