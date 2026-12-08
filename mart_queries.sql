-- Аналитические запросы к звезде: зерно fact_orders — один заказ.
-- A01 Продажи и число заказов по месяцу.
SELECT d.year_num, d.month_num, d.month_name,
       SUM(f.order_count) AS order_count,
       SUM(f.sales_amount_cents) AS sales_cents
FROM fact_orders AS f
JOIN dim_date AS d ON d.date_key=f.date_key
GROUP BY d.year_num,d.month_num,d.month_name
ORDER BY d.year_num,d.month_num;

-- A02 Продажи и доля отмен по региону, знаменатель — все заказы региона.
SELECT r.region_name,
       SUM(f.sales_amount_cents) AS sales_cents,
       SUM(f.order_count) AS all_orders,
       SUM(f.cancelled_count) AS cancelled_orders,
       1.0*SUM(f.cancelled_count)/NULLIF(SUM(f.order_count),0) AS cancellation_share
FROM fact_orders AS f
JOIN dim_region AS r ON r.region_key=f.region_key
GROUP BY r.region_key,r.region_name
ORDER BY sales_cents DESC;

-- A03 Продажи по статусу, факты не размножаются, так как связь с dim_status — N:1.
SELECT s.status_name, SUM(f.order_count) AS order_count,
       SUM(f.sales_amount_cents) AS sales_cents,
       SUM(f.gross_amount_cents) AS gross_cents
FROM fact_orders AS f
JOIN dim_status AS s ON s.status_key=f.status_key
GROUP BY s.status_key,s.status_name
ORDER BY s.status_key;
