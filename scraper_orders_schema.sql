-- Pesanan Architech Scraper daripada halaman /scraper.
--
-- Aliran:
--   1. Klien isi borang -> baris dicipta dengan status 'pending'
--   2. Emel notifikasi dihantar kepada admin
--   3. Klien bayar melalui DuitNow QR / pindahan bank
--   4. Admin tanda 'paid' + masukkan rujukan pembayaran
--   5. Admin jana kunci lesen di Admin-Panel Workspace 07
--   6. Admin tandakan 'delivered' + masukkan kunci lesen
--   7. Emel kunci lesen dihantar kepada klien secara automatik
--
-- Idempoten: selamat dijalankan berulang kali.

CREATE TABLE IF NOT EXISTS scraper_orders (
    id              BIGSERIAL PRIMARY KEY,
    -- Kod rujukan untuk memadankan bayaran. Contoh: ORD-2026-0001.
    reference       TEXT NOT NULL UNIQUE,

    customer_name   TEXT NOT NULL,
    customer_phone  TEXT NOT NULL,
    customer_email  TEXT NOT NULL DEFAULT '',

    plan            TEXT NOT NULL DEFAULT 'standard',
    amount_sen      INTEGER NOT NULL CHECK (amount_sen >= 0),
    order_type      TEXT NOT NULL DEFAULT 'new'
                    CHECK (order_type IN ('new', 'renewal')),

    status          TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'paid', 'delivered',
                                      'cancelled', 'refunded')),

    -- Butiran pembayaran. Diisi oleh admin selepas bayaran disahkan.
    payment_method  TEXT NOT NULL DEFAULT '',
    payment_reference TEXT NOT NULL DEFAULT '',
    paid_at         TIMESTAMPTZ,

    -- Kunci lesen yang diberikan. Diisi oleh admin semasa deliver.
    license_key     TEXT NOT NULL DEFAULT '',
    delivered_at    TIMESTAMPTZ,

    notes           TEXT NOT NULL DEFAULT '',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_scraper_orders_status
    ON scraper_orders (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_scraper_orders_email
    ON scraper_orders (customer_email);
CREATE INDEX IF NOT EXISTS idx_scraper_orders_created
    ON scraper_orders (created_at DESC);
