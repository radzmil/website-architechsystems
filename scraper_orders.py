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

import html
import logging
import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

#: E-mel sokongan/admin. Notifikasi pesanan dihantar ke sini.
#: Lalai mesti akaun yang benar-benar wujud pada Zoho — e-mel dihantar sebagai
#: `From:` alamat ini sambil login sebagai `SMTP_USERNAME`, jadi alamat yang
#: tidak wujud akan ditolak oleh pelayan. `app.py` sudah menggunakan alamat
#: yang sama untuk borang Hubungi.
SUPPORT_EMAIL = os.environ.get(
    'SUPPORT_EMAIL', 'support@architechsystems.my').strip()

#: Awalan kod rujukan pesanan.
REFERENCE_PREFIX = 'ORD'

#: Logger modul. Menggunakan logger bernama (bukan `root`) supaya amaran emel
#: boleh ditapis dalam log Vercel dan senang dicari.
_LOGGER = logging.getLogger(__name__)

#: Warna jenama untuk e-mel HTML (sama dengan tema laman: indigo + emerald).
_BRAND_ACCENT = '#4f46e5'
_BRAND_OK = '#059669'
_BRAND_WARN = '#b45309'
_BRAND_BG = '#0b0b0d'
_BRAND_CARD = '#15151a'
_BRAND_BORDER = '#2a2a33'
_BRAND_TEXT = '#e4e4e7'
_BRAND_MUTED = '#9ca3af'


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


def _html_cell(value, *, mono=False, color=None, weight='normal',
               size='14px'):
    """Bina satu sel jadual ringkasan yang menonjolkan nilainya.

    Nilai di-escape dengan `html.escape` kerana data datang daripada borang
    klien — tanpa escape, klien boleh menyuntik HTML ke dalam e-mel admin.

    Args:
        value: Teks atau angka untuk dipaparkan.
        mono: True jika nilai patut guna fon monospace (rujukan, kunci).
        color: Warna CSS untuk nilai. Lalai warna teks biasa.
        weight: Ketebalan fon CSS (`normal`, `600`, `700`).
        size: Saiz fon CSS.

    Returns:
        String HTML untuk satu `<td>`.
    """
    family = ("'JetBrains Mono', ui-monospace, Consolas, monospace" if mono
              else "'Inter', Helvetica, Arial, sans-serif")
    style = (f"padding:10px 0;text-align:right;font-family:{family};"
             f"font-size:{size};font-weight:{weight};"
             f"color:{color or _BRAND_TEXT};")
    return (f'<td style="{style}">{html.escape(str(value))}</td>')


def _html_label(label):
    """Bina satu sel label kiri untuk jadual ringkasan.

    Args:
        label: Nama medan (contoh `'Jumlah'`).

    Returns:
        String HTML untuk satu `<td>`.
    """
    style = (f"padding:10px 0;text-align:left;font-family:'Inter',"
             f"Helvetica,Arial,sans-serif;font-size:12px;letter-spacing:.04em;"
             f"text-transform:uppercase;color:{_BRAND_MUTED};")
    return f'<td style="{style}">{html.escape(str(label))}</td>'


def _html_rows(rows):
    """Gabungkan beberapa pasangan label/nilai menjadi baris jadual.

    Args:
        rows: Senarai tuple `(label, nilai_html)`. `nilai_html` mesti sudah
            dijana oleh `_html_cell()` supaya escape berlaku sekali sahaja.

    Returns:
        String HTML bagi semua `<tr>`.
    """
    parts = []
    for label, value_html in rows:
        parts.append(
            f'<tr style="border-bottom:1px solid {_BRAND_BORDER};">'
            f'{_html_label(label)}{value_html}</tr>')
    return ''.join(parts)


def _html_highlight(inner_html, *, color=_BRAND_ACCENT, label=''):
    """Bina blok tersorot untuk item yang paling penting dalam e-mel.

    Digunakan untuk kod rujukan (admin) dan kunci lesen (klien) supaya mata
    terus tertuju ke situ walaupun e-mel dibaca sepintas lalu.

    Args:
        inner_html: Kandungan yang SUDAH di-escape.
        color: Warna aksen blok.
        label: Kapsyen kecil di atas kandungan.

    Returns:
        String HTML blok tersorot.
    """
    caption = ''
    if label:
        caption = (f'<div style="font-family:\'Inter\',Helvetica,Arial,'
                   f'sans-serif;font-size:11px;letter-spacing:.12em;'
                   f'text-transform:uppercase;color:{color};'
                   f'margin-bottom:6px;">{html.escape(label)}</div>')
    return (
        f'<div style="margin:18px 0;padding:16px 18px;border-radius:10px;'
        f'background:{_BRAND_CARD};border:1px solid {color};">'
        f'{caption}'
        f'<div style="font-family:\'JetBrains Mono\',ui-monospace,Consolas,'
        f'monospace;font-size:20px;font-weight:700;letter-spacing:.06em;'
        f'color:{color};word-break:break-all;">{inner_html}</div>'
        f'</div>')


def _html_note(text, *, color=_BRAND_WARN):
    """Bina blok nota penting (contoh: langkah seterusnya untuk admin).

    Args:
        text: Teks nota. Akan di-escape.
        color: Warna aksen sempadan dan teks.

    Returns:
        String HTML blok nota.
    """
    return (
        f'<div style="margin:18px 0;padding:14px 16px;border-radius:10px;'
        f'background:transparent;border-left:4px solid {color};">'
        f'<p style="margin:0;font-family:\'Inter\',Helvetica,Arial,sans-serif;'
        f'font-size:13px;line-height:1.6;color:{_BRAND_TEXT};">'
        f'{html.escape(str(text))}</p></div>')


def _html_shell(title, kicker, body_html, *, accent=_BRAND_ACCENT):
    """Balut kandungan dalam templat e-mel HTML ringkas.

    Guna jadual dan gaya inline supaya paparan seragam dalam Gmail, Outlook
    dan Apple Mail (klien e-mel menyekat `<style>` luaran).

    Args:
        title: Tajuk besar (`<h1>`).
        kicker: Kapsyen kecil di atas tajuk.
        body_html: Kandungan utama yang sudah dijana.
        accent: Warna jalur atas.

    Returns:
        Dokumen HTML lengkap sebagai string.
    """
    return f"""<!DOCTYPE html>
<html lang="ms"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:24px;background:{_BRAND_BG};">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
       style="max-width:600px;margin:0 auto;background:{_BRAND_CARD};
              border:1px solid {_BRAND_BORDER};border-radius:14px;
              border-top:4px solid {accent};">
<tr><td style="padding:28px 26px;">
<div style="font-family:'Inter',Helvetica,Arial,sans-serif;font-size:11px;
            letter-spacing:.16em;text-transform:uppercase;
            color:{_BRAND_MUTED};margin-bottom:8px;">
{html.escape(kicker)}</div>
<h1 style="margin:0 0 16px;font-family:'Inter',Helvetica,Arial,sans-serif;
           font-size:22px;line-height:1.3;color:#ffffff;font-weight:800;">
{html.escape(title)}</h1>
{body_html}
</td></tr>
<tr><td style="padding:0 26px 22px;">
<p style="margin:0;font-family:'Inter',Helvetica,Arial,sans-serif;
          font-size:11px;line-height:1.6;color:{_BRAND_MUTED};">
Architech Systems (003893898-X) &middot; Laman Niaga, Ampang Waterfront,
68000 Ampang, Selangor</p>
</td></tr>
</table>
</body></html>"""


def build_admin_order_html(order, amount):
    """Bina versi HTML e-mel notifikasi admin.

    Item yang disorot: **kod rujukan** (blok indigo besar), **jumlah** (hijau,
    tebal) dan blok nota langkah seterusnya supaya admin tidak terlepas.

    Args:
        order: Dictionary pesanan daripada `create_order()`.
        amount: Jumlah sudah diformat, contoh `'RM99.00'`.

    Returns:
        Dokumen HTML lengkap sebagai string.
    """
    rows = _html_rows([
        ('Nama klien', _html_cell(order.get('customer_name', '-'),
                                  weight='700', size='15px')),
        ('Telefon', _html_cell(order.get('customer_phone', '-'), mono=True)),
        ('E-mel', _html_cell(order.get('customer_email', '') or '-')),
        ('Pakej', _html_cell(order.get('plan', '-'))),
        ('Jumlah', _html_cell(amount, color=_BRAND_OK, weight='700',
                              size='18px')),
        ('Jenis', _html_cell(order.get('order_type', 'new'))),
        ('Masa pesanan', _html_cell(order.get('created_at', '-'), mono=True)),
    ])
    body = (
        _html_highlight(html.escape(order.get('reference', '-')),
                        color=_BRAND_ACCENT, label='Kod rujukan pesanan')
        + f'<table role="presentation" width="100%" cellpadding="0"'
          f' cellspacing="0" style="border-collapse:collapse;">{rows}</table>'
        + _html_note(
            'Langkah seterusnya: (1) Tunggu bayaran DuitNow QR daripada '
            'klien. (2) Sahkan bayaran dalam Admin-Panel → Workspace 07. '
            '(3) Jana kunci lesen dan hantar kepada klien.')
    )
    return _html_shell(
        'Pesanan Scraper baharu', f'Architech Scraper · {amount}', body)


def build_client_order_html(order, amount, download_url='', whatsapp='60183172114'):
    """Bina versi HTML e-mel pengesahan untuk klien.

    Item yang disorot: **kod rujukan** (blok indigo) dan **jumlah** (hijau),
    diikuti arahan bayaran bernombor dan butang muat turun.

    Args:
        order: Dictionary pesanan daripada `create_order()`.
        amount: Jumlah sudah diformat, contoh `'RM99.00'`.
        download_url: Pautan ZIP percubaan, jika ada.
        whatsapp: Nombor WhatsApp sokongan.

    Returns:
        Dokumen HTML lengkap sebagai string.
    """
    name = order.get('customer_name', 'Pelanggan')
    rows = _html_rows([
        ('Pakej', _html_cell(order.get('plan', '-'))),
        ('Jumlah', _html_cell(amount, color=_BRAND_OK, weight='700',
                              size='18px')),
        ('Status', _html_cell('Menunggu bayaran', color=_BRAND_WARN,
                              weight='700')),
    ])
    steps = (
        f'<p style="margin:0 0 10px;font-family:\'Inter\',Helvetica,Arial,'
        f'sans-serif;font-size:14px;line-height:1.7;color:{_BRAND_TEXT};">'
        f'Hai <strong>{html.escape(str(name))}</strong>, terima kasih kerana '
        f'memesan Architech Scraper. Butiran pesanan anda:</p>'
        f'<table role="presentation" width="100%" cellpadding="0"'
        f' cellspacing="0" style="border-collapse:collapse;">{rows}</table>'
        + _html_note(
            'CARA BAYAR — 1. Kami akan hubungi anda melalui WhatsApp untuk '
            'kod DuitNow QR. 2. Sertakan kod rujukan di atas semasa membuat '
            'bayaran. 3. Selepas bayaran disahkan, kunci lesen akan '
            'diemelkan.', color=_BRAND_WARN))
    if download_url:
        steps += (
            f'<div style="margin:18px 0 8px;padding:14px 16px;'
            f'border-radius:10px;border:1px solid {_BRAND_OK};">'
            f'<p style="margin:0 0 10px;font-family:\'Inter\',Helvetica,'
            f'Arial,sans-serif;font-size:13px;line-height:1.6;'
            f'color:{_BRAND_TEXT};">'
            f'<strong style="color:{_BRAND_OK};">Percubaan 14 hari percuma'
            f'</strong> — mula serta-merta sekarang, kemudian naik taraf '
            f'apabila kunci lesen tiba.</p>'
            f'<a href="{html.escape(download_url)}" '
            f'style="display:inline-block;padding:10px 18px;border-radius:8px;'
            f'background:{_BRAND_OK};color:#000000;font-family:\'Inter\','
            f'Helvetica,Arial,sans-serif;font-size:13px;font-weight:700;'
            f'text-decoration:none;">Muat turun sekarang</a></div>')
    steps += (
        f'<p style="margin:16px 0 0;font-family:\'Inter\',Helvetica,Arial,'
        f'sans-serif;font-size:13px;line-height:1.6;color:{_BRAND_MUTED};">'
        f'Ada soalan? WhatsApp kami: '
        f'<a href="https://wa.me/{html.escape(str(whatsapp))}" '
        f'style="color:{_BRAND_ACCENT};">wa.me/{html.escape(str(whatsapp))}'
        f'</a></p>')
    return _html_shell(
        'Pesanan anda diterima',
        f'Architech Scraper · {order.get("reference", "-")}',
        _html_highlight(html.escape(order.get('reference', '-')),
                        color=_BRAND_ACCENT,
                        label='Kod rujukan pesanan') + steps)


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
    # Versi HTML: rujukan, jumlah dan langkah seterusnya disorot. Klien e-mel
    # tanpa sokongan HTML kekal menerima teks polos di atas.
    admin_message.add_alternative(
        build_admin_order_html(order, amount), subtype='html')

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
        client_message.add_alternative(
            build_client_order_html(order, amount,
                                    download_url=download_url,
                                    whatsapp=whatsapp), subtype='html')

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
    client_ok = None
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
                client_ok = True
            except smtplib.SMTPException as error:
                # Pesanan sudah selamat dalam pangkalan data dan emel admin
                # sudah keluar, jadi kegagalan ini tidak membatalkan apa-apa.
                # Ia tetap direkod supaya admin tahu klien tidak menerima
                # pengesahan dan perlu dihubungi melalui telefon/WhatsApp.
                client_ok = False
                _LOGGER.warning(
                    'Emel pengesahan klien gagal untuk pesanan %s (%s): %s',
                    reference, email, error)
    if admin_ok and client_ok is False:
        _LOGGER.warning(
            'Pesanan %s disimpan, tetapi klien %s hanya boleh dihubungi '
            'melalui telefon/WhatsApp.', reference, order.get(
                'customer_phone', '-'))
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


def build_license_email_html(order, whatsapp='60183172114'):
    """Bina versi HTML e-mel kunci lesen kepada klien.

    Item yang disorot: **kunci lesen** (blok emerald besar, monospace) dan
    **kod rujukan**. Langkah aktivasi dipaparkan bernombor.

    Args:
        order: Dictionary pesanan dengan `license_key` terisi.
        whatsapp: Nombor WhatsApp sokongan.

    Returns:
        Dokumen HTML lengkap sebagai string.
    """
    key = str(order.get('license_key', '')).strip()
    reference = str(order.get('reference', '-'))
    rows = _html_rows([
        ('Kod rujukan', _html_cell(reference, mono=True)),
        ('Status bayaran', _html_cell('Disahkan', color=_BRAND_OK,
                                      weight='700')),
        ('Produk', _html_cell('Architech Scraper')),
    ])
    steps = (
        f'<p style="margin:0 0 10px;font-family:\'Inter\',Helvetica,Arial,'
        f'sans-serif;font-size:14px;line-height:1.7;color:{_BRAND_TEXT};">'
        f'Hai <strong>{html.escape(str(order.get("customer_name", "Pelanggan")))}'
        f'</strong>, pembayaran anda telah disahkan. Terima kasih!</p>'
        + _html_highlight(html.escape(key), color=_BRAND_OK,
                          label='Kunci lesen anda')
        + f'<table role="presentation" width="100%" cellpadding="0"'
          f' cellspacing="0" style="border-collapse:collapse;">{rows}</table>'
        + _html_note(
            'CARA AKTIFKAN — 1. Buka ArchitechScraper.exe. 2. Klik "Urus '
            'Lesen" (atau dialog aktivasi akan muncul). 3. Tampal kunci lesen '
            'di atas. 4. Klik AKTIFKAN.', color=_BRAND_OK)
        + f'<p style="margin:16px 0 0;font-family:\'Inter\',Helvetica,Arial,'
          f'sans-serif;font-size:13px;line-height:1.6;color:{_BRAND_MUTED};">'
          f'Jika app tiada, muat turun di '
          f'<a href="https://www.architechsystems.my/scraper" '
          f'style="color:{_BRAND_ACCENT};">architechsystems.my/scraper</a>'
          f'. Masalah? WhatsApp '
          f'<a href="https://wa.me/{html.escape(str(whatsapp))}" '
          f'style="color:{_BRAND_ACCENT};">wa.me/{html.escape(str(whatsapp))}'
          f'</a></p>'
    )
    return _html_shell(
        'Kunci lesen anda sedia', f'Architech Scraper · {reference}', steps,
        accent=_BRAND_OK)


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
    # Versi HTML: kunci lesen disorot dalam blok emerald supaya mudah
    # disalin. Teks polos kekal untuk klien e-mel tanpa sokongan HTML.
    message.add_alternative(
        build_license_email_html(order, whatsapp=whatsapp), subtype='html')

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

