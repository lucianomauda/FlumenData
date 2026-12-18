"""The 22 TPC-H-derived queries as pandas code (task 4.2b).

Contract (the same as `polars_q`):

* every function is `qNN(tables)` (Q11 also takes `scale`, the scale factor, for its FRACTION); `tables` maps the 8
  TPC-H table names (`lineitem`, `orders`, `customer`, `part`, `partsupp`, `supplier`, `nation`, `region`) to
  `pandas.DataFrame`s with the column names `tpchgen-cli` writes;
* the frames are prepared with `from_arrow`: decimal columns become `float64` (pandas has no decimal arithmetic) and
  dates become `datetime64`. Use `from_arrow` on the `pyarrow.Table` you read, so that pandas does not first build
  slow Python `Decimal` objects;
* the function returns a `DataFrame` in final order, with the output columns of the TPC-H query text; a RangeIndex
  is not guaranteed, so compare by position. An aggregate over no rows is NaN (SQL NULL), as in SQL;
* the substitution parameters are the TPC-H validation parameters (the ones DuckDB's `tpch_queries()` uses).

The code is written from the query texts of the specification; no third-party query implementation is reused.
Because money is `float64`, sums can differ from the exact decimal answer in the last digits; validation rounds
money to the cent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

import pandas as pd
import pyarrow as pa

if TYPE_CHECKING:
    from pandas import DataFrame, Series

Tables = Mapping[str, pd.DataFrame]


def from_arrow(table: pa.Table) -> pd.DataFrame:
    """Convert a TPC-H Parquet table read with pyarrow into the frame the queries expect."""
    fields = [pa.field(f.name, pa.float64()) if pa.types.is_decimal(f.type) else f for f in table.schema]
    return table.cast(pa.schema(fields)).to_pandas(date_as_object=False)


def q11_fraction(scale: float) -> float:
    """Q11's FRACTION: 0.0001 / SF of the specification for SF >= 1 (the scales of the lab). Below SF 1 the official
    answers (DuckDB's `tpch_answers()`) were made with 0.0001, so that is used there (same rule as the SQL)."""
    return 0.0001 / max(1.0, scale)


def _ts(text: str) -> pd.Timestamp:
    return pd.Timestamp(text)


def _net(df: DataFrame) -> Series:
    """`l_extendedprice * (1 - l_discount)`, the net price of a line item."""
    return df["l_extendedprice"] * (1 - df["l_discount"])


def _in_region(t: Tables, region: str) -> DataFrame:
    """The nations (`n_nationkey`, `n_name`) of one region."""
    regions = t["region"][t["region"]["r_name"] == region]
    return t["nation"].merge(regions, left_on="n_regionkey", right_on="r_regionkey")[["n_nationkey", "n_name"]]


def q01(t: Tables) -> DataFrame:
    """Pricing summary report: totals and averages of the shipped line items, per return flag and line status."""
    li = t["lineitem"]
    li = li[li["l_shipdate"] <= _ts("1998-09-02")]
    li = li.assign(disc_price=_net(li))
    li = li.assign(charge=li["disc_price"] * (1 + li["l_tax"]))
    return (
        li.groupby(["l_returnflag", "l_linestatus"], as_index=False)
        .agg(
            sum_qty=("l_quantity", "sum"),
            sum_base_price=("l_extendedprice", "sum"),
            sum_disc_price=("disc_price", "sum"),
            sum_charge=("charge", "sum"),
            avg_qty=("l_quantity", "mean"),
            avg_price=("l_extendedprice", "mean"),
            avg_disc=("l_discount", "mean"),
            count_order=("l_quantity", "size"),
        )
        .sort_values(["l_returnflag", "l_linestatus"])
    )


def q02(t: Tables) -> DataFrame:
    """Minimum cost supplier: for each BRASS part of size 15, the European suppliers with the lowest supply cost."""
    supplier = t["supplier"].merge(_in_region(t, "EUROPE"), left_on="s_nationkey", right_on="n_nationkey")
    part = t["part"]
    part = part[(part["p_size"] == 15) & part["p_type"].str.endswith("BRASS")][["p_partkey", "p_mfgr"]]
    offers = part.merge(t["partsupp"], left_on="p_partkey", right_on="ps_partkey").merge(
        supplier, left_on="ps_suppkey", right_on="s_suppkey"
    )
    offers = offers[offers["ps_supplycost"] == offers.groupby("p_partkey")["ps_supplycost"].transform("min")]
    return (
        offers[["s_acctbal", "s_name", "n_name", "p_partkey", "p_mfgr", "s_address", "s_phone", "s_comment"]]
        .sort_values(["s_acctbal", "n_name", "s_name", "p_partkey"], ascending=[False, True, True, True])
        .head(100)
    )


def q03(t: Tables) -> DataFrame:
    """Shipping priority: the 10 unshipped orders of the BUILDING segment with the highest revenue."""
    cutoff = _ts("1995-03-15")
    customer = t["customer"]
    customer = customer.loc[customer["c_mktsegment"] == "BUILDING", ["c_custkey"]]
    orders = t["orders"]
    orders = orders[orders["o_orderdate"] < cutoff][["o_orderkey", "o_custkey", "o_orderdate", "o_shippriority"]]
    li = t["lineitem"]
    li = li[li["l_shipdate"] > cutoff]
    li = li.assign(revenue=_net(li))[["l_orderkey", "revenue"]]
    joined = customer.merge(orders, left_on="c_custkey", right_on="o_custkey").merge(
        li, left_on="o_orderkey", right_on="l_orderkey"
    )
    return (
        joined.groupby(["l_orderkey", "o_orderdate", "o_shippriority"], as_index=False)["revenue"]
        .sum()[["l_orderkey", "revenue", "o_orderdate", "o_shippriority"]]
        .sort_values(["revenue", "o_orderdate"], ascending=[False, True])
        .head(10)
    )


def q04(t: Tables) -> DataFrame:
    """Order priority checking: orders of 1993 Q3 with at least one late line item, counted per priority."""
    orders = t["orders"]
    orders = orders[(orders["o_orderdate"] >= _ts("1993-07-01")) & (orders["o_orderdate"] < _ts("1993-10-01"))]
    li = t["lineitem"]
    late_orders = li.loc[li["l_commitdate"] < li["l_receiptdate"], "l_orderkey"]
    orders = orders[orders["o_orderkey"].isin(late_orders)]
    return (
        orders.groupby("o_orderpriority", as_index=False)
        .agg(order_count=("o_orderkey", "size"))
        .sort_values("o_orderpriority")
    )


def q05(t: Tables) -> DataFrame:
    """Local supplier volume: 1994 revenue per Asian nation, where customer and supplier are in the same nation."""
    supplier = t["supplier"].merge(_in_region(t, "ASIA"), left_on="s_nationkey", right_on="n_nationkey")
    supplier = supplier[["s_suppkey", "s_nationkey", "n_name"]]
    orders = t["orders"]
    orders = orders[(orders["o_orderdate"] >= _ts("1994-01-01")) & (orders["o_orderdate"] < _ts("1995-01-01"))]
    li = t["lineitem"][["l_orderkey", "l_suppkey", "l_extendedprice", "l_discount"]]
    joined = (
        orders[["o_orderkey", "o_custkey"]]
        .merge(t["customer"][["c_custkey", "c_nationkey"]], left_on="o_custkey", right_on="c_custkey")
        .merge(li, left_on="o_orderkey", right_on="l_orderkey")
        .merge(supplier, left_on=["l_suppkey", "c_nationkey"], right_on=["s_suppkey", "s_nationkey"])
    )
    joined = joined.assign(revenue=_net(joined))
    return joined.groupby("n_name", as_index=False)["revenue"].sum().sort_values("revenue", ascending=False)


def q06(t: Tables) -> DataFrame:
    """Forecasting revenue change: revenue gained by removing 5-7% discounts on small 1994 orders."""
    li = t["lineitem"]
    selected = li[
        (li["l_shipdate"] >= _ts("1994-01-01"))
        & (li["l_shipdate"] < _ts("1995-01-01"))
        & li["l_discount"].between(0.05, 0.07)
        & (li["l_quantity"] < 24)
    ]
    return pd.DataFrame({"revenue": [(selected["l_extendedprice"] * selected["l_discount"]).sum(min_count=1)]})


def q07(t: Tables) -> DataFrame:
    """Volume shipping: revenue shipped between France and Germany (either direction) per year, 1995-1996."""
    nation = t["nation"]
    pair = nation[nation["n_name"].isin(["FRANCE", "GERMANY"])]
    supp_nation = pair[["n_nationkey", "n_name"]].rename(
        columns={"n_nationkey": "s_nationkey", "n_name": "supp_nation"}
    )
    cust_nation = pair[["n_nationkey", "n_name"]].rename(
        columns={"n_nationkey": "c_nationkey", "n_name": "cust_nation"}
    )
    li = t["lineitem"]
    li = li[(li["l_shipdate"] >= _ts("1995-01-01")) & (li["l_shipdate"] <= _ts("1996-12-31"))]
    li = li.assign(volume=_net(li), l_year=li["l_shipdate"].dt.year)
    li = li[["l_orderkey", "l_suppkey", "volume", "l_year"]]
    joined = (
        li.merge(t["supplier"][["s_suppkey", "s_nationkey"]], left_on="l_suppkey", right_on="s_suppkey")
        .merge(supp_nation, on="s_nationkey")
        .merge(t["orders"][["o_orderkey", "o_custkey"]], left_on="l_orderkey", right_on="o_orderkey")
        .merge(t["customer"][["c_custkey", "c_nationkey"]], left_on="o_custkey", right_on="c_custkey")
        .merge(cust_nation, on="c_nationkey")
    )
    joined = joined[joined["supp_nation"] != joined["cust_nation"]]
    return (
        joined.groupby(["supp_nation", "cust_nation", "l_year"], as_index=False)
        .agg(revenue=("volume", "sum"))
        .sort_values(["supp_nation", "cust_nation", "l_year"])
    )


def q08(t: Tables) -> DataFrame:
    """National market share: Brazil's share of the revenue of one part type sold in America, per year."""
    america = _in_region(t, "AMERICA")
    customer = t["customer"]
    customer = customer.loc[customer["c_nationkey"].isin(america["n_nationkey"]), ["c_custkey"]]
    supplier = t["supplier"].merge(t["nation"], left_on="s_nationkey", right_on="n_nationkey")
    supplier = supplier[["s_suppkey", "n_name"]].rename(columns={"n_name": "nation"})
    orders = t["orders"]
    orders = orders[(orders["o_orderdate"] >= _ts("1995-01-01")) & (orders["o_orderdate"] <= _ts("1996-12-31"))]
    orders = orders.assign(o_year=orders["o_orderdate"].dt.year)[["o_orderkey", "o_custkey", "o_year"]]
    part = t["part"]
    part = part.loc[part["p_type"] == "ECONOMY ANODIZED STEEL", ["p_partkey"]]
    li = t["lineitem"][["l_orderkey", "l_partkey", "l_suppkey", "l_extendedprice", "l_discount"]]
    joined = (
        li.merge(part, left_on="l_partkey", right_on="p_partkey")
        .merge(supplier, left_on="l_suppkey", right_on="s_suppkey")
        .merge(orders, left_on="l_orderkey", right_on="o_orderkey")
        .merge(customer, left_on="o_custkey", right_on="c_custkey")
    )
    volume = _net(joined)
    joined = joined.assign(volume=volume, brazil=volume.where(joined["nation"] == "BRAZIL", 0.0))
    sums = joined.groupby("o_year", as_index=False)[["brazil", "volume"]].sum()
    sums["mkt_share"] = sums["brazil"] / sums["volume"]
    return sums[["o_year", "mkt_share"]].sort_values("o_year")


def q09(t: Tables) -> DataFrame:
    """Product type profit measure: profit per supplier nation and year for parts whose name contains 'green'."""
    part = t["part"]
    part = part.loc[part["p_name"].str.contains("green", regex=False), ["p_partkey"]]
    supplier = t["supplier"].merge(t["nation"], left_on="s_nationkey", right_on="n_nationkey")
    supplier = supplier[["s_suppkey", "n_name"]].rename(columns={"n_name": "nation"})
    orders = t["orders"]
    orders = orders.assign(o_year=orders["o_orderdate"].dt.year)[["o_orderkey", "o_year"]]
    li = t["lineitem"][["l_orderkey", "l_partkey", "l_suppkey", "l_quantity", "l_extendedprice", "l_discount"]]
    joined = (
        li.merge(part, left_on="l_partkey", right_on="p_partkey")
        .merge(supplier, left_on="l_suppkey", right_on="s_suppkey")
        .merge(
            t["partsupp"][["ps_partkey", "ps_suppkey", "ps_supplycost"]],
            left_on=["l_partkey", "l_suppkey"],
            right_on=["ps_partkey", "ps_suppkey"],
        )
        .merge(orders, left_on="l_orderkey", right_on="o_orderkey")
    )
    joined = joined.assign(amount=_net(joined) - joined["ps_supplycost"] * joined["l_quantity"])
    return (
        joined.groupby(["nation", "o_year"], as_index=False)
        .agg(sum_profit=("amount", "sum"))
        .sort_values(["nation", "o_year"], ascending=[True, False])
    )


def q10(t: Tables) -> DataFrame:
    """Returned item reporting: the 20 customers who lost the most revenue to returns in 1993 Q4."""
    orders = t["orders"]
    orders = orders[(orders["o_orderdate"] >= _ts("1993-10-01")) & (orders["o_orderdate"] < _ts("1994-01-01"))]
    li = t["lineitem"]
    li = li[li["l_returnflag"] == "R"]
    li = li.assign(revenue=_net(li))[["l_orderkey", "revenue"]]
    customer = t["customer"].merge(
        t["nation"][["n_nationkey", "n_name"]], left_on="c_nationkey", right_on="n_nationkey"
    )
    joined = customer.merge(orders[["o_orderkey", "o_custkey"]], left_on="c_custkey", right_on="o_custkey").merge(
        li, left_on="o_orderkey", right_on="l_orderkey"
    )
    keys = ["c_custkey", "c_name", "c_acctbal", "c_phone", "n_name", "c_address", "c_comment"]
    return (
        joined.groupby(keys, as_index=False)["revenue"]
        .sum()[["c_custkey", "c_name", "revenue", "c_acctbal", "n_name", "c_address", "c_phone", "c_comment"]]
        .sort_values("revenue", ascending=False)
        .head(20)
    )


def q11(t: Tables, scale: float = 1.0) -> DataFrame:
    """Important stock identification: German parts worth more than 0.01% of the total German stock value."""
    nation = t["nation"]
    germany = nation.loc[nation["n_name"] == "GERMANY", "n_nationkey"]
    supplier = t["supplier"]
    suppliers = supplier.loc[supplier["s_nationkey"].isin(germany), "s_suppkey"]
    ps = t["partsupp"]
    ps = ps[ps["ps_suppkey"].isin(suppliers)]
    ps = ps.assign(value=ps["ps_supplycost"] * ps["ps_availqty"])
    per_part = ps.groupby("ps_partkey", as_index=False)["value"].sum()
    return per_part[per_part["value"] > ps["value"].sum() * q11_fraction(scale)].sort_values("value", ascending=False)


def q12(t: Tables) -> DataFrame:
    """Shipping modes and order priority: late MAIL/SHIP line items of 1994, split by urgent and other priorities."""
    li = t["lineitem"]
    li = li[
        li["l_shipmode"].isin(["MAIL", "SHIP"])
        & (li["l_commitdate"] < li["l_receiptdate"])
        & (li["l_shipdate"] < li["l_commitdate"])
        & (li["l_receiptdate"] >= _ts("1994-01-01"))
        & (li["l_receiptdate"] < _ts("1995-01-01"))
    ][["l_orderkey", "l_shipmode"]]
    joined = li.merge(t["orders"][["o_orderkey", "o_orderpriority"]], left_on="l_orderkey", right_on="o_orderkey")
    urgent = joined["o_orderpriority"].isin(["1-URGENT", "2-HIGH"])
    joined = joined.assign(high_line_count=urgent.astype("int64"), low_line_count=(~urgent).astype("int64"))
    return (
        joined.groupby("l_shipmode", as_index=False)[["high_line_count", "low_line_count"]]
        .sum()
        .sort_values("l_shipmode")
    )


def q13(t: Tables) -> DataFrame:
    """Customer distribution: how many customers have N orders whose comment is not 'special ... requests'."""
    orders = t["orders"]
    orders = orders.loc[~orders["o_comment"].str.contains("special.*requests", regex=True), ["o_orderkey", "o_custkey"]]
    joined = t["customer"][["c_custkey"]].merge(orders, left_on="c_custkey", right_on="o_custkey", how="left")
    per_customer = joined.groupby("c_custkey", as_index=False).agg(c_count=("o_orderkey", "count"))
    return (
        per_customer.groupby("c_count", as_index=False)
        .agg(custdist=("c_custkey", "size"))
        .sort_values(["custdist", "c_count"], ascending=[False, False])
    )


def q14(t: Tables) -> DataFrame:
    """Promotion effect: the percentage of September 1995 revenue that came from PROMO parts."""
    li = t["lineitem"]
    li = li[(li["l_shipdate"] >= _ts("1995-09-01")) & (li["l_shipdate"] < _ts("1995-10-01"))]
    joined = li.merge(t["part"][["p_partkey", "p_type"]], left_on="l_partkey", right_on="p_partkey")
    revenue = _net(joined)
    promo = revenue.where(joined["p_type"].str.startswith("PROMO"), 0.0)
    return pd.DataFrame({"promo_revenue": [100.0 * promo.sum() / revenue.sum()]})


def q15(t: Tables) -> DataFrame:
    """Top supplier: the supplier(s) with the highest revenue in 1996 Q1."""
    li = t["lineitem"]
    li = li[(li["l_shipdate"] >= _ts("1996-01-01")) & (li["l_shipdate"] < _ts("1996-04-01"))]
    li = li.assign(revenue=_net(li))
    revenue = li.groupby("l_suppkey", as_index=False)["revenue"].sum().rename(columns={"revenue": "total_revenue"})
    top = revenue[revenue["total_revenue"] == revenue["total_revenue"].max()]
    return (
        t["supplier"]
        .merge(top, left_on="s_suppkey", right_on="l_suppkey")[
            ["s_suppkey", "s_name", "s_address", "s_phone", "total_revenue"]
        ]
        .sort_values("s_suppkey")
    )


def q16(t: Tables) -> DataFrame:
    """Parts/supplier relationship: suppliers per part brand, type and size, leaving out complained-about suppliers."""
    part = t["part"]
    part = part[
        (part["p_brand"] != "Brand#45")
        & ~part["p_type"].str.startswith("MEDIUM POLISHED")
        & part["p_size"].isin([49, 14, 23, 45, 19, 3, 36, 9])
    ][["p_partkey", "p_brand", "p_type", "p_size"]]
    supplier = t["supplier"]
    complaints = supplier.loc[supplier["s_comment"].str.contains("Customer.*Complaints", regex=True), "s_suppkey"]
    ps = t["partsupp"][["ps_partkey", "ps_suppkey"]]
    ps = ps[~ps["ps_suppkey"].isin(complaints)]
    joined = ps.merge(part, left_on="ps_partkey", right_on="p_partkey")
    return (
        joined.groupby(["p_brand", "p_type", "p_size"], as_index=False)
        .agg(supplier_cnt=("ps_suppkey", "nunique"))
        .sort_values(["supplier_cnt", "p_brand", "p_type", "p_size"], ascending=[False, True, True, True])
    )


def q17(t: Tables) -> DataFrame:
    """Small-quantity-order revenue: yearly revenue lost if small orders of Brand#23 MED BOX parts were not filled."""
    part = t["part"]
    part = part.loc[(part["p_brand"] == "Brand#23") & (part["p_container"] == "MED BOX"), ["p_partkey"]]
    li = t["lineitem"][["l_partkey", "l_quantity", "l_extendedprice"]]
    li = li.merge(part, left_on="l_partkey", right_on="p_partkey")
    # the average quantity is over all line items of the part; the merge above keeps all of them
    small = li[li["l_quantity"] < 0.2 * li.groupby("l_partkey")["l_quantity"].transform("mean")]
    return pd.DataFrame({"avg_yearly": [small["l_extendedprice"].sum(min_count=1) / 7.0]})


def q18(t: Tables) -> DataFrame:
    """Large volume customer: the 100 largest orders whose line items total more than 300 units."""
    qty = t["lineitem"].groupby("l_orderkey", as_index=False).agg(qty=("l_quantity", "sum"))
    big = qty[qty["qty"] > 300]
    joined = (
        t["orders"][["o_orderkey", "o_custkey", "o_orderdate", "o_totalprice"]]
        .merge(big, left_on="o_orderkey", right_on="l_orderkey")
        .merge(t["customer"][["c_custkey", "c_name"]], left_on="o_custkey", right_on="c_custkey")
    )
    return (
        joined[["c_name", "c_custkey", "o_orderkey", "o_orderdate", "o_totalprice", "qty"]]
        .rename(columns={"qty": "sum(l_quantity)"})
        .sort_values(["o_totalprice", "o_orderdate"], ascending=[False, True])
        .head(100)
    )


def q19(t: Tables) -> DataFrame:
    """Discounted revenue: revenue of air-shipped, in-person line items matching one of three part/quantity profiles."""
    li = t["lineitem"]
    li = li[li["l_shipmode"].isin(["AIR", "AIR REG"]) & (li["l_shipinstruct"] == "DELIVER IN PERSON")]
    joined = li.merge(t["part"], left_on="l_partkey", right_on="p_partkey")
    qty = joined["l_quantity"]
    profile = (
        (
            (joined["p_brand"] == "Brand#12")
            & joined["p_container"].isin(["SM CASE", "SM BOX", "SM PACK", "SM PKG"])
            & qty.between(1, 11)
            & joined["p_size"].between(1, 5)
        )
        | (
            (joined["p_brand"] == "Brand#23")
            & joined["p_container"].isin(["MED BAG", "MED BOX", "MED PKG", "MED PACK"])
            & qty.between(10, 20)
            & joined["p_size"].between(1, 10)
        )
        | (
            (joined["p_brand"] == "Brand#34")
            & joined["p_container"].isin(["LG CASE", "LG BOX", "LG PACK", "LG PKG"])
            & qty.between(20, 30)
            & joined["p_size"].between(1, 15)
        )
    )
    return pd.DataFrame({"revenue": [_net(joined[profile]).sum(min_count=1)]})


def q20(t: Tables) -> DataFrame:
    """Potential part promotion: Canadian suppliers with excess stock of 'forest' parts, judged on 1994 sales."""
    part = t["part"]
    forest = part.loc[part["p_name"].str.startswith("forest"), "p_partkey"]
    li = t["lineitem"]
    li = li[(li["l_shipdate"] >= _ts("1994-01-01")) & (li["l_shipdate"] < _ts("1995-01-01"))]
    sold = li.groupby(["l_partkey", "l_suppkey"], as_index=False).agg(qty=("l_quantity", "sum"))
    ps = t["partsupp"]
    ps = ps[ps["ps_partkey"].isin(forest)].merge(
        sold, left_on=["ps_partkey", "ps_suppkey"], right_on=["l_partkey", "l_suppkey"]
    )
    excess = ps.loc[ps["ps_availqty"] > 0.5 * ps["qty"], "ps_suppkey"]
    nation = t["nation"]
    canada = nation.loc[nation["n_name"] == "CANADA", "n_nationkey"]
    supplier = t["supplier"]
    chosen = supplier[supplier["s_nationkey"].isin(canada) & supplier["s_suppkey"].isin(excess)]
    return chosen[["s_name", "s_address"]].sort_values("s_name")


def q21(t: Tables) -> DataFrame:
    """Suppliers who kept orders waiting: Saudi suppliers that were the only late one on a multi-supplier order."""
    li = t["lineitem"][["l_orderkey", "l_suppkey", "l_receiptdate", "l_commitdate"]]
    late = li[li["l_receiptdate"] > li["l_commitdate"]]
    n_suppliers = li.groupby("l_orderkey")["l_suppkey"].nunique()
    n_late_suppliers = late.groupby("l_orderkey")["l_suppkey"].nunique()
    # a late line item l1 qualifies when another supplier is on the order (EXISTS l2) and no other supplier
    # is late (NOT EXISTS l3), i.e. the only late supplier of the order is its own
    waiting = late[(late["l_orderkey"].map(n_suppliers) > 1) & (late["l_orderkey"].map(n_late_suppliers) == 1)][
        ["l_orderkey", "l_suppkey"]
    ]
    orders = t["orders"]
    waiting = waiting[waiting["l_orderkey"].isin(orders.loc[orders["o_orderstatus"] == "F", "o_orderkey"])]
    nation = t["nation"]
    saudi = nation.loc[nation["n_name"] == "SAUDI ARABIA", "n_nationkey"]
    supplier = t["supplier"]
    supplier = supplier.loc[supplier["s_nationkey"].isin(saudi), ["s_suppkey", "s_name"]]
    return (
        waiting.merge(supplier, left_on="l_suppkey", right_on="s_suppkey")
        .groupby("s_name", as_index=False)
        .agg(numwait=("l_orderkey", "size"))
        .sort_values(["numwait", "s_name"], ascending=[False, True])
        .head(100)
    )


def q22(t: Tables) -> DataFrame:
    """Global sales opportunity: well-off customers of seven country codes who have no orders, per country code."""
    codes = ["13", "31", "23", "29", "30", "18", "17"]
    customer = t["customer"][["c_custkey", "c_phone", "c_acctbal"]]
    customer = customer.assign(cntrycode=customer["c_phone"].str.slice(0, 2))
    customer = customer[customer["cntrycode"].isin(codes)]
    average = customer.loc[customer["c_acctbal"] > 0, "c_acctbal"].mean()
    customer = customer[(customer["c_acctbal"] > average) & ~customer["c_custkey"].isin(t["orders"]["o_custkey"])]
    return (
        customer.groupby("cntrycode", as_index=False)
        .agg(numcust=("c_custkey", "size"), totacctbal=("c_acctbal", "sum"))
        .sort_values("cntrycode")
    )


QUERIES = {n: globals()[f"q{n:02d}"] for n in range(1, 23)}
