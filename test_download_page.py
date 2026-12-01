"""Ujian halaman muat turun selepas bayaran (`/muat-turun/<token>`).

Jalankan dari folder website:

    python -m pytest test_download_page.py -q

Halaman ini ialah perkara PERTAMA yang pelanggan berbayar nampak. Versi lama
menunjuk ke Google Drive dan menyebut "Request access" — pembunuh
kepercayaan untuk produk RM99. Ujian ini mengunci kontrak baharu:

1. Tiada pautan Google Drive mentah yang dipaparkan sebagai arahan.
2. Tiada ayat "Request access".
3. Pautan http(s) biasa (blob/ CDN) diterima, bukan hanya Drive.
4. Butang bantuan WhatsApp membawa kod rujukan.
5. Timeline "Apa berlaku seterusnya" hadir supaya pelanggan tahu bila
   kunci lesen sampai.
"""
from __future__ import annotations

import datetime
import unittest
from unittest.mock import patch

import psycopg2

import app as website

_FUTURE = datetime.datetime(2030, 1, 1, tzinfo=datetime.timezone.utc)


class _Cursor:
    """Kursor tiruan: panggilan pertama token, kedua butiran produk."""

    def __init__(self, delivery_url, tokens=None):
        self.delivery_url = delivery_url
        self.tokens = tokens
        self.calls = 0

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, _sql, _params=None):
        self.calls += 1

    def fetchone(self):
        if self.calls == 1:
            if self.tokens is None:
                self.tokens = ('ORD-2026-0042', 7, 'ali@example.com', _FUTURE,
                               None, None)
            return self.tokens
        return ('Architech Scraper', self.delivery_url)


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def cursor(self):
        return self._cursor


class DownloadPageTests(unittest.TestCase):
    """Laluan pautan http(s) biasa dan pelbagai keadaan ralat."""

    def setUp(self):
        self.client = website.app.test_client()
        self.token = 'a' * 32

    def _get(self, delivery_url, tokens=None):
        cursor = _Cursor(delivery_url, tokens)
        with patch.object(website, '_marketplace_db_url',
                          return_value='postgres://x'), \
             patch.object(psycopg2, 'connect',
                          return_value=_Connection(cursor)):
            return self.client.get(f'/muat-turun/{self.token}')

    def test_url_http_biasa_diterima(self):
        """Blob Vercel / CDN — bukan hanya Google Drive."""
        response = self._get('https://blob.vercel-storage.com/scraper.zip')
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn('https://blob.vercel-storage.com/scraper.zip', body)

    def test_tiada_arahan_request_access(self):
        body = self._get('https://example.com/x.zip').get_data(as_text=True)
        # Teks yang bermasalah dalam versi lama: pelanggan berbayar diminta
        # "minta akses" melalui Google Drive. Ayat baharu menyebut frasa itu
        # HANYA untuk memberitahu supaya TIDAK berbuat demikian, jadi kita
        # semak ketiadaan arahan Drive, bukan ketiadaan frasa.
        self.assertNotIn('Fail dibuka melalui Google Drive', body)
        self.assertNotIn('sila hubungi kami — jangan minta akses terus', body)

    def test_tiada_google_drive_sebagai_pautan_utama(self):
        body = self._get('https://example.com/x.zip').get_data(as_text=True)
        self.assertNotIn('drive.google.com', body)

    def test_pautan_drive_lama_masih_berfungsi(self):
        """Produk sedia ada menggunakan pautan Drive — jangan pecahkan."""
        response = self._get(
            'https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWxYz012345/view')
        self.assertEqual(response.status_code, 200)
        self.assertIn('drive.google.com', response.get_data(as_text=True))

    def test_butang_bantuan_membawa_rujukan(self):
        body = self._get('https://example.com/x.zip').get_data(as_text=True)
        self.assertIn('wa.me/', body)
        # Mesej WhatsApp mesti menyebut kod rujukan supaya admin tidak
        # perlu bertanya soalan pertama.
        self.assertIn('ORD-2026-0042', body)

    def test_mesej_sokongan_mula_dengan_bantuan_pesanan(self):
        """Bot WhatsApp hanya mengenal pasti kes selepas bayar jika mesej
        bermula "BANTUAN PESANAN <rujukan>". Tanpa awalan ini, pelanggan
        berbayar menerima jawapan senarai harga."""
        body = self._get('https://example.com/x.zip').get_data(as_text=True)
        # Mesej di-URL-encode dalam href; ruang jadi %20 atau +.
        self.assertTrue(
            'BANTUAN%20PESANAN%20ORD-2026-0042' in body
            or 'BANTUAN+PESANAN+ORD-2026-0042' in body,
            'mesej WhatsApp mesti mula dengan BANTUAN PESANAN <rujukan>')

    def test_e_mel_sokongan_ialah_butang_utama(self):
        """Selepas bayar, e-mel mesti saluran utama (manusia), bukan bot."""
        body = self._get('https://example.com/x.zip').get_data(as_text=True)
        self.assertIn('mailto:support@architechsystems.my', body)
        # Subjek e-mel membawa rujukan supaya admin terus tahu pesanan.
        self.assertIn('BANTUAN%20PESANAN', body)

    def test_e_mel_dahulu_dalam_susunan(self):
        """Dalam blok bantuan, butang e-mel mesti muncul SEBELUM WhatsApp."""
        body = self._get('https://example.com/x.zip').get_data(as_text=True)
        # Hadkan carian kepada blok bantuan sahaja — `base.html` (footer) juga
        # mengandungi pautan wa.me dan akan mengelirukan perbandingan.
        start = body.index('Trouble installing?')
        block = body[start:start + 2500]
        self.assertLess(block.index('mailto:support@'), block.index('wa.me/'))

    def test_timeline_dipaparkan(self):
        body = self._get('https://example.com/x.zip').get_data(as_text=True)
        for text in ('Apa berlaku seterusnya', 'Bayaran disahkan',
                     'Masukkan kunci'):
            self.assertIn(text, body, f"teks hilang: {text}")

    def test_e_mel_pembeli_dipaparkan(self):
        body = self._get('https://example.com/x.zip').get_data(as_text=True)
        self.assertIn('ali@example.com', body)

    def test_pautan_tidak_sah_ditolak(self):
        response = self._get('bukan-pautan-langsung')
        self.assertEqual(response.status_code, 500)

    def test_token_tidak_sah_ditolak(self):
        client = website.app.test_client()
        response = client.get('/muat-turun/pendek')
        self.assertEqual(response.status_code, 404)

    def test_token_luput_ditolak(self):
        luput = ('ORD-2026-0042', 7, 'ali@example.com',
                 datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc),
                 None, None)
        response = self._get('https://example.com/x.zip', tokens=luput)
        self.assertEqual(response.status_code, 410)


if __name__ == '__main__':
    unittest.main()
