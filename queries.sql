-- ============================================================================
-- E-Commerce Sales Analysis | queries.sql
-- SQLite analytical queries: JOINs, CTEs, aggregates, window functions
--
-- Conventions
--   * Currency: INR
--   * Snapshot date: 2025-12-31
--   * Recognised revenue = Delivered + Shipped orders only
--     (Processing, Cancelled and Returned orders are excluded from revenue)
--   * Line revenue      = quantity * unit_price * (1 - discount)
--   * Line gross profit = quantity * (unit_price * (1 - discount) - cost_price)
--
-- Each block starts with `-- @query: <name>` so analysis.py can execute it.
-- Window functions used: LAG, AVG OVER, SUM OVER, ROW_NUMBER, RANK, NTILE.
-- ============================================================================


-- @query: kpi_overview
-- Headline KPIs (single row): revenue, profit, orders, customers, AOV, discount.
-- Techniques: JOIN, CTEs, aggregate functions, conditional aggregation.
WITH recognized_lines AS (
    SELECT
        o.order_id,
        o.customer_id,
        oi.quantity,
        oi.unit_price,
        oi.discount,
        p.cost_price
    FROM orders AS o
    JOIN order_items AS oi ON oi.order_id = o.order_id
    JOIN products AS p ON p.product_id = oi.product_id
    WHERE o.status IN ('Delivered', 'Shipped')
),
recognized_orders AS (
    SELECT
        order_id,
        customer_id,
        SUM(quantity * unit_price * (1 - discount)) AS order_revenue,
        SUM(quantity * (unit_price * (1 - discount) - cost_price)) AS order_profit
    FROM recognized_lines
    GROUP BY order_id, customer_id
),
customer_order_counts AS (
    SELECT
        customer_id,
        COUNT(*) AS order_count
    FROM recognized_orders
    GROUP BY customer_id
),
discount_base AS (
    SELECT
        SUM(quantity * unit_price) AS gross_list_value,
        SUM(quantity * unit_price * discount) AS total_discount
    FROM recognized_lines
)
SELECT
    ROUND((SELECT SUM(order_revenue) FROM recognized_orders), 2) AS total_revenue,
    ROUND((SELECT SUM(order_profit) FROM recognized_orders), 2) AS gross_profit,
    ROUND(
        100.0 * (SELECT SUM(order_profit) FROM recognized_orders)
              / (SELECT SUM(order_revenue) FROM recognized_orders), 2
    ) AS gross_margin_pct,
    (SELECT COUNT(*) FROM orders) AS total_orders,
    (SELECT COUNT(*) FROM recognized_orders) AS recognized_orders,
    (SELECT SUM(quantity) FROM recognized_lines) AS units_sold,
    (SELECT COUNT(*) FROM customer_order_counts) AS active_customers,
    (SELECT COUNT(*) FROM customers) AS total_customers,
    ROUND(
        (SELECT SUM(order_revenue) FROM recognized_orders)
        / (SELECT COUNT(*) FROM recognized_orders), 2
    ) AS avg_order_value,
    ROUND(
        1.0 * (SELECT SUM(quantity) FROM recognized_lines)
            / (SELECT COUNT(*) FROM recognized_orders), 2
    ) AS avg_units_per_order,
    ROUND(
        100.0 * (SELECT total_discount FROM discount_base)
              / (SELECT gross_list_value FROM discount_base), 2
    ) AS avg_discount_pct,
    ROUND(
        100.0 * (SELECT SUM(CASE WHEN order_count >= 2 THEN 1 ELSE 0 END) FROM customer_order_counts)
              / (SELECT COUNT(*) FROM customer_order_counts), 2
    ) AS repeat_customer_rate_pct
FROM (SELECT 1);


-- @query: monthly_revenue
-- Monthly recognised revenue with month-over-month growth, 3-month rolling
-- average and cumulative revenue.
-- Techniques: JOIN, CTE, aggregate, LAG(), AVG() OVER (ROWS), SUM() OVER (ROWS).
WITH monthly AS (
    SELECT
        strftime('%Y-%m', o.order_date) AS month,
        COUNT(DISTINCT o.order_id) AS order_count,
        SUM(oi.quantity) AS units_sold,
        SUM(oi.quantity * oi.unit_price * (1 - oi.discount)) AS revenue,
        SUM(oi.quantity * (oi.unit_price * (1 - oi.discount) - p.cost_price)) AS gross_profit
    FROM orders AS o
    JOIN order_items AS oi ON oi.order_id = o.order_id
    JOIN products AS p ON p.product_id = oi.product_id
    WHERE o.status IN ('Delivered', 'Shipped')
    GROUP BY strftime('%Y-%m', o.order_date)
),
monthly_windows AS (
    SELECT
        month,
        order_count,
        units_sold,
        revenue,
        gross_profit,
        ROUND(
            100.0 * (revenue - LAG(revenue) OVER (ORDER BY month))
                  / LAG(revenue) OVER (ORDER BY month), 2
        ) AS mom_growth_pct,
        AVG(revenue) OVER (
            ORDER BY month
            ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
        ) AS rolling_3m_revenue,
        SUM(revenue) OVER (
            ORDER BY month
            ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
        ) AS cumulative_revenue
    FROM monthly
)
SELECT
    month,
    order_count,
    units_sold,
    ROUND(revenue, 2) AS revenue,
    ROUND(gross_profit, 2) AS gross_profit,
    ROUND(revenue / order_count, 2) AS avg_order_value,
    mom_growth_pct,
    ROUND(rolling_3m_revenue, 2) AS rolling_3m_revenue,
    ROUND(cumulative_revenue, 2) AS cumulative_revenue
FROM monthly_windows
ORDER BY month;


-- @query: top_customers
-- Top 10 customers by lifetime recognised revenue.
-- Techniques: JOIN, CTE, aggregate, ROW_NUMBER(), SUM() OVER (running share).
WITH customer_sales AS (
    SELECT
        c.customer_id,
        c.first_name || ' ' || c.last_name AS customer_name,
        c.city,
        c.state,
        COUNT(DISTINCT o.order_id) AS total_orders,
        SUM(oi.quantity) AS units_bought,
        SUM(oi.quantity * oi.unit_price * (1 - oi.discount)) AS lifetime_revenue,
        MIN(o.order_date) AS first_order_date,
        MAX(o.order_date) AS last_order_date
    FROM customers AS c
    JOIN orders AS o ON o.customer_id = c.customer_id
    JOIN order_items AS oi ON oi.order_id = o.order_id
    WHERE o.status IN ('Delivered', 'Shipped')
    GROUP BY c.customer_id, c.first_name, c.last_name, c.city, c.state
),
ranked AS (
    SELECT
        ROW_NUMBER() OVER (ORDER BY lifetime_revenue DESC, customer_id) AS customer_rank,
        customer_id,
        customer_name,
        city,
        state,
        total_orders,
        units_bought,
        lifetime_revenue,
        lifetime_revenue / total_orders AS avg_order_value,
        first_order_date,
        last_order_date,
        ROUND(100.0 * lifetime_revenue / SUM(lifetime_revenue) OVER (), 2) AS revenue_share_pct,
        ROUND(
            100.0 * SUM(lifetime_revenue) OVER (
                ORDER BY lifetime_revenue DESC, customer_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
            ) / SUM(lifetime_revenue) OVER (), 2
        ) AS cumulative_revenue_share_pct
    FROM customer_sales
)
SELECT
    customer_rank,
    customer_id,
    customer_name,
    city,
    state,
    total_orders,
    units_bought,
    ROUND(lifetime_revenue, 2) AS lifetime_revenue,
    ROUND(avg_order_value, 2) AS avg_order_value,
    first_order_date,
    last_order_date,
    revenue_share_pct,
    cumulative_revenue_share_pct
FROM ranked
WHERE customer_rank <= 10
ORDER BY customer_rank;


-- @query: top_products
-- Top 10 products by recognised revenue, with overall rank, rank inside their
-- category, margin, revenue share and cumulative revenue share.
-- Techniques: JOIN, CTE, aggregate, ROW_NUMBER(), RANK() PARTITION BY, SUM() OVER.
WITH product_sales AS (
    SELECT
        p.product_id,
        p.product_name,
        p.category,
        COUNT(DISTINCT o.order_id) AS order_count,
        SUM(oi.quantity) AS units_sold,
        SUM(oi.quantity * oi.unit_price * (1 - oi.discount)) AS revenue,
        SUM(oi.quantity * (oi.unit_price * (1 - oi.discount) - p.cost_price)) AS gross_profit
    FROM products AS p
    JOIN order_items AS oi ON oi.product_id = p.product_id
    JOIN orders AS o ON o.order_id = oi.order_id
    WHERE o.status IN ('Delivered', 'Shipped')
    GROUP BY p.product_id, p.product_name, p.category
),
ranked AS (
    SELECT
        ROW_NUMBER() OVER (ORDER BY revenue DESC, product_id) AS product_rank,
        RANK() OVER (PARTITION BY category ORDER BY revenue DESC, product_id) AS category_rank,
        product_id,
        product_name,
        category,
        units_sold,
        order_count,
        revenue,
        gross_profit,
        ROUND(100.0 * revenue / SUM(revenue) OVER (), 2) AS revenue_share_pct,
        ROUND(
            100.0 * SUM(revenue) OVER (
                ORDER BY revenue DESC, product_id
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
            ) / SUM(revenue) OVER (), 2
        ) AS cumulative_revenue_share_pct
    FROM product_sales
)
SELECT
    product_rank,
    product_id,
    product_name,
    category,
    order_count,
    units_sold,
    ROUND(revenue, 2) AS revenue,
    ROUND(gross_profit, 2) AS gross_profit,
    ROUND(100.0 * gross_profit / revenue, 2) AS profit_margin_pct,
    revenue_share_pct,
    cumulative_revenue_share_pct,
    category_rank
FROM ranked
WHERE product_rank <= 10
ORDER BY product_rank;


-- @query: category_performance
-- Category scorecard: revenue, profit, margin, AOV and share of total revenue.
-- Techniques: JOIN, CTE, aggregate, RANK(), SUM() OVER ().
WITH category_sales AS (
    SELECT
        p.category,
        COUNT(DISTINCT o.order_id) AS order_count,
        SUM(oi.quantity) AS units_sold,
        SUM(oi.quantity * oi.unit_price * (1 - oi.discount)) AS revenue,
        SUM(oi.quantity * (oi.unit_price * (1 - oi.discount) - p.cost_price)) AS gross_profit
    FROM products AS p
    JOIN order_items AS oi ON oi.product_id = p.product_id
    JOIN orders AS o ON o.order_id = oi.order_id
    WHERE o.status IN ('Delivered', 'Shipped')
    GROUP BY p.category
),
ranked AS (
    SELECT
        category,
        order_count,
        units_sold,
        ROUND(revenue, 2) AS revenue,
        ROUND(gross_profit, 2) AS gross_profit,
        ROUND(100.0 * gross_profit / revenue, 2) AS profit_margin_pct,
        ROUND(revenue / order_count, 2) AS avg_order_value,
        ROUND(100.0 * revenue / SUM(revenue) OVER (), 2) AS revenue_share_pct,
        RANK() OVER (ORDER BY revenue DESC) AS category_rank
    FROM category_sales
)
SELECT
    category_rank,
    category,
    order_count,
    units_sold,
    revenue,
    gross_profit,
    profit_margin_pct,
    avg_order_value,
    revenue_share_pct
FROM ranked
ORDER BY category_rank;


-- @query: order_status_summary
-- Operational view: orders and order value by status, showing which statuses
-- feed recognised revenue.
-- Techniques: JOIN, CTE, aggregate, SUM() OVER () for share of total.
WITH order_values AS (
    SELECT
        o.order_id,
        o.status,
        SUM(oi.quantity * oi.unit_price * (1 - oi.discount)) AS order_value
    FROM orders AS o
    JOIN order_items AS oi ON oi.order_id = o.order_id
    GROUP BY o.order_id, o.status
),
status_totals AS (
    SELECT
        status,
        COUNT(*) AS order_count,
        SUM(order_value) AS order_value,
        AVG(order_value) AS avg_order_value
    FROM order_values
    GROUP BY status
)
SELECT
    status,
    order_count,
    ROUND(100.0 * order_count / SUM(order_count) OVER (), 2) AS order_share_pct,
    ROUND(order_value, 2) AS order_value,
    ROUND(100.0 * order_value / SUM(order_value) OVER (), 2) AS value_share_pct,
    ROUND(avg_order_value, 2) AS avg_order_value,
    CASE WHEN status IN ('Delivered', 'Shipped') THEN 1 ELSE 0 END AS recognized_flag
FROM status_totals
ORDER BY recognized_flag DESC, order_count DESC;


-- @query: rfm_segments
-- Customer segmentation from Recency, Frequency and Monetary scores.
-- Snapshot = latest recognised order date (2025-12-31).
--   R: days since last recognised order (fewer days -> higher score)
--   F: number of recognised orders
--   M: lifetime recognised revenue
-- Each metric is scored 1-5 with NTILE(5), then mapped to a segment.
-- Techniques: JOIN, CTE, aggregate, NTILE(), SUM() OVER ().
WITH snapshot AS (
    SELECT MAX(order_date) AS snapshot_date
    FROM orders
    WHERE status IN ('Delivered', 'Shipped')
),
customer_value AS (
    SELECT
        o.customer_id,
        COUNT(DISTINCT o.order_id) AS frequency,
        SUM(oi.quantity * oi.unit_price * (1 - oi.discount)) AS monetary,
        MAX(o.order_date) AS last_order_date,
        CAST(
            julianday((SELECT snapshot_date FROM snapshot)) - julianday(MAX(o.order_date))
            AS INTEGER
        ) AS recency_days
    FROM orders AS o
    JOIN order_items AS oi ON oi.order_id = o.order_id
    WHERE o.status IN ('Delivered', 'Shipped')
    GROUP BY o.customer_id
),
rfm_scores AS (
    SELECT
        customer_id,
        last_order_date,
        recency_days,
        frequency,
        monetary,
        NTILE(5) OVER (ORDER BY recency_days DESC) AS r_score,
        NTILE(5) OVER (ORDER BY frequency ASC, monetary ASC) AS f_score,
        NTILE(5) OVER (ORDER BY monetary ASC) AS m_score
    FROM customer_value
),
segmented AS (
    SELECT
        *,
        CASE
            WHEN r_score >= 4 AND f_score >= 4 AND m_score >= 4 THEN 'Champions'
            WHEN r_score >= 3 AND f_score >= 4 THEN 'Loyal Customers'
            WHEN r_score >= 4 AND f_score = 1 THEN 'New Customers'
            WHEN r_score >= 4 AND f_score IN (2, 3) THEN 'Potential Loyalists'
            WHEN r_score <= 2 AND f_score >= 3 THEN 'At Risk'
            ELSE 'Hibernating'
        END AS segment
    FROM rfm_scores
)
SELECT
    segment,
    COUNT(*) AS customers,
    ROUND(SUM(monetary), 2) AS revenue,
    ROUND(AVG(monetary), 2) AS avg_customer_value,
    ROUND(AVG(frequency), 1) AS avg_orders,
    ROUND(AVG(recency_days), 1) AS avg_recency_days,
    ROUND(100.0 * SUM(monetary) / SUM(SUM(monetary)) OVER (), 2) AS revenue_share_pct,
    ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) AS customer_share_pct
FROM segmented
GROUP BY segment
ORDER BY revenue DESC;
