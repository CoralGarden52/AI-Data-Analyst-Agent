from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta


def ensure_demo_warehouse(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()

    cur.executescript(
        """
        create table if not exists dim_region (
            region_id integer primary key,
            region_name text not null
        );

        create table if not exists dim_channel (
            channel_id integer primary key,
            channel_name text not null
        );

        create table if not exists dim_user (
            user_id integer primary key,
            user_type text not null
        );

        create table if not exists fact_orders (
            order_id text primary key,
            user_id integer not null,
            region_id integer not null,
            channel_id integer not null,
            business_line text not null,
            pay_amount real not null,
            pay_time text not null,
            discount_amount real default 0,
            refund_amount real default 0,
            order_status text default 'paid',
            product_category text default 'general',
            city_tier text default 'tier2'
        );

        create table if not exists metric_definitions (
            metric_name text primary key,
            metric_desc text not null,
            expr text not null,
            default_table text not null,
            default_time_field text not null
        );

        create table if not exists table_join_relations (
            source_table text not null,
            target_table text not null,
            join_key text not null,
            join_type text not null,
            cardinality text not null
        );
        """
    )

    _ensure_fact_orders_columns(cur)

    if _table_is_empty(cur, "dim_region"):
        cur.executemany(
            "insert into dim_region(region_id, region_name) values (?, ?)",
            [
                (1, "North"),
                (2, "East"),
                (3, "South"),
                (4, "West"),
                (5, "Central"),
                (6, "Northeast"),
            ],
        )

    if _table_is_empty(cur, "dim_channel"):
        cur.executemany(
            "insert into dim_channel(channel_id, channel_name) values (?, ?)",
            [
                (1, "App"),
                (2, "Web"),
                (3, "Mini Program"),
                (4, "Partner"),
                (5, "Live Stream"),
                (6, "Enterprise"),
            ],
        )

    if _table_is_empty(cur, "dim_user"):
        users = []
        for user_id in range(1, 3001):
            if user_id % 11 == 0:
                user_type = "vip"
            elif user_id % 4 == 0:
                user_type = "new"
            elif user_id % 9 == 0:
                user_type = "reactivated"
            else:
                user_type = "existing"
            users.append((user_id, user_type))
        cur.executemany("insert into dim_user(user_id, user_type) values (?, ?)", users)

    if _table_is_empty(cur, "metric_definitions"):
        cur.executemany(
            """
            insert into metric_definitions(metric_name, metric_desc, expr, default_table, default_time_field)
            values (?, ?, ?, ?, ?)
            """,
            [
                ("gmv", "Gross Merchandise Value", "sum(f.pay_amount)", "fact_orders", "pay_time"),
                ("order_cnt", "Order count", "count(distinct f.order_id)", "fact_orders", "pay_time"),
                ("buyer_cnt", "Buyer count", "count(distinct f.user_id)", "fact_orders", "pay_time"),
            ],
        )

    if _table_is_empty(cur, "table_join_relations"):
        cur.executemany(
            """
            insert into table_join_relations(source_table, target_table, join_key, join_type, cardinality)
            values (?, ?, ?, ?, ?)
            """,
            [
                ("fact_orders", "dim_region", "region_id", "left", "many_to_one"),
                ("fact_orders", "dim_channel", "channel_id", "left", "many_to_one"),
                ("fact_orders", "dim_user", "user_id", "left", "many_to_one"),
            ],
        )

    if _table_is_empty(cur, "fact_orders"):
        _seed_orders(cur, start_index=1, days=180, orders_per_day=220)
    else:
        _append_recent_orders_if_needed(cur, min_recent_days=30, orders_per_day=180)

    conn.commit()


def _ensure_fact_orders_columns(cur: sqlite3.Cursor) -> None:
    existing = {row[1] for row in cur.execute("pragma table_info('fact_orders')").fetchall()}
    required = {
        "discount_amount": "real default 0",
        "refund_amount": "real default 0",
        "order_status": "text default 'paid'",
        "product_category": "text default 'general'",
        "city_tier": "text default 'tier2'",
    }
    for col, ddl in required.items():
        if col not in existing:
            cur.execute(f"alter table fact_orders add column {col} {ddl}")


def _table_is_empty(cur: sqlite3.Cursor, table_name: str) -> bool:
    row = cur.execute(f"select count(*) from {table_name}").fetchone()
    return not row or row[0] == 0


def _append_recent_orders_if_needed(cur: sqlite3.Cursor, min_recent_days: int, orders_per_day: int) -> None:
    total_rows = cur.execute("select count(*) from fact_orders").fetchone()[0] or 0
    if total_rows < 30000:
        start_index_row = cur.execute(
            "select max(cast(substr(order_id, 2) as integer)) from fact_orders where order_id like 'O%'"
        ).fetchone()
        start_index = (start_index_row[0] or 0) + 1
        _seed_orders(cur, start_index=start_index, days=120, orders_per_day=220)
        return

    max_day = cur.execute("select max(pay_time) from fact_orders").fetchone()[0]
    if not max_day:
        return
    latest = date.fromisoformat(str(max_day))
    today = date.today()
    delta = (today - latest).days
    if delta <= 1:
        return

    start_index_row = cur.execute(
        "select max(cast(substr(order_id, 2) as integer)) from fact_orders where order_id like 'O%'"
    ).fetchone()
    start_index = (start_index_row[0] or 0) + 1
    _seed_orders(cur, start_index=start_index, days=delta, orders_per_day=orders_per_day)


def _seed_orders(cur: sqlite3.Cursor, start_index: int, days: int, orders_per_day: int) -> None:
    rng = random.Random(20260416 + start_index)
    today = date.today()
    rows = []
    order_index = start_index

    business_lines = [
        ("food_delivery", 0.47),
        ("hotel_travel", 0.16),
        ("grocery", 0.19),
        ("pharmacy", 0.08),
        ("digital_service", 0.10),
    ]
    product_categories = ["standard", "premium", "seasonal", "bundle", "flash_sale"]
    city_tiers = ["tier1", "tier2", "tier3", "tier4"]

    for day_offset in range(days - 1, -1, -1):
        dt = today - timedelta(days=day_offset)
        weekday = dt.weekday()
        is_weekend = weekday >= 5
        is_promo_day = dt.day in (1, 10, 18, 28)

        for _ in range(orders_per_day):
            user_id = rng.randint(1, 3000)
            region_id = rng.randint(1, 6)
            channel_id = rng.choices([1, 2, 3, 4, 5, 6], weights=[35, 17, 24, 8, 12, 4], k=1)[0]
            business_line = rng.choices(
                [item[0] for item in business_lines], weights=[item[1] for item in business_lines], k=1
            )[0]
            product_category = rng.choices(product_categories, weights=[42, 16, 13, 11, 18], k=1)[0]
            city_tier = rng.choices(city_tiers, weights=[21, 35, 29, 15], k=1)[0]

            base = rng.uniform(20, 210)
            if business_line == "hotel_travel":
                base *= 2.8
            elif business_line == "digital_service":
                base *= 1.35
            elif business_line == "pharmacy":
                base *= 0.95
            elif business_line == "grocery":
                base *= 1.15

            if channel_id == 5:
                base *= 1.24
            elif channel_id == 6:
                base *= 1.52
            elif channel_id == 2:
                base *= 0.93

            if is_weekend:
                base *= 1.08
            if is_promo_day:
                base *= 1.16
            if dt.month in (1, 2):
                base *= 0.95
            if dt.month in (6, 7, 8):
                base *= 1.07

            if region_id == 2 and channel_id == 1:
                base *= 1.05
            if region_id == 6 and business_line == "hotel_travel":
                base *= 0.91

            discount_ratio = rng.uniform(0.0, 0.22 if is_promo_day else 0.12)
            discount_amount = round(base * discount_ratio, 2)

            refund_rate = 0.02
            if business_line in ("food_delivery", "grocery"):
                refund_rate = 0.03
            if channel_id == 4:
                refund_rate += 0.01

            is_refund = rng.random() < refund_rate
            refund_amount = round(base * rng.uniform(0.25, 1.0), 2) if is_refund else 0.0
            order_status = "refunded" if is_refund else "paid"

            pay_amount = round(max(base - discount_amount - refund_amount, 0.01), 2)
            order_id = f"O{order_index:09d}"

            rows.append(
                (
                    order_id,
                    user_id,
                    region_id,
                    channel_id,
                    business_line,
                    pay_amount,
                    dt.isoformat(),
                    discount_amount,
                    refund_amount,
                    order_status,
                    product_category,
                    city_tier,
                )
            )
            order_index += 1

    cur.executemany(
        """
        insert into fact_orders(
            order_id, user_id, region_id, channel_id, business_line, pay_amount, pay_time,
            discount_amount, refund_amount, order_status, product_category, city_tier
        ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
