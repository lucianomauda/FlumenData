-- Gold layer: business aggregates, ready for a dashboard. Cancelled orders do not count.

CREATE MATERIALIZED VIEW medallion_gold.daily_sales
COMMENT 'Orders, units and revenue per day (cancelled orders excluded)'
AS
SELECT
  CAST(order_ts AS DATE) AS order_date,
  count(*) AS orders,
  sum(quantity) AS units,
  sum(quantity * unit_price) AS revenue
FROM medallion_silver.orders
WHERE status <> 'cancelled'
GROUP BY CAST(order_ts AS DATE);

CREATE MATERIALIZED VIEW medallion_gold.sales_by_country_product
COMMENT 'Orders, units and revenue per country and product (cancelled orders excluded)'
AS
SELECT
  country,
  product,
  count(*) AS orders,
  sum(quantity) AS units,
  sum(quantity * unit_price) AS revenue
FROM medallion_silver.orders
WHERE status <> 'cancelled'
GROUP BY country, product;
