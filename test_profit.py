import csv
import datetime as dt
from decimal import Decimal as D
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import profit as p


def sample():
    return {
        "start": p.timestamp("2026-01-01T00:00:00Z"),
        "end": p.timestamp("2026-02-01T00:00:00Z"),
        **p.allowance(None, None, None),
    }


def row(**override):
    r = {k: 0 for k in (*p.MONEY, *p.COUNTS)}
    r.update(group_id=None, rollup=1, label=None)
    return dict(r, **override)


class Tests(unittest.TestCase):
    def test_demo(self):
        r = p.demo()
        self.assertEqual(r["total"]["profit"], "192.92")
        self.assertEqual(r["total"]["revenue"], "680")
        self.assertEqual(r["total"]["margin_percent"], "28.37")
        self.assertEqual(r["total"]["requests"], 6900)
        self.assertEqual(len(r["warnings"]), 2)
        self.assertEqual(r["groups"][-1]["profit"], "-11.62")

    def test_empty(self):
        r = p.assemble([row()], sample(), p.UTC)
        self.assertIsNone(r["total"]["margin_percent"])
        self.assertIn("没有已入账", p.html_text(r))

    def test_reject_missing_rollup(self):
        for rows in [[], [row(rollup=0)], [row(), row()]]:
            with self.assertRaises(p.ReportError):
                p.assemble(rows, sample(), p.UTC)

    def test_reject_duplicate_group(self):
        with self.assertRaises(p.ReportError):
            p.assemble([row(), row(rollup=0), row(rollup=0)], sample(), p.UTC)

    def test_every_metric_reconciled(self):
        for k in (*p.MONEY, *p.COUNTS):
            if k in ("profit", "revenue"):
                continue
            with self.assertRaises(p.ReportError):
                p.assemble([row(**{k: 1}), row(rollup=0)], sample(), p.UTC)

    def test_allowance(self):
        self.assertEqual(
            p.allowance("1.25", "2026-01-01T08:00:00+08:00", "2026-02-01T00:00:00Z")["gift"],
            D("1.25"),
        )
        self.assertEqual(p.allowance(None, None, None)["gift"], 0)

    def test_require_dates_and_amount(self):
        a = "2026-01-01T00:00:00Z"
        b = "2026-01-01T01:00:00Z"
        for args in [
            (None, a, b),
            ("1", a, None),
            ("1", b, b),
            ("1", b, a),
            ("0", a, b),
            ("-2", a, b),
            ("NaN", a, b),
            ("inf", a, b),
        ]:
            with self.assertRaises(p.ReportError):
                p.allowance(*args)

    def test_ranges(self):
        now = p.timestamp("2026-02-05T14:00:00Z")
        for period, day in [("day", "2026-02-05"), ("week", "2026-02-02"), ("month", "2026-02-01")]:
            self.assertEqual(p.window(period, p.UTC, now)[0].date().isoformat(), day)
        self.assertEqual(p.window(None, p.UTC, now, "2026-01-01T00:00:00Z")[1], now)

    def test_bad_boundaries(self):
        now = p.timestamp("2026-02-05T14:00:00Z")
        for a, b in [
            (None, "2026-01-01T00:00:00Z"),
            ("2026-03-01T00:00:00Z", None),
            ("2026-01-01", None),
        ]:
            with self.assertRaises(p.ReportError):
                p.window(None, p.UTC, now, a, b)

    def test_dst(self):
        try:
            zone = ZoneInfo("America/New_York")
        except ZoneInfoNotFoundError:
            self.skipTest("安装 tzdata 后测试夏令时")
        a, b = p.window("day", zone, p.timestamp("2026-03-09T03:00:00Z"))
        self.assertEqual(b - a, dt.timedelta(hours=22))

    def test_precision(self):
        x = p.normalize(row(wallet="1000000000.0000000001", cost="1000000000.00000000009999"))
        self.assertEqual(p.number(x["profit"]), "0.00000000000001")
        self.assertEqual(p.fmt(x["profit"]), "0.00000000000001")
        self.assertIsNone(p.normalize(row(wallet=-1, cost=2))["margin_percent"])

    def test_csv_and_html_text(self):
        r = p.demo()
        r["groups"][0]["label"] = "  =DANGEROUS()\n<script>alert()</script>"
        page = p.html_text(r)
        self.assertNotIn("<script", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertTrue(list(csv.reader(p.csv_text(r).splitlines()))[2][4].startswith("'="))
        for s in ["+10", "-20", "\t@sum", "＝公式", "  ＋10"]:
            self.assertTrue(p.safe_label(s).startswith("'"))

    def test_export(self):
        with tempfile.TemporaryDirectory() as folder:
            p.export(p.demo(), Path(folder))
            p.export(p.demo(), Path(folder))
            self.assertEqual(
                sorted(f.name for f in Path(folder).iterdir()),
                ["groups.csv", "index.html", "profit.json"],
            )
            self.assertEqual(
                json.loads((Path(folder) / "profit.json").read_text(encoding="utf8")), p.demo()
            )

    def test_non_finite(self):
        with self.assertRaises(p.ReportError):
            p.normalize(row(wallet=D("NaN")))

    def test_small_groups(self):
        r = p.assemble(
            [row(wallet=1, cost=1, gift=1), row(rollup=0, group_id=9, wallet=1, cost=1, gift=1)],
            sample(),
            p.UTC,
        )
        self.assertEqual(r["total"]["profit"], "-1")
        self.assertEqual(r["groups"][0]["label"], "分组 9")


if __name__ == "__main__":
    unittest.main()
