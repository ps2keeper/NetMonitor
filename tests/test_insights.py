from tests import support  # noqa: F401

import os
import tempfile
import unittest
from datetime import datetime, timedelta

import insights
import nm_config
import storage
from collector import TrafficCollector
from tests.support import conn as make_conn


class InsightsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "insights.db")
        storage.init_db(self.db)
        self.conn = storage.connect(self.db)
        self.addCleanup(self.conn.close)
        # 清理隔离配置中的候选列表
        cfg = nm_config.load_json_config()
        cfg.pop("direct_candidates", None)
        nm_config.save_json_config(cfg)

    def test_overview_buckets_and_samples(self):
        now = datetime(2026, 12, 17, 23, 15)
        day = "2026-12-17"
        storage.write_batch(
            self.conn,
            [
                (day, "21", "chrome.exe", r"C:\Chrome\chrome.exe", "challenges.cloudflare.com", 200, 800, 1000, 0),
                (day, "22", "bilibili.exe", r"C:\Bili\bili.exe", "upos.bilivideo.com", 100, 400, 500, 0),
                (day, "22", "wx.exe", r"C:\WX\wx.exe", "weixin.qq.com", 50, 250, 0, 300),
            ],
            [
                (day, "21", "proxy", "HK-01", 200, 800),
                (day, "22", "proxy", "HK-01", 100, 400),
                (day, "22", "direct", "DIRECT", 50, 250),
            ],
            minute_rows=[("2026-12-17 23:10", "proxy", 10, 90)],
            rule_rows=[
                (day, "21", "Match", "proxy", 200, 800),
                (day, "22", "DomainSuffix, bilivideo.com", "proxy", 100, 400),
                (day, "22", "DomainSuffix, qq.com", "direct", 50, 250),
            ],
            sample_rows=[(day, "21", 3600), (day, "22", 3500)],
        )

        rng = insights.resolve_range(self.conn, "24h", now)
        ov = insights.overview(self.conn, rng)
        self.assertEqual(len(ov["buckets"]), 24)
        self.assertEqual(ov["split"]["proxy"]["total"], 1500)
        self.assertEqual(ov["split"]["direct"]["total"], 300)
        self.assertEqual(ov["counts"]["samples"], 7100)

        # 1h 范围读取分钟表
        rng_1h = insights.resolve_range(self.conn, "1h", now)
        ov_1h = insights.overview(self.conn, rng_1h)
        self.assertEqual(len(ov_1h["buckets"]), 12)
        self.assertEqual(ov_1h["split"]["proxy"]["total"], 100)

        # 域名表、应用表、规则表、节点表
        dom = insights.table(self.conn, rng, "domain", rng.start, rng.end, sort="proxy", scope="proxy")
        self.assertEqual([r["host"] for r in dom["rows"]], ["challenges.cloudflare.com", "upos.bilivideo.com"])
        self.assertAlmostEqual(dom["rows"][0]["proxy_pct"], 66.67, places=1)

        app = insights.table(self.conn, rng, "app", rng.start, rng.end, sort="total", scope="all")
        self.assertEqual(app["rows"][0]["process_name"], "chrome.exe")

        rule_tbl = insights.table(self.conn, rng, "rule", rng.start, rng.end, sort="total", scope="all")
        self.assertFalse(rule_tbl["fallback_nodes"])
        self.assertEqual(rule_tbl["rows"][0]["rule"], "Match")

        node_tbl = insights.table(self.conn, rng, "node", rng.start, rng.end, sort="total", scope="all")
        self.assertEqual(node_tbl["rows"][0]["node"], "HK-01")

        csv_bytes = insights.export_csv(dom)
        self.assertTrue(csv_bytes.startswith(b"\xef\xbb\xbf"))
        self.assertIn("challenges.cloudflare.com".encode("utf-8"), csv_bytes)

    def test_candidates_suggestions_and_savings(self):
        now = datetime(2026, 12, 17, 15, 0)
        day = "2026-12-17"
        storage.write_batch(
            self.conn,
            [
                (day, "13", "bili.exe", r"C:\bili.exe", "cdn.bilivideo.com", 50, 950, 1000, 0),
                (day, "14", "bili.exe", r"C:\bili.exe", "cdn.bilivideo.com", 100, 1900, 0, 2000),
                (day, "14", "app.exe", r"C:\app.exe", "api.zhihu.com", 20, 180, 200, 0),
            ],
            [
                (day, "13", "proxy", "JP-01", 50, 950),
                (day, "14", "direct", "DIRECT", 100, 1900),
                (day, "14", "proxy", "JP-01", 20, 180),
            ],
        )

        # 加入前应自动推荐 bilivideo.com 与 zhihu.com
        rng = insights.resolve_range(self.conn, "24h", now)
        cv_before = insights.candidates_view(self.conn, rng, now)
        sug_hosts = {s["host"] for s in cv_before["suggestions"]}
        self.assertIn("cdn.bilivideo.com", sug_hosts)
        self.assertIn("api.zhihu.com", sug_hosts)

        # 在 14:00 加入候选，之后 14:00 的 2000 字节直连计为已节省
        added_at = datetime(2026, 12, 17, 14, 0)
        insights.update_candidates("add", "bilivideo.com", ctype="DOMAIN-SUFFIX", now=added_at)
        cv_after = insights.candidates_view(self.conn, rng, now)
        self.assertEqual(len(cv_after["items"]), 1)
        self.assertEqual(cv_after["items"][0]["status"], "active")
        self.assertIn("DOMAIN-SUFFIX,bilivideo.com,DIRECT", cv_after["rules_text"])
        self.assertNotIn("cdn.bilivideo.com", {s["host"] for s in cv_after["suggestions"]})

        sav = insights.savings_view(self.conn, now, days=7)
        self.assertEqual(sav["totals"]["saved"], 2000)
        self.assertEqual(sav["totals"]["pending"], 0)
        self.assertEqual(sav["totals"]["effective_rate"], 100.0)
        self.assertEqual(len(sav["daily"]), 7)

    def test_collector_records_rules_minutes_and_samples(self):
        c = TrafficCollector(self.db, poll_interval=1.0)
        self.addCleanup(c._reset_db)
        t0 = datetime(2026, 12, 17, 10, 5)
        c1 = make_conn("c1", 0, chains=("HK-01",), host="chatgpt.com")
        c1["rule"] = "DomainSuffix"
        c1["rulePayload"] = "chatgpt.com"
        c.process_snapshot({"connections": [c1], "downloadTotal": 0, "uploadTotal": 0}, 0, t0)

        c2 = make_conn("c1", 500, up=100, chains=("HK-01",), host="chatgpt.com")
        c2["rule"] = "DomainSuffix"
        c2["rulePayload"] = "chatgpt.com"
        c.process_snapshot({"connections": [c2], "downloadTotal": 500, "uploadTotal": 100}, 1, t0 + timedelta(seconds=1))
        self.assertTrue(c.flush())

        rule_row = self.conn.execute("SELECT rule, route, download_bytes, upload_bytes FROM rule_traffic").fetchone()
        self.assertEqual(rule_row, ("DomainSuffix, chatgpt.com", "proxy", 500, 100))
        min_row = self.conn.execute("SELECT minute_str, route, download_bytes FROM route_minute").fetchone()
        self.assertEqual(min_row, ("2026-12-17 10:05", "proxy", 500))
        samples = self.conn.execute("SELECT SUM(samples) FROM sample_hourly").fetchone()[0]
        self.assertEqual(samples, 1)


if __name__ == "__main__":
    unittest.main()
