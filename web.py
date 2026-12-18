"""本地 Web 服务：看板页面与 JSON 接口。

安全边界：服务只监听 127.0.0.1，但浏览器中的任何网页都能向它发请求，因此
- 不返回 CORS 头，其他网站读不到响应；
- 校验 Host 头，阻止 DNS 重绑定；
- 有副作用的接口只接受带 X-NetMonitor 头的同源 POST（跨站请求无法携带自定义头）。
"""
from __future__ import annotations

import http.server
import json
import logging
import os
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timedelta

import insights
import nm_config
import nm_windows
import storage

logger = logging.getLogger("netmonitor.web")

CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; font-src 'self' data:; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
CSRF_HEADER = "X-NetMonitor"
MAX_BODY = 16384


def _read_static(name: str) -> bytes:
    with open(os.path.join(nm_config.STATIC_DIR, name), "rb") as f:
        return f.read()


class TTLCache:
    def __init__(self):
        self._items = {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            item = self._items.get(key)
            if item and item[0] > time.time():
                return item[1]
            self._items.pop(key, None)
            return None

    def set(self, key, value, ttl: float) -> None:
        with self._lock:
            if len(self._items) > 256:
                self._items.clear()
            self._items[key] = (time.time() + ttl, value)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    # Windows 上 SO_REUSEADDR 允许多个进程绑定同一端口，单实例依赖端口独占
    allow_reuse_address = not nm_config.IS_WINDOWS

    def __init__(self, address, collector, db_file: str):
        super().__init__(address, WebHandler)
        self.collector = collector
        self.db_file = db_file
        self.cache = TTLCache()
        self.index_html = _read_static("index.html")
        self.favicon = _read_static("favicon.svg")
        port = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost"}
        self.allowed_origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}


class WebHandler(http.server.BaseHTTPRequestHandler):
    server: ThreadedServer
    server_version = "NetMonitor"
    sys_version = ""

    # --- 公共 -------------------------------------------------------------------

    def log_message(self, format, *args):  # 访问日志写入 debug，不打扰控制台
        logger.debug("%s - %s", self.address_string(), format % args)

    def _send(self, status: int, body: bytes, content_type: str, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, payload, status: int = 200) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _send_download(self, body: bytes, content_type: str, filename: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _host_allowed(self) -> bool:
        host = self.headers.get("Host")
        return host is None or host.strip().lower() in self.server.allowed_hosts

    def _post_allowed(self) -> bool:
        if self.headers.get(CSRF_HEADER) != "1":
            return False
        origin = self.headers.get("Origin")
        if origin and origin.rstrip("/").lower() not in self.server.allowed_origins:
            return False
        return self.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site")

    def _json_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _db(self) -> sqlite3.Connection:
        return storage.connect(self.server.db_file, timeout=3)

    # --- 路由 -------------------------------------------------------------------

    def do_GET(self):
        if not self._host_allowed():
            return self.send_json({"error": "forbidden host"}, 403)
        parsed = urllib.parse.urlparse(self.path)
        route = GET_ROUTES.get(parsed.path)
        if route is None:
            if parsed.path in POST_ROUTES:
                return self.send_json({"error": "method not allowed"}, 405)
            return self.send_json({"error": "not found"}, 404)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        try:
            route(self, query)
        except sqlite3.Error:
            logger.exception("查询数据库失败：%s", parsed.path)
            self.send_json({"error": "database unavailable"}, 503)

    do_HEAD = do_GET

    def do_POST(self):
        if not self._host_allowed():
            return self.send_json({"error": "forbidden host"}, 403)
        route = POST_ROUTES.get(urllib.parse.urlparse(self.path).path)
        if route is None:
            return self.send_json({"error": "not found"}, 404)
        if not self._post_allowed():
            return self.send_json({"error": "cross-site request rejected"}, 403)
        route(self, self._json_body())

    # --- GET --------------------------------------------------------------------

    def get_index(self, query):
        self._send(200, self.server.index_html, "text/html; charset=utf-8")

    def get_favicon(self, query):
        self._send(200, self.server.favicon, "image/svg+xml; charset=utf-8", cache="public, max-age=86400")

    def get_health(self, query):
        self.send_json({
            "status": "ok",
            "pid": os.getpid(),
            "collector": self.server.collector.status_snapshot()["state"],
            "storage": storage.get_storage_info(self.server.db_file),
        })

    def get_storage_config(self, query):
        info = storage.get_storage_info(self.server.db_file)
        info["autostart"] = nm_windows.get_autostart_info()
        self.send_json(info)

    def get_autostart_config(self, query):
        self.send_json(nm_windows.get_autostart_info())

    def get_mini_stats(self, query):
        today = datetime.now().strftime("%Y-%m-%d")
        cache = self.server.cache
        cached = cache.get(("mini", today))
        if cached is None:
            conn = self._db()
            try:
                dl, ul, _days = storage.totals(conn, "WHERE date_str = ?", (today,))
                ranking, _total = storage.ranking(conn, today, limit=50, with_hosts=False)
                cached = {
                    "overview": {
                        "today": {"download": dl, "upload": ul, "total": dl + ul},
                        "route_today": storage.route_split_for_day(conn, today, node_limit=15),
                    },
                    "ranking": ranking,
                }
            finally:
                conn.close()
            cache.set(("mini", today), cached, 2.0)
        collector = self.server.collector
        self.send_json({
            "realtime": collector.realtime_snapshot(),
            "collector": collector.status_snapshot(),
            "storage": storage.get_storage_info(self.server.db_file),
            **cached,
        })

    def _overview(self, conn, now: datetime) -> dict:
        today = now.strftime("%Y-%m-%d")
        yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
        last_month_day = now.replace(day=1) - timedelta(days=1)
        last_month = last_month_day.strftime("%Y-%m")
        this_month = now.strftime("%Y-%m")
        t_dl, t_ul, _ = storage.totals(conn, "WHERE date_str = ?", (today,))
        y_dl, y_ul, _ = storage.totals(conn, "WHERE date_str = ?", (yesterday,))
        lm_dl, lm_ul, lm_days = storage.month_totals(conn, last_month)
        a_dl, a_ul, days = storage.totals(conn)
        return {
            "route": {
                "today": storage.route_split_for_day(conn, today, node_limit=10),
                "yesterday": storage.route_split_for_day(conn, yesterday),
                "this_month": storage.route_split_for_month(conn, this_month),
                "month": this_month,
            },
            "today": {"date": today, "download": t_dl, "upload": t_ul, "total": t_dl + t_ul},
            "yesterday": {"date": yesterday, "download": y_dl, "upload": y_ul, "total": y_dl + y_ul},
            # 不用 strftime 拼中文：Windows 上 Python 3.8/3.9 的 strftime 无法编码非 ASCII 格式串
            "last_month": {"month": last_month, "label": f"{last_month_day.year}年{last_month_day.month:02d}月",
                           "download": lm_dl, "upload": lm_ul, "total": lm_dl + lm_ul, "days_count": lm_days},
            "all_time": {"download": a_dl, "upload": a_ul, "total": a_dl + a_ul, "days_count": days},
        }

    def get_stats(self, query):
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        date_filter = query.get("date", "today")
        actual_date = {"today": today, "yesterday": (now - timedelta(days=1)).strftime("%Y-%m-%d")}.get(date_filter, date_filter)
        sort_by = query.get("sort", "total")
        search = query.get("search", "").strip()[:100]
        cache = self.server.cache

        conn = None
        try:
            summary = cache.get(("summary", today))
            if summary is None:
                conn = conn or self._db()
                daily = storage.daily_summary(conn)
                summary = {"overview": self._overview(conn, now), "daily_summary": daily,
                           "available_dates": [d["date"] for d in daily],
                           "available_months": storage.available_months(conn)}
                cache.set(("summary", today), summary, 5.0)

            key = ("ranking", actual_date, sort_by, search)
            ranked = cache.get(key)
            if ranked is None:
                conn = conn or self._db()
                ranked = storage.ranking(conn, None if actual_date == "all" else actual_date, search, sort_by)
                # 历史日期的数据不再变化，可以缓存更久
                cache.set(key, ranked, 5.0 if actual_date in (today, "all") else 60.0)
        finally:
            if conn is not None:
                conn.close()

        ranking, selected_total = ranked
        collector = self.server.collector
        self.send_json({
            "realtime": collector.realtime_snapshot(),
            "collector": collector.status_snapshot(),
            **summary,
            "selected_date": actual_date,
            "selected_date_total": selected_total or 1,
            "ranking": ranking,
        })

    def get_overview(self, query):
        now = datetime.now()
        rng_key = query.get("range", "24h")
        if rng_key not in insights.RANGE_KEYS:
            rng_key = "24h"
        cache_key = ("overview", rng_key, now.strftime("%Y-%m-%d %H:%M" if rng_key == "1h" else "%Y-%m-%d %H"))
        cached = self.server.cache.get(cache_key)
        if cached is None:
            conn = self._db()
            try:
                rng = insights.resolve_range(conn, rng_key, now)
                cached = insights.overview(conn, rng)
            finally:
                conn.close()
            self.server.cache.set(cache_key, cached, 3.0 if rng_key in ("1h", "24h") else 10.0)
        collector = self.server.collector
        self.send_json({
            "realtime": collector.realtime_snapshot(),
            "collector": collector.status_snapshot(),
            "candidates_count": len(insights.load_candidates()),
            **cached,
        })

    def get_table(self, query):
        now = datetime.now()
        rng_key = query.get("range", "24h")
        dim = query.get("dim", "domain")
        sort_by = query.get("sort", "total")
        scope = query.get("scope", "all")
        search = query.get("search", "").strip()[:100]
        start_text = query.get("start")
        end_text = query.get("end")
        try:
            limit = int(query.get("limit", "300"))
        except ValueError:
            limit = 300
        cache_key = ("table", rng_key, dim, sort_by, scope, search, start_text, end_text, limit)
        cached = self.server.cache.get(cache_key)
        if cached is None:
            conn = self._db()
            try:
                rng = insights.resolve_range(conn, rng_key, now)
                ws, we = insights.parse_window(rng, start_text, end_text)
                cached = insights.table(conn, rng, dim, ws, we, search=search, sort=sort_by, limit=limit, scope=scope)
            finally:
                conn.close()
            self.server.cache.set(cache_key, cached, 3.0 if rng_key in ("1h", "24h") else 10.0)
        self.send_json(cached)

    def get_candidates(self, query):
        now = datetime.now()
        rng_key = query.get("range", "24h")
        conn = self._db()
        try:
            rng = insights.resolve_range(conn, rng_key, now)
            payload = insights.candidates_view(conn, rng, now)
        finally:
            conn.close()
        self.send_json(payload)

    def get_savings(self, query):
        now = datetime.now()
        try:
            days = max(7, min(int(query.get("days", "30")), 90))
        except ValueError:
            days = 30
        conn = self._db()
        try:
            payload = insights.savings_view(conn, now, days=days)
        finally:
            conn.close()
        self.send_json(payload)

    def get_export(self, query):
        now = datetime.now()
        fmt = query.get("format", "csv").lower()
        stamp = now.strftime("%Y%m%d_%H%M")
        if fmt == "rules":
            candidates = insights.load_candidates()
            text = insights.rules_text(candidates, now).encode("utf-8")
            return self._send_download(text, "text/plain; charset=utf-8", f"netmonitor_direct_rules_{stamp}.yaml")
        rng_key = query.get("range", "24h")
        dim = query.get("dim", "domain")
        sort_by = query.get("sort", "total")
        scope = query.get("scope", "all")
        search = query.get("search", "").strip()[:100]
        conn = self._db()
        try:
            rng = insights.resolve_range(conn, rng_key, now)
            ws, we = insights.parse_window(rng, query.get("start"), query.get("end"))
            tbl = insights.table(conn, rng, dim, ws, we, search=search, sort=sort_by, limit=1000, scope=scope)
        finally:
            conn.close()
        if fmt == "json":
            body = json.dumps(tbl, ensure_ascii=False, indent=2).encode("utf-8")
            return self._send_download(body, "application/json; charset=utf-8", f"netmonitor_{dim}_{rng.key}_{stamp}.json")
        body = insights.export_csv(tbl)
        self._send_download(body, "text/csv; charset=utf-8", f"netmonitor_{dim}_{rng.key}_{stamp}.csv")

    # --- POST -------------------------------------------------------------------

    def post_candidates(self, body):
        action = str(body.get("action") or "add")
        value = body.get("value")
        ctype = body.get("type")
        try:
            items = insights.update_candidates(action, value, ctype=ctype)
        except ValueError as e:
            return self.send_json({"status": "error", "message": str(e)}, 400)
        except OSError:
            logger.warning("保存直连候选失败", exc_info=True)
            return self.send_json({"status": "error", "message": "save failed"}, 500)
        self.server.cache.clear()
        self.send_json({"status": "ok", "items": items, "count": len(items)})

    def post_theme(self, body):
        theme = str(body.get("theme") or "")
        if theme not in nm_config.THEMES:
            return self.send_json({"error": "unknown theme"}, 400)
        try:
            nm_config.update_json_config({"theme": theme})
        except OSError:
            logger.warning("保存主题失败", exc_info=True)
            return self.send_json({"error": "save failed"}, 500)
        self.send_json({"status": "ok"})

    def post_storage_config(self, body):
        target_path = body.get("db_file", "")
        migrate = bool(body.get("migrate", True))
        collector = self.server.collector
        try:
            if hasattr(collector, "db_exclusive"):
                with collector.db_exclusive():
                    res = storage.migrate_or_switch_db(self.server.db_file, target_path, migrate=migrate)
                    self.server.db_file = res["db_file"]
                    nm_config.DB_FILE = res["db_file"]
                    if hasattr(collector, "switch_db_file"):
                        collector.switch_db_file(res["db_file"])
            else:
                res = storage.migrate_or_switch_db(self.server.db_file, target_path, migrate=migrate)
                self.server.db_file = res["db_file"]
                nm_config.DB_FILE = res["db_file"]
            nm_config.update_json_config({"db_file": res["db_file"]})
            self.server.cache.clear()
            res["autostart"] = nm_windows.get_autostart_info()
            self.send_json(res, 200)
        except Exception as e:
            logger.warning("修改存储路径失败: %s", e)
            self.send_json({"status": "error", "message": str(e)}, 400)

    def post_autostart_config(self, body):
        try:
            res = nm_windows.set_autostart_config(
                autostart_enabled=body.get("autostart_enabled", None),
                launch_with_widget=body.get("launch_with_widget", None),
            )
            self.send_json(res, 200)
        except Exception as e:
            logger.warning("修改开机启动配置失败: %s", e)
            self.send_json({"status": "error", "message": str(e)}, 400)

    def post_db_vacuum(self, body):
        collector = self.server.collector
        try:
            if hasattr(collector, "db_exclusive"):
                with collector.db_exclusive():
                    res = storage.vacuum_db(self.server.db_file)
            else:
                res = storage.vacuum_db(self.server.db_file)
            self.server.cache.clear()
            self.send_json(res, 200)
        except Exception as e:
            logger.warning("数据库压缩失败: %s", e)
            self.send_json({"status": "error", "message": str(e)}, 500)

    def post_open_storage_dir(self, body):
        try:
            nm_windows.open_path_in_explorer(self.server.db_file)
            self.send_json({"status": "ok"})
        except Exception as e:
            self.send_json({"status": "error", "message": str(e)}, 500)

    def post_mini_launch(self, body):
        try:
            launch_widget()
        except OSError:
            logger.warning("拉起悬浮窗失败", exc_info=True)
            return self.send_json({"error": "launch failed"}, 500)
        self.send_json({"status": "ok"})

    def post_shutdown(self, body):
        self.send_json({"status": "stopping"})
        logger.info("收到停止请求，正在退出")
        threading.Thread(target=self.server.shutdown, daemon=True).start()


GET_ROUTES = {
    "/": WebHandler.get_index,
    "/index.html": WebHandler.get_index,
    "/favicon.ico": WebHandler.get_favicon,
    "/favicon.svg": WebHandler.get_favicon,
    "/api/health": WebHandler.get_health,
    "/api/stats": WebHandler.get_stats,
    "/api/mini/stats": WebHandler.get_mini_stats,
    "/api/overview": WebHandler.get_overview,
    "/api/table": WebHandler.get_table,
    "/api/candidates": WebHandler.get_candidates,
    "/api/savings": WebHandler.get_savings,
    "/api/export": WebHandler.get_export,
    "/api/config/storage": WebHandler.get_storage_config,
    "/api/config/autostart": WebHandler.get_autostart_config,
}
POST_ROUTES = {
    "/api/theme": WebHandler.post_theme,
    "/api/candidates": WebHandler.post_candidates,
    "/api/mini/launch": WebHandler.post_mini_launch,
    "/api/shutdown": WebHandler.post_shutdown,
    "/api/config/storage": WebHandler.post_storage_config,
    "/api/config/autostart": WebHandler.post_autostart_config,
    "/api/db/vacuum": WebHandler.post_db_vacuum,
    "/api/config/open_dir": WebHandler.post_open_storage_dir,
}


def pythonw_executable() -> str:
    """Windows 上优先用 pythonw.exe 启动 GUI/后台进程，避免控制台窗口闪现。"""
    candidate = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return candidate if os.path.exists(candidate) else sys.executable


def launch_widget(no_detail: bool = False) -> None:
    if not os.path.exists(nm_config.WIDGET_SCRIPT):
        raise OSError("mini_widget.py not found")
    flags = 0x08000000 if nm_config.IS_WINDOWS else 0  # CREATE_NO_WINDOW
    cmd = [pythonw_executable(), nm_config.WIDGET_SCRIPT]
    if no_detail:
        cmd.append("--no-detail")
    subprocess.Popen(cmd, cwd=nm_config.APP_DIR, creationflags=flags)
