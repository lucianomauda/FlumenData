"""The 22 TPC-H-derived queries as lazy Polars code (task 4.2b).

Contract (the same as `pandas_q`):

* every function is `qNN(tables, money=DEFAULT_MONEY)`; `tables` maps the 8 TPC-H table names (`lineitem`,
  `orders`, `customer`, `part`, `partsupp`, `supplier`, `nation`, `region`) to `polars.LazyFrame`s with the column
  names and types `tpchgen-cli` writes to Parquet (keys Int64, money Decimal(15, 2), dates Date); Q11 also takes
  `scale` (the TPC-H scale factor, for its FRACTION);
* every query casts the decimal columns of the input to the type `money` first (`@money_cast`). Polars' Decimal
  multiplication keeps the scale of its operands, so with the file's Decimal(15, 2) `l_extendedprice * (1 -
  l_discount)` would be rounded to the cent per row and the sums would be wrong. `DEFAULT_MONEY` is
  `pl.Decimal(38, 6)` (exact: six decimals hold every product of the TPC-H money expressions); the cheap form
  `pl.Float64` is passed explicitly (the `polars_float64` engine). The cast is part of the lazy plan (projection
  pushdown drops unused columns);
* the function returns a `LazyFrame`; the caller collects it;
* the substitution parameters are the TPC-H validation parameters (the ones DuckDB's `tpch_queries()` uses), the
  output columns and the ORDER BY / LIMIT are those of the query text of the TPC-H specification.

The code is written from the query texts of the specification; no third-party query implementation is reused.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from datetime import date

import polars as pl
import polars.selectors as cs

Tables = Mapping[str, pl.LazyFrame]

Money = pl.DataType | type[pl.DataType]
# The type money is computed in when the caller does not say.
DEFAULT_MONEY: Money = pl.Decimal(38, 6)


def money_cast(query: Callable[..., pl.LazyFrame]) -> Callable[..., pl.LazyFrame]:
    """Cast the Decimal columns of every table to `money` before the query sees them (a no-op on other columns)."""

    @functools.wraps(query)
    def wrapper(t: Tables, money: Money = DEFAULT_MONEY, **params: float) -> pl.LazyFrame:
        return query({name: frame.with_columns(cs.decimal().cast(money)) for name, frame in t.items()}, **params)

    return wrapper


def q11_fraction(scale: float) -> float:
    """Q11's FRACTION: 0.0001 / SF of the specification for SF >= 1 (the scales of the lab). Below SF 1 the official
    answers (DuckDB's `tpch_answers()`) were made with 0.0001, so that is used there (same rule as the SQL)."""
    return 0.0001 / max(1.0, scale)


def _sum_or_null(expr: pl.Expr) -> pl.Expr:
    """SQL `sum`: NULL, not 0, when no row qualifies (matters for Q6, Q17 and Q19 on tiny scale factors)."""
    return pl.when(pl.len() > 0).then(expr.sum())


def _revenue() -> pl.Expr:
    """`l_extendedprice * (1 - l_discount)`, the net price of a line item."""
    return pl.col("l_extendedprice") * (1 - pl.col("l_discount"))


@money_cast
def q01(t: Tables) -> pl.LazyFrame:
    """Pricing summary report: totals and averages of the shipped line items, per return flag and line status."""
    net = _revenue()
    return (
        t["lineitem"]
        .filter(pl.col("l_shipdate") <= date(1998, 9, 2))
        .group_by("l_returnflag", "l_linestatus")
        .agg(
            sum_qty=pl.col("l_quantity").sum(),
            sum_base_price=pl.col("l_extendedprice").sum(),
            sum_disc_price=net.sum(),
            sum_charge=(net * (1 + pl.col("l_tax"))).sum(),
            avg_qty=pl.col("l_quantity").mean(),
            avg_price=pl.col("l_extendedprice").mean(),
            avg_disc=pl.col("l_discount").mean(),
            count_order=pl.len(),
        )
        .sort("l_returnflag", "l_linestatus")
    )


@money_cast
def q02(t: Tables) -> pl.LazyFrame:
    """Minimum cost supplier: for each BRASS part of size 15, the European suppliers with the lowest supply cost."""
    europe = t["region"].filter(pl.col("r_name") == "EUROPE")
    nation = t["nation"].join(europe, left_on="n_regionkey", right_on="r_regionkey").select("n_nationkey", "n_name")
    supplier = t["supplier"].join(nation, left_on="s_nationkey", right_on="n_nationkey")
    part = t["part"].filter((pl.col("p_size") == 15) & pl.col("p_type").str.ends_with("BRASS"))
    offers = (
        part.join(t["partsupp"], left_on="p_partkey", right_on="ps_partkey")
        .join(supplier, left_on="ps_suppkey", right_on="s_suppkey")
        .filter(pl.col("ps_supplycost") == pl.col("ps_supplycost").min().over("p_partkey"))
    )
    return (
        offers.select("s_acctbal", "s_name", "n_name", "p_partkey", "p_mfgr", "s_address", "s_phone", "s_comment")
        .sort("s_acctbal", "n_name", "s_name", "p_partkey", descending=[True, False, False, False])
        .head(100)
    )


@money_cast
def q03(t: Tables) -> pl.LazyFrame:
    """Shipping priority: the 10 unshipped orders of the BUILDING segment with the highest revenue."""
    cutoff = date(1995, 3, 15)
    customer = t["customer"].filter(pl.col("c_mktsegment") == "BUILDING").select("c_custkey")
    orders = t["orders"].filter(pl.col("o_orderdate") < cutoff)
    lineitem = t["lineitem"].filter(pl.col("l_shipdate") > cutoff)
    return (
        customer.join(orders, left_on="c_custkey", right_on="o_custkey")
        .join(lineitem, left_on="o_orderkey", right_on="l_orderkey")
        .group_by("o_orderkey", "o_orderdate", "o_shippriority")
        .agg(revenue=_revenue().sum())
        .select(pl.col("o_orderkey").alias("l_orderkey"), "revenue", "o_orderdate", "o_shippriority")
        .sort("revenue", "o_orderdate", descending=[True, False])
        .head(10)
    )


@money_cast
def q04(t: Tables) -> pl.LazyFrame:
    """Order priority checking: orders of 1993 Q3 with at least one late line item, counted per priority."""
    late = t["lineitem"].filter(pl.col("l_commitdate") < pl.col("l_receiptdate"))
    return (
        t["orders"]
        .filter((pl.col("o_orderdate") >= date(1993, 7, 1)) & (pl.col("o_orderdate") < date(1993, 10, 1)))
        .join(late, left_on="o_orderkey", right_on="l_orderkey", how="semi")
        .group_by("o_orderpriority")
        .agg(order_count=pl.len())
        .sort("o_orderpriority")
    )


@money_cast
def q05(t: Tables) -> pl.LazyFrame:
    """Local supplier volume: 1994 revenue per Asian nation, where customer and supplier are in the same nation."""
    asia = t["region"].filter(pl.col("r_name") == "ASIA")
    nation = t["nation"].join(asia, left_on="n_regionkey", right_on="r_regionkey").select("n_nationkey", "n_name")
    supplier = (
        t["supplier"]
        .join(nation, left_on="s_nationkey", right_on="n_nationkey")
        .select("s_suppkey", "s_nationkey", "n_name")
    )
    orders = t["orders"].filter(
        (pl.col("o_orderdate") >= date(1994, 1, 1)) & (pl.col("o_orderdate") < date(1995, 1, 1))
    )
    return (
        orders.join(t["customer"], left_on="o_custkey", right_on="c_custkey")
        .join(t["lineitem"], left_on="o_orderkey", right_on="l_orderkey")
        .join(supplier, left_on=["l_suppkey", "c_nationkey"], right_on=["s_suppkey", "s_nationkey"])
        .group_by("n_name")
        .agg(revenue=_revenue().sum())
        .sort("revenue", descending=True)
    )


@money_cast
def q06(t: Tables) -> pl.LazyFrame:
    """Forecasting revenue change: revenue gained by removing 5-7% discounts on small 1994 orders."""
    return (
        t["lineitem"]
        .filter(
            (pl.col("l_shipdate") >= date(1994, 1, 1))
            & (pl.col("l_shipdate") < date(1995, 1, 1))
            & pl.col("l_discount").is_between(0.05, 0.07)
            & (pl.col("l_quantity") < 24)
        )
        .select(revenue=_sum_or_null(pl.col("l_extendedprice") * pl.col("l_discount")))
    )


@money_cast
def q07(t: Tables) -> pl.LazyFrame:
    """Volume shipping: revenue shipped between France and Germany (either direction) per year, 1995-1996."""
    pair = t["nation"].filter(pl.col("n_name").is_in(["FRANCE", "GERMANY"]))
    supp_nation = pair.select(s_nationkey="n_nationkey", supp_nation="n_name")
    cust_nation = pair.select(c_nationkey="n_nationkey", cust_nation="n_name")
    lineitem = t["lineitem"].filter(pl.col("l_shipdate").is_between(date(1995, 1, 1), date(1996, 12, 31)))
    return (
        lineitem.join(t["supplier"].select("s_suppkey", "s_nationkey"), left_on="l_suppkey", right_on="s_suppkey")
        .join(supp_nation, on="s_nationkey")
        .join(t["orders"].select("o_orderkey", "o_custkey"), left_on="l_orderkey", right_on="o_orderkey")
        .join(t["customer"].select("c_custkey", "c_nationkey"), left_on="o_custkey", right_on="c_custkey")
        .join(cust_nation, on="c_nationkey")
        .filter(pl.col("supp_nation") != pl.col("cust_nation"))
        .group_by("supp_nation", "cust_nation", l_year=pl.col("l_shipdate").dt.year())
        .agg(revenue=_revenue().sum())
        .sort("supp_nation", "cust_nation", "l_year")
    )


@money_cast
def q08(t: Tables) -> pl.LazyFrame:
    """National market share: Brazil's share of the revenue of one part type sold in America, per year."""
    america = t["region"].filter(pl.col("r_name") == "AMERICA")
    america_nations = t["nation"].join(america, left_on="n_regionkey", right_on="r_regionkey").select("n_nationkey")
    customer = t["customer"].join(america_nations, left_on="c_nationkey", right_on="n_nationkey", how="semi")
    supplier_nation = (
        t["supplier"]
        .join(t["nation"], left_on="s_nationkey", right_on="n_nationkey")
        .select("s_suppkey", nation="n_name")
    )
    orders = t["orders"].filter(pl.col("o_orderdate").is_between(date(1995, 1, 1), date(1996, 12, 31)))
    part = t["part"].filter(pl.col("p_type") == "ECONOMY ANODIZED STEEL").select("p_partkey")
    volume = _revenue()
    return (
        t["lineitem"]
        .join(part, left_on="l_partkey", right_on="p_partkey")
        .join(supplier_nation, left_on="l_suppkey", right_on="s_suppkey")
        .join(orders, left_on="l_orderkey", right_on="o_orderkey")
        .join(customer, left_on="o_custkey", right_on="c_custkey", how="semi")
        .group_by(o_year=pl.col("o_orderdate").dt.year())
        .agg(mkt_share=pl.when(pl.col("nation") == "BRAZIL").then(volume).otherwise(0).sum() / volume.sum())
        .sort("o_year")
    )


@money_cast
def q09(t: Tables) -> pl.LazyFrame:
    """Product type profit measure: profit per supplier nation and year for parts whose name contains 'green'."""
    part = t["part"].filter(pl.col("p_name").str.contains("green", literal=True)).select("p_partkey")
    supplier = (
        t["supplier"]
        .join(t["nation"], left_on="s_nationkey", right_on="n_nationkey")
        .select("s_suppkey", nation="n_name")
    )
    amount = _revenue() - pl.col("ps_supplycost") * pl.col("l_quantity")
    return (
        t["lineitem"]
        .join(part, left_on="l_partkey", right_on="p_partkey")
        .join(supplier, left_on="l_suppkey", right_on="s_suppkey")
        .join(
            t["partsupp"].select("ps_partkey", "ps_suppkey", "ps_supplycost"),
            left_on=["l_partkey", "l_suppkey"],
            right_on=["ps_partkey", "ps_suppkey"],
        )
        .join(t["orders"].select("o_orderkey", "o_orderdate"), left_on="l_orderkey", right_on="o_orderkey")
        .group_by("nation", o_year=pl.col("o_orderdate").dt.year())
        .agg(sum_profit=amount.sum())
        .sort("nation", "o_year", descending=[False, True])
    )


@money_cast
def q10(t: Tables) -> pl.LazyFrame:
    """Returned item reporting: the 20 customers who lost the most revenue to returns in 1993 Q4."""
    orders = t["orders"].filter(
        (pl.col("o_orderdate") >= date(1993, 10, 1)) & (pl.col("o_orderdate") < date(1994, 1, 1))
    )
    returned = t["lineitem"].filter(pl.col("l_returnflag") == "R")
    customer = t["customer"].join(
        t["nation"].select("n_nationkey", "n_name"), left_on="c_nationkey", right_on="n_nationkey"
    )
    return (
        customer.join(orders, left_on="c_custkey", right_on="o_custkey")
        .join(returned, left_on="o_orderkey", right_on="l_orderkey")
        .group_by("c_custkey", "c_name", "c_acctbal", "c_phone", "n_name", "c_address", "c_comment")
        .agg(revenue=_revenue().sum())
        .select("c_custkey", "c_name", "revenue", "c_acctbal", "n_name", "c_address", "c_phone", "c_comment")
        .sort("revenue", descending=True)
        .head(20)
    )


@money_cast
def q11(t: Tables, scale: float = 1.0) -> pl.LazyFrame:
    """Important stock identification: German parts worth more than 0.01% of the total German stock value."""
    germany = t["nation"].filter(pl.col("n_name") == "GERMANY").select("n_nationkey")
    supplier = t["supplier"].join(germany, left_on="s_nationkey", right_on="n_nationkey").select("s_suppkey")
    return (
        t["partsupp"]
        .join(supplier, left_on="ps_suppkey", right_on="s_suppkey")
        .group_by("ps_partkey")
        .agg(value=(pl.col("ps_supplycost") * pl.col("ps_availqty")).sum())
        # the sum over the grouped frame is the total value of all German stock
        .filter(pl.col("value") > pl.col("value").sum() * q11_fraction(scale))
        .sort("value", descending=True)
    )


@money_cast
def q12(t: Tables) -> pl.LazyFrame:
    """Shipping modes and order priority: late MAIL/SHIP line items of 1994, split by urgent and other priorities."""
    urgent = pl.col("o_orderpriority").is_in(["1-URGENT", "2-HIGH"])
    lineitem = t["lineitem"].filter(
        pl.col("l_shipmode").is_in(["MAIL", "SHIP"])
        & (pl.col("l_commitdate") < pl.col("l_receiptdate"))
        & (pl.col("l_shipdate") < pl.col("l_commitdate"))
        & (pl.col("l_receiptdate") >= date(1994, 1, 1))
        & (pl.col("l_receiptdate") < date(1995, 1, 1))
    )
    return (
        t["orders"]
        .select("o_orderkey", "o_orderpriority")
        .join(lineitem, left_on="o_orderkey", right_on="l_orderkey")
        .group_by("l_shipmode")
        .agg(
            high_line_count=pl.when(urgent).then(1).otherwise(0).sum(),
            low_line_count=pl.when(~urgent).then(1).otherwise(0).sum(),
        )
        .sort("l_shipmode")
    )


@money_cast
def q13(t: Tables) -> pl.LazyFrame:
    """Customer distribution: how many customers have N orders whose comment is not 'special ... requests'."""
    orders = t["orders"].filter(~pl.col("o_comment").str.contains("special.*requests"))
    return (
        t["customer"]
        .select("c_custkey")
        .join(orders.select("o_orderkey", "o_custkey"), left_on="c_custkey", right_on="o_custkey", how="left")
        .group_by("c_custkey")
        .agg(c_count=pl.col("o_orderkey").count())
        .group_by("c_count")
        .agg(custdist=pl.len())
        .sort("custdist", "c_count", descending=[True, True])
    )


@money_cast
def q14(t: Tables) -> pl.LazyFrame:
    """Promotion effect: the percentage of September 1995 revenue that came from PROMO parts."""
    lineitem = t["lineitem"].filter(
        (pl.col("l_shipdate") >= date(1995, 9, 1)) & (pl.col("l_shipdate") < date(1995, 10, 1))
    )
    revenue = _revenue()
    promo = pl.when(pl.col("p_type").str.starts_with("PROMO")).then(revenue).otherwise(0)
    return lineitem.join(t["part"].select("p_partkey", "p_type"), left_on="l_partkey", right_on="p_partkey").select(
        promo_revenue=100.0 * promo.sum() / revenue.sum()
    )


@money_cast
def q15(t: Tables) -> pl.LazyFrame:
    """Top supplier: the supplier(s) with the highest revenue in 1996 Q1."""
    revenue = (
        t["lineitem"]
        .filter((pl.col("l_shipdate") >= date(1996, 1, 1)) & (pl.col("l_shipdate") < date(1996, 4, 1)))
        .group_by(supplier_no=pl.col("l_suppkey"))
        .agg(total_revenue=_revenue().sum())
        .filter(pl.col("total_revenue") == pl.col("total_revenue").max())
    )
    return (
        t["supplier"]
        .join(revenue, left_on="s_suppkey", right_on="supplier_no")
        .select("s_suppkey", "s_name", "s_address", "s_phone", "total_revenue")
        .sort("s_suppkey")
    )


@money_cast
def q16(t: Tables) -> pl.LazyFrame:
    """Parts/supplier relationship: suppliers per part brand, type and size, leaving out complained-about suppliers."""
    part = t["part"].filter(
        (pl.col("p_brand") != "Brand#45")
        & ~pl.col("p_type").str.starts_with("MEDIUM POLISHED")
        & pl.col("p_size").is_in([49, 14, 23, 45, 19, 3, 36, 9])
    )
    complaints = t["supplier"].filter(pl.col("s_comment").str.contains("Customer.*Complaints")).select("s_suppkey")
    return (
        t["partsupp"]
        .select("ps_partkey", "ps_suppkey")
        .join(complaints, left_on="ps_suppkey", right_on="s_suppkey", how="anti")
        .join(part, left_on="ps_partkey", right_on="p_partkey")
        .group_by("p_brand", "p_type", "p_size")
        .agg(supplier_cnt=pl.col("ps_suppkey").n_unique())
        .sort("supplier_cnt", "p_brand", "p_type", "p_size", descending=[True, False, False, False])
    )


@money_cast
def q17(t: Tables) -> pl.LazyFrame:
    """Small-quantity-order revenue: yearly revenue lost if small orders of Brand#23 MED BOX parts were not filled."""
    part = (
        t["part"].filter((pl.col("p_brand") == "Brand#23") & (pl.col("p_container") == "MED BOX")).select("p_partkey")
    )
    return (
        t["lineitem"]
        .select("l_partkey", "l_quantity", "l_extendedprice")
        .join(part, left_on="l_partkey", right_on="p_partkey")
        # the average quantity is over all line items of the part; the join above keeps all of them
        .filter(pl.col("l_quantity") < 0.2 * pl.col("l_quantity").mean().over("l_partkey"))
        .select(avg_yearly=_sum_or_null(pl.col("l_extendedprice")) / 7.0)
    )


@money_cast
def q18(t: Tables) -> pl.LazyFrame:
    """Large volume customer: the 100 largest orders whose line items total more than 300 units."""
    big = t["lineitem"].group_by("l_orderkey").agg(qty=pl.col("l_quantity").sum()).filter(pl.col("qty") > 300)
    return (
        t["orders"]
        .join(big, left_on="o_orderkey", right_on="l_orderkey")
        .join(t["customer"].select("c_custkey", "c_name"), left_on="o_custkey", right_on="c_custkey")
        .select(
            "c_name",
            pl.col("o_custkey").alias("c_custkey"),
            "o_orderkey",
            "o_orderdate",
            "o_totalprice",
            pl.col("qty").alias("sum(l_quantity)"),
        )
        .sort("o_totalprice", "o_orderdate", descending=[True, False])
        .head(100)
    )


@money_cast
def q19(t: Tables) -> pl.LazyFrame:
    """Discounted revenue: revenue of air-shipped, in-person line items matching one of three part/quantity profiles."""
    qty = pl.col("l_quantity")
    size = pl.col("p_size")
    brand = pl.col("p_brand")
    container = pl.col("p_container")
    profile = (
        (
            (brand == "Brand#12")
            & container.is_in(["SM CASE", "SM BOX", "SM PACK", "SM PKG"])
            & qty.is_between(1, 11)
            & size.is_between(1, 5)
        )
        | (
            (brand == "Brand#23")
            & container.is_in(["MED BAG", "MED BOX", "MED PKG", "MED PACK"])
            & qty.is_between(10, 20)
            & size.is_between(1, 10)
        )
        | (
            (brand == "Brand#34")
            & container.is_in(["LG CASE", "LG BOX", "LG PACK", "LG PKG"])
            & qty.is_between(20, 30)
            & size.is_between(1, 15)
        )
    )
    lineitem = t["lineitem"].filter(
        pl.col("l_shipmode").is_in(["AIR", "AIR REG"]) & (pl.col("l_shipinstruct") == "DELIVER IN PERSON")
    )
    return (
        lineitem.join(t["part"], left_on="l_partkey", right_on="p_partkey")
        .filter(profile)
        .select(revenue=_sum_or_null(_revenue()))
    )


@money_cast
def q20(t: Tables) -> pl.LazyFrame:
    """Potential part promotion: Canadian suppliers with excess stock of 'forest' parts, judged on 1994 sales."""
    forest = t["part"].filter(pl.col("p_name").str.starts_with("forest")).select("p_partkey")
    sold = (
        t["lineitem"]
        .filter((pl.col("l_shipdate") >= date(1994, 1, 1)) & (pl.col("l_shipdate") < date(1995, 1, 1)))
        .group_by("l_partkey", "l_suppkey")
        .agg(qty=pl.col("l_quantity").sum())
    )
    excess = (
        t["partsupp"]
        .join(forest, left_on="ps_partkey", right_on="p_partkey", how="semi")
        .join(sold, left_on=["ps_partkey", "ps_suppkey"], right_on=["l_partkey", "l_suppkey"])
        .filter(pl.col("ps_availqty") > 0.5 * pl.col("qty"))
        .select("ps_suppkey")
    )
    canada = t["nation"].filter(pl.col("n_name") == "CANADA").select("n_nationkey")
    return (
        t["supplier"]
        .join(canada, left_on="s_nationkey", right_on="n_nationkey", how="semi")
        .join(excess, left_on="s_suppkey", right_on="ps_suppkey", how="semi")
        .select("s_name", "s_address")
        .sort("s_name")
    )


@money_cast
def q21(t: Tables) -> pl.LazyFrame:
    """Suppliers who kept orders waiting: Saudi suppliers that were the only late one on a multi-supplier order."""
    lineitem = t["lineitem"].select("l_orderkey", "l_suppkey", "l_receiptdate", "l_commitdate")
    is_late = pl.col("l_receiptdate") > pl.col("l_commitdate")
    per_order = lineitem.group_by("l_orderkey").agg(
        n_suppliers=pl.col("l_suppkey").n_unique(),
        n_late_suppliers=pl.col("l_suppkey").filter(is_late).n_unique(),
    )
    # a late line item l1 qualifies when another supplier is on the order (EXISTS l2) and no other supplier
    # is late (NOT EXISTS l3), i.e. the only late supplier of the order is its own
    waiting = (
        lineitem.filter(is_late)
        .join(per_order, on="l_orderkey")
        .filter((pl.col("n_suppliers") > 1) & (pl.col("n_late_suppliers") == 1))
    )
    saudi = t["nation"].filter(pl.col("n_name") == "SAUDI ARABIA").select("n_nationkey")
    supplier = t["supplier"].join(saudi, left_on="s_nationkey", right_on="n_nationkey", how="semi")
    finished = t["orders"].filter(pl.col("o_orderstatus") == "F").select("o_orderkey")
    return (
        waiting.join(finished, left_on="l_orderkey", right_on="o_orderkey", how="semi")
        .join(supplier.select("s_suppkey", "s_name"), left_on="l_suppkey", right_on="s_suppkey")
        .group_by("s_name")
        .agg(numwait=pl.len())
        .sort("numwait", "s_name", descending=[True, False])
        .head(100)
    )


@money_cast
def q22(t: Tables) -> pl.LazyFrame:
    """Global sales opportunity: well-off customers of seven country codes who have no orders, per country code."""
    codes = ["13", "31", "23", "29", "30", "18", "17"]
    customer = (
        t["customer"]
        .select("c_custkey", "c_acctbal", cntrycode=pl.col("c_phone").str.slice(0, 2))
        .filter(pl.col("cntrycode").is_in(codes))
    )
    average = pl.col("c_acctbal").filter(pl.col("c_acctbal") > 0).mean()
    return (
        customer.filter(pl.col("c_acctbal") > average)
        .join(t["orders"].select("o_custkey"), left_on="c_custkey", right_on="o_custkey", how="anti")
        .group_by("cntrycode")
        .agg(numcust=pl.len(), totacctbal=pl.col("c_acctbal").sum())
        .sort("cntrycode")
    )


QUERIES = {n: globals()[f"q{n:02d}"] for n in range(1, 23)}
