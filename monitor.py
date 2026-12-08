# NetMonitor - Clash Verge TUN 真实进程流量精准监控服务
"""命令行入口。

python monitor.py                 后台启动采集与 Web 看板（Windows 下隐藏控制台）
python monitor.py --show          调试模式，保留控制台与日志输出
python monitor.py --open          打开 Web 看板（服务未启动时等待其就绪）
python monitor.py --mini          启动桌面悬浮窗
python monitor.py --stop          停止本程序的后台服务与悬浮窗
python monitor.py --autostart     开启开机自启（Windows）
python monitor.py --no-autostart  取消开机自启
python monitor.py --cleanup DAYS  删除 DAYS 天前的全部数据并压缩数据库
"""
from __future__ import annotations

import argparse
import errno
import http.client
import json
import logging
import logging.handlers
import os
import sys
import time
import webbrowser
from datetime import datetime

# 嵌入式/隔离模式的 Python 不会自动把脚本目录加入 sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import nm_config  # noqa: E402
import nm_windows  # noqa: E402
import storage  # noqa: E402

logger = logging.getLogger("netmonitor")


def setup_logging(show_console: bool) -> None:
    handlers = []
    try:
        nm_config.ensure_data_dir()
        handlers.append(logging.handlers.RotatingFileHandler(
            nm_config.MONITOR_LOG, maxBytes=1_000_000, backupCount=2, encoding="utf-8"))
    except OSError:
        pass
    if show_console or not handlers:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")


def _port_in_use(error: OSError) -> bool:
    return getattr(error, "winerror", None) == 10048 or error.errno == errno.EADDRINUSE


def _is_bind_conflict(error: OSError) -> bool:
    """Windows 高权限进程占用或系统保留端口段会报 WinError 10013 (WSAEACCES)，普通占用报 10048。"""
    winerr = getattr(error, "winerror", None)
    return winerr in (10048, 10013) or error.errno in (errno.EADDRINUSE, errno.EACCES)


def is_monitor_healthy(port: int, timeout: float = 0.8) -> bool:
    """直连检测指定端口是否运行着健康的 NetMonitor 实例（不经过系统代理）。"""
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        conn.request("GET", "/api/health")
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status != 200:
            return False
        data = json.loads(raw.decode("utf-8", errors="replace"))
        return isinstance(data, dict) and data.get("status") == "ok" and "collector" in data
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


def find_running_monitor_port() -> int | None:
    """检测本机是否已有运行中的 NetMonitor 后台服务，返回其监听端口。"""
    candidates = []
    for p in (nm_config.active_web_port(), nm_config.WEB_PORT):
        if p and p not in candidates:
            candidates.append(p)
    for port in candidates:
        if is_monitor_healthy(port):
            return port
    return None


def bind_server(collector, db_file: str, preferred_port: int | None = None, server_cls=None):
    """绑定本地 HTTP 服务；若默认端口因 WinError 10013/10048 不可用，自动顺延至备用端口。"""
    if server_cls is None:
        from web import ThreadedServer
        server_cls = ThreadedServer
    pref = nm_config.WEB_PORT if preferred_port is None else preferred_port
    candidates = [pref] + [p for p in nm_config.WEB_FALLBACK_PORTS if p != pref] + [0]
    last_err = None
    for port in candidates:
        try:
            server = server_cls(("127.0.0.1", port), collector, db_file)
            actual_port = server.server_address[1]
            if actual_port != pref:
                logger.warning(
                    "默认端口 %d 不可用（可能被系统动态端口段或高权限进程占用），已自动切换至备用端口 %d",
                    pref, actual_port
                )
            return server, actual_port
        except OSError as e:
            if _is_bind_conflict(e):
                last_err = e
                logger.info("端口 %d 绑定冲突 (%s)，继续尝试备用端口", port, e)
                continue
            raise
    raise last_err or OSError(f"无法找到可用的本地监听端口（首选 {pref}）")


def wait_until_ready(timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if find_running_monitor_port() is not None:
            return True
        time.sleep(0.3)
    return False


def open_dashboard() -> int:
    wait_until_ready()
    port = find_running_monitor_port() or nm_config.active_web_port()
    url = nm_config.dashboard_url(nm_config.load_json_config().get("theme"), port=port)
    if not is_monitor_healthy(port, timeout=0.6):
        print(f"NetMonitor 服务尚未就绪：{url}")
    webbrowser.open(url)
    return 0


def cleanup(days: int) -> int:
    if days < 1:
        print("保留天数至少为 1")
        return 2
    storage.init_db(nm_config.DB_FILE)
    conn = storage.connect(nm_config.DB_FILE, timeout=30)
    try:
        removed = storage.prune(conn, datetime.now().date(), days, days)
        storage.vacuum(conn)
    finally:
        conn.close()
    print(f"已删除 {days} 天前的 {removed} 行数据，并完成数据库压缩：{nm_config.DB_FILE}")
    return 0


def run_service(show_console: bool, auto_launch_widget: bool = False) -> int:
    from collector import TrafficCollector
    from web import launch_widget

    if not show_console and os.environ.get("HIDE_CONSOLE", "1") == "1":
        nm_windows.hide_console_window()
    setup_logging(show_console)

    want_widget = auto_launch_widget and bool(nm_config.load_json_config().get("launch_with_widget", True))
    existing_port = find_running_monitor_port()
    if existing_port is not None:
        if want_widget:
            try:
                launch_widget(no_detail=True)
            except OSError:
                pass
        print(f"[提示] NetMonitor 已在端口 {existing_port} 正常运行：{nm_config.dashboard_url(port=existing_port)}")
        return 0

    db_file = nm_config.resolve_db_file()
    nm_config.DB_FILE = db_file

    collector = TrafficCollector(db_file)
    try:
        server, actual_port = bind_server(collector, db_file)
    except OSError as e:
        logger.exception("无法启动 Web 服务")
        nm_windows.show_error(f"NetMonitor 无法监听端口 {nm_config.WEB_PORT} 及全部备用端口：{e}")
        return 1

    try:
        db_parent = os.path.dirname(os.path.abspath(db_file))
        if db_parent:
            os.makedirs(db_parent, exist_ok=True)
        storage.init_db(db_file)
    except Exception as e:
        logger.exception("无法打开数据库 %s", db_file)
        server.server_close()
        nm_windows.show_error(
            f"NetMonitor 无法打开数据库：\n{db_file}\n\n{e}\n\n"
            "可通过环境变量 DB_FILE 或在设置页指定其他位置。")
        return 1

    collector.start()
    nm_windows.write_pid(nm_config.MONITOR_PID)
    try:
        nm_config.write_runtime_state(nm_config.MONITOR_RUNTIME, {"pid": os.getpid(), "web_port": actual_port})
    except OSError:
        logger.warning("写入运行时端口发现文件失败", exc_info=True)
    if want_widget:
        try:
            launch_widget(no_detail=True)
            logger.info("已按启动偏好静默拉起桌面胶囊悬浮窗")
        except OSError:
            logger.warning("按启动偏好拉起桌面悬浮窗失败", exc_info=True)
    dash_url = nm_config.dashboard_url(port=actual_port)
    logger.info("NetMonitor 已启动：%s（数据库 %s）", dash_url, db_file)
    print("=====================================================")
    print("  NetMonitor 流量监控服务已运行!")
    print(f"  Web 仪表盘访问地址: {dash_url}")
    print(f"  数据库: {db_file}")
    print("=====================================================")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止服务...")
    finally:
        collector.stop()
        collector.join(timeout=5)
        server.server_close()
        nm_windows.remove_pid(nm_config.MONITOR_PID)
        nm_config.remove_runtime_state(nm_config.MONITOR_RUNTIME)
        logger.info("NetMonitor 已停止")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="NetMonitor - Clash Verge TUN 进程流量监控")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--stop", action="store_true", help="停止后台服务与悬浮窗")
    group.add_argument("--mini", action="store_true", help="启动桌面悬浮窗")
    group.add_argument("--open", action="store_true", help="打开 Web 看板")
    group.add_argument("--autostart", action="store_true", help="开启开机自启（Windows）")
    group.add_argument("--no-autostart", action="store_true", help="取消开机自启")
    group.add_argument("--cleanup", type=int, metavar="DAYS", help="删除 DAYS 天前的数据并压缩数据库")
    parser.add_argument("--show", action="store_true", help="保留控制台窗口与日志输出")
    parser.add_argument("--from-autostart", action="store_true", help="由 Windows 开机自启脚本调用")
    parser.add_argument("--from-launcher", action="store_true", help="由桌面启动脚本调用")
    args = parser.parse_args(argv)

    if args.stop:
        messages = nm_windows.stop_all()
        print("\n".join(messages) if messages else "未发现正在运行的 NetMonitor 进程。")
        return 0
    if args.mini:
        from web import launch_widget
        launch_widget()
        print("[OK] NetMonitor 桌面悬浮窗已启动！")
        return 0
    if args.open:
        return open_dashboard()
    if args.autostart:
        if not nm_config.IS_WINDOWS:
            print("开机自启功能仅支持 Windows 系统。")
            return 1
        try:
            print(f"[OK] 已开启 NetMonitor 开机自动启动：{nm_windows.enable_autostart()}")
        except OSError as e:
            print(f"[ERROR] 设置开机自启失败：{e}")
            return 1
        return 0
    if args.no_autostart:
        print("[OK] 已取消 NetMonitor 开机自动启动。" if nm_windows.disable_autostart()
              else "[INFO] 当前未开启 NetMonitor 开机自启。")
        return 0
    if args.cleanup is not None:
        return cleanup(args.cleanup)
    return run_service(args.show, auto_launch_widget=(args.from_autostart or args.from_launcher))


if __name__ == "__main__":
    sys.exit(main())
