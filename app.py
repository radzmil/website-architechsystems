import logging
import json
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import parseaddr
from datetime import datetime
from xml.etree.ElementTree import Element, SubElement, tostring
from urllib.parse import urlsplit
from urllib.parse import urlencode
from urllib.parse import parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from pathlib import Path

from flask import Flask, render_template, request, flash, redirect, url_for, Response, jsonify, session, g
import psycopg2
import scraper_orders

# Local development only: hosting environment variables take precedence.
_local_env = Path(__file__).with_name('.env')
if _local_env.is_file():
    for _line in _local_env.read_text(encoding='utf-8-sig').splitlines():
        _line = _line.strip()
        if not _line or _line.startswith('#') or '=' not in _line:
            continue
        _name, _value = _line.split('=', 1)
        _name = _name.strip()
        if _name in ('ASAI_API_KEY', 'ASAI_MODEL', 'API_BASE_URL',
                     'DEEPGRAM_API_KEY', 'CARTESIA_API_KEY', 'CARTESIA_VOICE_ID', 'DATABASE_URL',
                     'DATABASE_PUBLIC_URL_DB_ARCHITECH_CORE'):
            os.environ.setdefault(_name, _value.strip().strip('"\''))

# Local development: dedicated core DB credential lives in the untracked workspace .env.
_workspace_env = Path(__file__).parent.parent / '.env'
if not os.environ.get('DATABASE_PUBLIC_URL_DB_ARCHITECH_CORE') and _workspace_env.is_file():
    for _line in _workspace_env.read_text(encoding='utf-8-sig').splitlines():
        _name, _separator, _value = _line.strip().partition('=')
        if _separator and _name == 'DATABASE_PUBLIC_URL_DB_ARCHITECH_CORE':
            os.environ['DATABASE_PUBLIC_URL_DB_ARCHITECH_CORE'] = _value.strip().strip('"\'')
            break

app = Flask(__name__)
# Require a persistent secret in production; never use a publicly known fallback.
app.secret_key = os.environ.get('SECRET_KEY') or os.urandom(32)
app.config['MAX_CONTENT_LENGTH'] = 2 * 1024 * 1024
# Kuki sesi hanya dihantar melalui HTTPS (Vercel sentiasa HTTPS), tidak boleh
# dibaca JavaScript, dan tidak dihantar bersama permintaan rentas laman —
# melindungi borang daripada CSRF ringkas tanpa memecahkan penggunaan biasa.
# `SESSION_COOKIE_SECURE` dimatikan dalam ujian kerana klien ujian Flask
# berjalan pada http://localhost dan tidak akan menyimpan kuki Secure.
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=not app.config.get('TESTING', False),
)

def _clean_scalar(value, default=''):
    """Bersihkan nilai skalar (harga, saiz, versi) daripada aksara halimunan.

    Nilai yang ditampal ke dashboard Vercel kerap membawa BOM UTF-8 (`\\ufeff`)
    atau aksara lebar-sifar di hadapan. Untuk URL, `_clean_url()` sudah
    membuangnya, tetapi nilai seperti `SCRAPER_PRICE_FIRST_YEAR` pula tidak —
    harga `"\\ufeff99"` muncul sebagai `RM` diikuti aksara halimunan dalam
    mesej WhatsApp dan pada halaman jualan.

    Args:
        value: Nilai mentah daripada persekitaran.
        default: Nilai lalai jika kosong selepas pembersihan.

    Returns:
        Nilai bersih, atau `default`.
    """
    if value is None:
        return default
    cleaned = str(value).replace('\ufeff', '').replace('\u200b', '')
    cleaned = cleaned.strip().strip('"').strip("'").strip()
    return cleaned or default


def _clean_url(value, default=''):
    """Bersihkan URL daripada aksara yang sering tersalah masuk.

    Apabila URL ditampal ke dashboard Vercel, beberapa masalah biasa berlaku:

    - BOM UTF-8 (`\ufeff`) di hadapan — sangat kerap apabila nilai disalin
      daripada Notepad atau Excel. BOM muncul sebagai `%EF%BB%BF` dalam URL
      dan merosakkan pautan sepenuhnya.
    - Ruang atau baris baharu di hujung.
    - Tanda petik (`"` atau `'`) daripada salinan .env.
    - Bilangan garis miring berlebihan di hujung (`//`).

    Args:
        value: Nilai mentah daripada persekitaran.
        default: Nilai lalai jika kosong selepas pembersihan.

    Returns:
        URL bersih tanpa garis miring di hujung, atau `default`.
    """
    if not value:
        return default
    # Buang BOM, ruang tak kelihatan, dan petik pembalut.
    cleaned = str(value).replace('\ufeff', '').strip().strip('"').strip("'").strip()
    if not cleaned:
        return default
    # Jika nilai mengandungi lebih daripada satu 'https://' (contoh URL salah
    # terlekat di hadapan nilai betul), ambil yang TERAKHIR — URL sebenar
    # biasanya berada di hujung selepas tampalan berulang.
    for scheme in ('https://', 'http://'):
        if cleaned.count(scheme) > 1:
            cleaned = scheme + cleaned.rsplit(scheme, 1)[1]
            break
    # Buang sisa teks sebelum skema (contoh '/\ufeff' atau domain lama).
    for scheme in ('https://', 'http://'):
        index = cleaned.find(scheme)
        if index > 0:
            cleaned = cleaned[index:]
            break
    return cleaned.rstrip('/')


# Gateway AI prabayar (projek Railway berasingan). Boleh ditukar melalui
# pemboleh ubah persekitaran AI_GATEWAY_URL tanpa mengubah template.
#
# DIBERSIHKAN melalui _clean_url: nilai dalam dashboard Vercel kerap mengandungi
# BOM atau ruang yang tidak kelihatan. Tanpa pembersihan, pautan menjadi
# `https://www.architechsystems.my/%EF%BB%BFhttps:/serverai...` — rosak.
AI_GATEWAY_URL = _clean_url(
    os.environ.get('AI_GATEWAY_URL'),
    'https://serverai.architechsystems.my')

# ------------------------------------------------------------------ ARRESTRUCT
# Produk desktop. Laman jualan di /arrestruct; API lesen di Railway.
#
# ARRESTRUCT_DOWNLOAD_URL menunjuk ke fail .exe (GitHub Releases disyorkan).
# Jangan simpan .exe 36 MB dalam repo Vercel — had deployment 50 MB.
ARRESTRUCT_DOWNLOAD_URL = os.environ.get('ARRESTRUCT_DOWNLOAD_URL', '').strip()

# Nombor WhatsApp untuk pesanan lesen, tanpa '+' dan tanpa sengkang.
ARRESTRUCT_WHATSAPP = os.environ.get(
    'ARRESTRUCT_WHATSAPP', '60183172114').strip()

# Versi yang dipaparkan pada halaman muat turun. Kemas kini apabila .exe baharu.
ARRESTRUCT_VERSION = _clean_scalar(os.environ.get('ARRESTRUCT_VERSION'), '1.0.0')

# Saiz fail untuk paparan (bukan dikira automatik — elak muat turun semasa render).
ARRESTRUCT_SIZE_MB = _clean_scalar(os.environ.get('ARRESTRUCT_SIZE_MB'), '36')

# Harga pakej (RM). Kosong = papar "Hubungi". Ditukar melalui env atau template.
#
# Lalai disamakan dengan harga sebenar yang dipaparkan pada /arrestruct
# (Personal RM99, Business RM249 setahun). Sebelum ini lalai kosong, jadi
# kad perbandingan pada /pricing memaparkan "—" apabila env tidak disalin ke
# deployment baharu — harga betul wujud pada env Vercel tetapi hilang pada
# preview deployment dan pembangunan setempat.
ARRESTRUCT_PRICES = {
    'trial': _clean_scalar(os.environ.get('ARRESTRUCT_PRICE_TRIAL'), '0'),
    'personal': _clean_scalar(os.environ.get('ARRESTRUCT_PRICE_PERSONAL'), '99'),
    'business': _clean_scalar(os.environ.get('ARRESTRUCT_PRICE_BUSINESS'), '249'),
}

# Video demo pada halaman Arrestruct (seksyen #demo).
#
# Terima bentuk URL:
#   - YouTube   : https://www.youtube.com/watch?v=XXXX atau https://youtu.be/XXXX
#   - Vimeo     : https://vimeo.com/123456789
#   - Google Drive: https://drive.google.com/file/d/<ID>/view?usp=sharing
#   - Fail terus: https://contoh.com/arrestruct-demo.mp4 (atau .webm / .ogg)
#
# Jika kosong ATAU tidak sah, seksyen video tidak dipaparkan — halaman tetap
# berfungsi seperti biasa.
ARRESTRUCT_DEMO_VIDEO_URL = _clean_url(os.environ.get('ARRESTRUCT_DEMO_VIDEO_URL'))

# ------------------------------------------------------------------- SCRAPER
# Produk desktop kedua. Laman jualan di /scraper.
#
# SCRAPER_DOWNLOAD_URL menunjuk ke ZIP (GitHub Releases disyorkan). Build
# foldered diperlukan kerana pemasangan Chromium memerlukan driver Playwright
# yang dibundel — ZIP menyimpan struktur folder itu.
SCRAPER_DOWNLOAD_URL = os.environ.get('SCRAPER_DOWNLOAD_URL', '').strip()

# Nombor WhatsApp untuk pesanan lesen Scraper (lalai sama dengan syarikat).
SCRAPER_WHATSAPP = os.environ.get(
    'SCRAPER_WHATSAPP', '60183172114').strip()

# Versi yang dipaparkan. Kemas kini apabila ZIP baharu dimuat naik.
SCRAPER_VERSION = _clean_scalar(os.environ.get('SCRAPER_VERSION'), '1.0.0')

# Saiz ZIP untuk paparan (bukan dikira automatik). 287 MB sejak Chromium
# dibundel bersama ZIP — sebelum ini 78 MB kerana pelanggan memuat turun
# Chromium secara berasingan selepas memasang.
SCRAPER_SIZE_MB = _clean_scalar(os.environ.get('SCRAPER_SIZE_MB'), '287')

# Harga pakej (RM). Kosong = papar "Hubungi".
# Satu pakej sahaja: RM99 tahun pertama, RM149 renew. Percubaan 14 hari percuma.
SCRAPER_PRICES = {
    'first_year': _clean_scalar(os.environ.get('SCRAPER_PRICE_FIRST_YEAR'), '99'),
    'renewal': _clean_scalar(os.environ.get('SCRAPER_PRICE_RENEWAL'), '149'),
}

# Video demo pada halaman Scraper (seksyen #demo). Kosong = tiada video.
SCRAPER_DEMO_VIDEO_URL = _clean_url(os.environ.get('SCRAPER_DEMO_VIDEO_URL'))

# Format fail video yang boleh dimainkan terus oleh pelayar (tanpa embed).
_VIDEO_FILE_EXTENSIONS = {
    '.mp4': 'video/mp4',
    '.webm': 'video/webm',
    '.ogg': 'video/ogg',
    '.ogv': 'video/ogg',
}

# ID video YouTube/Vimeo: 11 aksara base64url (YouTube) atau digit (Vimeo).
_EMBED_ID_RE = re.compile(r'^[A-Za-z0-9_-]{6,20}$')

# ID fail Google Drive: 28-45 aksara base64url (contoh
# `1KnjiBpLkwEwFjB7HsQ2r3uZ-5diuKONR`).
_DRIVE_ID_RE = re.compile(r'^[A-Za-z0-9_-]{20,64}$')

# Host Google Drive yang sah untuk pautan kongsi `/file/d/<ID>/...`.
_DRIVE_HOSTS = ('drive.google.com',)


def _google_drive_file_id(parsed):
    """Ambil ID fail daripada pautan kongsi Google Drive.

    Pautan `/view?usp=drive_link` ialah halaman pemapar Drive, BUKAN video —
    memasukkan URL itu ke `src` iframe akan gagal. Embed yang betul ialah
    `/file/d/<ID>/preview`. Fungsi ini menyokong bentuk biasa:

    - `https://drive.google.com/file/d/<ID>/view?usp=sharing`
    - `https://drive.google.com/file/d/<ID>/preview`
    - `https://drive.google.com/d/<ID>/edit`
    - `https://drive.google.com/open?id=<ID>`

    Args:
        parsed: Hasil `urlsplit()` URL kongsi.

    Returns:
        ID fail jika sah, atau None.
    """
    parts = [part for part in parsed.path.split('/') if part]
    # Buang segmen 'file' / 'u/0' di hadapan; ID sentiasa selepas 'd'.
    if 'd' in parts:
        index = parts.index('d')
        candidate = parts[index + 1] if len(parts) > index + 1 else ''
    else:
        # Bentuk lama/ringkas: /open?id=<ID> atau /uc?id=<ID>.
        candidate = (parse_qs(parsed.query).get('id') or [''])[0]
    if candidate and _DRIVE_ID_RE.match(candidate):
        return candidate
    return None


def resolve_demo_video(raw_url):
    """Tukar URL video mentah kepada butiran yang selamat untuk template.

    Nilai daripada pemboleh ubah persekitaran tidak boleh terus dimasukkan ke
    atribut `src` iframe — URL jahat (contoh `javascript:`) akan menjadi
    kelemahan XSS. Fungsi ini hanya memulangkan bentuk yang dijangka:

    - `{'kind': 'embed', 'provider': 'YouTube'|'Vimeo'|'Google Drive', 'src': ...}`
      untuk video yang dipaparkan melalui iframe embed.
    - `{'kind': 'file', 'mime': ..., 'src': ...}`
      untuk fail video yang dimainkan terus oleh `<video>`.

    Semua URL yang tidak dikenali (atau bukan https) menghasilkan `None`
    supaya template menyembunyikan seksyen video sepenuhnya.

    Args:
        raw_url: Nilai `ARRESTRUCT_DEMO_VIDEO_URL` selepas pembersihan.

    Returns:
        dict atau None.
    """
    if not raw_url:
        return None
    parsed = urlsplit(raw_url)
    if (parsed.scheme != 'https' or not parsed.hostname
            or parsed.username or parsed.password):
        return None
    host = parsed.hostname.lower()
    path = parsed.path

    # ---- YouTube ---------------------------------------------------------
    if host in ('youtu.be',):
        candidate = path.strip('/').split('/')[0]
        if _EMBED_ID_RE.match(candidate):
            return {'kind': 'embed', 'provider': 'YouTube',
                    'src': 'https://www.youtube-nocookie.com/embed/' + candidate}
        return None
    if host in ('youtube.com', 'www.youtube.com', 'm.youtube.com'):
        if path.rstrip('/') in ('/watch', ''):
            candidate = (parse_qs(parsed.query).get('v') or [''])[0]
        elif path.startswith('/embed/') or path.startswith('/shorts/'):
            candidate = path.strip('/').split('/')[1]
        else:
            return None
        if _EMBED_ID_RE.match(candidate):
            return {'kind': 'embed', 'provider': 'YouTube',
                    'src': 'https://www.youtube-nocookie.com/embed/' + candidate}
        return None

    # ---- Vimeo -----------------------------------------------------------
    if host in ('vimeo.com', 'www.vimeo.com', 'player.vimeo.com'):
        parts = [part for part in path.split('/') if part]
        if parts and parts[0] == 'video' and len(parts) > 1:
            parts = parts[1:]
        if not parts or not parts[0].isdigit():
            return None
        return {'kind': 'embed', 'provider': 'Vimeo',
                'src': 'https://player.vimeo.com/video/' + parts[0]}

    # ---- Google Drive ----------------------------------------------------
    # Pautan kongsi (`/view?usp=drive_link`) mesti ditukar kepada `/preview`,
    # jika tidak iframe hanya memaparkan halaman Drive atau gagal.
    # Fail mesti dikongsi "Anyone with the link" — jika tidak, Drive memaparkan
    # skrin log masuk di dalam iframe.
    if host in _DRIVE_HOSTS:
        drive_id = _google_drive_file_id(parsed)
        if drive_id:
            return {'kind': 'embed', 'provider': 'Google Drive',
                    'src': 'https://drive.google.com/file/d/' + drive_id + '/preview'}
        return None

    # ---- Fail video terus ------------------------------------------------
    suffix = Path(path).suffix.lower()
    if suffix in _VIDEO_FILE_EXTENSIONS:
        return {'kind': 'file', 'mime': _VIDEO_FILE_EXTENSIONS[suffix],
                'src': raw_url}

    return None




@app.before_request
def check_post_origin():
    if request.method != 'POST':
        return None
    origin = request.headers.get('Origin')
    if origin:
        allowed = urlsplit(PUBLIC_URL)
        supplied = urlsplit(origin)
        if (supplied.scheme, supplied.netloc) != (allowed.scheme, allowed.netloc) and (
                supplied.scheme, supplied.netloc) != (request.scheme, request.host):
            return jsonify(error='Asal permintaan tidak dibenarkan.'), 403
    return None


@app.before_request
def arrestruct_subdomain_landing():
    """Pada subdomain Arrestruct, '/' memaparkan halaman produk terus.

    Subdomain `arrestruct.architechsystems.my` dipetakan ke projek Vercel yang
    sama. Tanpa ini, pengunjung nampak halaman utama syarikat dan perlu klik
    pautan Arrestruct — mengelirukan untuk kempen pemasaran produk tunggal.

    Hanya '/' dialihkan; laluan lain (contoh '/contact') kekal pada website
    utama supaya navigasi tidak patah.
    """
    host = (request.host or '').split(':')[0].strip().lower()
    if host == 'arrestruct.architechsystems.my' and request.path == '/':
        return redirect('/arrestruct')
    return None


SUPPORT_EMAIL = 'support@architechsystems.my'
PUBLIC_URL = 'https://www.architechsystems.my'
SEO_PAGES = {
    '/': ('Architech Systems | Business Automation in Malaysia', 'Architech Systems builds business automation, WhatsApp solutions and software systems for Malaysian organisations.'),
    '/solutions': ('Business Automation Solutions | Architech Systems Malaysia', 'Explore software engineering, WhatsApp automation and business system solutions by Architech Systems in Malaysia.'),
    '/pricing': ('Products and Subscriptions | Architech Systems Malaysia', 'Compare business automation and AI Call Centre packages, setup fees and monthly pricing from Architech Systems Malaysia.'),
    '/marketplace': ('Digital Marketplace | Architech Systems Malaysia', 'Explore digital products from Architech Systems Malaysia.'),
    '/about': ('About Architech Systems | Malaysian Software Engineering', 'Learn about Architech Systems, a registered software engineering business in Malaysia.'),
    '/policy': ('Privacy Policy and Terms | Architech Systems', 'Read the privacy policy and service terms for Architech Systems.'),
    '/contact': ('Contact Architech Systems | Malaysia', 'Contact Architech Systems about business automation and software solutions in Malaysia.'),
}


@app.context_processor
def seo_context():
    title, description = SEO_PAGES.get(request.path, ('Architech Systems Demo', 'Explore a simulated Architech Systems product demonstration.'))
    return dict(seo_title=title, seo_description=description,
                seo_canonical=PUBLIC_URL + request.path,
                seo_image=PUBLIC_URL + url_for('static', filename='logo.png'),
                seo_organization={'@context': 'https://schema.org', '@type': 'Organization',
                                  'name': 'Architech Systems', 'url': PUBLIC_URL,
                                  'logo': PUBLIC_URL + url_for('static', filename='logo.png'),
                                  'email': SUPPORT_EMAIL},
                seo_noindex=request.path not in SEO_PAGES,
                analytics_enabled=os.environ.get('VERCEL_WEB_ANALYTICS') == 'true',
                visitor_count=getattr(g, 'visitor_count', None),
                ai_gateway_url=AI_GATEWAY_URL)


@app.before_request
def count_public_visitor():
    """Count one browser session on public HTML pages; never count API or crawlers."""
    if (request.method != 'GET' or request.path not in SEO_PAGES or
            any(token in request.headers.get('User-Agent', '').lower()
                for token in ('bot', 'spider', 'crawler'))):
        return
    database_url = os.environ.get('DATABASE_PUBLIC_URL_DB_ARCHITECH_CORE')
    if not database_url:
        return
    try:
        with psycopg2.connect(database_url, connect_timeout=3) as conn:
            with conn.cursor() as cursor:
                cursor.execute('''CREATE TABLE IF NOT EXISTS website_visitor_counter (
                    id INTEGER PRIMARY KEY CHECK (id = 1), total BIGINT NOT NULL)''')
                cursor.execute('''INSERT INTO website_visitor_counter (id, total)
                    VALUES (1, 797) ON CONFLICT (id) DO NOTHING''')
                if not session.get('website_visitor_counted'):
                    cursor.execute('''UPDATE website_visitor_counter SET total = total + 1
                        WHERE id = 1 RETURNING total''')
                    g.visitor_count = cursor.fetchone()[0]
                else:
                    cursor.execute('SELECT total FROM website_visitor_counter WHERE id = 1')
                    g.visitor_count = cursor.fetchone()[0]
        if not session.get('website_visitor_counted'):
            session['website_visitor_counted'] = True
    except psycopg2.Error:
        app.logger.exception('Visitor counter unavailable')


@app.route('/robots.txt')
def robots():
    return Response('User-agent: *\nAllow: /\nSitemap: ' + PUBLIC_URL + '/sitemap.xml\n', mimetype='text/plain')


@app.route('/sitemap.xml')
def sitemap():
    root = Element('urlset', xmlns='http://www.sitemaps.org/schemas/sitemap/0.9')
    for path in SEO_PAGES:
        SubElement(SubElement(root, 'url'), 'loc').text = PUBLIC_URL + path
    return Response(tostring(root, encoding='utf-8', xml_declaration=True), mimetype='application/xml')


def send_contact_emails(name, email, message):
    host = os.environ.get('SMTP_HOST')
    username = os.environ.get('SMTP_USERNAME')
    password = os.environ.get('SMTP_PASSWORD')
    if not all((host, username, password)):
        raise RuntimeError('SMTP_HOST, SMTP_USERNAME and SMTP_PASSWORD must be configured')

    port = int(os.environ.get('SMTP_PORT', '587'))
    use_ssl = os.environ.get('SMTP_SSL', 'false').lower() == 'true'

    incoming = EmailMessage()
    incoming['From'] = SUPPORT_EMAIL
    incoming['To'] = SUPPORT_EMAIL
    incoming['Reply-To'] = email
    incoming['Subject'] = 'Mesej baharu daripada borang Hubungi Architech Systems'
    incoming.set_content(f'Nama: {name}\nE-mel: {email}\n\nMesej:\n{message}')

    reply = EmailMessage()
    reply['From'] = SUPPORT_EMAIL
    reply['To'] = email
    reply['Subject'] = 'Terima kasih kerana menghubungi Architech Systems'
    reply.set_content(
        f'Hai {name},\n\nTerima kasih kerana menghubungi Architech Systems. '
        'Kami telah menerima mesej anda dan pasukan kami akan membalas secepat mungkin.\n\n'
        'Salam,\nPasukan Architech Systems\n'
    )

    connection = (smtplib.SMTP_SSL(host, port, timeout=15) if use_ssl
                  else smtplib.SMTP(host, port, timeout=15))
    with connection as smtp:
        if not use_ssl:
            smtp.starttls(context=ssl.create_default_context())
        smtp.login(username, password)
        smtp.send_message(incoming)
        try:
            smtp.send_message(reply)
        except smtplib.SMTPException:
            app.logger.exception('Contact received, but automatic reply failed')
            return False
    return True

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/solutions')
def solutions():
    return render_template('solutions.html')

@app.route('/pricing')
def pricing():
    demo_url = os.environ.get('VOICE_DEMO_URL', '').strip().rstrip('/')
    parsed = urlsplit(demo_url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
            or parsed.path or parsed.query or parsed.fragment):
        demo_url = None
    # Harga produk dipaparkan pada kad perbandingan. Dihantar sebagai
    # pemboleh ubah template supaya nilai dalam `app.py` (dan env Vercel)
    # kekal satu sumber kebenaran — halaman /scraper dan /arrestruct
    # membaca nilai yang sama.
    return render_template(
        'pricing.html', voice_demo_url=demo_url,
        scraper_price_first=SCRAPER_PRICES['first_year'],
        scraper_price_renewal=SCRAPER_PRICES['renewal'],
        arrestruct_packages=_arrestruct_packages())


@app.get('/marketplace')
def marketplace():
    products = []
    catalog_unavailable = False
    database_url = os.environ.get('DATABASE_URL')
    if not database_url:
        catalog_unavailable = True
    else:
        try:
            with psycopg2.connect(database_url, connect_timeout=5) as conn:
                with conn.cursor() as cursor:
                    cursor.execute('''SELECT id, name, description, price_sen, image_url
                        FROM marketplace_products WHERE active = TRUE
                        ORDER BY created_at DESC, id DESC LIMIT 100''')
                    products = [dict(id=row[0], name=row[1], description=row[2],
                                     price=f'{row[3] // 100}.{row[3] % 100:02d}', image_url=row[4])
                                for row in cursor.fetchall()]
                    cursor.execute("SELECT to_regclass('public.marketplace_product_images')")
                    if cursor.fetchone()[0]:
                        cursor.execute('SELECT product_id FROM marketplace_product_images WHERE product_id = ANY(%s)',
                                       ([item['id'] for item in products],))
                        uploaded_ids = {row[0] for row in cursor.fetchall()}
                        for item in products:
                            if item['id'] in uploaded_ids:
                                item['image_url'] = url_for('marketplace_product_image', product_id=item['id'])
        except psycopg2.Error:
            app.logger.exception('Marketplace catalog unavailable')
            catalog_unavailable = True
    response = Response(render_template('marketplace.html', products=products,
                                        catalog_unavailable=catalog_unavailable))
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.get('/marketplace/beli/<int:product_id>')
def marketplace_buy(product_id):
    """Rekod pesanan marketplace dan halakan pembeli ke WhatsApp bot.

    Aliran: butang Beli -> rekod `marketplace_orders` (status pending) ->
    WhatsApp bot dengan kod rujukan. Pautan muat turun TIDAK dihantar di sini;
    ia hanya dihantar melalui e-mel selepas admin mengesahkan bayaran.

    Args:
        product_id: ID produk dalam `marketplace_products`.
    """
    import hashlib

    database_url = _marketplace_db_url()
    if not database_url:
        app.logger.error('Tiada pangkalan data marketplace yang boleh disambung')
        return redirect(url_for('marketplace'))
    client_id = (os.environ.get('CLIENT_ID', '')
                 .replace('\ufeff', '').replace('\u200b', '')
                 .strip().strip('"').strip("'"))
    if not client_id.isdigit():
        app.logger.error('CLIENT_ID tidak sah untuk pesanan marketplace')
        return redirect(url_for('marketplace'))
    try:
        with psycopg2.connect(database_url, connect_timeout=8) as conn:
            with conn.cursor() as cursor:
                cursor.execute('''SELECT id, name, price_sen FROM marketplace_products
                    WHERE id = %s AND active = TRUE''', (product_id,))
                product = cursor.fetchone()
                if not product:
                    return redirect(url_for('marketplace'))
                cursor.execute('''CREATE TABLE IF NOT EXISTS marketplace_orders (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    client_id INTEGER NOT NULL,
                    reference TEXT NOT NULL,
                    product_id BIGINT NOT NULL,
                    product_name TEXT NOT NULL,
                    price_sen INTEGER NOT NULL CHECK (price_sen > 0),
                    buyer_name TEXT NOT NULL DEFAULT '',
                    buyer_email TEXT NOT NULL DEFAULT '',
                    buyer_phone TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    delivered_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())''')
                # Pangkalan data sedia ada mungkin dicipta tanpa DEFAULT pada
                # buyer_email — selaraskan supaya pesanan boleh dicipta sebelum
                # e-mel diketahui (bot mengisi kemudian dalam chat).
                cursor.execute("ALTER TABLE marketplace_orders "
                               "ALTER COLUMN buyer_email SET DEFAULT ''")
                reference = f"MP-{product[0]}-{hashlib.sha256(os.urandom(16)).hexdigest()[:6].upper()}"
                cursor.execute('''INSERT INTO marketplace_orders
                    (client_id, reference, product_id, product_name, price_sen,
                     buyer_email)
                    VALUES (%s, %s, %s, %s, %s, '')''',
                               (int(client_id), reference, product[0], product[1], product[2]))
                # Pembeli melengkapkan e-mel mereka dalam chat bot.
                message = (
                    f"[dari website] Saya nak beli marketplace {reference}\n"
                    f"Produk: {product[1]}\n"
                    f"Harga: RM{product[2] / 100:.2f}")
        whatsapp = os.environ.get('MARKETPLACE_WHATSAPP', '60183172114')
        return redirect(f"https://wa.me/{whatsapp}?{urlencode({'text': message})}")
    except psycopg2.Error:
        app.logger.exception('Gagal mencipta pesanan marketplace')
        return redirect(url_for('marketplace'))


@app.get('/muat-turun/<token>')
def download_product(token):
    """Sahkan token muat turun dan halakan pembeli ke fail Drive.

    Token dijana bot selepas bayaran disahkan, unik per pesanan dan tamat
    tempoh (lalai 72 jam). Pautan Drive mentah tidak pernah dipaparkan di
    halaman awam — hanya melalui token ini.

    Args:
        token: Token daripada e-mel pembeli.
    """
    import re
    from datetime import datetime, timezone

    database_url = _marketplace_db_url()
    if not database_url or not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', token or ''):
        return render_template('download_error.html',
                               message='Pautan tidak sah atau tidak lengkap.'), 404
    # Buang BOM/ruang/petik yang mungkin terlekat semasa nilai env disalin.
    database_url = database_url.replace('\ufeff', '').strip().strip('"').strip("'")
    try:
        with psycopg2.connect(database_url, connect_timeout=8,
                              sslmode='prefer') as conn:
            with conn.cursor() as cursor:
                cursor.execute('''SELECT reference, product_id, buyer_email, expires_at,
                        used_at, files FROM marketplace_downloads WHERE token = %s''', (token,))
                row = cursor.fetchone()
                if not row:
                    return render_template('download_error.html',
                                           message='Pautan tidak sah atau sudah dipadam.'), 404
                if row[3] < datetime.now(timezone.utc):
                    return render_template(
                        'download_error.html',
                        message='Pautan ini telah tamat tempoh. Hubungi sales@architechsystems.my '
                                'dengan kod rujukan pesanan anda untuk pautan baharu.'), 410
                cursor.execute('UPDATE marketplace_downloads SET used_at = NOW() '
                               'WHERE token = %s', (token,))
                cursor.execute('SELECT name, delivery_url FROM marketplace_products '
                               'WHERE id = %s', (row[1],))
                product = cursor.fetchone()
        if not product:
            return render_template('download_error.html',
                                   message='Produk tidak lagi tersedia.'), 404

        # Produk berpecah: senarai bahagian disimpan semasa token dijana.
        parts = row[5] or []
        if isinstance(parts, str):
            import json as _json
            try:
                parts = _json.loads(parts)
            except ValueError:
                parts = []
        for item in parts:
            try:
                item['mb'] = round(int(item.get('size') or 0) / 1024 / 1024)
            except (TypeError, ValueError):
                item['mb'] = 0

        match = re.search(r'drive\.google\.com/(?:file/d/|open\?id=)([A-Za-z0-9_-]{20,64})',
                          product[1] or '')
        folder = re.search(r'drive\.google\.com/drive/(?:u/\d+/)?folders/([A-Za-z0-9_-]{20,64})',
                           product[1] or '')
        if folder:
            drive_url = f'https://drive.google.com/drive/folders/{folder.group(1)}'
        elif match:
            drive_url = f'https://drive.google.com/file/d/{match.group(1)}/view'
        else:
            # Bukan pautan Drive — mesti URL http(s) biasa (contoh: blob Vercel,
            # Railway, atau CDN). Menyokong kedua-duanya supaya produk lama
            # tidak pecah semasa penghijrahan.
            candidate = (product[1] or '').strip()
            if not re.match(r'^https?://', candidate):
                app.logger.error('delivery_url tidak sah untuk produk %s', row[1])
                return render_template('download_error.html',
                                       message='Pautan produk tidak sah. Hubungi sales@architechsystems.my.'), 500
            drive_url = candidate

        # Mesej sokongan sedia tulis. SENGAJA bermula "BANTUAN PESANAN" dan
        # membawa kod rujukan: bot WhatsApp menjawab pertanyaan jualan biasa
        # dengan senarai harga, jadi pelanggan yang SUDAH BAYAR akan menerima
        # jawapan harga jika mesej berbunyi seperti pertanyaan biasa.
        # Awalan ini membolehkan bot mengesan kes selepas bayar dan
        # mengeskalakannya kepada admin.
        support_message = (
            f"BANTUAN PESANAN {row[0]}\n\n"
            f"Saya sudah bayar untuk {product[0]}.\n"
            f"Masalah: "
        )
        return render_template('download_ready.html', product_name=product[0],
                               reference=row[0], download_url=drive_url,
                               parts=parts, buyer_email=row[2] or '',
                               support_whatsapp=SCRAPER_WHATSAPP,
                               support_message=support_message,
                               support_email=SUPPORT_EMAIL)
    except psycopg2.Error:
        app.logger.exception('Semakan token muat turun gagal')
        return render_template('download_error.html',
                               message='Sistem tidak dapat disemak. Sila cuba lagi.'), 503


def _marketplace_db_url():
    """Pilih URL pangkalan data marketplace yang benar-benar boleh disambung.

    `DATABASE_URL_MARKETPLACE` diutamakan (jika diset dan sihat), kemudian
    `DATABASE_URL`. Jika kedua-duanya ada tetapi yang pertama rosak, fungsi
    ini memilih yang berjaya disambung supaya pesanan tidak hilang senyap.

    Returns:
        URL yang sah, atau string kosong.
    """
    candidates = [os.environ.get('DATABASE_URL_MARKETPLACE'),
                  os.environ.get('DATABASE_URL')]
    for url in candidates:
        clean = (url or '').replace('\ufeff', '').strip().strip('"').strip("'")
        if not clean:
            continue
        try:
            with psycopg2.connect(clean, connect_timeout=6, sslmode='prefer') as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT to_regclass('public.marketplace_products')")
                    if cur.fetchone()[0]:
                        return clean
        except psycopg2.Error:
            app.logger.warning('Marketplace DB calon gagal disambung; cuba seterusnya')
    return ''


def _arrestruct_packages():
    """Bina senarai pakej Arrestruct untuk halaman jualan dan /pricing.

    Satu sumber kebenaran: halaman `/arrestruct` dan kad perbandingan pada
    `/pricing` mesti memaparkan harga, had dan ciri yang sama. Sebelum ini
    senarai ini disalin dua kali dalam fail, jadi perubahan harga mudah
    tertinggal pada satu halaman.

    Returns:
        Senarai dictionary pakej, termasuk `popular` dan `free` untuk
        kawalan paparan template.
    """
    return [
        {
            'key': 'trial',
            'name': 'Trial',
            'name_en': 'Trial',
            'duration': '14 hari',
            'duration_en': '14 days',
            'pcs': 1,
            'sources': 1,
            'price': ARRESTRUCT_PRICES['trial'] or '0',
            'free': True,
            'features': [
                'Imbas & kelaskan fail automatik',
                'Kesan fail duplikat',
                'Mod dry-run (tiada perubahan)',
            ],
            'features_en': [
                'Automatic scan & file classification',
                'Duplicate detection',
                'Dry-run mode (no changes)',
            ],
        },
        {
            'key': 'personal',
            'name': 'Personal',
            'name_en': 'Personal',
            'duration': '1 tahun',
            'duration_en': '1 year',
            'pcs': 1,
            'sources': 1,
            'price': ARRESTRUCT_PRICES['personal'],
            'free': False,
            'features': [
                'Semua ciri Trial',
                'Baiki struktur folder',
                'Quarantine untuk duplikat',
                'Sokongan WhatsApp',
            ],
            'features_en': [
                'Everything in Trial',
                'Folder structure repair',
                'Quarantine for duplicates',
                'WhatsApp support',
            ],
        },
        {
            'key': 'business',
            'name': 'Business',
            'name_en': 'Business',
            'duration': '1 tahun',
            'duration_en': '1 year',
            'pcs': 3,
            'sources': 4,
            'price': ARRESTRUCT_PRICES['business'],
            'free': False,
            'popular': True,
            'features': [
                'Semua ciri Personal',
                '3 komputer',
                '4 pemacu serentak',
                'Sesuai kedai repair',
                'Sokongan keutamaan',
            ],
            'features_en': [
                'Everything in Personal',
                '3 computers',
                '4 drives at once',
                'Ideal for repair shops',
                'Priority support',
            ],
        },
    ]


@app.get('/arrestruct')
def arrestruct():
    """Laman jualan Arrestruct — ciri, harga, muat turun, langganan.

    Halaman ini juga boleh dicapai melalui subdomain
    `arrestruct.architechsystems.my` yang dipetakan ke projek Vercel yang sama.
    """
    packages = _arrestruct_packages()
    response = Response(render_template(
        'arrestruct.html',
        packages=packages,
        download_url=ARRESTRUCT_DOWNLOAD_URL,
        whatsapp=ARRESTRUCT_WHATSAPP,
        version=ARRESTRUCT_VERSION,
        size_mb=ARRESTRUCT_SIZE_MB,
        demo_video=resolve_demo_video(ARRESTRUCT_DEMO_VIDEO_URL),
    ))
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.post('/arrestruct/subscribe')
def arrestruct_subscribe():
    """Terima permintaan langganan dan hantar mesej WhatsApp sedia tulis.

    Tiada gerbang pembayaran: permintaan direkodkan dan pengguna diarahkan ke
    WhatsApp dengan butiran pesanan. Admin menjana kunci melalui Admin-Panel
    kemudian menghantar kunci kepada pelanggan.
    """
    name = request.form.get('name', '').strip()[:100]
    email = request.form.get('email', '').strip()[:160]
    phone = request.form.get('phone', '').strip()[:40]
    package = request.form.get('package', 'personal').strip()

    allowed = {'trial', 'personal', 'business'}
    if package not in allowed:
        package = 'personal'

    errors = []
    if len(name) < 2:
        errors.append('Nama diperlukan.' if session.get('lang') != 'en' else 'Name is required.')
    # Semakan e-mel ringkas: cukup untuk menolak input sampah, bukan RFC penuh.
    if email and ('@' not in email or email.startswith('@') or email.endswith('@')):
        errors.append('E-mel tidak sah.' if session.get('lang') != 'en' else 'Invalid email.')
    if len(phone.replace(' ', '').replace('-', '')) < 9:
        errors.append('Nombor telefon diperlukan.' if session.get('lang') != 'en' else 'Phone number is required.')

    if errors:
        for message in errors:
            flash(message, 'error')
        return redirect(url_for('arrestruct') + '#harga')

    # Bina mesej WhatsApp sedia hantar. Nombor pelanggan kekal dalam borang
    # kerana wa.me hanya menyasarkan nombor peniaga.
    #
    # Penanda `[dari website]` dan frasa produk yang tepat diperlukan supaya
    # bot boleh mencipta pesanan + kod rujukan secara automatik. Tanpa ini,
    # pelanggan terpaksa memilih pakej sekali lagi dalam chat.
    product_phrase = {
        'trial': 'arrestruct trial',
        'personal': 'arrestruct personal',
        'business': 'arrestruct business',
    }[package]
    label = {'trial': 'Trial (14 hari)', 'personal': 'Personal (1 tahun)',
             'business': 'Business (1 tahun)'}[package]
    text = (
        f"[dari website] Saya nak beli {product_phrase}{chr(10)}"
        f"Pakej: {label}{chr(10)}"
        f"Nama: {name}{chr(10)}"
        f"E-mel: {email or '-'}{chr(10)}"
        f"Telefon: {phone}"
    )
    target = f"https://wa.me/{ARRESTRUCT_WHATSAPP}?{urlencode({'text': text})}"
    return redirect(target, code=303)


@app.get('/scraper')
def scraper():
    """Laman jualan Architech Scraper — ciri, harga, muat turun, langganan.

    Struktur sama seperti `/arrestruct` supaya kedua-dua produk desktop
    Architech Sistem kelihatan sekeluarga.

    Satu pakej sahaja (RM99 tahun pertama, RM149 renew) supaya keputusan
    beli mudah. Percubaan 14 hari disertakan dalam app, bukan pakej berasingan.
    """
    packages = [
        {
            'key': 'standard',
            'name': 'Architech Scraper',
            'name_en': 'Architech Scraper',
            'duration': '1 tahun',
            'duration_en': '1 year',
            'pcs': 1,
            'searches': 0,
            'price': SCRAPER_PRICES['first_year'] or '99',
            'renewal': SCRAPER_PRICES['renewal'] or '149',
            'free': False,
            'popular': True,
            'features': [
                'Carian Google Maps tanpa had kata kunci',
                'Carian tanpa had harian',
                '1 PC (boleh dipindah dengan reset)',
                'Eksport CSV penuh',
                'Percubaan percuma 14 hari disertakan',
                'Sokongan WhatsApp',
            ],
            'features_en': [
                'Unlimited Google Maps keyword searches',
                'Unlimited daily searches',
                '1 PC (transferable via reset)',
                'Full CSV export',
                'Free 14-day trial included',
                'WhatsApp support',
            ],
        },
    ]
    response = Response(render_template(
        'scraper.html',
        packages=packages,
        download_url=SCRAPER_DOWNLOAD_URL,
        whatsapp=SCRAPER_WHATSAPP,
        version=SCRAPER_VERSION,
        size_mb=SCRAPER_SIZE_MB,
        demo_video=resolve_demo_video(SCRAPER_DEMO_VIDEO_URL),
    ))
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.post('/scraper/subscribe')
def scraper_subscribe():
    """Terima permintaan langganan Scraper dan hantar mesej WhatsApp sedia tulis.

    Tiada gerbang pembayaran: pelanggan bayar melalui kaedah yang admin
    tetapkan (pindahan bank / DuitNow), kemudian admin menjana kunci lesen di
    Admin-Panel Workspace 07 dan menghantar kepada pelanggan.
    """
    name = request.form.get('name', '').strip()[:100]
    email = request.form.get('email', '').strip()[:160]
    phone = request.form.get('phone', '').strip()[:40]
    # Satu pakej sahaja — medan `package` dikekalkan untuk keserasian borang
    # lama dan bot WhatsApp, tetapi nilainya sentiasa 'standard'.
    package = 'standard'

    english = session.get('lang') == 'en'
    errors = []
    if len(name) < 2:
        errors.append('Name is required.' if english else 'Nama diperlukan.')
    # Semakan e-mel ringkas: cukup untuk menolak input sampah, bukan RFC penuh.
    if email and ('@' not in email or email.startswith('@')
                  or email.endswith('@')):
        errors.append('Invalid email.' if english else 'E-mel tidak sah.')
    if len(phone.replace(' ', '').replace('-', '')) < 9:
        errors.append('Phone number is required.' if english
                      else 'Nombor telefon diperlukan.')

    if errors:
        for message in errors:
            flash(message, 'error')
        return redirect(url_for('scraper') + '#harga')

    # Penanda `[dari website]` dan frasa produk yang tepat membolehkan bot
    # WhatsApp mencipta pesanan + kod rujukan secara automatik.
    price = SCRAPER_PRICES['first_year'] or '99'
    text = (
        f"[dari website] Saya nak beli architech scraper{chr(10)}"
        f"Pakej: Langganan 1 tahun - RM{price} (renew RM"
        f"{SCRAPER_PRICES['renewal'] or '149'}){chr(10)}"
        f"Nama: {name}{chr(10)}"
        f"E-mel: {email or '-'}{chr(10)}"
        f"Telefon: {phone}"
    )
    target = (f"https://wa.me/{SCRAPER_WHATSAPP}?"
              f"{urlencode({'text': text})}")

    # ---------------------------------------------------- simpan + emel
    # Pesanan disimpan dalam pangkalan data DAN emel dihantar supaya admin
    # tidak bergantung pada WhatsApp sahaja. Kegagalan (DB atau SMTP) tidak
    # menghalang klien daripada diarahkan ke WhatsApp — pesanan masih sampai.
    _record_scraper_order(name, phone, email)
    return redirect(target, code=303)


def _scraper_amount_sen():
    """Harga tahun pertama dalam sen untuk jadual pesanan.

    Returns:
        Integer sen (RM99 → 9900). Lalai 9900 jika nilai tidak sah.
    """
    try:
        ringgit = float(SCRAPER_PRICES['first_year'] or '99')
    except (TypeError, ValueError):
        ringgit = 99.0
    return int(round(ringgit * 100))


def _record_scraper_order(name, phone, email):
    """Simpan pesanan dan hantar emel notifikasi; senyap jika gagal.

    Args:
        name: Nama klien.
        phone: Nombor telefon klien.
        email: E-mel klien (boleh kosong — emel klien dilangkau).
    """
    order = None
    database_url = os.environ.get('DATABASE_URL', '').strip()
    if database_url:
        try:
            with psycopg2.connect(database_url, connect_timeout=8) as conn:
                with conn.cursor():
                    scraper_orders.ensure_schema(conn)
                order = scraper_orders.create_order(
                    conn, name, phone, email,
                    amount_sen=_scraper_amount_sen(),
                    plan='standard', order_type='new')
                conn.commit()
        except (psycopg2.Error, scraper_orders.OrderError):
            app.logger.exception('Pesanan Scraper gagal disimpan')
            order = None

    # Emel tetap dihantar walaupun DB gagal, supaya pesanan tidak hilang.
    fallback = {
        'reference': 'TANPA-RUJUKAN',
        'customer_name': name,
        'customer_phone': phone,
        'customer_email': email,
        'plan': 'standard',
        'amount_sen': _scraper_amount_sen(),
        'order_type': 'new',
        'created_at': datetime.now().strftime('%d/%m/%Y %H:%M'),
    }
    try:
        scraper_orders.send_order_emails(
            order or fallback, download_url=SCRAPER_DOWNLOAD_URL,
            whatsapp=SCRAPER_WHATSAPP)
    except (OSError, smtplib.SMTPException, RuntimeError,
            scraper_orders.OrderError):
        # Klien masih diarahkan ke WhatsApp; admin nampak pesanan di sana.
        app.logger.exception('Emel pesanan Scraper gagal dihantar')


@app.get('/marketplace/images/<int:product_id>')
def marketplace_product_image(product_id):
    database_url = os.environ.get('DATABASE_URL')
    if not database_url:
        return '', 404
    try:
        with psycopg2.connect(database_url, connect_timeout=5) as conn:
            with conn.cursor() as cursor:
                cursor.execute('''SELECT i.content, i.mime_type FROM marketplace_product_images i
                    JOIN marketplace_products p ON p.id=i.product_id
                    WHERE p.id=%s AND p.active=TRUE''', (product_id,))
                image = cursor.fetchone()
        if image and image[1] in ('image/png', 'image/jpeg', 'image/webp'):
            response = Response(bytes(image[0]), mimetype=image[1])
            response.headers['Cache-Control'] = 'public, max-age=300'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            return response
    except psycopg2.Error:
        app.logger.exception('Marketplace image unavailable')
    return '', 404

@app.route('/demo-dashboard')
def demo_dashboard():
    return render_template('demo_dashboard.html')

@app.route('/demo-ai-call-centre')
def demo_ai_call_centre():
    return render_template('demo_ai_call_centre.html')


@app.post('/demo-ai-call-centre/chat')
def demo_voice_chat():
    if request.content_length is None or request.content_length > 4096:
        return jsonify(error='Permintaan terlalu besar.'), 413
    payload = request.get_json(silent=True)
    message = payload.get('message') if isinstance(payload, dict) else None
    history = payload.get('history', []) if isinstance(payload, dict) else None
    if not isinstance(message, str) or not message.strip() or len(message) > 300:
        return jsonify(error='Mesej tidak sah.'), 400
    if (not isinstance(history, list) or len(history) > 8 or
            any(not isinstance(item, dict) or item.get('role') not in ('user', 'assistant') or
                not isinstance(item.get('content'), str) or not item['content'].strip() or
                len(item['content']) > 700 for item in history)):
        return jsonify(error='Sejarah perbualan tidak sah.'), 400
    key = os.environ.get('ASAI_API_KEY', '').strip()
    model = os.environ.get('ASAI_MODEL', '').strip()
    base = os.environ.get('API_BASE_URL', '').strip().rstrip('/')
    parsed = urlsplit(base)
    if (not key or not model or parsed.scheme != 'https' or not parsed.hostname or
            parsed.username or parsed.password or parsed.query or parsed.fragment or
            parsed.path not in ('', '/v1')):
        return jsonify(error='API chat belum dikonfigurasi dengan betul.'), 503
    messages = [{'role': 'system', 'content': (
        'Anda Leea Bot, pembantu demo suara Architech Systems. Berbual secara mesra dalam Bahasa Melayu, '
        'jawab ringkas (1-2 ayat) supaya sesuai untuk suara. Jika ditanya harga atau fakta yang tidak '
        'disahkan, jangan reka jawapan; sarankan hubungi pasukan Architech Systems. '
        'Jangan minta data peribadi atau rahsia. Ini simulasi, bukan panggilan telefon sebenar.'
    )}, *[{'role': item['role'], 'content': item['content']} for item in history],
                {'role': 'user', 'content': message.strip()}]
    upstream = Request(base + '/chat/completions', data=json.dumps({
        'model': model, 'messages': messages, 'max_tokens': 200,
    }).encode('utf-8'), headers={
        'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'
    }, method='POST')
    try:
        with urlopen(upstream, timeout=20) as result:
            data = json.load(result)
        reply = data['choices'][0]['message']['content']
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError('Empty chat response')
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, TypeError):
        app.logger.warning('Demo chat provider unavailable')
        return jsonify(error='Leea Bot tidak dapat menjawab sekarang. Sila cuba lagi.'), 502
    return jsonify(reply=reply.strip()[:700])


@app.post('/demo-ai-call-centre/transcribe')
def demo_voice_transcribe():
    if request.content_length is None or request.content_length > 2 * 1024 * 1024:
        return jsonify(error='Rakaman terlalu besar atau kosong.'), 413
    content_type = request.content_type.split(';')[0].lower() if request.content_type else ''
    if content_type not in ('audio/webm', 'audio/ogg', 'audio/mp4'):
        return jsonify(error='Format rakaman tidak disokong.'), 400
    audio = request.get_data(cache=False)
    if not audio:
        return jsonify(error='Rakaman kosong.'), 400
    key = os.environ.get('DEEPGRAM_API_KEY')
    if not key:
        return jsonify(error='Deepgram belum dikonfigurasi.'), 503
    upstream = Request('https://api.deepgram.com/v1/listen?' + urlencode({
        'model': 'nova-3', 'language': 'ms', 'smart_format': 'true'
    }), data=audio, headers={'Authorization': 'Token ' + key, 'Content-Type': content_type}, method='POST')
    try:
        with urlopen(upstream, timeout=25) as result:
            transcript = json.load(result)['results']['channels'][0]['alternatives'][0]['transcript']
        if not isinstance(transcript, str):
            raise ValueError('Invalid transcript')
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, IndexError):
        app.logger.exception('Deepgram transcription failed')
        return jsonify(error='Transkripsi gagal. Sila taip soalan.'), 502
    return jsonify(transcript=transcript[:300])


@app.post('/demo-ai-call-centre/tts')
def demo_voice_tts():
    if request.content_length is None or request.content_length > 4096:
        return jsonify(error='Teks terlalu panjang.'), 413
    payload = request.get_json(silent=True)
    text = payload.get('text') if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip() or len(text) > 1000:
        return jsonify(error='Teks tidak sah.'), 400
    key = os.environ.get('CARTESIA_API_KEY')
    voice = os.environ.get('CARTESIA_VOICE_ID')
    if not key or not voice:
        return jsonify(error='Cartesia belum dikonfigurasi.'), 503
    upstream = Request('https://api.cartesia.ai/tts/bytes', data=json.dumps({
        'model_id': 'sonic-3.6', 'transcript': text, 'voice': voice, 'language': 'ms',
        'output_format': {'container': 'wav', 'encoding': 'pcm_s16le', 'sample_rate': 44100}
    }).encode('utf-8'), headers={
        'Authorization': 'Bearer ' + key, 'Cartesia-Version': '2026-08-14',
        'Content-Type': 'application/json'
    }, method='POST')
    try:
        with urlopen(upstream, timeout=20) as result:
            audio = result.read(10 * 1024 * 1024 + 1)
        if not audio or len(audio) > 10 * 1024 * 1024:
            raise ValueError('Invalid audio')
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        app.logger.exception('Cartesia synthesis failed')
        return jsonify(error='Audio Cartesia gagal; jawapan teks masih tersedia.'), 502
    return Response(audio, mimetype='audio/wav', headers={'Cache-Control': 'no-store'})

@app.route('/demo-gerak-gempur')
def demo_gerak_gempur():
    return render_template('demo_gerak_gempur.html')

@app.route('/about')
def about():
    return render_template('about.html')
    
@app.route('/policy')
def policy():
    return render_template('policy.html')

@app.route('/contact', methods=['GET', 'POST'])
def contact():
    if request.method == 'POST':
        if request.content_length is None or request.content_length > 8192:
            return render_template('contact.html'), 413
        if request.form.get('website'):
            return render_template('contact.html'), 400
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip()
        message = request.form.get('message', '').strip()
        if (not name or len(name) > 120 or not message or len(message) > 4000 or
                not email or len(email) > 254 or parseaddr(email)[1] != email or
                '@' not in email or '\n' in email or '\r' in email):
            flash('invalid', 'error')
            return render_template('contact.html'), 400

        try:
            replied = send_contact_emails(name, email, message)
        except (OSError, smtplib.SMTPException, RuntimeError, ValueError):
            app.logger.exception('Contact email delivery failed')
            flash('delivery_failed', 'error')
            return render_template('contact.html'), 503

        if replied:
            flash('sent', 'success')
        else:
            flash('reply_failed', 'error')
        return redirect(url_for('contact'))
        
    return render_template('contact.html')

if __name__ == '__main__':
    # Buka di port lalai 5000, tambah debug=True untuk mudah kesan error
    app.run(debug=True, port=5000)
