#!/usr/bin/env python3
"""Private usage-margin reports for Sub2API. No request or user details are exported."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import decimal
import html
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

D = decimal.Decimal
UTC = dt.timezone.utc
ROOT = Path(__file__).resolve().parent
decimal.getcontext().prec = 60
MONEY = {
    "wallet": "钱包实扣",
    "gift": "注册赠金",
    "revenue": "付费收入",
    "cost": "上游成本",
    "profit": "调用毛利",
    "admin_excluded": "排除管理员扣费",
    "nonwallet_excluded": "排除非钱包扣费",
    "unknown_excluded": "排除未知用户扣费",
    "admin_cost": "管理员成本",
    "nonwallet_cost": "非钱包成本",
    "unknown_cost": "未知用户成本",
}
COUNTS = {
    "requests": "请求",
    "admin_rows": "管理员",
    "nonwallet_rows": "非钱包",
    "unknown_rows": "未知用户",
    "unassigned_rows": "分组缺失",
    "missing_rate_rows": "缺成本倍率",
    "missing_amount_rows": "缺金额",
    "negative_rows": "负数记录",
}
CAUTIONS = {
    "unknown_rows": "用户缺失，收入已排除",
    "unassigned_rows": "分组缺失或已删除，单独归集",
    "missing_rate_rows": "历史成本倍率缺失，暂按 1 估算",
    "missing_amount_rows": "金额缺失，空值暂按 0 计",
    "negative_rows": "存在负数，请核对冲销和退款",
}


class ReportError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise ReportError(message)


def timestamp(text):
    try:
        value = dt.datetime.fromisoformat(
            text.removesuffix("Z") + ("+00:00" if text.endswith("Z") else "")
        )
    except (ValueError, TypeError):
        raise ReportError("时间请使用带时区的 ISO 8601 格式") from None
    require(value.utcoffset() is not None, "时间必须包含时区偏移或 Z")
    return value.astimezone(UTC)


def window(period, tz, now, start=None, end=None):
    if start is not None:
        a = timestamp(start)
        b = timestamp(end) if end else now
    else:
        require(end is None, "使用 --end 时请给出 --start")
        local = now.astimezone(tz)
        date = local.date()
        if period == "week":
            date -= dt.timedelta(days=date.weekday())
        if period == "month":
            date = date.replace(day=1)
        a = dt.datetime.combine(date, dt.time.min, tz).astimezone(UTC)
        b = now
    require(a < b, "开始时间需早于截止时间")
    require(b <= now, "截止时间晚于数据库当前时间")
    return a, b


def allowance(gift, start, end):
    if gift is None and not start and not end:
        return {"gift": D(0), "gift_from": None, "gift_until": None}
    require(gift is not None and start and end, "注册赠金需同时指定额度、注册起点和截止时间")
    try:
        value = D(gift)
    except decimal.InvalidOperation:
        raise ReportError("注册赠金额度无效") from None
    require(
        value.is_finite() and 0 < value <= 10**10 and value.as_tuple().exponent >= -10,
        "赠金额度需为正数且最多 10 位小数",
    )
    a, b = timestamp(start), timestamp(end)
    require(a < b, "注册起点需早于截止时间")
    return {"gift": value, "gift_from": a, "gift_until": b}


def number(value):
    if value is None:
        return None
    if not value:
        return "0"
    s = format(value, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def normalize(row):
    output = dict(row)
    for key in MONEY:
        if key in ("revenue", "profit"):
            continue
        output[key] = D(output[key])
        require(output[key].is_finite(), "账本有非有限金额，已停止生成报表")
    output["revenue"] = output["wallet"] - output["gift"]
    output["profit"] = output["revenue"] - output["cost"]
    output["margin_percent"] = (
        (output["profit"] * 100 / output["revenue"]).quantize(
            D("0.01"), rounding=decimal.ROUND_HALF_UP
        )
        if output["revenue"] > 0
        else None
    )
    if output.pop("rollup"):
        output["label"] = "全站"
    elif output["group_id"] is None:
        output["label"] = "未归属"
    else:
        output["label"] = output.get("label") or f"分组 {output['group_id']}"
    return output


def assemble(rows, params, zone, demo=False):
    require(
        rows and rows[0]["rollup"] == 1 and all(r["rollup"] == 0 for r in rows[1:]),
        "缺少唯一的全站汇总",
    )
    total, *groups = map(normalize, rows)
    require(len({g["group_id"] for g in groups}) == len(groups), "分组重复")
    for key in (*MONEY, *COUNTS):
        require(sum(g[key] for g in groups) == total[key], "分组与全站合计不一致，已停止输出")

    def encode(row):
        return {k: number(v) if isinstance(v, D) else v for k, v in row.items()}

    def local(value):
        return value.astimezone(zone).isoformat() if value else None

    return {
        "demo": demo,
        "timezone": str(zone),
        "start": local(params["start"]),
        "end": local(params["end"]),
        "gift_policy": {
            "amount": number(params["gift"]),
            "registered_from": local(params["gift_from"]),
            "registered_until": local(params["gift_until"]),
        },
        "unit": "Sub2API",
        "reconciled": True,
        "total": encode(total),
        "groups": [encode(g) for g in sorted(groups, key=lambda g: -g["profit"])],
        "warnings": [f"{text}（{total[k]} 笔）" for k, text in CAUTIONS.items() if total[k]],
    }


def fetch(db, params, zone):
    sql = (ROOT / "profit.sql").read_text(encoding="utf-8")
    return assemble(db.execute(sql, params).fetchall(), params, zone)


def query(args, zone, policy):
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError:
        raise ReportError("连接数据库前请安装 requirements.txt") from None
    try:
        with psycopg.connect(
            connect_timeout=6,
            row_factory=dict_row,
            application_name="yeclaw_profit",
            options="-c default_transaction_read_only=on -c statement_timeout=45000 -c lock_timeout=800 -c search_path=pg_catalog -c timezone=UTC",
        ) as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            now = db.execute("SELECT transaction_timestamp() AS ts").fetchone()["ts"]
            start, end = window(args.period, zone, now, args.start, args.end)
            return fetch(db, dict(policy, start=start, end=end, names=args.names), zone)
    except psycopg.Error as exc:
        raise ReportError(
            "查询失败，请核对连接、只读授权、超时和表结构。SQLSTATE " + (exc.sqlstate or "不可用")
        ) from None


def demo():
    # Synthetic grouped rows, including one unassigned cost. No database is contacted.
    rows = []

    def group(gid, label, requests, wallet, gift, cost, **extra):
        row = {k: D(0) for k in MONEY if k not in ("revenue", "profit")}
        row.update({k: 0 for k in COUNTS})
        row.update(
            rollup=0,
            group_id=gid,
            label=label,
            requests=requests,
            wallet=D(wallet),
            gift=D(gift),
            cost=D(cost),
        )
        row.update(extra)
        rows.append(row)

    group(
        1,
        "通用对话",
        4812,
        "412.80",
        "12.80",
        "253.34",
        admin_rows=6,
        admin_excluded=D("3.5"),
        admin_cost=D("2.1"),
    )
    group(
        2,
        "长文本",
        1860,
        "226.5",
        "3",
        "164.78",
        nonwallet_rows=9,
        nonwallet_excluded=D("4"),
        nonwallet_cost=D("2.8"),
    )
    group(3, "图像任务", 226, "56.5", "0", "68.12")
    group(
        None,
        None,
        2,
        "0",
        "0",
        "0.84",
        unassigned_rows=2,
        missing_rate_rows=1,
        admin_rows=2,
        admin_cost=D("0.84"),
        admin_excluded=D(1),
    )
    totals = {k: sum(r[k] for r in rows) for k in rows[0] if k in MONEY or k in COUNTS}
    totals.update(rollup=1, label=None, group_id=None)
    end = timestamp("2026-01-08T00:00:00Z")
    params = dict(
        start=end - dt.timedelta(days=7),
        end=end,
        gift=D(2),
        gift_from=end - dt.timedelta(days=31),
        gift_until=end,
    )
    return assemble([totals, *rows], params, UTC, True)


def safe_label(label):
    text = " ".join(label.split())
    return "'" + text if text.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) else text


def csv_text(report):
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    columns = {"requests": COUNTS["requests"], **MONEY, "margin_percent": "毛利率（%）", **COUNTS}
    writer.writerow(["开始", "截止（不含）", "范围", "分组号", "名称", *columns.values()])
    for kind, row in [("总计", report["total"]), *(("分组", g) for g in report["groups"])]:
        writer.writerow(
            [
                report["start"],
                report["end"],
                kind,
                row["group_id"],
                safe_label(row["label"]),
                *(row[k] for k in columns),
            ]
        )
    return "\ufeff" + buf.getvalue()


def fmt(value):
    if value is None:
        return "—"
    x = D(value)
    if x and abs(x) < D("0.01"):
        return number(x)
    return f"{x:,.2f}"


def html_text(report):
    esc = html.escape
    total = report["total"]

    def cls(amount):
        return "loss" if D(amount) < 0 else "gain"

    def amount(r, k):
        return f'<span title="{esc(r[k])}">{fmt(r[k])}</span>'

    def item(r):
        label = esc(r["label"])
        gid = r["group_id"]
        sub = f"#{gid}" if gid is not None else "历史"
        cells = "".join(
            f'<td data-label="{key}" class="{style}">{value}</td>'
            for key, value, style in [
                ("请求量", f"{r['requests']:,}", ""),
                ("钱包实扣", amount(r, "wallet"), ""),
                ("赠金", amount(r, "gift"), ""),
                ("收入", amount(r, "revenue"), ""),
                ("成本", amount(r, "cost"), ""),
                ("毛利", amount(r, "profit"), cls(r["profit"])),
                (
                    "毛利率",
                    fmt(r["margin_percent"]) + "%" if r["margin_percent"] is not None else "—",
                    "",
                ),
            ]
        )
        return f'<tr><th scope="row"><span>{label}</span> <small>{sub}</small></th>{cells}</tr>'

    warning = "".join(f"<li>{esc(text)}</li>" for text in report["warnings"])
    hint = (
        "<ul>" + warning + "</ul>" if warning else "<p>未发现缺失字段、未归属请求或负数记录。</p>"
    )
    policy = report["gift_policy"]
    if D(policy["amount"]) > 0:
        gift_info = f"按每人 {esc(policy['amount'])} 单位估算注册赠金。适用注册期从 {esc(policy['registered_from'])} 至 {esc(policy['registered_until'])}，不含截止时刻。"
    else:
        gift_info = "未启用注册赠金扣除。若站点有赠金，收入可能偏高。"
    rows = (
        "".join(map(item, report["groups"]))
        or '<tr><td class="empty" colspan="8">本期没有已入账请求。</td></tr>'
    )
    rendered = (ROOT / "report.css").read_text(encoding="utf-8")
    badge = "离线演示" if report["demo"] else "内部报表"
    margin = (
        fmt(total["margin_percent"]) + "%" if total["margin_percent"] is not None else "无正收入"
    )
    interval = "".join(
        f'<time datetime="{esc(s)}">{esc(s.replace("T", " "))}</time>'
        for s in (report["start"], report["end"])
    )
    omitted = "".join(
        f"<div><dt>{name} · {total[prefix + '_rows']:,} 笔</dt><dd>排除扣费 {amount(total, prefix + '_excluded')}，计入成本 {amount(total, prefix + '_cost')}</dd></div>"
        for prefix, name in [
            ("admin", "管理员"),
            ("nonwallet", "订阅等非钱包"),
            ("unknown", "未知用户"),
        ]
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<title>调用毛利报表 · yeclaw</title><style>{rendered}</style></head>
<body><main>
<header><strong>yeclaw <span>/ Sub2API</span></strong><span>{badge}</span></header>
<div class="heading"><h1>调用毛利报表</h1><div class="range">{interval}</div></div>
<p class="meta">{esc(report["timezone"])} · 不含截止时刻 · 金额单位为站内计费单位</p>
<section class="overview" aria-label="全站统计">
<div class="lead"><span>全站毛利</span><strong class="{cls(total["profit"])}">{amount(total, "profit")}</strong><span>毛利率　{margin}</span></div>
<dl><div><dt>钱包实扣</dt><dd>{amount(total, "wallet")}</dd></div>
<div><dt>注册赠金抵扣</dt><dd>{amount(total, "gift")}</dd></div>
<div><dt>付费收入</dt><dd>{amount(total, "revenue")}</dd></div>
<div><dt>全部上游成本</dt><dd>{amount(total, "cost")}</dd></div></dl></section>
<section><div class="grouphead"><h2>分组明细</h2><span>{total["requests"]:,} 次请求 · 分组与全站合计一致</span></div>
<table><thead><tr><th scope="col">分组</th><th>请求量</th><th>钱包实扣</th><th>赠金</th><th>收入</th><th>成本</th><th>毛利</th><th>毛利率</th></tr></thead><tbody>{rows}</tbody></table></section>
<section class="notes"><h2>核对项目</h2>{hint}<dl>{omitted}</dl></section>
<footer>{esc(gift_info)} 调用毛利为付费收入减上游成本，未扣除服务器、手续费等账外开支。页面金额通常保留两位小数，精确金额请查看同目录 CSV 或 JSON。</footer>
</main></body></html>"""


def export(report, folder):
    payload = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if folder:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(folder.resolve() != ROOT, "请把输出写到独立私有目录")
        for name, content in (
            ("profit.json", payload),
            ("groups.csv", csv_text(report)),
            ("index.html", html_text(report)),
        ):
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=folder, delete=False) as f:
                    temp = Path(f.name)
                    f.write(content.encode("utf-8"))
                os.replace(temp, folder / name)
            finally:
                if temp is not None:
                    temp.unlink(missing_ok=True)
    return payload


def main():
    cli = argparse.ArgumentParser(description="Sub2API 分组与全站账面毛利")
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="合成示例，不连接数据库")
    mode.add_argument("--database", action="store_true", help="使用环境变量连接只读 PostgreSQL")
    bounds = cli.add_mutually_exclusive_group()
    bounds.add_argument(
        "--period", choices=["day", "week", "month"], help="自然日、周一至今或本月，默认当天"
    )
    bounds.add_argument("--start", help="自定义起始时刻，需含时区")
    cli.add_argument("--end", help="自定义截止时刻，不含该时刻")
    cli.add_argument("--timezone", default="UTC", help="例如 Asia/Shanghai")
    cli.add_argument("--gift", help="每位符合注册时间段的用户获得的固定赠金")
    cli.add_argument("--gift-from", help="赠金适用注册时间起点")
    cli.add_argument("--gift-until", help="赠金适用注册截止时刻，不含")
    cli.add_argument("--names", action="store_true", help="输出分组当前名称")
    cli.add_argument("--out", type=Path, help="写出 HTML、JSON、CSV 的私有目录")
    args = cli.parse_args()
    if args.demo:
        require(
            not any(
                (
                    args.names,
                    args.gift,
                    args.gift_from,
                    args.gift_until,
                    args.period,
                    args.start,
                    args.end,
                    args.timezone != "UTC",
                )
            ),
            "演示使用固定日期和规则，仅支持 --out",
        )
        report = demo()
    else:
        try:
            zone = ZoneInfo(args.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ReportError("时区无效或本机缺少时区数据库") from None
        report = query(args, zone, allowance(args.gift, args.gift_from, args.gift_until))
    print(export(report, args.out), end="")


if __name__ == "__main__":
    try:
        main()
    except ReportError as exc:
        sys.exit(str(exc))
    except (ValueError, TypeError, OverflowError, OSError, decimal.DecimalException):
        sys.exit("读取或生成失败，请检查参数、账本数据和本地目录权限")
    except KeyboardInterrupt:
        sys.exit(130)
