#!/usr/bin/env python3
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parent
FBO_ROOT = ROOT.parent / "wb-fbo-supply-notifications"
sys.path.insert(0, str(FBO_ROOT))

import build_sheet_supplies_md as fbo  # noqa: E402
from custom_wb_fbo_supplies import McpSql  # noqa: E402


START = datetime.now(fbo.REPORT_TZ).date()
REPORT_RUN_LABEL = os.getenv("REPORT_RUN_LABEL", "08:05 по МСК")
ACTION_MIN_FBO = int(os.getenv("ACTION_MIN_FBO", "50"))
PRICE_ACTION_THRESHOLD = int(os.getenv("PRICE_ACTION_THRESHOLD", "80000"))
RK_LOW_SPEND_THRESHOLD = int(os.getenv("RK_LOW_SPEND_THRESHOLD", "3000"))
RK_DISABLE_YESTERDAY_SPEND_THRESHOLD = int(os.getenv("RK_DISABLE_YESTERDAY_SPEND_THRESHOLD", "1000"))
DRR_DISABLE_THRESHOLD = float(os.getenv("DRR_DISABLE_THRESHOLD", "4"))
TURNOVER_DISABLE_DAYS = float(os.getenv("TURNOVER_DISABLE_DAYS", "5"))
SUPPLY_LOOKAHEAD_DAYS = int(os.getenv("SUPPLY_LOOKAHEAD_DAYS", "30"))
SUPPLY_DISABLE_MIN_DAYS = int(os.getenv("SUPPLY_DISABLE_MIN_DAYS", "5"))
CHECK_RK_EXCLUDED_CATEGORIES = {
    category.strip().casefold()
    for category in os.getenv("CHECK_RK_EXCLUDED_CATEGORIES", "Колготки").split(",")
    if category.strip()
}


def md_cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ").strip()


def article_md(article):
    return f"`{md_cell(article)}`"


def code_value(value):
    return f"`{str(value).replace('`', '').strip()}`"


def rub(value):
    return f"{int(round(float(value or 0))):,}".replace(",", " ") + " ₽"


def money_or_dash(value):
    amount = int(round(float(value or 0)))
    return rub(amount) if amount > 0 else "-"


def pct(value):
    return f"{float(value or 0):.1f}%".replace(".", ",")


def number(value):
    value = float(value or 0)
    if value == int(value):
        return str(int(value))
    return f"{value:.1f}".replace(".", ",")


def price_spp_label(info):
    price_before_spp = float(info.get("price_before_spp") or 0)
    price_with_spp = float(info.get("price_with_spp") or 0)
    spp_percent = float(info.get("spp_percent") or 0)
    if not spp_percent and price_before_spp > 0 and price_with_spp > 0:
        spp_percent = round((1 - price_with_spp / price_before_spp) * 100)
    spp_label = f" ({int(round(spp_percent))}%)" if price_with_spp > 0 and spp_percent > 0 else ""
    return f"{money_or_dash(price_before_spp)} / {money_or_dash(price_with_spp)}{spp_label}"


def price_message_label(info):
    price_before_spp = float(info.get("price_before_spp") or 0)
    return code_value(money_or_dash(price_before_spp))


def reviews_rating_label(info):
    if info.get("nm_feedbacks") is None:
        return "—"
    rating = float(info.get("nm_review_rating") or 0)
    rating_label = f"{rating:.1f}".replace(".", ",") if rating else "0"
    return f"{int(info.get('nm_feedbacks') or 0)} ({rating_label} ★)"


def bzo_label(info):
    if not info.get("card_metrics_verified"):
        return "не проверено"
    points = int(info.get("feedback_points") or 0)
    return f"да ({rub(points)})" if points > 0 else "нет"


def message_marketer_label(info):
    return "`не указан маркетолог`" if info.get("marketer") == "-" else info["marketer"]


def message_manager_label(info):
    return "`не указан менеджер`" if info.get("manager") == "-" else info["manager"]


def bzo_message_recipient_label(info):
    return f"{message_manager_label(info)} / {fbo.bzo_employee_mention()}"


def nearest_supply_label(info):
    supply = info.get("nearest_supply")
    if not supply:
        return "-"
    return f"{supply['date'].strftime('%d.%m.%Y')} (+{supply['qty']}, через {supply['days_until']}д)"


def pachca_message_text(lines):
    return "\n".join(f"{line}  " if line else "" for line in lines).rstrip()


def load_base_rows(db):
    stock_snapshot = fbo.load_valid_wb_stock_snapshot(db, START)
    rows = db.query(
        f"""
        WITH latest_stocks AS (
            {fbo.wb_stock_by_sku_sql(stock_snapshot["date"])}
        )
        SELECT CAST(card.sku AS CHAR) AS sku,
               MAX(card.short_name) AS name,
               MAX(card.object) AS category,
               COALESCE(MAX(latest_stocks.fbo_current), 0) AS fbo
        FROM mp.wb_core__card card
        JOIN latest_stocks
          ON latest_stocks.sku = CAST(card.sku AS CHAR)
        GROUP BY card.sku
        HAVING fbo > 0;
        """
    )
    items = {
        str(row["sku"]): {
            "article": str(row["sku"]),
            "name": row.get("name") or "-",
            "category": row.get("category") or "-",
            "fbo": int(float(row.get("fbo") or 0)),
        }
        for row in rows
    }
    if not items:
        raise RuntimeError(
            "Валидный срез остатков WB выбран, но после сопоставления с карточками нет товаров"
        )
    stock_snapshot = {**stock_snapshot, "matched_articles": len(items)}
    return items, stock_snapshot


def load_ad_spend_3d_excluding_today(db, articles):
    article_num_sql = ",".join(sorted(str(a) for a in articles if str(a).isdigit()))
    if not article_num_sql:
        return {}
    spend_from = START - timedelta(days=3)
    spend_to = START - timedelta(days=1)
    rows = db.query(
        f"""
        SELECT CAST(sku AS CHAR) AS sku, ROUND(SUM(consumptions), 0) AS spend
        FROM mp.wb_core__campaign_stat_daily_sku
        WHERE CAST(sku AS UNSIGNED) IN ({article_num_sql})
          AND DATE(date_at) BETWEEN DATE('{spend_from.isoformat()}')
                                AND DATE('{spend_to.isoformat()}')
        GROUP BY sku;
        """
    )
    return {str(row.get("sku")): int(float(row.get("spend") or 0)) for row in rows}


def load_ad_spend_yesterday_by_article(db, articles):
    article_num_sql = ",".join(sorted(str(a) for a in articles if str(a).isdigit()))
    if not article_num_sql:
        return {}
    yesterday = START - timedelta(days=1)
    rows = db.query(
        f"""
        SELECT CAST(sku AS CHAR) AS sku, ROUND(SUM(consumptions), 0) AS spend
        FROM mp.wb_core__campaign_stat_daily_sku
        WHERE CAST(sku AS UNSIGNED) IN ({article_num_sql})
          AND DATE(date_at) = DATE('{yesterday.isoformat()}')
        GROUP BY sku;
        """
    )
    return {str(row.get("sku")): int(float(row.get("spend") or 0)) for row in rows}


def load_orders_3d_excluding_today(db, articles):
    article_num_sql = ",".join(sorted(str(a) for a in articles if str(a).isdigit()))
    if not article_num_sql:
        return {}
    orders_from = START - timedelta(days=3)
    orders_to = START - timedelta(days=1)
    rows = db.query(
        f"""
        SELECT CAST(sku AS CHAR) AS sku,
               COUNT(*) AS orders_3d,
               ROUND(SUM(order_price), 0) AS revenue_3d
        FROM (
            SELECT sku,
                   COALESCE(NULLIF(srid, ''), order_number) AS order_key,
                   MAX(order_price) AS order_price
            FROM mp.wb_core__order
            WHERE CAST(sku AS UNSIGNED) IN ({article_num_sql})
              AND order_date >= DATE('{orders_from.isoformat()}')
              AND order_date < DATE('{orders_to.isoformat()}') + INTERVAL 1 DAY
              AND COALESCE(is_cancel, 0) = 0
            GROUP BY sku, order_key
        ) dedup_orders
        GROUP BY sku;
        """
    )
    result = {}
    for row in rows:
        sku = str(row.get("sku"))
        result[sku] = {
            "orders_3d_excl_today": int(row.get("orders_3d") or 0),
            "revenue_3d_excl_today": float(row.get("revenue_3d") or 0),
        }
    return result


def load_nearest_supplies():
    grouped = defaultdict(int)
    for row in fbo.load_supply_sheet_rows():
        if len(row) < 13:
            continue
        row_date = fbo.parse_sheet_date(row[0])
        if not row_date or row_date < START or row_date > START + timedelta(days=SUPPLY_LOOKAHEAD_DAYS):
            continue
        product = str(row[9]).strip() if len(row) > 9 and row[9] else ""
        barcode = str(row[11]).strip() if len(row) > 11 and row[11] else ""
        qty = fbo.to_int(row[12])
        article = fbo.parse_wb_article(product, barcode)
        if article and qty > 0:
            grouped[(article, row_date)] += qty

    nearest = {}
    for (article, supply_date), qty in grouped.items():
        days_until = (supply_date - START).days
        current = nearest.get(article)
        if not current or supply_date < current["date"]:
            nearest[article] = {"date": supply_date, "qty": qty, "days_until": days_until}
        elif current["date"] == supply_date:
            current["qty"] += qty
    return nearest


def enrich_items():
    db = McpSql()
    try:
        items, stock_snapshot = load_base_rows(db)
        articles = set(items)
        rk_by_article = fbo.load_rk_by_article(db, articles)
        ad_spend_by_article = fbo.load_ad_spend_by_article(db, articles)
        ad_spend_excl_by_article = load_ad_spend_3d_excluding_today(db, articles)
        ad_spend_yesterday_by_article = load_ad_spend_yesterday_by_article(db, articles)
        orders_7d_by_article = fbo.load_orders_7d_by_article(db, articles)
        orders_3d_by_article = load_orders_3d_excluding_today(db, articles)
        price_by_article = fbo.load_price_by_article(db, articles)
        wb_metrics_by_article = fbo.load_wb_card_metrics_by_article(articles, db)
    finally:
        db.close()

    marketer_by_article = fbo.load_marketer_by_article()
    manager_by_article = fbo.load_manager_by_article()
    nearest_supplies = load_nearest_supplies()

    for article, info in items.items():
        rk_info = rk_by_article.get(article, {})
        info["rk_created"] = bool(rk_info.get("rk_created"))
        info["rk_count"] = int(rk_info.get("rk_count") or 0)
        info["rk_campaign_ids"] = rk_info.get("rk_campaign_ids", "")
        info["ad_spend_3d"] = ad_spend_by_article.get(article, 0)
        info["ad_spend_3d_excl_today"] = ad_spend_excl_by_article.get(article, 0)
        info["ad_spend_yesterday"] = ad_spend_yesterday_by_article.get(article, 0)
        order_stats = orders_3d_by_article.get(article, {})
        info["orders_3d_excl_today"] = int(order_stats.get("orders_3d_excl_today") or 0)
        info["revenue_3d_excl_today"] = float(order_stats.get("revenue_3d_excl_today") or 0)
        info["orders_7d"] = orders_7d_by_article.get(article, 0)
        metrics = wb_metrics_by_article.get(article, {})
        info["card_metrics_verified"] = bool(metrics.get("card_metrics_verified"))
        info["feedback_points"] = metrics.get("feedback_points")
        info["nm_feedbacks"] = int(metrics["nm_feedbacks"]) if metrics.get("nm_feedbacks") is not None else None
        info["nm_review_rating"] = float(metrics["nm_review_rating"]) if metrics.get("nm_review_rating") is not None else None
        price = price_by_article.get(article, {})
        info["price_before_spp"] = float(price.get("price_before_spp") or 0)
        info["price_with_spp"] = float(price.get("price_with_spp") or 0)
        info["spp_percent"] = float(price.get("spp_percent") or 0)
        info["manager"] = manager_by_article.get(article, "-")
        info["marketer"] = marketer_by_article.get(article, "-")
        info["nearest_supply"] = nearest_supplies.get(article)

        orders_3d = int(info["orders_3d_excl_today"])
        info["turnover_3d"] = None
        if orders_3d > 0:
            info["turnover_3d"] = info["fbo"] / (orders_3d / 3)
        revenue_3d = float(info["revenue_3d_excl_today"] or 0)
        info["drr_3d_excl_today"] = (
            float(info["ad_spend_3d_excl_today"] or 0) / revenue_3d * 100 if revenue_3d > 0 else 0
        )

    return items, stock_snapshot


def has_action_stock(info):
    return int(info.get("fbo") or 0) >= ACTION_MIN_FBO


def is_price_action(info):
    return has_action_stock(info) and float(info.get("price_before_spp") or 0) >= PRICE_ACTION_THRESHOLD


def is_bzo_action(info):
    return (
        has_action_stock(info)
        and info.get("card_metrics_verified")
        and int(info.get("feedback_points") or 0) <= 0
        and int(info.get("nm_feedbacks") or 0) <= 10
        and int(info.get("orders_7d") or 0) <= 10
    )


def is_create_rk_action(info):
    return has_action_stock(info) and not info.get("rk_created")


def is_check_rk_excluded_category(info):
    return str(info.get("category") or "").strip().casefold() in CHECK_RK_EXCLUDED_CATEGORIES


def is_check_rk_action(info):
    turnover = info.get("turnover_3d")
    return (
        has_action_stock(info)
        and bool(info.get("rk_created"))
        and float(info.get("ad_spend_3d") or 0) < RK_LOW_SPEND_THRESHOLD
        and turnover is not None
        and turnover > 30
        and not is_check_rk_excluded_category(info)
    )


def is_disable_rk_action(info):
    supply = info.get("nearest_supply")
    supply_is_far_or_missing = not supply or int(supply.get("days_until") or 0) >= SUPPLY_DISABLE_MIN_DAYS
    turnover = info.get("turnover_3d")
    return (
        bool(info.get("rk_created"))
        and turnover is not None
        and turnover < TURNOVER_DISABLE_DAYS
        and (
            float(info.get("ad_spend_3d_excl_today") or 0) > RK_LOW_SPEND_THRESHOLD
            or float(info.get("drr_3d_excl_today") or 0) > DRR_DISABLE_THRESHOLD
        )
        and float(info.get("ad_spend_yesterday") or 0) >= RK_DISABLE_YESTERDAY_SPEND_THRESHOLD
        and supply_is_far_or_missing
    )


def message_item_line(action, info):
    base = f"• {code_value(info['article'])} / FBO: {code_value(int(info.get('fbo') or 0))}"
    if action == "price":
        return f"{base} / Цена: {price_message_label(info)} / {info['name']} {message_manager_label(info)}"
    if action == "bzo":
        return (
            f"{base} / Отзывы: {code_value(reviews_rating_label(info))} / "
            f"{info['name']} {bzo_message_recipient_label(info)}"
        )
    if action == "create_rk":
        return f"{base} / Траты (3д): {code_value(rub(info.get('ad_spend_3d')))} / {info['name']} {message_marketer_label(info)}"
    if action == "check_rk":
        return (
            f"{base} / Обор-сть (3д): {code_value(number(info.get('turnover_3d')) + ' д')} / "
            f"Траты (3д): {code_value(rub(info.get('ad_spend_3d')))} / "
            f"ДРР (3д): {code_value(pct(info.get('drr_3d_excl_today')))} / "
            f"{info['name']} {message_marketer_label(info)}"
        )
    if action == "disable_rk":
        return (
            f"{base} / Обор-сть (3д): {code_value(number(info.get('turnover_3d')) + ' д')} / "
            f"Траты (3д): {code_value(rub(info.get('ad_spend_3d_excl_today')))} / "
            f"Траты (вчера): {code_value(rub(info.get('ad_spend_yesterday')))} / "
            f"ДРР (3д): {code_value(pct(info.get('drr_3d_excl_today')))} / "
            f"Ближайшая поставка: {code_value(nearest_supply_label(info))} / "
            f"{info['name']} {message_marketer_label(info)}"
        )
    return "-"


def check_rk_message_lines(rows):
    grouped = defaultdict(lambda: defaultdict(list))
    for item in rows:
        category = str(item.get("category") or "-").strip() or "-"
        marketer = message_marketer_label(item)
        grouped[marketer][category].append(item)

    lines = []
    marketer_keys = sorted(
        grouped,
        key=lambda marketer: (
            -sum(len(items) for items in grouped[marketer].values()),
            marketer.casefold(),
        ),
    )
    for marketer in marketer_keys:
        lines.append(f"• {marketer}")
        category_groups = grouped[marketer]
        category_keys = sorted(
            category_groups,
            key=lambda category: (-len(category_groups[category]), category.casefold()),
        )
        for category in category_keys:
            articles = sorted(
                [str(item["article"]) for item in category_groups[category]],
                key=lambda article: (0, int(article)) if article.isdigit() else (1, article),
            )
            article_list = ", ".join(article_md(article) for article in articles)
            lines.append(f"• • **{category}** / SKU: {code_value(len(articles))} / {article_list}")
    return lines


def md_action_label(action):
    labels = {
        "price": "Цена: проверить цену",
        "bzo": "БЗО: включить БЗО",
        "create_rk": "РК: создать РК",
        "check_rk": "РК: проверить активность РК",
        "disable_rk": "РК: выключить РК",
    }
    return labels[action]


def table_row(action, info):
    return (
        f"| {article_md(info['article'])} | {md_cell(info['name'])} | {md_cell(info['category'])} | "
        f"{int(info.get('fbo') or 0)} | {md_action_label(action)} | {price_spp_label(info)} | "
        f"{reviews_rating_label(info)} | {bzo_label(info)} | {int(info.get('orders_7d') or 0)} | "
        f"{'да' if info.get('rk_created') else 'нет'} | {rub(info.get('ad_spend_3d'))} | "
        f"{number(info.get('turnover_3d')) if info.get('turnover_3d') is not None else '-'} | "
        f"{rub(info.get('ad_spend_3d_excl_today'))} | {pct(info.get('drr_3d_excl_today'))} | "
        f"{nearest_supply_label(info)} | {md_cell(info.get('manager') or '-')} | {md_cell(info.get('marketer') or '-')} |"
    )


def segment_sort(action, items):
    if action == "price":
        return sorted(items, key=lambda x: (-float(x.get("price_before_spp") or 0), str(x["article"])))
    if action == "disable_rk":
        return sorted(items, key=lambda x: (float(x.get("turnover_3d") or 999999), -float(x.get("drr_3d_excl_today") or 0), str(x["article"])))
    return sorted(items, key=lambda x: (-int(x.get("fbo") or 0), str(x["article"])))


def build_segments(items):
    values = list(items.values())
    segments = [
        ("price", "НАСТРОИТЬ ЦЕНУ", [item for item in values if is_price_action(item)]),
        ("bzo", "ВКЛЮЧИТЬ БЗО", [item for item in values if is_bzo_action(item)]),
        ("create_rk", "СОЗДАТЬ РК", [item for item in values if is_create_rk_action(item)]),
        ("disable_rk", "ВЫКЛЮЧИТЬ РК", [item for item in values if is_disable_rk_action(item)]),
        ("check_rk", "ПРОВЕРИТЬ АКТИВНОСТЬ РК", [item for item in values if is_check_rk_action(item)]),
    ]
    return [(key, title, segment_sort(key, rows)) for key, title, rows in segments]


def build_outputs(items, stock_snapshot):
    segments = build_segments(items)
    stock_date_label = stock_snapshot["date"].strftime("%d.%m.%Y")
    fallback_label = "; использован последний валидный срез" if stock_snapshot.get("fallback_used") else ""
    stock_source_line = (
        f"_Остатки FBO на {stock_date_label}: {stock_snapshot['total_fbo']:,} шт."
        f"{fallback_label}._"
    ).replace(",", " ")
    message_lines = [
        f"**ПРЕДУСТАНОВЛЕННЫЕ ДЕЙСТВИЯ WB (отчет {REPORT_RUN_LABEL})**",
        "",
        stock_source_line,
        "",
    ]
    md_lines = [
        "# Действия WB",
        "",
        f"_Отчет сформирован: {START.strftime('%d.%m.%Y')}. Тестовый проект: `/действия_уведомление`._",
        stock_source_line,
        "",
        "## Условия",
        "",
        f"- Цена: FBO >= {ACTION_MIN_FBO}, цена до СПП >= {PRICE_ACTION_THRESHOLD} руб.",
        f"- БЗО: FBO >= {ACTION_MIN_FBO}, БЗО нет, отзывов <= 10, заказов 7д <= 10.",
        f"- Создать РК: FBO >= {ACTION_MIN_FBO}, нет неархивной РК.",
        f"- Проверить активность РК: FBO >= {ACTION_MIN_FBO}, РК есть, траты (3д) < {RK_LOW_SPEND_THRESHOLD} руб., оборачиваемость > 30д.",
        "  - Временное условие: категория `Колготки` исключается из сообщения и Markdown-таблицы.",
        f"- Выключить РК: оборачиваемость 3 полных дней < 5д, траты (3д) > 3 000 руб. или ДРР (3д) > 4%, траты (вчера) >= {RK_DISABLE_YESTERDAY_SPEND_THRESHOLD} руб., ближайшая поставка через 5+ дней или отсутствует.",
        "",
    ]

    total_action_rows = 0
    header = "| Артикул ВБ | Название товара | Категория | FBO | Действие | Цена / СПП | Отзывы и рейтинг | БЗО | Заказы (7д) | Наличие кампании РК | Траты (3д) | Оборачиваемость (3д) | Траты РК (3д без сегодня) | ДРР (3д без сегодня) | Ближайшая поставка FBO | Менеджер | Маркетолог |"
    divider = "|---:|---|---|---:|---|---|---|---|---:|---|---:|---:|---:|---:|---|---|---|"

    for key, title, rows in segments:
        md_lines.append(f"## {title}")
        md_lines.append("")
        if rows:
            message_lines.append(f"**{title}:**")
            md_lines.append(header)
            md_lines.append(divider)
            for item in rows:
                total_action_rows += 1
                md_lines.append(table_row(key, item))
            if key == "check_rk":
                message_lines.extend(check_rk_message_lines(rows))
            else:
                for item in rows:
                    message_lines.append(message_item_line(key, item))
            message_lines.append("")
            md_lines.append("")
        else:
            md_lines.append("_Нет товаров под условия._")
            md_lines.append("")

    if total_action_rows == 0:
        message_lines.append("Нет товаров под условия действий.")

    report_date = START.isoformat()
    out_md = ROOT / f"pachca_wb_actions_{report_date}.md"
    out_message = ROOT / f"pachca_wb_actions_{report_date}_message.md"
    out_json = ROOT / f"pachca_wb_actions_{report_date}.json"
    rendered_message = pachca_message_text(message_lines)

    out_md.write_text("\n".join(md_lines).rstrip() + "\n", encoding="utf-8")
    out_message.write_text(rendered_message + "\n", encoding="utf-8")
    out_json.write_text(
        json.dumps(
            {
                "items": list(items.values()),
                "segments": {key: len(rows) for key, _, rows in segments},
                "stock_snapshot": stock_snapshot,
                "message": rendered_message,
            },
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    return {
        "md": str(out_md),
        "message": str(out_message),
        "json": str(out_json),
        "items": total_action_rows,
        "base_items": len(items),
        "segments": {key: len(rows) for key, _, rows in segments},
        "stock_snapshot": stock_snapshot,
    }


def main():
    items, stock_snapshot = enrich_items()
    print(json.dumps(build_outputs(items, stock_snapshot), ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
