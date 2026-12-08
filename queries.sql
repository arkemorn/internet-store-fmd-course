-- Q01: Фильтрация заказов по интервалу [from, to).
SELECT order_id, order_no, ordered_at, status, total_cents
FROM orders WHERE ordered_at >= ? AND ordered_at < ? ORDER BY ordered_at, order_id;

-- Q02: Фильтрация по минимальной сумме.
SELECT order_id, order_no, total_cents, status
FROM orders WHERE total_cents >= ? ORDER BY total_cents DESC, order_id;

-- Q03: JOIN заказов и покупателей.
SELECT o.order_no, c.full_name, c.region, o.ordered_at, o.status, o.total_cents
FROM orders AS o JOIN customers AS c ON c.customer_id=o.customer_id
ORDER BY o.ordered_at, o.order_id;

-- Q04: JOIN позиции заказа и каталога.
SELECT o.order_no, p.sku, p.name, i.quantity, i.unit_price_cents, i.discount_cents, i.line_total_cents
FROM order_items AS i JOIN orders AS o ON o.order_id=i.order_id
JOIN products AS p ON p.product_id=i.product_id
WHERE o.order_no=? ORDER BY i.item_id;

-- Q05: LEFT JOIN. Заказы без отправления остаются в результате; shipment_id будет NULL.
SELECT o.order_no, o.status, s.shipment_id, s.status AS shipment_status, s.tracking_no
FROM orders AS o LEFT JOIN shipments AS s ON s.order_id=o.order_id
WHERE s.shipment_id IS NULL ORDER BY o.order_id;

-- Q06: Группировка продаж по региону. NULL выделен в группу «Регион не указан».
SELECT COALESCE(shipping_region, 'Регион не указан') AS region,
       COUNT(*) AS paid_order_count, SUM(total_cents) AS sales_cents
FROM orders WHERE status IN ('paid','processing','shipped','delivered')
GROUP BY COALESCE(shipping_region, 'Регион не указан') ORDER BY sales_cents DESC;

-- Q07: Группировка продаж по месяцу.
SELECT substr(ordered_at,1,7) AS month, COUNT(*) AS paid_order_count,
       SUM(total_cents) AS sales_cents
FROM orders WHERE status IN ('paid','processing','shipped','delivered')
GROUP BY substr(ordered_at,1,7) ORDER BY month;

-- Q08: Группировка продаж и количества по товару.
SELECT p.sku, p.name, SUM(i.quantity) AS units,
       SUM(i.line_total_cents) AS line_revenue_cents
FROM order_items AS i JOIN products AS p ON p.product_id=i.product_id
JOIN orders AS o ON o.order_id=i.order_id
WHERE o.status IN ('paid','processing','shipped','delivered')
GROUP BY p.product_id, p.sku, p.name ORDER BY line_revenue_cents DESC;

-- Q09: EXISTS. Покупатели хотя бы с одним доставленным заказом.
SELECT c.customer_id, c.full_name
FROM customers AS c WHERE EXISTS (
  SELECT 1 FROM orders AS o WHERE o.customer_id=c.customer_id AND o.status='delivered'
) ORDER BY c.customer_id;

-- Q10: NOT EXISTS. Товары, которые ни разу не встречались в заказе.
SELECT p.product_id, p.sku, p.name FROM products AS p
WHERE NOT EXISTS (SELECT 1 FROM order_items AS i WHERE i.product_id=p.product_id)
ORDER BY p.product_id;

-- Q11: Условное изменение статуса; приложение добавляет событие истории в той же транзакции.
UPDATE orders SET status=?, canceled_at=? WHERE order_id=? AND status=?;

-- Q12: Условное изменение статуса отправления.
UPDATE shipments SET status='delivered', delivered_at=?
WHERE shipment_id=? AND status='in_transit';
