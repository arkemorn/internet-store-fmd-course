PRAGMA foreign_keys = ON;

-- Измерения задают признаки для группировки заказов.
CREATE TABLE IF NOT EXISTS dim_date (
    date_key   INTEGER PRIMARY KEY,
    full_date  TEXT NOT NULL UNIQUE,
    year_num   INTEGER NOT NULL,
    month_num  INTEGER NOT NULL CHECK (month_num BETWEEN 1 AND 12),
    month_name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_region (
    region_key  INTEGER PRIMARY KEY,
    region_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dim_status (
    status_key  INTEGER PRIMARY KEY,
    status_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS dim_customer (
    customer_key INTEGER PRIMARY KEY,
    customer_id  INTEGER NOT NULL UNIQUE REFERENCES customers(customer_id),
    customer_name TEXT NOT NULL
);

-- Зерно: одна строка на один операционный заказ.
CREATE TABLE IF NOT EXISTS fact_orders (
    order_id          INTEGER PRIMARY KEY REFERENCES orders(order_id),
    date_key          INTEGER NOT NULL REFERENCES dim_date(date_key),
    region_key        INTEGER NOT NULL REFERENCES dim_region(region_key),
    status_key        INTEGER NOT NULL REFERENCES dim_status(status_key),
    customer_key      INTEGER NOT NULL REFERENCES dim_customer(customer_key),
    order_count       INTEGER NOT NULL DEFAULT 1 CHECK (order_count = 1),
    gross_amount_cents INTEGER NOT NULL CHECK (gross_amount_cents >= 0),
    sales_amount_cents INTEGER NOT NULL CHECK (sales_amount_cents >= 0),
    cancelled_count   INTEGER NOT NULL CHECK (cancelled_count IN (0, 1)),
    CHECK ((cancelled_count = 1 AND sales_amount_cents = 0) OR cancelled_count = 0)
);

CREATE INDEX IF NOT EXISTS idx_fact_date_region ON fact_orders(date_key, region_key);
