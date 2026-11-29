"""Pesanan Architech Scraper — simpan pesanan dan hantar emel automatik.

Aliran penuh:

1. Klien hantar borang di `/scraper` → `create_order()`
2. `send_order_emails()` hantar notifikasi kepada admin + pengesahan kepada klien
3. Klien bayar melalui DuitNow QR / pindahan bank (di luar sistem)
4. Admin tanda bayaran di Admin-Panel → `mark_paid()`
5. Admin jana kunci lesen dalam Admin-Panel Workspace 07
6. Admin masukkan kunci → `mark_delivered()` → emel kunci kepada klien

Semua fungsi menerima sambungan psycopg2 aktif supaya transaksi jelas dan
mudah diuji. Jika `DATABASE_URL` tiada, pesanan tidak disimpan tetapi emel
tetap dihantar supaya pesanan tidak hilang sepenuhnya.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

#: E-mel sokongan/admin. Notifikasi pesanan dihantar ke sini.
SUPPORT_EMAIL = os.environ.get(
    'SUPPORT_EMAIL', 'admin@architechsystems.my').strip()

#: Awalan kod rujukan pesanan.
REFERENCE_PREFIX = 'ORD'


class OrderError(Exception):
    """Ralat pesanan yang boleh dipaparkan kepada admin atau klien."""


def generate_reference(conn):
    """Jana kod rujukan pesanan unik, contoh `ORD-2026-0042`.

    Nombor berurutan dikira daripada jumlah pesanan pada tahun semasa, jadi
    admin dan klien boleh memadankan bayaran dengan mudah.

    Args:
        conn: Sambungan psycopg2 aktif (boleh None untuk fallback masa).

    Returns:
        String kod rujukan.
    """
    year = datetime.now().year
    sequence = 1
    if conn is not None:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(scraper_orders.id) FROM scraper_orders"
                " WHERE EXTRACT(YEAR FROM created_at) = %s", (year,))
            sequence = int(cursor.fetchone()[0]) + 1
    return f"{REFERENCE_PREFIX}-{year}-{sequence:04d}"


def ensure_schema(conn):
    """Cipta jadual `scraper_orders` jika belum wujud.

    Args:
        conn: Sambungan psycopg2 aktif.

    Returns:
        True jika berjaya.

    Raises:
        OrderError: Jika fail skema tidak dijumpai.
    """
    schema = Path(__file__).resolve().parent / 'scraper_orders_schema.sql'
    if not schema.is_file():
        raise OrderError('Fail scraper_orders_schema.sql tidak dijumpai.')
    with conn.cursor() as cursor:
        cursor.execute(schema.read_text(encoding='utf-8'))
    return True


def create_order(conn, customer_name, customer_phone, customer_email,
                 amount_sen, plan='standard', order_type='new', notes=''):
    """Simpan pesanan baharu dengan status `pending`.

    Args:
        conn: Sambungan psycopg2 aktif.
        customer_name: Nama klien.
        customer_phone: Nombor telefon klien.
        customer_email: E-mel klien (boleh kosong).
        amount_sen: Jumlah dalam sen (RM99 → 9900).
        plan: Nama pakej.
        order_type: `'new'` atau `'renewal'`.
        notes: Nota tambahan.

    Returns:
        Dictionary pesanan yang dicipta, atau None jika `conn` tiada.

    Raises:
        OrderError: Jika nama atau telefon kosong.
    """
    if not str(customer_name).strip():
        raise OrderError('Nama diperlukan.')
    if not str(customer_phone).strip():
        raise OrderError('Nombor telefon diperlukan.')
    if conn is None:
        return None

    reference = generate_reference(conn)
    with conn.cursor() as cursor:
        cursor.execute(
            """INSERT INTO scraper_orders
                 (reference, customer_name, customer_phone, customer_email,
                  plan, amount_sen, order_type, status, notes)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 'pending', %s)
               RETURNING id, reference, customer_name, customer_phone,
                         customer_email, plan, amount_sen, order_type,
                         status, created_at""",
            (reference, str(customer_name).strip(),
             str(customer_phone).strip(), str(customer_email).strip(),
             str(plan).strip(), int(amount_sen), str(order_type).strip(),
             str(notes).strip()))
        row = cursor.fetchone()
        columns = [d[0] for d in cursor.description]
        return dict(zip(columns, row))


def _smtp_connection():
    """Buka sambungan SMTP daripada pemboleh ubah persekitaran.

    Menggunakan tetapan yang sama seperti borang Hubungi supaya hanya satu
    set kelayakan perlu diselenggara.

    Returns:
        Tuple `(sambungan_smtp, alamat_pengirim)`.

    Raises:
        OrderError: Jika SMTP belum dikonfigurasi.
    """
    host = os.environ.get('SMTP_HOST', '').strip()
    username = os.environ.get('SMTP_USERNAME', '').strip()
    password = os.environ.get('SMTP_PASSWORD', '').strip()
    if not all((host, username, password)):
        raise OrderError('SMTP_HOST, SMTP_USERNAME dan SMTP_PASSWORD '
                         'belum dikonfigurasi.')
    port = int(os.environ.get('SMTP_PORT', '587'))
    use_ssl = os.environ.get('SMTP_SSL', 'false').lower() == 'true'
    connection = (smtplib.SMTP_SSL(host, port, timeout=20) if use_ssl
                  else smtplib.SMTP(host, port, timeout=20))
    sender = os.environ.get('SUPPORT_EMAIL', username).strip() or username
    return connection, sender


def _send(connection, message, use_ssl):
    """Hantar satu mesej melalui sambungan yang sudah log masuk.

    Args:
        connection: Objek SMTP yang sudah `login()`.
        message: Objek `EmailMessage`.
        use_ssl: True jika sambungan SSL (tiada STARTTLS diperlukan).
    """
    if not use_ssl:
        connection.starttls(context=ssl.create_default_context())
    connection.send_message(message)


def send_order_emails(order, download_url='', whatsapp='60183172114'):
    """Hantar emel notifikasi admin dan pengesahan klien.

    Dua emel dihantar:

    1. **Admin** — butiran pesanan + kod rujukan untuk pemadanan bayaran.
    2. **Klien** — pengesahan pesanan + arahan bayaran (DuitNow QR) +
       pautan muat turun untuk mula percubaan serta-merta.

    Kegagalan menghantar emel klien tidak membatalkan pesanan admin — pesanan
    sudah selamat dalam pangkalan data.

    Args:
        order: Dictionary pesanan daripada `create_order()`.
        download_url: Pautan ZIP untuk dimasukkan dalam emel klien.
        whatsapp: Nombor WhatsApp admin untuk klien hubungi.

    Returns:
        True jika emel admin berjaya dihantar, False jika sebaliknya.
    """
    if not order:
        return False

    amount = f"RM{order['amount_sen'] / 100:.2f}"
    reference = order.get('reference', '-')
    name = order.get('customer_name', 'Pelanggan')
    email = str(order.get('customer_email', '')).strip()

    admin_message = EmailMessage()
    admin_message['Subject'] = (f'[PESANAN BAHARU] {reference} — '
                                f'Architech Scraper {amount}')
    admin_message.set_content(
        f"Pesanan baharu daripada laman web.\n\n"
        f"Kod rujukan : {reference}\n"
        f"Nama        : {name}\n"
        f"Telefon     : {order.get('customer_phone', '-')}\n"
        f"E-mel       : {email or '-'}\n"
        f"Pakej       : {order.get('plan', '-')}\n"
        f"Jumlah      : {amount}\n"
        f"Jenis       : {order.get('order_type', 'new')}\n"
        f"Masa        : {order.get('created_at', '-')}\n\n"
        f"LANGKAH SETERUSNYA:\n"
        f"1. Tunggu bayaran DuitNow QR daripada klien (kod {reference}).\n"
        f"2. Sahkan bayaran dalam Admin-Panel -> Workspace 07.\n"
        f"3. Jana kunci lesen dan hantar kepada klien.\n")

    client_message = None
    if email:
        client_message = EmailMessage()
        client_message['Subject'] = (f'Pesanan {reference} diterima — '
                                     f'Architech Scraper')
        lines = [
            f"Hai {name},",
            "",
            f"Terima kasih kerana memesan Architech Scraper.",
            "",
            f"Kod rujukan pesanan : {reference}",
            f"Pakej               : {order.get('plan', '-')}",
            f"Jumlah             : {amount}",
            "",
            "CARA BAYAR:",
            "1. Kami akan hubungi anda melalui WhatsApp untuk kod DuitNow QR.",
            "2. Sertakan kod rujukan di atas semasa membuat bayaran.",
            "3. Selepas bayaran disahkan, kunci lesen akan diemelkan.",
            "",
            f"WhatsApp: https://wa.me/{whatsapp}",
        ]
        if download_url:
            lines += [
                "",
                "MUAT TURUN SEKARANG (percubaan 14 hari percuma):",
                download_url,
                "",
                "Anda boleh mula mencuba serta-merta. Apabila kunci lesen",
                "tiba, masukkan dalam app untuk naik taraf.",
            ]
        lines += ["", "Salam,", "Pasukan Architech Systems"]
        client_message.set_content("\n".join(lines))

    host = os.environ.get('SMTP_HOST', '').strip()
    username = os.environ.get('SMTP_USERNAME', '').strip()
    password = os.environ.get('SMTP_PASSWORD', '').strip()
    if not all((host, username, password)):
        raise OrderError('SMTP belum dikonfigurasi; emel tidak dihantar.')

    use_ssl = os.environ.get('SMTP_SSL', 'false').lower() == 'true'
    connection, sender = _smtp_connection()
    admin_message['From'] = sender
    admin_message['To'] = SUPPORT_EMAIL
    if email:
        admin_message['Reply-To'] = email

    admin_ok = False
    with connection as smtp:
        if not use_ssl:
            smtp.starttls(context=ssl.create_default_context())
        smtp.login(username, password)
        smtp.send_message(admin_message)
        admin_ok = True
        if client_message is not None:
            client_message['From'] = sender
            client_message['To'] = email
            try:
                smtp.send_message(client_message)
            except smtplib.SMTPException:
                # Pesanan sudah selamat; klien boleh dihubungi melalui telefon.
                pass
    return admin_ok



def list_orders(conn, status='', limit=200):
    """Senaraikan pesanan untuk paparan admin.

    Args:
        conn: Sambungan psycopg2 aktif.
        status: Tapisan status (`pending`/`paid`/`delivered`/`cancelled`).
        limit: Bilangan baris maksimum.

    Returns:
        Senarai dictionary pesanan, terkini dahulu.
    """
    sql = ("SELECT id, reference, customer_name, customer_phone, "
           "customer_email, plan, amount_sen, order_type, status, "
           "payment_method, payment_reference, paid_at, license_key, "
           "delivered_at, notes, created_at FROM scraper_orders")
    params = []
    if status:
        sql += " WHERE status = %s"
        params.append(status)
    sql += " ORDER BY created_at DESC LIMIT %s"
    params.append(int(limit))
    with conn.cursor() as cursor:
        cursor.execute(sql, tuple(params))
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def get_order(conn, order_id):
    """Ambil satu pesanan mengikut ID.

    Args:
        conn: Sambungan psycopg2 aktif.
        order_id: ID pesanan.

    Returns:
        Dictionary pesanan, atau None.
    """
    with conn.cursor() as cursor:
        cursor.execute(
            """SELECT id, reference, customer_name, customer_phone,
                      customer_email, plan, amount_sen, order_type, status,
                      payment_method, payment_reference, paid_at, license_key,
                      delivered_at, notes, created_at
                 FROM scraper_orders WHERE id = %s""", (int(order_id),))
        row = cursor.fetchone()
        if row is None:
            return None
        columns = [d[0] for d in cursor.description]
        return dict(zip(columns, row))


def mark_paid(conn, order_id, payment_method='', payment_reference=''):
    """Tanda pesanan sebagai dibayar (pengesahan admin).

    Hanya pesanan `pending` boleh ditanda bayar. Ini menghalang admin
    tersilap menanda pesanan yang sudah dihantar atau dibatalkan.

    Args:
        conn: Sambungan psycopg2 aktif.
        order_id: ID pesanan.
        payment_method: Contoh `'DuitNow QR'`, `'Pindahan bank'`.
        payment_reference: Rujukan transaksi bank/DuitNow.

    Returns:
        Dictionary pesanan selepas dikemas kini, atau None jika tiada.

    Raises:
        OrderError: Jika pesanan bukan dalam status `pending`.
    """
    current = get_order(conn, order_id)
    if current is None:
        return None
    if current['status'] != 'pending':
        raise OrderError(
            f"Pesanan {current['reference']} berstatus "
            f"'{current['status']}' — hanya pesanan 'pending' boleh "
            f"ditanda dibayar.")
    with conn.cursor() as cursor:
        cursor.execute(
            """UPDATE scraper_orders
                  SET status = 'paid', payment_method = %s,
                      payment_reference = %s, paid_at = NOW(),
                      updated_at = NOW()
                WHERE id = %s
              RETURNING id""",
            (str(payment_method).strip(), str(payment_reference).strip(),
             int(order_id)))
        cursor.fetchone()
    return get_order(conn, order_id)


def mark_delivered(conn, order_id, license_key):
    """Tanda pesanan sebagai dihantar dengan kunci lesen.

    Args:
        conn: Sambungan psycopg2 aktif.
        order_id: ID pesanan.
        license_key: Kunci lesen yang dijana di Admin-Panel.

    Returns:
        Dictionary pesanan selepas dikemas kini, atau None jika tiada.

    Raises:
        OrderError: Jika kunci kosong atau pesanan belum dibayar.
    """
    key = str(license_key or '').strip().upper()
    if not key:
        raise OrderError('Kunci lesen diperlukan untuk menanda dihantar.')
    current = get_order(conn, order_id)
    if current is None:
        return None
    if current['status'] not in ('paid', 'delivered'):
        raise OrderError(
            f"Pesanan {current['reference']} belum dibayar. "
            f"Sahkan pembayaran terlebih dahulu.")
    with conn.cursor() as cursor:
        cursor.execute(
            """UPDATE scraper_orders
                  SET status = 'delivered', license_key = %s,
                      delivered_at = NOW(), updated_at = NOW()
                WHERE id = %s
              RETURNING id""", (key, int(order_id)))
        cursor.fetchone()
    return get_order(conn, order_id)


def send_license_email(order, whatsapp='60183172114'):
    """Hantar kunci lesen kepada klien selepas pesanan dihantar.

    Args:
        order: Dictionary pesanan dengan `license_key` terisi.
        whatsapp: Nombor WhatsApp sokongan.

    Returns:
        True jika emel berjaya dihantar.

    Raises:
        OrderError: Jika kunci tiada, e-mel klien kosong, atau SMTP belum
            dikonfigurasi.
    """
    if not order or not str(order.get('license_key', '')).strip():
        raise OrderError('Pesanan belum mempunyai kunci lesen.')
    email = str(order.get('customer_email', '')).strip()
    if not email:
        raise OrderError('Pesanan tiada e-mel klien; hantar kunci melalui '
                         'WhatsApp.')
    if not os.environ.get('SMTP_HOST', '').strip():
        raise OrderError('SMTP belum dikonfigurasi.')

    name = order.get('customer_name', 'Pelanggan')
    use_ssl = os.environ.get('SMTP_SSL', 'false').lower() == 'true'
    connection, sender = _smtp_connection()

    message = EmailMessage()
    message['From'] = sender
    message['To'] = email
    message['Subject'] = ('Kunci lesen Architech Scraper anda — '
                          f"{order.get('reference', '')}")
    message.set_content(
        f"Hai {name},\n\n"
        f"Pembayaran anda telah disahkan. Terima kasih!\n\n"
        f"Kod rujukan : {order.get('reference', '-')}\n"
        f"Kunci lesen : {order['license_key']}\n\n"
        f"CARA AKTIFKAN:\n"
        f"1. Buka ArchitechScraper.exe\n"
        f"2. Klik \"Urus Lesen\" (atau dialog aktivasi akan muncul)\n"
        f"3. Tampal kunci lesen di atas\n"
        f"4. Klik AKTIFKAN\n\n"
        f"Jika app tiada, muat turun di:\n"
        f"https://www.architechsystems.my/scraper\n\n"
        f"Masalah? WhatsApp kami: https://wa.me/{whatsapp}\n\n"
        f"Salam,\nPasukan Architech Systems\n")

    with connection as smtp:
        if not use_ssl:
            smtp.starttls(context=ssl.create_default_context())
        smtp.login(os.environ.get('SMTP_USERNAME', ''),
                   os.environ.get('SMTP_PASSWORD', ''))
        smtp.send_message(message)
    return True


def summary(conn):
    """Ringkasan bilangan pesanan mengikut status dan hasil.

    Args:
        conn: Sambungan psycopg2 aktif.

    Returns:
        Dictionary `{'total': n, 'by_status': {...}, 'revenue_sen': n}`.
    """
    with conn.cursor() as cursor:
        cursor.execute("SELECT COUNT(scraper_orders.id) FROM scraper_orders")
        total = int(cursor.fetchone()[0])
        cursor.execute(
            "SELECT status, COUNT(scraper_orders.id),"
            " COALESCE(SUM(amount_sen), 0) FROM scraper_orders"
            " GROUP BY status")
        by_status = {}
        revenue = 0
        for status, count, amount in cursor.fetchall():
            by_status[status] = int(count)
            if status in ('paid', 'delivered'):
                revenue += int(amount)
    return {'total': total, 'by_status': by_status, 'revenue_sen': revenue}

    return get_order(conn, order_id)
