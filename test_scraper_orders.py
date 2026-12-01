"""Ujian sistem pesanan Architech Scraper (emel + pengesahan admin).

Jalankan dari folder website:

    python -m pytest test_scraper_orders.py -q

Ujian menggunakan SMTP palsu supaya tiada emel sebenar dihantar, dan sambungan
DB palsu supaya tiada data pelanggan tersentuh.
"""
import unittest
from unittest.mock import MagicMock, patch

from flask import session as flask_session

import scraper_orders as orders


class FakeSMTP:
    """Rakaman mesej yang 'dihantar' tanpa rangkaian."""

    sent = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def starttls(self, **kwargs):
        pass

    def login(self, username, password):
        pass

    def send_message(self, message):
        FakeSMTP.sent.append(message)


def smtp_env():
    """Pemboleh ubah persekitaran SMTP palsu.

    Returns:
        Dict untuk `patch.dict`.
    """
    return {"SMTP_HOST": "smtp.test", "SMTP_USERNAME": "user",
            "SMTP_PASSWORD": "pass", "SMTP_SSL": "false",
            "SUPPORT_EMAIL": "support@architechsystems.my"}


def plain_body(message):
    """Ambil bahagian teks polos daripada mesej berbilang bahagian.

    `EmailMessage.set_content()` diikuti `add_alternative()` menghasilkan
    `multipart/alternative`, jadi `get_content()` tidak lagi memulangkan teks
    terus. Ujian lama memerlukan teks polos; ujian HTML guna `html_body()`.

    Args:
        message: Objek `EmailMessage` yang sudah dihantar.

    Returns:
        String badan teks polos.
    """
    return message.get_body(preferencelist=("plain",)).get_content()


def html_body(message):
    """Ambil bahagian HTML daripada mesej berbilang bahagian.

    Args:
        message: Objek `EmailMessage` yang sudah dihantar.

    Returns:
        String badan HTML, atau string kosong jika tiada bahagian HTML.
    """
    part = message.get_body(preferencelist=("html",))
    return part.get_content() if part is not None else ""



ORDER = {
    "id": 1,
    "reference": "ORD-2026-0001",
    "customer_name": "Ahmad bin Ali",
    "customer_phone": "0123456789",
    "customer_email": "ahmad@kedaikopi.my",
    "plan": "standard",
    "amount_sen": 9900,
    "order_type": "new",
    "status": "pending",
    "license_key": "",
    "created_at": "29/11/2026 17:30",
}


class TestCreateOrder(unittest.TestCase):
    """Pengesahan input dan penjanaan kod rujukan."""

    def test_nama_kosong_ditolak(self):
        with self.assertRaises(orders.OrderError):
            orders.create_order(None, "  ", "0123456789", "", 9900)

    def test_telefon_kosong_ditolak(self):
        with self.assertRaises(orders.OrderError):
            orders.create_order(None, "Ahmad", "  ", "", 9900)

    def test_tiada_conn_pulangkan_none(self):
        self.assertIsNone(
            orders.create_order(None, "Ahmad", "0123456789", "a@b.my", 9900))

    def test_rujukan_format(self):
        reference = orders.generate_reference(None)
        self.assertRegex(reference, r"^ORD-\d{4}-\d{4}$")

    def test_rujukan_berurutan_dengan_conn(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (5,)
        self.assertTrue(orders.generate_reference(conn).endswith("0006"))


class TestOrderEmails(unittest.TestCase):
    """Emel notifikasi admin dan pengesahan klien."""

    def setUp(self):
        FakeSMTP.sent = []

    def test_dua_emel_dihantar(self):
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            result = orders.send_order_emails(
                ORDER, download_url="https://example.com/app.zip")
        self.assertTrue(result)
        self.assertEqual(len(FakeSMTP.sent), 2)

    def test_emel_admin_ke_alamat_sokongan(self):
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(ORDER)
        admin = FakeSMTP.sent[0]
        self.assertEqual(admin["To"], "support@architechsystems.my")
        self.assertIn("PESANAN BAHARU", admin["Subject"])
        self.assertIn("ORD-2026-0001", admin["Subject"])

    def test_emel_klien_ke_alamat_klien(self):
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(ORDER)
        client = FakeSMTP.sent[1]
        self.assertEqual(client["To"], "ahmad@kedaikopi.my")
        self.assertIn("diterima", client["Subject"])

    def test_emel_klien_ada_kod_rujukan_dan_harga(self):
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(ORDER)
        body = plain_body(FakeSMTP.sent[1])
        self.assertIn("ORD-2026-0001", body)
        self.assertIn("RM99.00", body)

    def test_emel_klien_ada_pautan_muat_turun(self):
        url = "https://example.com/ArchitechScraper-Windows.zip"
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(ORDER, download_url=url)
        self.assertIn(url, plain_body(FakeSMTP.sent[1]))


    def test_tiada_emel_klien_hanya_admin(self):
        """Klien tanpa e-mel tetap menghasilkan pesanan admin."""
        order = dict(ORDER, customer_email="")
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(order)
        self.assertEqual(len(FakeSMTP.sent), 1)
        self.assertEqual(FakeSMTP.sent[0]["To"], "support@architechsystems.my")

    def test_smtp_tiada_ralat_jelas(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(orders.OrderError):
                orders.send_order_emails(ORDER)


class TestEmphasizedHtml(unittest.TestCase):
    """Item disorot dalam mesej berbilang bahagian (HTML + teks polos).

    Setiap e-mel mesti ada dua bahagian: HTML (untuk klien moden) dan teks
    polos (fallback). Item utama — kod rujukan, jumlah, kunci lesen — mesti
    berada dalam kedua-dua bahagian supaya tiada maklumat hilang.
    """

    def setUp(self):
        FakeSMTP.sent = []

    def _send(self, **kwargs):
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(ORDER, **kwargs)
        return FakeSMTP.sent

    def test_emel_multipart_ada_teks_dan_html(self):
        admin, client = self._send()
        for message in (admin, client):
            self.assertTrue(message.is_multipart())
            self.assertEqual(message.get_content_type(),
                             "multipart/alternative")
            self.assertTrue(plain_body(message).strip())
            self.assertTrue(html_body(message).strip())

    def test_html_admin_sorot_rujukan_dan_jumlah(self):
        admin = self._send()[0]
        body = html_body(admin)
        self.assertIn("ORD-2026-0001", body)
        self.assertIn("RM99.00", body)
        # Rujukan dan jumlah mesti dalam blok tersorot, bukan teks biasa.
        self.assertIn("Kod rujukan pesanan", body)
        self.assertIn(f"color:{orders._BRAND_OK}", body)
        self.assertIn(f"border:1px solid {orders._BRAND_ACCENT}", body)

    def test_html_admin_ada_langkah_seterusnya(self):
        body = html_body(self._send()[0])
        self.assertIn("Langkah seterusnya", body)
        self.assertIn("Workspace 07", body)

    def test_html_klien_sorot_rujukan_dan_pautan(self):
        url = "https://example.com/ArchitechScraper-Windows.zip"
        body = html_body(self._send(download_url=url)[1])
        self.assertIn("ORD-2026-0001", body)
        self.assertIn("RM99.00", body)
        self.assertIn("CARA BAYAR", body)
        self.assertIn(f'href="{url}"', body)
        self.assertIn("Muat turun sekarang", body)

    def test_html_klien_tiada_butang_tanpa_pautan(self):
        body = html_body(self._send()[1])
        self.assertNotIn("Muat turun sekarang", body)

    def test_html_escape_data_klien(self):
        """Nama klien dengan HTML tidak boleh menyuntik markup."""
        order = dict(ORDER, customer_name="<script>alert(1)</script>",
                     reference="ORD-2026-<b>9</b>")
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(order)
        body = html_body(FakeSMTP.sent[0])
        self.assertNotIn("<script>", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn("&lt;b&gt;", body)

    def test_html_kunci_lesen_disorot(self):
        order = dict(ORDER, status="delivered",
                     license_key="SCR-7K2M-9QX4-P3TB")
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_license_email(order)
        body = html_body(FakeSMTP.sent[0])
        self.assertIn("Kunci lesen anda", body)
        self.assertIn("SCR-7K2M-9QX4-P3TB", body)
        self.assertIn(f"color:{orders._BRAND_OK}", body)
        self.assertIn("CARA AKTIFKAN", body)
        self.assertIn("Disahkan", body)


class TestSessionCookieHardening(unittest.TestCase):
    """Kuki sesi mesti tidak boleh dibaca JavaScript dan tidak rentas laman.

    Halaman ini menulis `session` untuk kiraan pelawat dan pilihan bahasa.
    Tetapan Secure/HttpOnly/SameSite menghalang kuki dicuri melalui XSS atau
    dihantar bersama permintaan rentas laman, tanpa memecahkan borang.
    """

    def test_tetapan_kuki_diketatkan(self):
        from app import app as website
        self.assertTrue(website.config['SESSION_COOKIE_HTTPONLY'])
        self.assertEqual(website.config['SESSION_COOKIE_SAMESITE'], 'Lax')
        self.assertTrue(website.config['SESSION_COOKIE_SECURE'])

    def test_kuki_yang_dihantar_ada_atribut_keselamatan(self):
        """`Set-Cookie` yang Flask hasilkan membawa atribut keselamatan.

        Kiraan pelawat (satu-satunya penulis `session` di laman awam) hanya
        aktif apabila pangkalan data tersedia, jadi ujian tidak boleh bergantung
        pada laluan itu. Sebaliknya ia memanggil `save_session()` daripada
        session interface — fungsi yang sama membina kuki sebenar — dan
        memeriksa tajuk yang terhasil.
        """
        from app import app as website
        interface = website.session_interface
        with website.test_request_context('/scraper'):
            flask_session['website_visitor_counted'] = True
            response = website.response_class()
            interface.save_session(website, flask_session, response)
        cookies = response.headers.getlist('Set-Cookie')
        cookie = next((c for c in cookies if c.startswith('session=')), '')
        self.assertTrue(cookie, 'save_session sepatutnya menulis kuki session')
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Lax', cookie)
        self.assertIn('Secure', cookie)

    def test_borang_masih_berfungsi_dengan_kuki_ketat(self):
        """Kuki Secure tidak boleh memutuskan aliran borang."""
        from app import app as website
        client = website.test_client()
        with patch.dict('os.environ', {'SMTP_HOST': '', 'DATABASE_URL': ''}):
            self.assertEqual(client.get('/scraper').status_code, 200)
            response = client.post('/scraper/subscribe', data={
                'name': 'Ahmad bin Ali', 'phone': '0123456789',
                'email': 'ahmad@kedaikopi.my'})
        self.assertEqual(response.status_code, 303)
        self.assertIn('wa.me', response.headers.get('Location', ''))


class TestClientEmailFailureLogged(unittest.TestCase):
    """Emel klien yang gagal mesti direkod, bukan ditelan senyap.

    Emel admin sudah keluar dan pesanan sudah selamat dalam DB, jadi kegagalan
    ini bukan ralat maut — tetapi tanpa log, admin tidak tahu klien tidak
    menerima pengesahan dan perlu dihubungi melalui telefon/WhatsApp.
    """

    def setUp(self):
        FakeSMTP.sent = []

    def _failing_client(self):
        """SMTP palsu yang gagal HANYA untuk emel kedua (klien)."""
        sent = FakeSMTP.sent

        class FlakySMTP(FakeSMTP):
            def send_message(self, message):
                if sent:
                    raise __import__('smtplib').SMTPException('peti penuh')
                sent.append(message)

        return FlakySMTP

    def test_kegagalan_emel_klien_direkod(self):
        with patch.dict('os.environ', smtp_env()), \
                patch('smtplib.SMTP', self._failing_client()), \
                self.assertLogs('scraper_orders', level='WARNING') as logs:
            result = orders.send_order_emails(ORDER)
        # Emel admin tetap berjaya — pesanan tidak terjejas.
        self.assertTrue(result)
        self.assertEqual(len(FakeSMTP.sent), 1)
        joined = '\n'.join(logs.output)
        self.assertIn('ORD-2026-0001', joined)
        self.assertIn('ahmad@kedaikopi.my', joined)


class TestSummaryShape(unittest.TestCase):
    """`summary()` mesti pulangkan dict ringkasan, bukan None.

    Fungsi ini pernah mempunyai `return get_order(conn, order_id)` yang mati
    selepas `return {...}` — rujukan kepada pemboleh ubah yang tidak wujud
    dalam skop itu. Ujian ini mengunci bentuk pulangan yang betul.
    """

    def test_summary_pulangkan_dict(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (3,)
        cursor.fetchall.return_value = [('pending', 1, 9900),
                                        ('paid', 1, 9900),
                                        ('delivered', 1, 9900)]
        result = orders.summary(conn)
        self.assertEqual(result['total'], 3)
        self.assertEqual(result['by_status'],
                         {'pending': 1, 'paid': 1, 'delivered': 1})
        # Hanya 'paid' dan 'delivered' dikira sebagai hasil.
        self.assertEqual(result['revenue_sen'], 19800)


class TestSenderAddressConsistency(unittest.TestCase):
    """`From:` mesti alamat yang boleh dihantar oleh akaun yang login.

    E-mel dihantar sebagai `From: SUPPORT_EMAIL` sambil login sebagai
    `SMTP_USERNAME`. Jika kedua-duanya berbeza domain-akaun dan pelayan tidak
    mempunyai alias, Zoho menolak mesej. Nilai lalai kod mesti akaun yang
    benar-benar wujud, dan `app.py` mesti guna alamat yang sama.
    """

    def test_lalai_support_email_ialah_akaun_zoho_sedia_ada(self):
        """Lalai tidak boleh merujuk peti yang belum didaftarkan."""
        import importlib
        import os as _os

        saved = _os.environ.pop('SUPPORT_EMAIL', None)
        try:
            reloaded = importlib.reload(orders)
            self.assertEqual(reloaded.SUPPORT_EMAIL,
                             'support@architechsystems.my')
            self.assertNotIn('admin@', reloaded.SUPPORT_EMAIL)
        finally:
            if saved is not None:
                _os.environ['SUPPORT_EMAIL'] = saved
            importlib.reload(orders)

    def test_app_dan_scraper_orders_sepakat(self):
        """Satu alamat untuk borang Hubungi dan notifikasi pesanan."""
        from app import SUPPORT_EMAIL as app_support
        self.assertEqual(app_support, orders.SUPPORT_EMAIL)


class TestPaymentVerification(unittest.TestCase):
    """Pengesahan pembayaran oleh admin — kawalan keselamatan utama.

    Kunci lesen TIDAK boleh dihantar sebelum bayaran disahkan. Ini menghalang
    admin tersilap memberi lesen percuma.
    """

    def test_deliver_sebelum_bayar_ditolak(self):
        with patch.object(orders, "get_order",
                          return_value=dict(ORDER, status="pending")):
            with self.assertRaises(orders.OrderError) as ctx:
                orders.mark_delivered(None, 1, "SCR-AAAA-BBBB-CCCC")
        self.assertIn("belum dibayar", str(ctx.exception))

    def test_deliver_tanpa_kunci_ditolak(self):
        with patch.object(orders, "get_order",
                          return_value=dict(ORDER, status="paid")):
            with self.assertRaises(orders.OrderError):
                orders.mark_delivered(None, 1, "   ")

    def test_pesanan_tidak_wujud_pulangkan_none(self):
        with patch.object(orders, "get_order", return_value=None):
            self.assertIsNone(orders.mark_paid(None, 999))

    def test_bayar_pesanan_dibatalkan_ditolak(self):
        with patch.object(orders, "get_order",
                          return_value=dict(ORDER, status="cancelled")):
            with self.assertRaises(orders.OrderError):
                orders.mark_paid(None, 1, "DuitNow QR", "TX123")

    def test_bayar_pesanan_dihantar_ditolak(self):
        """Pesanan yang sudah selesai tidak boleh ditanda bayar semula."""
        with patch.object(orders, "get_order",
                          return_value=dict(ORDER, status="delivered")):
            with self.assertRaises(orders.OrderError):
                orders.mark_paid(None, 1, "DuitNow QR", "TX123")


class TestLicenseEmail(unittest.TestCase):
    """Emel kunci lesen selepas pesanan dihantar."""

    def setUp(self):
        FakeSMTP.sent = []

    def test_kunci_dihantar_kepada_klien(self):
        order = dict(ORDER, status="delivered",
                     license_key="SCR-7K2M-9QX4-P3TB")
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            self.assertTrue(orders.send_license_email(order))
        message = FakeSMTP.sent[0]
        self.assertEqual(message["To"], "ahmad@kedaikopi.my")
        body = plain_body(message)
        self.assertIn("SCR-7K2M-9QX4-P3TB", body)
        self.assertIn("AKTIFKAN", body)


    def test_tanpa_kunci_ralat(self):
        with self.assertRaises(orders.OrderError):
            orders.send_license_email(dict(ORDER, license_key=""))

    def test_tiada_emel_klien_ralat(self):
        order = dict(ORDER, customer_email="", license_key="SCR-AAA")
        with patch.dict("os.environ", {"SMTP_HOST": "smtp.test"}):
            with self.assertRaises(orders.OrderError) as ctx:
                orders.send_license_email(order)
        self.assertIn("WhatsApp", str(ctx.exception))

    def test_smtp_tiada_ralat(self):
        order = dict(ORDER, license_key="SCR-AAA")
        with patch.dict("os.environ", {"SMTP_HOST": ""}):
            with self.assertRaises(orders.OrderError):
                orders.send_license_email(order)


class TestWebhookIntegration(unittest.TestCase):
    """Borang /scraper/subscribe menyimpan pesanan dan menghantar emel."""

    def setUp(self):
        FakeSMTP.sent = []
        from app import app
        self.client = app.test_client()

    def test_hantar_borang_menghantar_dua_emel(self):
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP), \
                patch.dict("os.environ", {"DATABASE_URL": ""}):
            response = self.client.post("/scraper/subscribe", data={
                "name": "Ahmad bin Ali", "phone": "0123456789",
                "email": "ahmad@kedaikopi.my"})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(len(FakeSMTP.sent), 2)

    def test_smtp_gagal_tidak_menghalang_redirect(self):
        """Klien tetap diarahkan ke WhatsApp walaupun emel gagal."""
        with patch.dict("os.environ", {"DATABASE_URL": "", "SMTP_HOST": ""}):
            response = self.client.post("/scraper/subscribe", data={
                "name": "Ahmad", "phone": "0123456789",
                "email": "a@b.my"})
        self.assertEqual(response.status_code, 303)
        self.assertIn("wa.me", response.headers.get("Location", ""))

    def test_borang_tidak_sah_tiada_emel(self):
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            self.client.post("/scraper/subscribe", data={
                "name": "A", "phone": "123"})


class TestRealDatabase(unittest.TestCase):
    """Ujian terhadap pangkalan data SEBENAR (dilangkau jika tiada DB).

    Ujian di atas menggunakan `MagicMock`, yang menyembunyikan bug sebenar:
    `create_order()` pernah kehilangan `return dict(...)` sehingga ia
    memulangkan None walaupun baris berjaya dimasukkan. Emel admin kemudian
    memaparkan rujukan "TANPA-RUJUKAN". Ujian di sini menggunakan sambungan
    sebenar supaya regresi itu ditangkap.
    """

    @classmethod
    def setUpClass(cls):
        import os as _os
        cls.url = _os.environ.get("DATABASE_URL", "").strip()
        if not cls.url:
            try:
                from dotenv import load_dotenv
                load_dotenv("../.env")
                cls.url = _os.environ.get("DATABASE_URL", "").strip()
            except Exception:  # noqa: BLE001 - dotenv tiada
                cls.url = ""
        if not cls.url:
            raise unittest.SkipTest("Tiada DATABASE_URL")
        import psycopg2
        cls.conn = psycopg2.connect(cls.url, connect_timeout=15)
        orders.ensure_schema(cls.conn)
        cls.conn.commit()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.conn.close()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self):
        self._ids = []

    def tearDown(self):
        if self._ids:
            with self.conn.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM scraper_orders WHERE id = ANY(%s)",
                    (self._ids,))
            self.conn.commit()

    def _create(self, name="Ujian Automasik"):
        order = orders.create_order(
            self.conn, name, "0170000000", "uji@architech.my", 9900)
        self.conn.commit()
        if order:
            self._ids.append(order["id"])
        return order

    def test_create_pulangkan_dict_bukan_none(self):
        order = self._create()
        self.assertIsNotNone(order, "create_order mesti pulangkan dict")
        self.assertIn("reference", order)
        self.assertIn("id", order)

    def test_rujukan_dijana_dan_unik(self):
        first = self._create()
        second = self._create()
        self.assertRegex(first["reference"], r"^ORD-\d{4}-\d{4}$")
        self.assertNotEqual(first["reference"], second["reference"])

    def test_status_awal_pending(self):
        self.assertEqual(self._create()["status"], "pending")

    def test_mark_paid_pulangkan_status_paid(self):
        order = self._create()
        paid = orders.mark_paid(self.conn, order["id"], "DuitNow QR", "TX1")
        self.conn.commit()
        self.assertIsNotNone(paid, "mark_paid mesti pulangkan dict")
        self.assertEqual(paid["status"], "paid")
        self.assertEqual(paid["payment_method"], "DuitNow QR")

    def test_mark_delivered_pulangkan_kunci(self):
        order = self._create()
        orders.mark_paid(self.conn, order["id"], "DuitNow QR", "TX2")
        self.conn.commit()
        done = orders.mark_delivered(self.conn, order["id"],
                                     "scr-abcd-efgh-ijkl")
        self.conn.commit()
        self.assertIsNotNone(done, "mark_delivered mesti pulangkan dict")
        self.assertEqual(done["status"], "delivered")
        self.assertEqual(done["license_key"], "SCR-ABCD-EFGH-IJKL")

    def test_bayar_dua_kali_ditolak(self):
        order = self._create()
        orders.mark_paid(self.conn, order["id"], "DuitNow QR", "TX3")
        self.conn.commit()
        with self.assertRaises(orders.OrderError):
            orders.mark_paid(self.conn, order["id"], "DuitNow QR", "TX4")

    def test_deliver_sebelum_bayar_ditolak(self):
        order = self._create()
        with self.assertRaises(orders.OrderError):
            orders.mark_delivered(self.conn, order["id"], "SCR-XXXX")

    def test_senarai_dan_ringkasan_konsisten(self):
        order = self._create()
        listed = orders.list_orders(self.conn)
        self.assertIn(order["id"], [row["id"] for row in listed])
        summary = orders.summary(self.conn)
        self.assertGreaterEqual(summary["total"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
