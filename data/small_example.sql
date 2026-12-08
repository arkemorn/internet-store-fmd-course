-- Минимальный набор для проверки Q01, Q05 и Q07.
PRAGMA foreign_keys = ON;

CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    order_no TEXT NOT NULL,
    ordered_at TEXT NOT NULL,
    status TEXT NOT NULL,
    total_cents INTEGER NOT NULL,
    shipping_region TEXT
);

CREATE TABLE shipments (
    shipment_id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL UNIQUE REFERENCES orders(order_id),
    status TEXT,
    tracking_no TEXT
);

INSERT INTO orders(order_id,order_no,ordered_at,status,total_cents,shipping_region) VALUES
    (1,'DEMO-001','2026-01-10T10:00:00','paid',1599,'Москва'),
    (2,'DEMO-002','2026-01-15T11:30:00','cancelled',400,NULL);
