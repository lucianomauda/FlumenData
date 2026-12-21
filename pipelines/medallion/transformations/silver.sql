-- Silver layer: typed, conformed, de-duplicated and quality-checked orders.
--
--  * try_cast turns a value that does not parse into NULL instead of failing the run.
--  * country is trimmed and capitalised ('  germany ' and 'GERMANY' become 'Germany').
--  * the 12 orders delivered twice are collapsed to one row per order_id.
--  * quality rules, as plain filters: a row with no customer, a quantity that is not a
--    positive integer or a missing or negative price is dropped. SDP (as of task 2.2) has no
--    declarative expectations (CONSTRAINT ... EXPECT is a syntax error), so the rules live
--    in the WHERE clause and the dropped rows are the difference between bronze and silver.
CREATE MATERIALIZED VIEW medallion_silver.orders
COMMENT 'Cleaned orders: one row per order_id'
AS
WITH typed AS (
  SELECT
    order_id,
    nullif(trim(customer_id), '') AS customer_id,
    concat(upper(substr(trim(country), 1, 1)), lower(substr(trim(country), 2))) AS country,
    lower(trim(product)) AS product,
    try_cast(quantity AS INT) AS quantity,
    try_cast(unit_price AS DECIMAL(10, 2)) AS unit_price,
    try_cast(order_ts AS TIMESTAMP) AS order_ts,
    lower(trim(status)) AS status
  FROM medallion_bronze.orders_raw
  WHERE order_id IS NOT NULL
),
ranked AS (
  SELECT *, row_number() OVER (PARTITION BY order_id ORDER BY order_ts, customer_id) AS rn
  FROM typed
)
SELECT order_id, customer_id, country, product, quantity, unit_price, order_ts, status
FROM ranked
WHERE rn = 1
  AND customer_id IS NOT NULL
  AND quantity > 0
  AND unit_price >= 0;
