"""Ujian halaman jualan Architech Scraper (`/scraper`).

Jalankan dari folder website:

    python -m pytest test_scraper_page.py -q
"""
import unittest
from unittest.mock import patch
from urllib.parse import unquote_plus

import app as app_module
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

    def test_kad_harga_tunggal_di_tengah(self):
        """Satu pakej sahaja — kad mesti di tengah, bukan tersangkut kiri.

        Grid asal `lg:grid-cols-4` memaksa kad tunggal mengisi 1/4 lebar di
        kolum pertama. Kad tunggal kini dijarakkan ke kolum tengah dengan
        `col-start` + `justify-self-center` + `max-w-md`.
        """
        html = self._page()
        self.assertIn('lg:col-start-2', html)
        self.assertIn('justify-self-center', html)
        self.assertIn('max-w-md', html)

    def test_kandungan_kad_harga_ditengah(self):
        """Tajuk, harga dan butang dalam kad harga rata tengah."""
        html = self._page()
        self.assertIn('text-lg mb-1 text-center', html)
        self.assertIn('justify-center gap-1.5', html)
        self.assertIn('package-select block w-full text-center', html)


class NavbarCtaTests(unittest.TestCase):
    """Butang CTA navbar (API AI / Arrestruct / Scraper) seragam."""

    def setUp(self):
        self.html = app.test_client().get('/').get_data(as_text=True)

    def _cta_links(self):
        """Kumpul tag `<a>` yang guna kelas `nav-cta`."""
        return [line for line in self.html.splitlines()
                if 'class="nav-cta' in line]

    def test_tiga_butang_cta_hadir(self):
        self.assertEqual(len(self._cta_links()), 3)

    def test_semua_butang_guna_kelas_seragam(self):
        """Setiap butang mesti ada `nav-cta` + `items-center` + `justify-center`.

        Tanpa ketiga-tiga, tinggi butang berbeza kerana bilangan ikon berbeza
        (Arrestruct ada dot status, API AI ada ikon sahaja).
        """
        for link in self._cta_links():
            self.assertIn('nav-cta', link)
            self.assertIn('items-center', link)
            self.assertIn('justify-center', link)

    def test_tiada_padding_tak_seragam(self):
        """Padding lama `px-4`/`px-5` bertindih mesti dibuang.

        Saiz butang kini dikawal `.nav-cta` supaya tinggi dan lebar sama.
        """
        for link in self._cta_links():
            self.assertNotIn('px-5', link)
            self.assertNotIn('py-2.5', link)
            self.assertNotIn('px-4', link)

    def test_kelas_nav_cta_ditakrif_dalam_css(self):
        self.assertIn('.nav-cta {', self.html)
        self.assertIn('height: 2.375rem', self.html)
        self.assertIn('min-width: 6.5rem', self.html)

    def test_ikon_saiz_tetap(self):
        """Semua ikon butang guna `w-3.5` supaya lebar sejajar."""
        self.assertEqual(self.html.count('w-3.5 text-center'), 3)

    def test_hanya_api_ai_buka_tab_baharu(self):
        """Hanya API AI (perkhidmatan luaran) membuka tab baharu.

        Arrestruct dan Scraper ialah halaman laman ini, jadi ia mesti kekal
        dalam tab yang sama supaya butang 'kembali' pelayar berfungsi.
        Arrestruct dahulunya menunjuk ke domain produksi secara hardcode,
        yang memecahkan navigasi pada preview deployment.
        """
        block_start = self.html.find('nav-cta hidden md:inline-flex')
        self.assertGreater(block_start, -1, 'blok CTA tidak dijumpai')
        block = self.html[block_start:self.html.find('</nav>', block_start)]
        self.assertEqual(block.count('target="_blank"'), 1)
        self.assertIn('rel="noopener noreferrer"', block)

    def test_pautan_guna_url_for_bukan_hardcode(self):
        """Arrestruct mesti guna `url_for` supaya preview deployment berfungsi."""
        self.assertIn('href="/arrestruct"', self.html)
        self.assertNotIn('href="https://www.architechsystems.my/arrestruct"',
                         self.html)


class ScraperVideoPageTests(unittest.TestCase):
    """Video demo Google Drive pada halaman `/scraper` (seksyen `#demo`).

    Corak sama seperti `test_arrestruct_video.py`: URL dikawal melalui
    `SCRAPER_DEMO_VIDEO_URL`, dan `resolve_demo_video()` menukar pautan kongsi
    Drive (`/view?usp=drive_link`) kepada embed `/preview`.
    """

    #: Pautan video sebenar yang dimasukkan oleh pengguna.
    DRIVE_URL = ('https://drive.google.com/file/d/'
                 '1Li1rKfZamHLfwKF2v6VtM1RrnRu_nS6H/view?usp=drive_link')
    #: Bentuk embed yang betul — `/preview`, bukan `/view`.
    DRIVE_EMBED = ('https://drive.google.com/file/d/'
                   '1Li1rKfZamHLfwKF2v6VtM1RrnRu_nS6H/preview')
    #: Bentuk `/view` yang dijana semula oleh template (tanpa query `?usp`).
    DRIVE_VIEW = ('https://drive.google.com/file/d/'
                  '1Li1rKfZamHLfwKF2v6VtM1RrnRu_nS6H/view')

    def setUp(self):
        self.client = app.test_client()

    def _page(self, url):
        with patch('app.SCRAPER_DEMO_VIDEO_URL', url):
            return self.client.get('/scraper').get_data(as_text=True)

    def test_seksyen_tersembunyi_jika_tiada_video(self):
        page = self._page('')
        self.assertNotIn('id="demo"', page)
        self.assertNotIn('href="#demo"', page)
        self.assertNotIn('<iframe', page)

    def test_video_drive_dirender_sebagai_embed(self):
        page = self._page(self.DRIVE_URL)
        self.assertIn('id="demo"', page)
        self.assertIn('href="#demo"', page)
        self.assertIn(self.DRIVE_EMBED, page)
        # Pautan `/view` tidak boleh masuk atribut src — hanya `/preview`.
        self.assertNotIn('src="' + self.DRIVE_URL + '"', page)
        self.assertIn('aspect-video', page)

    def test_iframe_ada_atribut_keselamatan(self):
        page = self._page(self.DRIVE_URL)
        self.assertIn('allowfullscreen', page)
        self.assertIn('referrerpolicy="strict-origin-when-cross-origin"', page)
        self.assertIn('loading="lazy"', page)

    def test_pautan_buka_tab_baharu_ke_halaman_view(self):
        """Butang 'Open in a new tab' menunjuk ke `/view`, bukan `/preview`."""
        page = self._page(self.DRIVE_URL)
        self.assertIn('href="' + self.DRIVE_VIEW + '"', page)
        self.assertNotIn('href="' + self.DRIVE_EMBED + '"', page)
        self.assertIn('rel="noopener noreferrer"', page)
        self.assertIn('target="_blank"', page)

    def test_video_tidak_mengganggu_seksyen_lain(self):
        page = self._page(self.DRIVE_URL)
        for anchor in ('id="harga"', 'id="langgan"'):
            self.assertIn(anchor, page)
        self.assertIn('data-package="standard"', page)

    def test_seksyen_demo_dwibahasa(self):
        page = self._page(self.DRIVE_URL)
        self.assertIn('data-en="See Architech Scraper in Action"', page)
        self.assertIn('data-ms="Lihat Architech Scraper Beraksi"', page)

    def test_url_tidak_sah_menyembunyikan_seksyen(self):
        for bad in ('javascript:alert(1)',
                    'https://drive.google.com/drive/folders/abc123',
                    'https://evil.test/demo.html'):
            page = self._page(bad)
            self.assertNotIn('id="demo"', page, bad)
            self.assertNotIn('<iframe', page, bad)

    def test_fail_video_terus_guna_tag_video(self):
        url = 'https://example.com/scraper-demo.mp4'
        page = self._page(url)
        self.assertIn('<video', page)
        self.assertIn('src="' + url + '"', page)
        self.assertIn('type="video/mp4"', page)
        self.assertNotIn('<iframe', page)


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


class ScraperPriceCleaningTests(unittest.TestCase):
    """Nilai harga mestilah bersih daripada BOM dan aksara halimunan.

    Nilai `SCRAPER_PRICE_FIRST_YEAR` ditampal ke dashboard Vercel dengan BOM
    UTF-8 di hadapan. Sebelum pembersihan, mesej WhatsApp mengandungi
    `RM%EF%BB%BF99` — harga dengan aksara halimunan yang mengelirukan.
    """

    def test_harga_tanpa_bom(self):
        """Harga yang dipaparkan mesti bersih, walau nilai env ada BOM."""
        for key in ('first_year', 'renewal'):
            value = app_module.SCRAPER_PRICES[key]
            self.assertNotIn('\ufeff', value, key)
            self.assertNotIn('\u200b', value, key)
            self.assertEqual(value, value.strip(), key)

    def test_clean_scalar_buang_bom_dan_petik(self):
        for raw in ('\ufeff99', '"99"', "'99'", '  99  ', '\u200b99'):
            self.assertEqual(app_module._clean_scalar(raw), '99', repr(raw))

    def test_clean_scalar_kosong_pulang_lalai(self):
        for raw in ('', '   ', None, '\ufeff'):
            self.assertEqual(app_module._clean_scalar(raw, '78'), '78',
                             repr(raw))

    def test_mesej_whatsapp_tiada_aksara_halimunan(self):
        with patch.dict('os.environ', {'SMTP_HOST': '', 'DATABASE_URL': ''}):
            response = app.test_client().post('/scraper/subscribe', data={
                'name': 'Ahmad bin Ali', 'phone': '0123456789'})
        self.assertEqual(response.status_code, 303)
        location = unquote_plus(response.headers.get('Location', ''))
        self.assertNotIn('\ufeff', location)
        self.assertIn('RM99', location)
        self.assertIn('RM149', location)


class ScraperMarkupIntegrityTests(unittest.TestCase):
    """Markup `/scraper` mesti seimbang dan tiada kod mati tertinggal.

    Hero `<section>` pernah dibuka tanpa `</section>`, dan satu `</section>`
    yatim duduk selepas `{% endblock %}` sehingga ia dirender selepas
    `</html>`. Kedua-duanya rosak senyap kerana pelayar membetulkannya sendiri.
    """

    def setUp(self):
        self.html = app.test_client().get('/scraper').get_data(as_text=True)

    def test_section_seimbang(self):
        self.assertEqual(self.html.count('<section'),
                         self.html.count('</section>'))

    def test_tiada_markup_selepas_html(self):
        self.assertEqual(self.html.split('</html>')[-1].strip(), '')

    def test_data_package_berfungsi(self):
        """`data-package` menulis ke hidden input yang memang wujud."""
        self.assertIn('data-package="standard"', self.html)
        self.assertIn('name="package"', self.html)
        self.assertIn('class="package-select', self.html)

    def test_butang_langgan_masih_ke_borang(self):
        self.assertIn('href="#langgan"', self.html)


if __name__ == '__main__':
    unittest.main(verbosity=2)
