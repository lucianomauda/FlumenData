-- Daft variant of Q22. Daft cannot bind outer references in the NOT EXISTS subquery, so it is a left join with
-- o_orderkey IS NULL; substr is 0-based in Daft (substr(c_phone, 0, 2) is the first two characters).
select
    cntrycode,
    count(*) as numcust,
    sum(c_acctbal) as totacctbal
from
    (
        select
            substr(c_phone, 0, 2) as cntrycode,
            c_acctbal
        from
            customer
            left join orders on o_custkey = c_custkey
        where
            substr(c_phone, 0, 2) in ('13', '31', '23', '29', '30', '18', '17')
            and c_acctbal > (
                select
                    avg(c_acctbal)
                from
                    customer
                where
                    c_acctbal > 0.00
                    and substr(c_phone, 0, 2) in ('13', '31', '23', '29', '30', '18', '17')
            )
            and o_orderkey is null
    ) as custsale
group by
    cntrycode
order by
    cntrycode
