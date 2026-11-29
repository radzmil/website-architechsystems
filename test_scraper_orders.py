"""Ujian sistem pesanan Architech Scraper (emel + pengesahan admin).

Jalankan dari folder website:

    python -m pytest test_scraper_orders.py -q

Ujian menggunakan SMTP palsu supaya tiada emel sebenar dihantar, dan sambungan
DB palsu supaya tiada data pelanggan tersentuh.
"""
import unittest
from unittest.mock import MagicMock, patch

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
            "SUPPORT_EMAIL": "admin@architechsystems.my"}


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
        self.assertEqual(admin["To"], "admin@architechsystems.my")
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
        body = FakeSMTP.sent[1].get_content()
        self.assertIn("ORD-2026-0001", body)
        self.assertIn("RM99.00", body)

    def test_emel_klien_ada_pautan_muat_turun(self):
        url = "https://example.com/ArchitechScraper-Windows.zip"
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(ORDER, download_url=url)
        self.assertIn(url, FakeSMTP.sent[1].get_content())

    def test_tiada_emel_klien_hanya_admin(self):
        """Klien tanpa e-mel tetap menghasilkan pesanan admin."""
        order = dict(ORDER, customer_email="")
        with patch.dict("os.environ", smtp_env()), \
                patch("smtplib.SMTP", FakeSMTP):
            orders.send_order_emails(order)
        self.assertEqual(len(FakeSMTP.sent), 1)
        self.assertEqual(FakeSMTP.sent[0]["To"], "admin@architechsystems.my")

    def test_smtp_tiada_ralat_jelas(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(orders.OrderError):
                orders.send_order_emails(ORDER)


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
        body = message.get_content()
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
        self.assertEqual(len(FakeSMTP.sent), 0)
