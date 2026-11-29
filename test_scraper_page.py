"""Ujian halaman jualan Architech Scraper (`/scraper`).

Jalankan dari folder website:

    python -m pytest test_scraper_page.py -q
"""
import unittest
from unittest.mock import patch
from urllib.parse import unquote_plus

from app import app


class ScraperPageTests(unittest.TestCase):
    """Halaman `/scraper` memaparkan semua seksyen jualan."""

    def setUp(self):
        self.client = app.test_client()
        self.html = None

    def _page(self):
        if self.html is None:
            self.html = self.client.get('/scraper').get_data(as_text=True)
        return self.html

    def test_halaman_memaparkan_200(self):
        self.assertEqual(self.client.get('/scraper').status_code, 200)

    def test_hero_hadir(self):
        self.assertIn('Cari 50 Nombor Perniagaan', self._page())

    def test_jadual_perbandingan_hadir(self):
        html = self._page()
        self.assertIn('Cara Lama vs Architech Scraper', html)
        self.assertIn('20 minit untuk 50 prospek', html)

    def test_empat_langkah_hadir(self):
        html = self._page()
        self.assertIn('Empat Langkah Mudah', html)
        self.assertIn('Masukkan kata kunci', html)
        self.assertIn('Simpan CSV', html)

    def test_ciri_hadir(self):
        html = self._page()
        self.assertIn('Apa Yang Anda Dapat', html)
        self.assertIn('Eksport CSV', html)

    def test_persona_hadir(self):
        self.assertIn('Siapa Yang Guna Architech Scraper', self._page())

    def test_satu_pakej_sahaja(self):
        """Satu pakej — medan `data-package` muncul sekali sahaja."""
        self.assertEqual(self._page().count('data-package='), 1)

    def test_harga_tahun_pertama_dipaparkan(self):
        self.assertIn('RM99', self._page())

    def test_harga_renew_dipaparkan(self):
        html = self._page()
        self.assertIn('RM149', html)
        self.assertIn('/year to renew', html)

    def test_penanda_satu_pakej(self):
        self.assertIn('THE ONLY PLAN', self._page())

    def test_percubaan_disebut(self):
        html = self._page()
        self.assertIn('free 14-day trial', html.lower())
        self.assertIn('14 days', html.lower())

    def test_borang_langganan_hadir(self):
        html = self._page()
        self.assertIn('Daftar Minat', html)
        self.assertIn('/scraper/subscribe', html)

    def test_seksyen_muat_turun_hadir(self):
        html = self._page()
        self.assertIn('Muat Turun Architech Scraper', html)
        self.assertIn('bukan virus', html)

    def test_faq_hadir(self):
        html = self._page()
        self.assertIn('Soalan Lazim', html)
        self.assertIn('Adakah ini sah digunakan?', html)

    def test_dwibahasa(self):
        """Setiap teks utama mesti ada versi Inggeris (`data-en`)."""
        html = self._page()
        self.assertIn('data-en="Find 50 Business Numbers in 20 Minutes"', html)
        self.assertIn('data-en="One Plan. All Features."', html)

    def test_pautan_nav_hadir(self):
        self.assertIn('href="/scraper"',
                      self.client.get('/').get_data(as_text=True))

    def test_pautan_pilih_pakej(self):
        """Butang kad harga membawa `data-package` untuk borang."""
        self.assertIn('data-package="standard"', self._page())


class ScraperSubscribeTests(unittest.TestCase):
    """Borang langganan menghantar mesej WhatsApp yang betul."""

    def setUp(self):
        self.client = app.test_client()

    def _location(self, response):
        return unquote_plus(response.headers.get('Location', ''))

    def test_hantar_sah_redirect_ke_whatsapp(self):
        response = self.client.post('/scraper/subscribe', data={
            'name': 'Ahmad bin Ali', 'phone': '0123456789',
            'email': 'ahmad@contoh.my'})
        self.assertEqual(response.status_code, 303)
        location = self._location(response)
        self.assertIn('wa.me/', location)
        self.assertIn('architech scraper', location)
        self.assertIn('Ahmad bin Ali', location)

    def test_harga_dalam_mesej_whatsapp(self):
        response = self.client.post('/scraper/subscribe', data={
            'name': 'Test User', 'phone': '0123456789'})
        location = self._location(response)
        self.assertIn('RM99', location)
        self.assertIn('RM149', location)

    def test_pakej_tidak_bergantung_input_borang(self):
        """Hanya satu pakej — nilai palsu dalam borang diabaikan."""
        response = self.client.post('/scraper/subscribe', data={
            'name': 'Test User', 'phone': '0123456789',
            'package': 'agency'})
        self.assertIn('architech scraper', self._location(response))

    def test_nama_pendek_ditolak(self):
        response = self.client.post('/scraper/subscribe', data={
            'name': 'A', 'phone': '0123456789', 'package': 'personal'})
        self.assertEqual(response.status_code, 302)
        self.assertIn('#harga', response.headers.get('Location', ''))

    def test_telefon_pendek_ditolak(self):
        response = self.client.post('/scraper/subscribe', data={
            'name': 'Test User', 'phone': '123', 'package': 'personal'})
        self.assertIn('#harga', response.headers.get('Location', ''))

    def test_e_mel_salah_ditolak(self):
        response = self.client.post('/scraper/subscribe', data={
            'name': 'Test User', 'phone': '0123456789',
            'email': 'bukan-emel', 'package': 'personal'})
        self.assertIn('#harga', response.headers.get('Location', ''))

    def test_pakej_palsu_diabaikan(self):
        """Hanya satu pakej — nilai palsu dalam borang tidak mengubah mesej."""
        response = self.client.post('/scraper/subscribe', data={
            'name': 'Test User', 'phone': '0123456789', 'package': 'hack'})
        location = self._location(response)
        self.assertIn('architech scraper', location)
        self.assertNotIn('hack', location)

    def test_e_mel_kosong_dibenarkan(self):
        """E-mel adalah pilihan — hanya nama dan telefon wajib."""
        response = self.client.post('/scraper/subscribe', data={
            'name': 'Test User', 'phone': '0123456789', 'package': 'personal'})
        self.assertEqual(response.status_code, 303)


class ScraperDownloadTests(unittest.TestCase):
    """Butang muat turun berfungsi apabila URL ditetapkan."""

    def test_tiada_url_memaparkan_coming_soon(self):
        with patch('app.SCRAPER_DOWNLOAD_URL', ''):
            html = app.test_client().get('/scraper').get_data(as_text=True)
        self.assertIn('Download coming soon', html)

    def test_ada_url_memaparkan_butang(self):
        url = 'https://github.com/contoh/releases/download/v1.0.0/app.zip'
        with patch('app.SCRAPER_DOWNLOAD_URL', url):
            html = app.test_client().get('/scraper').get_data(as_text=True)
        self.assertIn(url, html)
        self.assertIn('Download ZIP', html)


if __name__ == '__main__':
    unittest.main(verbosity=2)
