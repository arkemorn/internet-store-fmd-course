PRAGMA foreign_keys = ON;

-- Справочники покупателей, категорий и товаров.
CREATE TABLE IF NOT EXISTS customers (
    customer_id       INTEGER PRIMARY KEY,
    source_customer_key TEXT NOT NULL UNIQUE,
    full_name         TEXT NOT NULL CHECK (length(trim(full_name)) > 0),
    email             TEXT UNIQUE,
    region             TEXT,
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    category_id INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE CHECK (length(trim(name)) > 0)
);

CREATE TABLE IF NOT EXISTS products (
    product_id  INTEGER PRIMARY KEY,
    sku         TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL CHECK (length(trim(name)) > 0),
    category_id INTEGER NOT NULL REFERENCES categories(category_id) ON DELETE RESTRICT,
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    stock_qty   INTEGER NOT NULL DEFAULT 0 CHECK (stock_qty >= 0),
    active      INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
);

-- Заказы и их позиции. Цена в позиции сохраняется на момент заказа.
CREATE TABLE IF NOT EXISTS orders (
    order_id         INTEGER PRIMARY KEY,
    order_no         TEXT NOT NULL UNIQUE,
    customer_id      INTEGER NOT NULL REFERENCES customers(customer_id) ON DELETE RESTRICT,
    ordered_at       TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('new','paid','processing','shipped','delivered','cancelled')),
    shipping_region  TEXT,
    shipping_cents   INTEGER NOT NULL DEFAULT 0 CHECK (shipping_cents >= 0),
    total_cents      INTEGER NOT NULL CHECK (total_cents >= 0),
    canceled_at      TEXT,
    CHECK ((status = 'cancelled' AND canceled_at IS NOT NULL) OR
           (status <> 'cancelled' AND canceled_at IS NULL))
);

CREATE TABLE IF NOT EXISTS order_items (
    item_id             INTEGER PRIMARY KEY,
    order_id            INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE RESTRICT,
    product_id          INTEGER NOT NULL REFERENCES products(product_id) ON DELETE RESTRICT,
    quantity            INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_cents    INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    discount_cents      INTEGER NOT NULL DEFAULT 0 CHECK (discount_cents >= 0),
    line_total_cents    INTEGER GENERATED ALWAYS AS (quantity * unit_price_cents - discount_cents) VIRTUAL,
    CHECK (discount_cents <= quantity * unit_price_cents),
    UNIQUE (order_id, product_id)
);

-- Платежи, отправления и история изменений статуса.
CREATE TABLE IF NOT EXISTS payments (
    payment_id          INTEGER PRIMARY KEY,
    order_id            INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE RESTRICT,
    provider            TEXT NOT NULL,
    external_payment_id TEXT NOT NULL,
    amount_cents        INTEGER NOT NULL CHECK (amount_cents > 0),
    status              TEXT NOT NULL CHECK (status IN ('pending','succeeded','failed','refunded')),
    paid_at             TEXT,
    UNIQUE (provider, external_payment_id)
);

CREATE TABLE IF NOT EXISTS shipments (
    shipment_id INTEGER PRIMARY KEY,
    order_id    INTEGER NOT NULL UNIQUE REFERENCES orders(order_id) ON DELETE RESTRICT,
    carrier     TEXT NOT NULL,
    tracking_no TEXT UNIQUE,
    status      TEXT NOT NULL CHECK (status IN ('created','in_transit','delivered','cancelled')),
    shipped_at  TEXT,
    delivered_at TEXT,
    CHECK (delivered_at IS NULL OR shipped_at IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS order_status_history (
    event_id      INTEGER PRIMARY KEY,
    order_id      INTEGER NOT NULL REFERENCES orders(order_id) ON DELETE RESTRICT,
    old_status    TEXT CHECK (old_status IS NULL OR old_status IN ('new','paid','processing','shipped','delivered','cancelled')),
    new_status    TEXT NOT NULL CHECK (new_status IN ('new','paid','processing','shipped','delivered','cancelled')),
    changed_at    TEXT NOT NULL,
    actor         TEXT NOT NULL,
    reason        TEXT
);

-- Индексы для поиска заказов и связанных записей.
CREATE INDEX IF NOT EXISTS idx_orders_customer_date ON orders(customer_id, ordered_at);
CREATE INDEX IF NOT EXISTS idx_orders_status_date ON orders(status, ordered_at);
CREATE INDEX IF NOT EXISTS idx_items_product ON order_items(product_id);
CREATE INDEX IF NOT EXISTS idx_history_order_time ON order_status_history(order_id, changed_at);
