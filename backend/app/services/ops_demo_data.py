from __future__ import annotations

import random
import sqlite3
from datetime import date, datetime, time, timedelta


def ensure_ops_warehouse(conn: sqlite3.Connection) -> None:
    cur = conn.cursor()

    cur.executescript(
        """
        create table if not exists dim_date (
            date_key integer primary key,
            full_date text not null,
            year integer not null,
            month integer not null,
            day integer not null,
            week_of_year integer not null,
            quarter integer not null,
            is_weekend integer not null
        );

        create table if not exists dim_region (
            region_id integer primary key,
            region_name text not null,
            country_code text not null,
            city_tier integer not null
        );

        create table if not exists dim_channel (
            channel_id integer primary key,
            channel_name text not null,
            channel_group text not null
        );

        create table if not exists dim_merchant (
            merchant_id integer primary key,
            merchant_name text not null,
            industry text not null,
            region_id integer not null,
            onboard_date text not null,
            risk_level text not null
        );

        create table if not exists dim_store (
            store_id integer primary key,
            merchant_id integer not null,
            store_name text not null,
            region_id integer not null,
            fulfillment_mode_id integer not null
        );

        create table if not exists dim_category (
            category_id integer primary key,
            category_name text not null,
            parent_category text not null
        );

        create table if not exists dim_product (
            product_id integer primary key,
            product_name text not null,
            category_id integer not null,
            brand_name text not null
        );

        create table if not exists dim_sku (
            sku_id integer primary key,
            product_id integer not null,
            sku_name text not null,
            list_price real not null,
            cost_price real not null
        );

        create table if not exists dim_customer (
            customer_id integer primary key,
            gender text not null,
            age_band text not null,
            register_date text not null,
            membership_level text not null,
            region_id integer not null
        );

        create table if not exists dim_payment_method (
            payment_method_id integer primary key,
            payment_method_name text not null,
            provider_name text not null
        );

        create table if not exists dim_fulfillment_mode (
            fulfillment_mode_id integer primary key,
            mode_name text not null,
            service_level text not null
        );

        create table if not exists dim_promo (
            promo_id integer primary key,
            promo_name text not null,
            promo_type text not null,
            discount_cap real not null
        );

        create table if not exists dim_campaign (
            campaign_id integer primary key,
            campaign_name text not null,
            channel_id integer not null,
            objective text not null,
            start_date text not null,
            end_date text not null
        );

        create table if not exists bridge_campaign_promo (
            campaign_id integer not null,
            promo_id integer not null,
            weight real not null,
            primary key (campaign_id, promo_id)
        );

        create table if not exists dim_team (
            team_id integer primary key,
            team_name text not null
        );

        create table if not exists dim_ticket_channel (
            channel_id integer primary key,
            channel_name text not null
        );

        create table if not exists dim_severity (
            severity_id integer primary key,
            severity_name text not null
        );

        create table if not exists fact_orders (
            order_id text primary key,
            date_key integer not null,
            customer_id integer not null,
            store_id integer not null,
            merchant_id integer not null,
            region_id integer not null,
            channel_id integer not null,
            campaign_id integer,
            promo_id integer,
            order_time text not null,
            pay_time text,
            order_status text not null,
            gross_amount real not null,
            discount_amount real not null,
            pay_amount real not null
        );

        create table if not exists fact_order_items (
            order_item_id text primary key,
            order_id text not null,
            sku_id integer not null,
            quantity integer not null,
            unit_price real not null,
            discount_rate real not null,
            line_amount real not null,
            line_cost real not null,
            line_status text not null
        );

        create table if not exists fact_payments (
            payment_id text primary key,
            order_id text not null,
            payment_method_id integer not null,
            paid_amount real not null,
            pay_status text not null,
            pay_time text not null,
            fee_amount real not null,
            chargeback_flag integer default 0
        );

        create table if not exists fact_fulfillment (
            shipment_id text primary key,
            order_id text not null,
            fulfillment_mode_id integer not null,
            promised_date text not null,
            delivered_date text,
            delivery_hours real,
            on_time_flag integer default 0
        );

        create table if not exists fact_returns (
            return_id text primary key,
            order_item_id text not null,
            order_id text not null,
            return_reason text not null,
            requested_at text not null,
            refunded_at text,
            return_amount real not null
        );

        create table if not exists fact_inventory_snapshot (
            snapshot_id text primary key,
            date_key integer not null,
            store_id integer not null,
            sku_id integer not null,
            on_hand_qty integer not null,
            reserved_qty integer not null,
            inbound_qty integer not null
        );

        create table if not exists fact_marketing_spend (
            spend_id text primary key,
            date_key integer not null,
            channel_id integer not null,
            campaign_id integer not null,
            impressions integer not null,
            clicks integer not null,
            ad_spend real not null,
            conversions integer not null
        );

        create table if not exists fact_settlement (
            settlement_id text primary key,
            order_id text not null,
            merchant_id integer not null,
            settled_amount real not null,
            commission_amount real not null,
            payout_date text not null
        );

        create table if not exists fact_risk_events (
            risk_event_id text primary key,
            order_id text not null,
            customer_id integer not null,
            event_type text not null,
            risk_score real not null,
            is_blocked integer default 0,
            event_time text not null
        );

        create table if not exists fact_support_tickets (
            ticket_id text primary key,
            order_id text,
            customer_id integer,
            team_id integer not null,
            channel_id integer not null,
            severity_id integer not null,
            created_at text not null,
            resolved_at text,
            resolution_hours real,
            csat_score real,
            is_escalated integer default 0,
            reopen_count integer default 0,
            status text not null,
            agent_count integer default 1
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

        create index if not exists idx_fact_orders_date on fact_orders(date_key);
        create index if not exists idx_fact_orders_store on fact_orders(store_id);
        create index if not exists idx_fact_order_items_order on fact_order_items(order_id);
        create index if not exists idx_fact_returns_order on fact_returns(order_id);
        create index if not exists idx_fact_marketing_date on fact_marketing_spend(date_key);
        create index if not exists idx_fact_inventory_date on fact_inventory_snapshot(date_key);
        create index if not exists idx_fact_tickets_created on fact_support_tickets(created_at);
        """
    )

    _ensure_ticket_columns(cur)
    _seed_dimensions(cur)
    _seed_reference_tables(cur)
    _seed_metric_and_join_meta(cur)
    _seed_facts(cur)
    conn.commit()


def _seed_dimensions(cur: sqlite3.Cursor) -> None:
    rng = random.Random(20260417)
    today = date.today()

    if _table_is_empty(cur, "dim_date"):
        rows = []
        start = today - timedelta(days=365)
        for i in range(0, 460):
            d = start + timedelta(days=i)
            rows.append(
                (
                    int(d.strftime("%Y%m%d")),
                    d.isoformat(),
                    d.year,
                    d.month,
                    d.day,
                    int(d.strftime("%W")),
                    (d.month - 1) // 3 + 1,
                    1 if d.weekday() >= 5 else 0,
                )
            )
        cur.executemany(
            """
            insert into dim_date(date_key, full_date, year, month, day, week_of_year, quarter, is_weekend)
            values (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    if _table_is_empty(cur, "dim_region"):
        cur.executemany(
            "insert into dim_region(region_id, region_name, country_code, city_tier) values (?, ?, ?, ?)",
            [
                (1, "华东", "CN", 1),
                (2, "华南", "CN", 1),
                (3, "华北", "CN", 1),
                (4, "西南", "CN", 2),
                (5, "华中", "CN", 2),
                (6, "西北", "CN", 3),
            ],
        )

    if _table_is_empty(cur, "dim_channel"):
        cur.executemany(
            "insert into dim_channel(channel_id, channel_name, channel_group) values (?, ?, ?)",
            [
                (1, "APP自然流量", "organic"),
                (2, "搜索广告", "paid"),
                (3, "直播带货", "paid"),
                (4, "私域社群", "owned"),
                (5, "联盟分销", "affiliate"),
            ],
        )

    if _table_is_empty(cur, "dim_fulfillment_mode"):
        cur.executemany(
            "insert into dim_fulfillment_mode(fulfillment_mode_id, mode_name, service_level) values (?, ?, ?)",
            [
                (1, "同城即时配", "same_day"),
                (2, "仓配次日达", "next_day"),
                (3, "商家自配送", "standard"),
                (4, "跨区干线", "economy"),
            ],
        )

    if _table_is_empty(cur, "dim_payment_method"):
        cur.executemany(
            "insert into dim_payment_method(payment_method_id, payment_method_name, provider_name) values (?, ?, ?)",
            [
                (1, "信用卡", "Visa"),
                (2, "借记卡", "UnionPay"),
                (3, "电子钱包", "Alipay"),
                (4, "电子钱包", "WeChatPay"),
                (5, "分期支付", "Huabei"),
                (6, "企业转账", "CorporateBank"),
            ],
        )

    if _table_is_empty(cur, "dim_category"):
        cur.executemany(
            "insert into dim_category(category_id, category_name, parent_category) values (?, ?, ?)",
            [
                (1, "手机通讯", "3C"),
                (2, "电脑办公", "3C"),
                (3, "智能家居", "3C"),
                (4, "个护美妆", "快消"),
                (5, "母婴玩具", "快消"),
                (6, "食品饮料", "快消"),
                (7, "服饰鞋包", "时尚"),
                (8, "运动户外", "时尚"),
                (9, "家装家纺", "家居"),
                (10, "汽车用品", "家居"),
            ],
        )

    if _table_is_empty(cur, "dim_merchant"):
        industries = ["3C", "快消", "时尚", "家居", "跨境"]
        risk_levels = ["low", "medium", "medium", "high"]
        rows = []
        for merchant_id in range(1, 101):
            region_id = rng.randint(1, 6)
            onboard = today - timedelta(days=rng.randint(200, 1200))
            rows.append(
                (
                    merchant_id,
                    f"商家{merchant_id:03d}",
                    rng.choice(industries),
                    region_id,
                    onboard.isoformat(),
                    rng.choice(risk_levels),
                )
            )
        cur.executemany(
            """
            insert into dim_merchant(merchant_id, merchant_name, industry, region_id, onboard_date, risk_level)
            values (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    if _table_is_empty(cur, "dim_store"):
        merchant_rows = cur.execute("select merchant_id, region_id from dim_merchant").fetchall()
        rows = []
        store_id = 1
        for merchant_id, merchant_region in merchant_rows:
            store_cnt = rng.choice([1, 1, 2, 2, 3, 4])
            for _ in range(store_cnt):
                region_id = merchant_region if rng.random() < 0.75 else rng.randint(1, 6)
                mode_id = rng.choices([1, 2, 3, 4], weights=[18, 38, 30, 14], k=1)[0]
                rows.append((store_id, merchant_id, f"门店{store_id:04d}", region_id, mode_id))
                store_id += 1
        cur.executemany(
            "insert into dim_store(store_id, merchant_id, store_name, region_id, fulfillment_mode_id) values (?, ?, ?, ?, ?)",
            rows,
        )

    if _table_is_empty(cur, "dim_product"):
        brands = ["Aurora", "Nova", "Peak", "Ming", "Horizon", "Flux", "Glory", "Pioneer"]
        rows = []
        product_id = 1
        for category_id in range(1, 11):
            for _ in range(26):
                rows.append((product_id, f"商品{product_id:04d}", category_id, rng.choice(brands)))
                product_id += 1
        cur.executemany(
            "insert into dim_product(product_id, product_name, category_id, brand_name) values (?, ?, ?, ?)",
            rows,
        )

    if _table_is_empty(cur, "dim_sku"):
        product_rows = cur.execute("select product_id, category_id from dim_product").fetchall()
        rows = []
        sku_id = 1
        for product_id, category_id in product_rows:
            sku_cnt = rng.choice([1, 2, 2, 3])
            for _ in range(sku_cnt):
                base = 25 + category_id * 12 + rng.uniform(-8, 60)
                list_price = round(max(base * rng.uniform(1.2, 4.2), 12.0), 2)
                cost_price = round(list_price * rng.uniform(0.45, 0.75), 2)
                rows.append((sku_id, product_id, f"SKU{sku_id:05d}", list_price, cost_price))
                sku_id += 1
        cur.executemany(
            "insert into dim_sku(sku_id, product_id, sku_name, list_price, cost_price) values (?, ?, ?, ?, ?)",
            rows,
        )

    if _table_is_empty(cur, "dim_customer"):
        genders = ["M", "F"]
        age_bands = ["18-24", "25-34", "35-44", "45+"]
        levels = ["normal", "silver", "gold", "platinum"]
        rows = []
        for customer_id in range(1, 8501):
            register_date = today - timedelta(days=rng.randint(10, 1800))
            rows.append(
                (
                    customer_id,
                    rng.choice(genders),
                    rng.choices(age_bands, weights=[22, 44, 25, 9], k=1)[0],
                    register_date.isoformat(),
                    rng.choices(levels, weights=[48, 30, 16, 6], k=1)[0],
                    rng.randint(1, 6),
                )
            )
        cur.executemany(
            """
            insert into dim_customer(customer_id, gender, age_band, register_date, membership_level, region_id)
            values (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    if _table_is_empty(cur, "dim_campaign"):
        rows = []
        for campaign_id in range(1, 41):
            start = today - timedelta(days=rng.randint(40, 320))
            length = rng.randint(20, 80)
            rows.append(
                (
                    campaign_id,
                    f"营销活动{campaign_id:03d}",
                    rng.randint(1, 5),
                    rng.choice(["拉新", "召回", "促活", "清库存"]),
                    start.isoformat(),
                    (start + timedelta(days=length)).isoformat(),
                )
            )
        cur.executemany(
            """
            insert into dim_campaign(campaign_id, campaign_name, channel_id, objective, start_date, end_date)
            values (?, ?, ?, ?, ?, ?)
            """,
            rows,
        )

    if _table_is_empty(cur, "dim_promo"):
        promo_types = ["满减", "折扣", "赠品", "跨店券"]
        rows = []
        for promo_id in range(1, 61):
            rows.append((promo_id, f"促销{promo_id:03d}", rng.choice(promo_types), round(rng.uniform(20, 400), 2)))
        cur.executemany(
            "insert into dim_promo(promo_id, promo_name, promo_type, discount_cap) values (?, ?, ?, ?)",
            rows,
        )

    if _table_is_empty(cur, "bridge_campaign_promo"):
        rows = []
        for campaign_id in range(1, 41):
            for promo_id in rng.sample(range(1, 61), k=rng.choice([1, 2, 3])):
                rows.append((campaign_id, promo_id, round(rng.uniform(0.2, 1.0), 2)))
        cur.executemany(
            "insert into bridge_campaign_promo(campaign_id, promo_id, weight) values (?, ?, ?)",
            rows,
        )


def _seed_reference_tables(cur: sqlite3.Cursor) -> None:
    if _table_is_empty(cur, "dim_team"):
        cur.executemany(
            "insert into dim_team(team_id, team_name) values (?, ?)",
            [
                (1, "支付稳定性"),
                (2, "履约调度"),
                (3, "客服质检"),
                (4, "商家运营支持"),
                (5, "风控治理"),
            ],
        )

    if _table_is_empty(cur, "dim_ticket_channel"):
        cur.executemany(
            "insert into dim_ticket_channel(channel_id, channel_name) values (?, ?)",
            [
                (1, "在线工单"),
                (2, "电话热线"),
                (3, "企业IM"),
                (4, "监控告警"),
            ],
        )

    if _table_is_empty(cur, "dim_severity"):
        cur.executemany(
            "insert into dim_severity(severity_id, severity_name) values (?, ?)",
            [
                (1, "P0"),
                (2, "P1"),
                (3, "P2"),
                (4, "P3"),
            ],
        )


def _seed_metric_and_join_meta(cur: sqlite3.Cursor) -> None:
    cur.execute("delete from metric_definitions")
    cur.executemany(
        """
        insert into metric_definitions(metric_name, metric_desc, expr, default_table, default_time_field)
        values (?, ?, ?, ?, ?)
        """,
        [
            ("gmv", "支付GMV", "sum(f.pay_amount)", "fact_orders", "pay_time"),
            ("order_cnt", "订单量", "count(distinct f.order_id)", "fact_orders", "order_time"),
            ("refund_amount", "退款金额", "sum(f.return_amount)", "fact_returns", "requested_at"),
            ("ad_spend", "广告花费", "sum(f.ad_spend)", "fact_marketing_spend", "date_key"),
            ("chargeback_rate", "拒付率", "avg(f.chargeback_flag)", "fact_payments", "pay_time"),
            ("ticket_cnt", "工单总量", "count(distinct f.ticket_id)", "fact_support_tickets", "created_at"),
            ("avg_resolution_hours", "平均解决时长", "avg(f.resolution_hours)", "fact_support_tickets", "created_at"),
            ("avg_csat", "平均满意度", "avg(f.csat_score)", "fact_support_tickets", "created_at"),
            (
                "escalation_rate",
                "升级率",
                "sum(case when f.is_escalated = 1 then 1 else 0 end) * 1.0 / count(*)",
                "fact_support_tickets",
                "created_at",
            ),
        ],
    )

    cur.execute("delete from table_join_relations")
    cur.executemany(
        """
        insert into table_join_relations(source_table, target_table, join_key, join_type, cardinality)
        values (?, ?, ?, ?, ?)
        """,
        [
            ("fact_orders", "dim_date", "date_key", "left", "many_to_one"),
            ("fact_orders", "dim_customer", "customer_id", "left", "many_to_one"),
            ("fact_orders", "dim_store", "store_id", "left", "many_to_one"),
            ("fact_orders", "dim_merchant", "merchant_id", "left", "many_to_one"),
            ("fact_orders", "dim_region", "region_id", "left", "many_to_one"),
            ("fact_orders", "dim_channel", "channel_id", "left", "many_to_one"),
            ("fact_orders", "dim_campaign", "campaign_id", "left", "many_to_one"),
            ("fact_orders", "dim_promo", "promo_id", "left", "many_to_one"),
            ("fact_order_items", "fact_orders", "order_id", "left", "many_to_one"),
            ("fact_order_items", "dim_sku", "sku_id", "left", "many_to_one"),
            ("fact_payments", "fact_orders", "order_id", "left", "many_to_one"),
            ("fact_payments", "dim_payment_method", "payment_method_id", "left", "many_to_one"),
            ("fact_fulfillment", "fact_orders", "order_id", "left", "many_to_one"),
            ("fact_fulfillment", "dim_fulfillment_mode", "fulfillment_mode_id", "left", "many_to_one"),
            ("fact_returns", "fact_orders", "order_id", "left", "many_to_one"),
            ("fact_inventory_snapshot", "dim_date", "date_key", "left", "many_to_one"),
            ("fact_inventory_snapshot", "dim_store", "store_id", "left", "many_to_one"),
            ("fact_inventory_snapshot", "dim_sku", "sku_id", "left", "many_to_one"),
            ("fact_marketing_spend", "dim_date", "date_key", "left", "many_to_one"),
            ("fact_marketing_spend", "dim_channel", "channel_id", "left", "many_to_one"),
            ("fact_marketing_spend", "dim_campaign", "campaign_id", "left", "many_to_one"),
            ("fact_settlement", "fact_orders", "order_id", "left", "many_to_one"),
            ("fact_settlement", "dim_merchant", "merchant_id", "left", "many_to_one"),
            ("fact_risk_events", "fact_orders", "order_id", "left", "many_to_one"),
            ("fact_risk_events", "dim_customer", "customer_id", "left", "many_to_one"),
            ("fact_support_tickets", "dim_team", "team_id", "left", "many_to_one"),
            ("fact_support_tickets", "dim_ticket_channel", "channel_id", "left", "many_to_one"),
            ("fact_support_tickets", "dim_severity", "severity_id", "left", "many_to_one"),
            ("fact_support_tickets", "fact_orders", "order_id", "left", "many_to_one"),
            ("fact_support_tickets", "dim_customer", "customer_id", "left", "many_to_one"),
        ],
    )


def _ensure_ticket_columns(cur: sqlite3.Cursor) -> None:
    columns = {row[1] for row in cur.execute("pragma table_info(fact_support_tickets)").fetchall()}
    if "order_id" not in columns:
        cur.execute("alter table fact_support_tickets add column order_id text")
    if "customer_id" not in columns:
        cur.execute("alter table fact_support_tickets add column customer_id integer")


def _seed_facts(cur: sqlite3.Cursor) -> None:
    if not _table_is_empty(cur, "fact_orders"):
        return

    rng = random.Random(2026041701)
    today = date.today()

    stores = cur.execute("select store_id, merchant_id, region_id, fulfillment_mode_id from dim_store").fetchall()
    customers = [row[0] for row in cur.execute("select customer_id from dim_customer").fetchall()]
    sku_rows = cur.execute("select sku_id, list_price, cost_price from dim_sku").fetchall()
    payment_methods = [row[0] for row in cur.execute("select payment_method_id from dim_payment_method").fetchall()]
    channels = [row[0] for row in cur.execute("select channel_id from dim_channel").fetchall()]
    promo_ids = [row[0] for row in cur.execute("select promo_id from dim_promo").fetchall()]
    campaign_ids = [row[0] for row in cur.execute("select campaign_id from dim_campaign").fetchall()]

    orders_rows = []
    item_rows = []
    payment_rows = []
    fulfillment_rows = []
    return_rows = []
    settlement_rows = []
    risk_rows = []
    ticket_rows = []
    marketing_rows = []
    inventory_rows = []

    order_seq = 1
    item_seq = 1
    return_seq = 1
    shipment_seq = 1
    payment_seq = 1
    settlement_seq = 1
    risk_seq = 1
    ticket_seq = 1
    spend_seq = 1
    inv_seq = 1
    item_amount_by_id: dict[str, float] = {}

    for day_offset in range(180, -1, -1):
        day = today - timedelta(days=day_offset)
        is_weekend = day.weekday() >= 5
        season_boost = 1.18 if day.month in (6, 11, 12) else 1.0
        day_orders = int(rng.randint(80, 140) * season_boost * (0.88 if is_weekend else 1.0))

        active_campaigns = [c for c in campaign_ids if rng.random() < 0.24]
        if not active_campaigns:
            active_campaigns = rng.sample(campaign_ids, k=2)

        for channel_id in channels:
            for campaign_id in rng.sample(active_campaigns, k=min(len(active_campaigns), rng.choice([1, 2]))):
                impressions = rng.randint(20000, 95000)
                clicks = int(impressions * rng.uniform(0.02, 0.12))
                conversions = int(clicks * rng.uniform(0.03, 0.18))
                spend = round(clicks * rng.uniform(0.3, 2.8), 2)
                marketing_rows.append(
                    (
                        f"SP{spend_seq:010d}",
                        int(day.strftime("%Y%m%d")),
                        channel_id,
                        campaign_id,
                        impressions,
                        clicks,
                        spend,
                        conversions,
                    )
                )
                spend_seq += 1

        for _ in range(day_orders):
            store_id, merchant_id, region_id, fulfillment_mode_id = rng.choice(stores)
            customer_id = rng.choice(customers)
            channel_id = rng.choices(channels, weights=[44, 18, 14, 15, 9], k=1)[0]
            campaign_id = rng.choice(active_campaigns) if rng.random() < 0.62 else None
            promo_id = rng.choice(promo_ids) if rng.random() < 0.56 else None

            order_id = f"O{order_seq:010d}"
            order_time = datetime.combine(day, time(hour=rng.randint(8, 23), minute=rng.randint(0, 59)))
            order_status = rng.choices(
                ["completed", "shipped", "cancelled", "refunded"],
                weights=[66, 20, 8, 6],
                k=1,
            )[0]

            item_count = rng.choices([1, 2, 3, 4], weights=[46, 33, 15, 6], k=1)[0]
            gross_amount = 0.0
            pay_amount = 0.0
            order_item_ids: list[str] = []

            for _item_idx in range(item_count):
                sku_id, list_price, cost_price = rng.choice(sku_rows)
                quantity = rng.choices([1, 2, 3], weights=[72, 22, 6], k=1)[0]
                discount_rate = 0.0 if promo_id is None else round(rng.uniform(0.03, 0.26), 2)
                line_gross = round(list_price * quantity, 2)
                line_amount = round(line_gross * (1 - discount_rate), 2)
                line_cost = round(cost_price * quantity, 2)
                gross_amount += line_gross
                pay_amount += line_amount

                order_item_id = f"OI{item_seq:011d}"
                order_item_ids.append(order_item_id)
                item_amount_by_id[order_item_id] = line_amount
                item_rows.append(
                    (
                        order_item_id,
                        order_id,
                        sku_id,
                        quantity,
                        list_price,
                        discount_rate,
                        line_amount,
                        line_cost,
                        "ok",
                    )
                )
                item_seq += 1

            gross_amount = round(gross_amount, 2)
            pay_amount = round(pay_amount, 2)
            discount_amount = round(gross_amount - pay_amount, 2)
            if order_status == "cancelled":
                pay_amount = 0.0
                discount_amount = 0.0

            pay_time = None
            if order_status != "cancelled":
                pay_time = (order_time + timedelta(minutes=rng.randint(1, 90))).isoformat()
                payment_method_id = rng.choices(payment_methods, weights=[18, 13, 26, 28, 10, 5], k=1)[0]
                chargeback_flag = 1 if rng.random() < 0.012 else 0
                fee_amount = round(pay_amount * rng.uniform(0.002, 0.012), 2)
                payment_rows.append(
                    (
                        f"PM{payment_seq:010d}",
                        order_id,
                        payment_method_id,
                        pay_amount,
                        "paid",
                        pay_time,
                        fee_amount,
                        chargeback_flag,
                    )
                )
                payment_seq += 1

                promise_day = day + timedelta(days=rng.choices([1, 2, 3], weights=[38, 47, 15], k=1)[0])
                delayed = rng.random() < (0.09 if fulfillment_mode_id in (1, 2) else 0.16)
                delivered = promise_day + timedelta(days=1 if delayed else 0)
                delivery_hours = round(rng.uniform(6, 60) + (18 if delayed else 0), 2)
                fulfillment_rows.append(
                    (
                        f"SH{shipment_seq:010d}",
                        order_id,
                        fulfillment_mode_id,
                        promise_day.isoformat(),
                        delivered.isoformat(),
                        delivery_hours,
                        0 if delayed else 1,
                    )
                )
                shipment_seq += 1

                settled_amount = round(pay_amount * rng.uniform(0.88, 0.97), 2)
                commission_amount = round(pay_amount - settled_amount, 2)
                payout_date = (day + timedelta(days=rng.randint(7, 18))).isoformat()
                settlement_rows.append(
                    (
                        f"ST{settlement_seq:010d}",
                        order_id,
                        merchant_id,
                        settled_amount,
                        commission_amount,
                        payout_date,
                    )
                )
                settlement_seq += 1

                if rng.random() < 0.024:
                    risk_rows.append(
                        (
                            f"RK{risk_seq:010d}",
                            order_id,
                            customer_id,
                            rng.choice(["异常设备", "高频下单", "收货地址异常", "疑似盗刷"]),
                            round(rng.uniform(0.55, 0.98), 3),
                            1 if rng.random() < 0.28 else 0,
                            (order_time + timedelta(minutes=rng.randint(1, 35))).isoformat(),
                        )
                    )
                    risk_seq += 1

            if order_status == "refunded" and order_item_ids:
                returned_items = rng.sample(order_item_ids, k=min(len(order_item_ids), rng.choice([1, 1, 2])))
                for order_item_id in returned_items:
                    line_amount = item_amount_by_id[order_item_id]
                    return_amount = round(line_amount * rng.uniform(0.6, 1.0), 2)
                    requested_at = (order_time + timedelta(days=rng.randint(1, 12))).isoformat()
                    refunded_at = (datetime.fromisoformat(requested_at) + timedelta(days=rng.randint(1, 5))).isoformat()
                    return_rows.append(
                        (
                            f"RT{return_seq:010d}",
                            order_item_id,
                            order_id,
                            rng.choice(["质量问题", "尺码不符", "重复下单", "配送破损"]),
                            requested_at,
                            refunded_at,
                            return_amount,
                        )
                    )
                    return_seq += 1

            if rng.random() < 0.12:
                created_at = (order_time + timedelta(minutes=rng.randint(10, 420))).isoformat()
                resolution_hours = round(rng.uniform(0.4, 38.0), 2)
                resolved_at = (datetime.fromisoformat(created_at) + timedelta(hours=resolution_hours)).isoformat()
                severity_id = rng.choices([1, 2, 3, 4], weights=[6, 16, 42, 36], k=1)[0]
                escalated = 1 if severity_id <= 2 and rng.random() < 0.3 else 0
                csat = round(max(2.6, min(5.0, 4.8 - resolution_hours * 0.05 + rng.uniform(-0.2, 0.2))), 2)
                ticket_rows.append(
                    (
                        f"T{ticket_seq:010d}",
                        order_id,
                        customer_id,
                        rng.choices([1, 2, 3, 4, 5], weights=[14, 24, 30, 16, 16], k=1)[0],
                        rng.choices([1, 2, 3, 4], weights=[52, 20, 18, 10], k=1)[0],
                        severity_id,
                        created_at,
                        resolved_at,
                        resolution_hours,
                        csat,
                        escalated,
                        rng.choice([0, 0, 0, 1, 1, 2]),
                        "resolved",
                        rng.choice([1, 1, 2, 2, 3]),
                    )
                )
                ticket_seq += 1

            orders_rows.append(
                (
                    order_id,
                    int(day.strftime("%Y%m%d")),
                    customer_id,
                    store_id,
                    merchant_id,
                    region_id,
                    channel_id,
                    campaign_id,
                    promo_id,
                    order_time.isoformat(),
                    pay_time,
                    order_status,
                    gross_amount,
                    discount_amount,
                    pay_amount,
                )
            )
            order_seq += 1

        sampled_stores = rng.sample(stores, k=min(90, len(stores)))
        sampled_skus = rng.sample(sku_rows, k=min(130, len(sku_rows)))
        for store_id, _merchant_id, _region_id, _mode in sampled_stores:
            for sku_id, _lp, _cp in rng.sample(sampled_skus, k=28):
                on_hand = rng.randint(8, 360)
                reserved = rng.randint(0, min(48, on_hand))
                inbound = rng.randint(0, 80)
                inventory_rows.append(
                    (
                        f"IV{inv_seq:011d}",
                        int(day.strftime("%Y%m%d")),
                        store_id,
                        sku_id,
                        on_hand,
                        reserved,
                        inbound,
                    )
                )
                inv_seq += 1

    cur.executemany(
        """
        insert into fact_orders(
            order_id, date_key, customer_id, store_id, merchant_id, region_id, channel_id, campaign_id, promo_id,
            order_time, pay_time, order_status, gross_amount, discount_amount, pay_amount
        ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        orders_rows,
    )
    cur.executemany(
        """
        insert into fact_order_items(
            order_item_id, order_id, sku_id, quantity, unit_price, discount_rate, line_amount, line_cost, line_status
        ) values (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        item_rows,
    )
    cur.executemany(
        """
        insert into fact_payments(
            payment_id, order_id, payment_method_id, paid_amount, pay_status, pay_time, fee_amount, chargeback_flag
        ) values (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        payment_rows,
    )
    cur.executemany(
        """
        insert into fact_fulfillment(
            shipment_id, order_id, fulfillment_mode_id, promised_date, delivered_date, delivery_hours, on_time_flag
        ) values (?, ?, ?, ?, ?, ?, ?)
        """,
        fulfillment_rows,
    )
    if return_rows:
        cur.executemany(
            """
            insert into fact_returns(
                return_id, order_item_id, order_id, return_reason, requested_at, refunded_at, return_amount
            ) values (?, ?, ?, ?, ?, ?, ?)
            """,
            return_rows,
        )
    cur.executemany(
        """
        insert into fact_settlement(
            settlement_id, order_id, merchant_id, settled_amount, commission_amount, payout_date
        ) values (?, ?, ?, ?, ?, ?)
        """,
        settlement_rows,
    )
    if risk_rows:
        cur.executemany(
            """
            insert into fact_risk_events(
                risk_event_id, order_id, customer_id, event_type, risk_score, is_blocked, event_time
            ) values (?, ?, ?, ?, ?, ?, ?)
            """,
            risk_rows,
        )
    if ticket_rows:
        cur.executemany(
            """
            insert into fact_support_tickets(
                ticket_id, order_id, customer_id, team_id, channel_id, severity_id, created_at, resolved_at,
                resolution_hours, csat_score, is_escalated, reopen_count, status, agent_count
            ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ticket_rows,
        )
    cur.executemany(
        """
        insert into fact_marketing_spend(
            spend_id, date_key, channel_id, campaign_id, impressions, clicks, ad_spend, conversions
        ) values (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        marketing_rows,
    )
    cur.executemany(
        """
        insert into fact_inventory_snapshot(
            snapshot_id, date_key, store_id, sku_id, on_hand_qty, reserved_qty, inbound_qty
        ) values (?, ?, ?, ?, ?, ?, ?)
        """,
        inventory_rows,
    )


def _table_is_empty(cur: sqlite3.Cursor, table_name: str) -> bool:
    row = cur.execute(f"select count(*) from {table_name}").fetchone()
    return not row or row[0] == 0
