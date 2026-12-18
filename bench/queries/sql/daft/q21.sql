-- Daft variant of Q21. Daft cannot bind outer references in correlated EXISTS / NOT EXISTS subqueries, so the two
-- subqueries are decorrelated into joins over per-order supplier counts (same answer as the specification text).
with late_orders as (
    select
        l_orderkey,
        count(distinct l_suppkey) as n_late
    from
        lineitem
    where
        l_receiptdate > l_commitdate
    group by
        l_orderkey
),
all_orders as (
    select
        l_orderkey,
        count(distinct l_suppkey) as n_supp
    from
        lineitem
    group by
        l_orderkey
)
select
    s_name,
    count(*) as numwait
from
    supplier,
    lineitem l1,
    orders,
    nation,
    late_orders lo,
    all_orders ao
where
    s_suppkey = l1.l_suppkey
    and o_orderkey = l1.l_orderkey
    and o_orderstatus = 'F'
    and l1.l_receiptdate > l1.l_commitdate
    and lo.l_orderkey = l1.l_orderkey
    and ao.l_orderkey = l1.l_orderkey
    and ao.n_supp > 1
    and lo.n_late = 1
    and s_nationkey = n_nationkey
    and n_name = 'SAUDI ARABIA'
group by
    s_name
order by
    numwait desc,
    s_name
limit 100
