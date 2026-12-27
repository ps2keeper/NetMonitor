from tests import support  # noqa: F401

import http.client
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime

import nm_config
import storage
import web


class StubCollector:
    def status_snapshot(self):
        return {"state": "ok", "message": "采集正常", "last_write_error": None, "pending_rows": 0}

    def realtime_snapshot(self):
        return {"current_down_speed": 1, "current_up_speed": 2, "process_speeds": {
            "evil.exe": {"up": 0, "down": 1, "proxy_speed": 1, "direct_speed": 0, "route": "proxy",
                         "node": "<img src=x onerror=alert(1)>"}},
            "proxy_down_speed": 0, "proxy_up_speed": 0, "direct_down_speed": 0, "direct_up_speed": 0}


class WebSecurityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.db = os.path.join(cls.tmp, "w.db")
        storage.init_db(cls.db)
        conn = storage.connect(cls.db)
        # 用当前小时而不是固定钟点，否则在该钟点之前运行时数据落在未来，24h 范围查不到
        today, hour = datetime.now().strftime("%Y-%m-%d %H").split()
        storage.write_batch(conn, [(today, hour, "steam.exe", r"C:\Steam\steam.exe", "cdn.test", 1, 100, 101, 0)],
                            [(today, hour, "proxy", "HK", 1, 100)])
        conn.close()
        cls.server = web.ThreadedServer(("127.0.0.1", 0), StubCollector(), cls.db)
        cls.port = cls.server.server_address[1]
        # 与真实端口一致的 Host / Origin 白名单
        cls.server.allowed_hosts = {f"127.0.0.1:{cls.port}", f"localhost:{cls.port}"}
        cls.server.allowed_origins = {f"http://127.0.0.1:{cls.port}", f"http://localhost:{cls.port}"}
        cls.origin = f"http://127.0.0.1:{cls.port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def request(self, method, path, headers=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def test_api_has_no_cors_and_sends_security_headers(self):
        resp, data = self.request("GET", "/api/stats?date=all", {"Origin": "https://evil.example"})
        self.assertEqual(resp.status, 200)
        self.assertIsNone(resp.getheader("Access-Control-Allow-Origin"))
        self.assertIn("connect-src 'self'", resp.getheader("Content-Security-Policy"))
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        payload = json.loads(data)
        self.assertEqual(payload["ranking"][0]["process_name"], "steam.exe")
        self.assertEqual(payload["collector"]["state"], "ok")

    def test_foreign_host_header_is_rejected(self):
        resp, _ = self.request("GET", "/api/stats", {"Host": f"attacker.example:{self.port}"})
        self.assertEqual(resp.status, 403)

    def test_side_effect_endpoints_reject_get_and_cross_site_post(self):
        self.assertEqual(self.request("GET", "/api/theme?set=light")[0].status, 405)
        self.assertEqual(self.request("GET", "/api/mini/launch")[0].status, 405)
        body = json.dumps({"theme": "light"})
        plain = {"Content-Type": "application/json"}
        self.assertEqual(self.request("POST", "/api/theme", plain, body)[0].status, 403)
        cross = dict(plain, **{"X-NetMonitor": "1", "Origin": "https://evil.example"})
        self.assertEqual(self.request("POST", "/api/theme", cross, body)[0].status, 403)
        fetch_meta = dict(plain, **{"X-NetMonitor": "1", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(self.request("POST", "/api/theme", fetch_meta, body)[0].status, 403)

    def test_same_origin_theme_update_is_saved(self):
        headers = {"Content-Type": "application/json", "X-NetMonitor": "1", "Origin": self.origin}
        resp, _ = self.request("POST", "/api/theme", headers, json.dumps({"theme": "ocean"}))
        self.assertEqual(resp.status, 200)
        self.assertEqual(nm_config.load_json_config()["theme"], "ocean")
        resp, _ = self.request("POST", "/api/theme", headers, json.dumps({"theme": "<script>"}))
        self.assertEqual(resp.status, 400)

    def test_mini_stats_and_dashboard(self):
        resp, data = self.request("GET", "/api/mini/stats")
        payload = json.loads(data)
        self.assertEqual(payload["overview"]["today"]["download"], 100)
        self.assertEqual(payload["ranking"][0]["process_name"], "steam.exe")
        resp, html = self.request("GET", "/")
        self.assertEqual(resp.status, 200)
        self.assertIn(b"<!DOCTYPE html>", html)

    def test_unknown_path_is_404(self):
        self.assertEqual(self.request("GET", "/etc/passwd")[0].status, 404)

    def test_config_storage_and_autostart_endpoints_enforce_csrf_and_persist(self):
        # GET 读取配置
        resp, data = self.request("GET", "/api/config/storage")
        self.assertEqual(resp.status, 200)
        stg = json.loads(data)
        self.assertIn("db_file", stg)
        self.assertIn("autostart", stg)

        resp, data = self.request("GET", "/api/config/autostart")
        self.assertEqual(resp.status, 200)
        self.assertIn("launch_with_widget", json.loads(data))

        # 缺少 X-NetMonitor 头的写请求必须被 403 拒绝
        plain = {"Content-Type": "application/json"}
        self.assertEqual(self.request("POST", "/api/config/autostart", plain, json.dumps({"launch_with_widget": False}))[0].status, 403)
        self.assertEqual(self.request("POST", "/api/config/storage", plain, json.dumps({"db_file": self.db}))[0].status, 403)
        self.assertEqual(self.request("POST", "/api/db/vacuum", plain, "{}")[0].status, 403)

        # 合法同源 POST 更新 launch_with_widget 并持久化
        headers = {"Content-Type": "application/json", "X-NetMonitor": "1", "Origin": self.origin}
        resp, data = self.request("POST", "/api/config/autostart", headers, json.dumps({"launch_with_widget": False}))
        self.assertEqual(resp.status, 200)
        self.assertFalse(json.loads(data)["launch_with_widget"])
        self.assertFalse(nm_config.load_json_config()["launch_with_widget"])

        resp, data = self.request("POST", "/api/config/autostart", headers, json.dumps({"launch_with_widget": True}))
        self.assertEqual(resp.status, 200)
        self.assertTrue(json.loads(data)["launch_with_widget"])

        # 合法同源 POST 迁移数据库并执行 VACUUM，随后切回原测试库保持测试隔离
        orig_db = self.server.db_file
        alt_db = os.path.join(self.tmp, "migrated.db")
        try:
            resp, data = self.request("POST", "/api/config/storage", headers, json.dumps({"db_file": alt_db, "migrate": True}))
            self.assertEqual(resp.status, 200)
            payload = json.loads(data)
            self.assertTrue(payload["migrated"])
            self.assertEqual(os.path.normcase(self.server.db_file), os.path.normcase(alt_db))

            resp, data = self.request("POST", "/api/db/vacuum", headers, "{}")
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(data)["status"], "ok")
        finally:
            self.server.db_file = orig_db
            cfg = nm_config.load_json_config()
            cfg.pop("db_file", None)
            nm_config.save_json_config(cfg)

    def test_new_tracker_endpoints_and_candidate_csrf(self):
        # 概览、表格、候选、节省量、导出 GET 接口正常返回
        resp, data = self.request("GET", "/api/overview?range=24h")
        self.assertEqual(resp.status, 200)
        ov = json.loads(data)
        self.assertEqual(ov["range"]["key"], "24h")
        self.assertEqual(ov["split"]["proxy"]["total"], 101)

        resp, data = self.request("GET", "/api/table?range=24h&dim=domain&scope=proxy")
        self.assertEqual(resp.status, 200)
        tbl = json.loads(data)
        self.assertEqual(tbl["rows"][0]["host"], "cdn.test")

        resp, csv_data = self.request("GET", "/api/export?range=24h&dim=domain&format=csv")
        self.assertEqual(resp.status, 200)
        self.assertIn("text/csv", resp.getheader("Content-Type"))
        self.assertIn(b"cdn.test", csv_data)

        # POST /api/candidates 强制校验 X-NetMonitor
        plain = {"Content-Type": "application/json"}
        self.assertEqual(self.request("POST", "/api/candidates", plain, json.dumps({"action": "add", "value": "cdn.test"}))[0].status, 403)

        headers = {"Content-Type": "application/json", "X-NetMonitor": "1", "Origin": self.origin}
        try:
            resp, data = self.request("POST", "/api/candidates", headers, json.dumps({"action": "add", "value": "cdn.test"}))
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(data)["count"], 1)

            resp, data = self.request("GET", "/api/candidates?range=24h")
            self.assertEqual(resp.status, 200)
            self.assertEqual(len(json.loads(data)["items"]), 1)

            resp, data = self.request("GET", "/api/savings?days=7")
            self.assertEqual(resp.status, 200)
            self.assertEqual(json.loads(data)["totals"]["candidates"], 1)

            resp, rules_data = self.request("GET", "/api/export?format=rules")
            self.assertEqual(resp.status, 200)
            self.assertIn(b"DOMAIN-SUFFIX,cdn.test,DIRECT", rules_data)

            # 非法域名应返回 400
            resp, _ = self.request("POST", "/api/candidates", headers, json.dumps({"action": "add", "value": "<script>"}))
            self.assertEqual(resp.status, 400)
        finally:
            self.request("POST", "/api/candidates", headers, json.dumps({"action": "remove", "value": "cdn.test"}))


class DashboardTemplateTest(unittest.TestCase):
    """看板脚本中来自数据的字段必须经过 esc()。"""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(nm_config.STATIC_DIR, "index.html"), encoding="utf-8") as f:
            cls.html = f.read()

    def test_untrusted_fields_are_escaped(self):
        for raw in ('title="${h}"', '>${item.process_name}<', '>${proc}<', "${s.node ||", "${item.top_process}<",
                    'title="${item.process_path'):
            self.assertNotIn(raw, self.html)
        for escaped in ("esc(h)", "esc(item.process_name)", "esc(proc)", "esc(s.node", "esc(item.top_process)",
                        "esc(item.process_path"):
            self.assertIn(escaped, self.html)

    def test_side_effects_use_post_with_header(self):
        self.assertNotIn("/api/theme?set=", self.html)
        self.assertNotIn("fetch('/api/mini/launch')", self.html)
        self.assertIn("'X-NetMonitor': '1'", self.html)


if __name__ == "__main__":
    unittest.main()
