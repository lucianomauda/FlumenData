-- Daft variant of Q15. Daft cannot compare a float64 sum with its own maximum for equality (the money columns are
-- float64 in the Daft adapter), so the test is "at most 0.00005 below the maximum" instead of "= max". Revenue is
-- price x (1 - discount), so it has four decimals: two different sums differ by at least 0.0001 and 0.00005 is half
-- of that, which separates the maximum from any other sum and absorbs float64 noise.
with revenue0 as (
    select
        l_suppkey as supplier_no,
        sum(l_extendedprice * (1 - l_discount)) as total_revenue
    from
        lineitem
    where
        l_shipdate >= date '1996-01-01'
        and l_shipdate < date '1996-04-01'
    group by
        l_suppkey
)
select
    s_suppkey,
    s_name,
    s_address,
    s_phone,
    total_revenue
from
    supplier,
    revenue0
where
    s_suppkey = supplier_no
    and total_revenue >= (
        select
            max(total_revenue)
        from
            revenue0
    ) - 0.00005
order by
    s_suppkey
