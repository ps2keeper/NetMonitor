"""看板查询：时间范围、流量图表、域名/应用/节点排行、直连候选与节省量追踪。

时间范围只接受固定的几个键，图表分桶与明细表的数据来源在这里统一决定：
- 本小时：图表读分钟表 route_minute，明细读小时表；
- 24 小时 ~ 30 天：图表读小时表 route_traffic，明细在小时明细保留期内读 process_traffic，否则读 daily_traffic；
- 全部：按天或按月汇总。

直连候选保存在 mini_config.json 的 direct_candidates 中，导出为 Clash 规则由用户自行粘贴到配置里。
"""
from __future__ import annotations

import csv
import io
import ipaddress
import re
from bisect import bisect_right
from datetime import datetime, timedelta

import nm_config
import storage

RANGE_KEYS = ("1h", "24h", "3d", "7d", "30d", "all")
DIMENSIONS = ("domain", "app", "rule", "node")
CANDIDATE_TYPES = ("DOMAIN-SUFFIX", "DOMAIN", "IP-CIDR", "IP-CIDR6")
MAX_CANDIDATES = 500
_SORTS = {"total": "total", "download": "dl", "upload": "ul", "proxy": "px", "direct": "dr"}
_HOUR_FMT = "%Y-%m-%d %H"
_MINUTE_FMT = "%Y-%m-%d %H:%M"
_DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z0-9-]{1,63}$")


# --- 时间范围 ------------------------------------------------------------------

class Range:
    def __init__(self, key, start, end, buckets, unit, source):
        self.key = key
        self.start = start          # 范围起点（含）
        self.end = end              # 当前时刻
        self.buckets = buckets      # [(start, end)]，end 不含
        self.unit = unit            # 图表数据粒度：minute / hour / day
        self.source = source        # 明细数据来源：hour / day

    def to_json(self) -> dict:
        step = (self.buckets[0][1] - self.buckets[0][0]) if self.buckets else timedelta(0)
        return {"key": self.key, "start": self.start.strftime(_MINUTE_FMT), "end": self.end.strftime(_MINUTE_FMT),
                "unit": self.unit, "source": self.source, "bucket_seconds": int(step.total_seconds()),
                "clickable": self.unit != "minute"}


def _month_start(d: datetime) -> datetime:
    return d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month(d: datetime) -> datetime:
    return d.replace(year=d.year + 1, month=1) if d.month == 12 else d.replace(month=d.month + 1)


def resolve_range(conn, key: str, now: datetime) -> Range:
    key = key if key in RANGE_KEYS else "24h"
    hour0 = now.replace(minute=0, second=0, microsecond=0)
    day0 = hour0.replace(hour=0)
    unit = "hour"
    if key == "1h":
        start, step, count, unit = hour0, timedelta(minutes=5), 12, "minute"
    elif key == "24h":
        start, step, count = hour0 - timedelta(hours=23), timedelta(hours=1), 24
    elif key == "3d":
        start, step, count = day0 - timedelta(days=2), timedelta(hours=3), 24
    elif key == "7d":
        start, step, count = day0 - timedelta(days=6), timedelta(hours=6), 28
    elif key == "30d":
        start, step, count, unit = day0 - timedelta(days=29), timedelta(days=1), 30, "day"
    else:
        first = conn.execute("SELECT MIN(date_str) FROM daily_traffic").fetchone()[0]
        try:
            start = datetime.strptime(first, "%Y-%m-%d") if first else day0
        except ValueError:
            start = day0
        start = min(start, day0)
        unit = "day"
        days = (day0 - start).days + 1
        if days <= 62:
            step, count = timedelta(days=1), days
        else:
            buckets, cur = [], _month_start(start)
            while cur <= now:
                nxt = _next_month(cur)
                buckets.append((cur, nxt))
                cur = nxt
            return Range(key, start, now, buckets, unit, "day")
    buckets = [(start + step * i, start + step * (i + 1)) for i in range(count)]
    source = "day" if key == "all" else ("hour" if _hourly_covers(start, now) else "day")
    return Range(key, start, now, buckets, unit, source)


def _hourly_covers(start: datetime, now: datetime) -> bool:
    days = nm_config.HOURLY_RETENTION_DAYS
    return not days or start.date() >= (now - timedelta(days=days - 1)).date()


def parse_window(rng: Range, start_text: str | None, end_text: str | None) -> tuple[datetime, datetime]:
    """明细表的筛选窗口：默认整个范围；点击图表柱子时收窄到该柱（必须落在范围内）。"""
    if start_text and end_text:
        try:
            ws = datetime.strptime(start_text, _MINUTE_FMT)
            we = datetime.strptime(end_text, _MINUTE_FMT)
        except ValueError:
            return rng.start, rng.end
        if rng.start <= ws < we and ws <= rng.end:
            return ws, min(we, rng.end + timedelta(hours=1))
    return rng.start, rng.end


def _ceil_hour(dt: datetime) -> datetime:
    floor = dt.replace(minute=0, second=0, microsecond=0)
    return floor if floor == dt else floor + timedelta(hours=1)


def _hour_where(ws: datetime, we: datetime) -> tuple[str, tuple]:
    ws = ws.replace(minute=0, second=0, microsecond=0)
    we = _ceil_hour(we)
    if we <= ws:
        we = ws + timedelta(hours=1)
    return ("date_str >= ? AND date_str <= ? AND (date_str || ' ' || hour_str) >= ? AND (date_str || ' ' || hour_str) < ?",
            (ws.strftime("%Y-%m-%d"), we.strftime("%Y-%m-%d"), ws.strftime(_HOUR_FMT), we.strftime(_HOUR_FMT)))


def _day_where(ws: datetime, we: datetime) -> tuple[str, tuple]:
    end_day = we.date() if we == we.replace(hour=0, minute=0, second=0, microsecond=0) and we > ws else we.date() + timedelta(days=1)
    return "date_str >= ? AND date_str < ?", (ws.date().isoformat(), end_day.isoformat())


def detail_where(rng: Range, ws: datetime, we: datetime) -> tuple[str, str, tuple]:
    """返回 (表名, WHERE 条件, 参数)。"""
    if rng.source == "hour":
        where, params = _hour_where(ws, we)
        return "process_traffic", where, params
    where, params = _day_where(ws, we)
    return "daily_traffic", where, params


def _route_where(rng: Range, ws: datetime, we: datetime) -> tuple[str, tuple]:
    return _day_where(ws, we) if rng.key == "all" else _hour_where(ws, we)


# --- 图表与概览 ----------------------------------------------------------------

def chart(conn, rng: Range) -> list[dict]:
    starts = [b[0] for b in rng.buckets]
    data = [{"start": s.strftime(_MINUTE_FMT), "end": e.strftime(_MINUTE_FMT),
             "proxy": {"download": 0, "upload": 0}, "direct": {"download": 0, "upload": 0}} for s, e in rng.buckets]
    if not data:
        return data
    first, last = rng.buckets[0][0], rng.buckets[-1][1]
    if rng.unit == "minute":
        rows = conn.execute("""
            SELECT minute_str, route, SUM(upload_bytes), SUM(download_bytes) FROM route_minute
            WHERE minute_str >= ? AND minute_str < ? GROUP BY minute_str, route
        """, (first.strftime(_MINUTE_FMT), last.strftime(_MINUTE_FMT)))
        parse = lambda k: datetime.strptime(k, _MINUTE_FMT)  # noqa: E731
    elif rng.key == "all":
        rows = conn.execute("""
            SELECT date_str, route, SUM(upload_bytes), SUM(download_bytes) FROM route_traffic
            WHERE date_str >= ? GROUP BY date_str, route
        """, (first.strftime("%Y-%m-%d"),))
        parse = lambda k: datetime.strptime(k, "%Y-%m-%d")  # noqa: E731
    else:
        where, params = _hour_where(first, last)
        rows = conn.execute(f"""
            SELECT date_str || ' ' || hour_str, route, SUM(upload_bytes), SUM(download_bytes) FROM route_traffic
            WHERE {where} GROUP BY date_str, hour_str, route
        """, params)
        parse = lambda k: datetime.strptime(k, _HOUR_FMT)  # noqa: E731
    for key, route, ul, dl in rows:
        if route not in ("proxy", "direct"):
            continue
        try:
            dt = parse(key)
        except (TypeError, ValueError):
            continue
        idx = bisect_right(starts, dt) - 1
        if 0 <= idx and dt < rng.buckets[idx][1]:
            data[idx][route]["download"] += dl or 0
            data[idx][route]["upload"] += ul or 0
    return data


def overview(conn, rng: Range) -> dict:
    buckets = chart(conn, rng)
    split = {r: {"download": sum(b[r]["download"] for b in buckets), "upload": sum(b[r]["upload"] for b in buckets)}
             for r in ("proxy", "direct")}
    for r in split:
        split[r]["total"] = split[r]["download"] + split[r]["upload"]
    table, where, params = detail_where(rng, rng.start, rng.end)
    dl, ul, hosts, apps = conn.execute(f"""
        SELECT COALESCE(SUM(download_bytes), 0), COALESCE(SUM(upload_bytes), 0),
               COUNT(DISTINCT host), COUNT(DISTINCT process_name)
        FROM {table} WHERE {where}
    """, params).fetchone()
    rwhere, rparams = _route_where(rng, rng.start, rng.end)
    samples = conn.execute(f"SELECT COALESCE(SUM(samples), 0) FROM sample_hourly WHERE {rwhere}", rparams).fetchone()[0]
    return {"range": rng.to_json(), "buckets": buckets, "split": split,
            "all_traffic": {"download": dl, "upload": ul, "total": dl + ul},
            "counts": {"domains": hosts, "apps": apps, "samples": samples}}


# --- 明细排行 ------------------------------------------------------------------

def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def table(conn, rng: Range, dim: str, ws: datetime, we: datetime, search: str = "", sort: str = "total",
          limit: int = 300, scope: str = "all") -> dict:
    dim = dim if dim in DIMENSIONS else "domain"
    order = _SORTS.get(sort, "total")
    limit = max(1, min(int(limit), 1000))
    proxy_only = (scope == "proxy")
    pattern = f"%{_escape_like(search)}%" if search else None
    if dim == "rule":
        return _rule_table(conn, rng, ws, we, pattern, order, limit, proxy_only)
    if dim == "node":
        return _node_table(conn, rng, ws, we, pattern, order, limit, proxy_only)
    tbl, where, params = detail_where(rng, ws, we)
    proxy_total, grand_total = conn.execute(f"""
        SELECT COALESCE(SUM(proxy_bytes), 0), COALESCE(SUM(download_bytes + upload_bytes), 0)
        FROM {tbl} WHERE {where}
    """, params).fetchone()
    sel = """SUM(COALESCE(download_bytes, 0)) AS dl, SUM(COALESCE(upload_bytes, 0)) AS ul,
             SUM(COALESCE(download_bytes, 0) + COALESCE(upload_bytes, 0)) AS total,
             SUM(COALESCE(proxy_bytes, 0)) AS px, SUM(COALESCE(direct_bytes, 0)) AS dr"""
    swhere, sparams = where, list(params)
    having = " HAVING px > 0" if proxy_only else ""
    rows_out = []
    if dim == "domain":
        if pattern:
            swhere += " AND (host LIKE ? ESCAPE '\\' OR process_name LIKE ? ESCAPE '\\')"
            sparams += [pattern, pattern]
        rows = conn.execute(f"""
            SELECT host, {sel}, COUNT(DISTINCT process_name) FROM {tbl} WHERE {swhere}
            GROUP BY host{having} ORDER BY {order} DESC LIMIT ?
        """, (*sparams, limit)).fetchall()
        top = {h: p for h, p in conn.execute(f"""
            SELECT host, process_name FROM (
                SELECT host, process_name, ROW_NUMBER() OVER (
                    PARTITION BY host ORDER BY SUM(COALESCE(download_bytes, 0) + COALESCE(upload_bytes, 0)) DESC) AS rn
                FROM {tbl} WHERE {swhere} GROUP BY host, process_name
            ) WHERE rn = 1
        """, sparams)} if rows else {}
        candidates = load_candidates()
        for rank, (host, dl, ul, tot, px, dr, n_apps) in enumerate(rows, 1):
            rows_out.append({
                "rank": rank, "host": host, "top_process": top.get(host, ""), "app_count": n_apps,
                "download": dl, "upload": ul, "total": tot, "proxy": px, "direct": dr,
                "proxy_pct": round(px / proxy_total * 100, 2) if proxy_total else 0,
                "pct": round(tot / grand_total * 100, 2) if grand_total else 0,
                "can_add": _candidate_value(host) is not None,
                "candidate": any(_matches(host, c) for c in candidates),
            })
    else:
        if pattern:
            swhere += " AND (process_name LIKE ? ESCAPE '\\' OR process_path LIKE ? ESCAPE '\\')"
            sparams += [pattern, pattern]
        rows = conn.execute(f"""
            SELECT process_name, COALESCE(process_path, '') AS p, {sel}, COUNT(DISTINCT host) FROM {tbl}
            WHERE {swhere} GROUP BY process_name, p{having} ORDER BY {order} DESC LIMIT ?
        """, (*sparams, limit)).fetchall()
        hosts = {}
        if rows:
            for proc, path, host in conn.execute(f"""
                SELECT process_name, p, host FROM (
                    SELECT process_name, COALESCE(process_path, '') AS p, host, ROW_NUMBER() OVER (
                        PARTITION BY process_name, COALESCE(process_path, '')
                        ORDER BY SUM(COALESCE(download_bytes, 0) + COALESCE(upload_bytes, 0)) DESC) AS rn
                    FROM {tbl} WHERE {swhere} GROUP BY process_name, p, host
                ) WHERE rn <= 3
            """, sparams):
                hosts.setdefault((proc, path), []).append(host)
        for rank, (proc, path, dl, ul, tot, px, dr, n_hosts) in enumerate(rows, 1):
            rows_out.append({
                "rank": rank, "process_name": proc, "process_path": path, "host_count": n_hosts,
                "top_hosts": hosts.get((proc, path), []),
                "download": dl, "upload": ul, "total": tot, "proxy": px, "direct": dr,
                "proxy_pct": round(px / proxy_total * 100, 2) if proxy_total else 0,
                "pct": round(tot / grand_total * 100, 2) if grand_total else 0,
            })
    return {"dim": dim, "window": {"start": ws.strftime(_MINUTE_FMT), "end": we.strftime(_MINUTE_FMT)},
            "proxy_total": proxy_total, "grand_total": grand_total, "rows": rows_out}


def _node_table(conn, rng: Range, ws, we, pattern, order, limit, proxy_only: bool = False) -> dict:
    where, params = _route_where(rng, ws, we)
    params = list(params)
    totals = {r: t for r, t in conn.execute(f"""
        SELECT route, COALESCE(SUM(upload_bytes + download_bytes), 0) FROM route_traffic
        WHERE {where} GROUP BY route
    """, params)}
    proxy_total = totals.get("proxy", 0)
    grand_total = proxy_total + totals.get("direct", 0)
    if pattern:
        where += " AND node LIKE ? ESCAPE '\\'"
        params.append(pattern)
    route_clause = "route = 'proxy'" if proxy_only else "route IN ('proxy', 'direct')"
    order = {"px": "total", "dr": "total"}.get(order, order)
    rows = conn.execute(f"""
        SELECT route, node, SUM(download_bytes) AS dl, SUM(upload_bytes) AS ul,
               SUM(download_bytes + upload_bytes) AS total
        FROM route_traffic WHERE {where} AND {route_clause}
        GROUP BY route, node ORDER BY {order} DESC LIMIT ?
    """, (*params, limit)).fetchall()
    out = []
    for rank, (route, node, dl, ul, tot) in enumerate(rows, 1):
        out.append({"rank": rank, "node": node, "route": route, "download": dl, "upload": ul, "total": tot,
                    "proxy_pct": round(tot / proxy_total * 100, 2) if route == "proxy" and proxy_total else 0,
                    "pct": round(tot / grand_total * 100, 2) if grand_total else 0})
    return {"dim": "node", "window": {"start": ws.strftime(_MINUTE_FMT), "end": we.strftime(_MINUTE_FMT)},
            "proxy_total": proxy_total, "grand_total": grand_total, "rows": out}


def _rule_table(conn, rng: Range, ws, we, pattern, order, limit, proxy_only: bool = False) -> dict:
    where, params = _route_where(rng, ws, we)
    params = list(params)
    totals = {r: t for r, t in conn.execute(f"""
        SELECT route, COALESCE(SUM(upload_bytes + download_bytes), 0) FROM rule_traffic
        WHERE {where} GROUP BY route
    """, params)}
    proxy_total = totals.get("proxy", 0)
    grand_total = proxy_total + totals.get("direct", 0)
    if grand_total == 0:
        fallback = _node_table(conn, rng, ws, we, pattern, order, limit, proxy_only)
        fallback["dim"] = "rule"
        fallback["fallback_nodes"] = True
        return fallback
    if pattern:
        where += " AND rule LIKE ? ESCAPE '\\'"
        params.append(pattern)
    route_clause = "route = 'proxy'" if proxy_only else "route IN ('proxy', 'direct')"
    order = {"px": "px", "dr": "dr"}.get(order, order)
    rows = conn.execute(f"""
        SELECT rule,
               SUM(download_bytes) AS dl,
               SUM(upload_bytes) AS ul,
               SUM(download_bytes + upload_bytes) AS total,
               SUM(CASE WHEN route = 'proxy' THEN download_bytes + upload_bytes ELSE 0 END) AS px,
               SUM(CASE WHEN route = 'direct' THEN download_bytes + upload_bytes ELSE 0 END) AS dr
        FROM rule_traffic WHERE {where} AND {route_clause}
        GROUP BY rule ORDER BY {order} DESC LIMIT ?
    """, (*params, limit)).fetchall()
    out = []
    for rank, (rule, dl, ul, tot, px, dr) in enumerate(rows, 1):
        route = "proxy" if px and not dr else ("direct" if dr and not px else "mixed")
        out.append({
            "rank": rank, "rule": rule, "route": route,
            "download": dl, "upload": ul, "total": tot, "proxy": px, "direct": dr,
            "proxy_pct": round(px / proxy_total * 100, 2) if proxy_total else 0,
            "pct": round(tot / grand_total * 100, 2) if grand_total else 0,
        })
    return {"dim": "rule", "fallback_nodes": False,
            "window": {"start": ws.strftime(_MINUTE_FMT), "end": we.strftime(_MINUTE_FMT)},
            "proxy_total": proxy_total, "grand_total": grand_total, "rows": out}


def export_csv(tbl_data: dict) -> bytes:
    """将当前明细排行导出为带 UTF-8 BOM 的 CSV（便于 Windows Excel 直接打开）。"""
    buf = io.StringIO()
    writer = csv.writer(buf)
    dim = tbl_data.get("dim", "domain")
    rows = tbl_data.get("rows") or []
    if dim == "domain":
        writer.writerow(["排名", "域名/目标", "主要进程", "代理占比(%)", "总占比(%)", "下载(Bytes)", "上传(Bytes)", "总计(Bytes)", "代理(Bytes)", "直连(Bytes)", "已加直连候选"])
        for r in rows:
            writer.writerow([r["rank"], r["host"], r.get("top_process", ""), r["proxy_pct"], r["pct"],
                             r["download"], r["upload"], r["total"], r["proxy"], r["direct"],
                             "是" if r.get("candidate") else "否"])
    elif dim == "app":
        writer.writerow(["排名", "应用进程", "程序路径", "主要访问域名", "代理占比(%)", "总占比(%)", "下载(Bytes)", "上传(Bytes)", "总计(Bytes)", "代理(Bytes)", "直连(Bytes)"])
        for r in rows:
            writer.writerow([r["rank"], r["process_name"], r.get("process_path", ""),
                             " | ".join(r.get("top_hosts") or []), r["proxy_pct"], r["pct"],
                             r["download"], r["upload"], r["total"], r["proxy"], r["direct"]])
    else:
        is_node = dim == "node" or tbl_data.get("fallback_nodes")
        writer.writerow(["排名", "出站节点" if is_node else "规则", "分流方向", "代理占比(%)", "总占比(%)", "下载(Bytes)", "上传(Bytes)", "总计(Bytes)"])
        for r in rows:
            writer.writerow([r["rank"], r.get("node") if is_node else r.get("rule", ""), r.get("route", ""),
                             r["proxy_pct"], r["pct"], r["download"], r["upload"], r["total"]])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# --- 直连候选 ------------------------------------------------------------------

def _candidate_value(value) -> tuple[str, str] | None:
    """规范化目标：返回 (值, 默认规则类型)，不可作为规则目标时返回 None。"""
    v = str(value or "").strip().lower().rstrip(".")
    if not v:
        return None
    try:
        ip = ipaddress.ip_address(v)
    except ValueError:
        return (v, "DOMAIN-SUFFIX") if _DOMAIN_RE.match(v) else None
    return str(ip), ("IP-CIDR" if ip.version == 4 else "IP-CIDR6")


def load_candidates() -> list[dict]:
    items = nm_config.load_json_config().get("direct_candidates") or []
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        norm = _candidate_value(item.get("value"))
        if norm is None:
            continue
        ctype = item.get("type") if item.get("type") in CANDIDATE_TYPES else norm[1]
        if norm[1].startswith("IP") != ctype.startswith("IP"):
            ctype = norm[1]
        out.append({"value": norm[0], "type": ctype, "added": str(item.get("added") or "")[:16]})
    return out


def update_candidates(action: str, value, ctype=None, now: datetime | None = None) -> list[dict]:
    norm = _candidate_value(value)
    if norm is None:
        raise ValueError("无效的域名或 IP")
    items = [c for c in load_candidates() if c["value"] != norm[0]]
    if action in ("add", "update"):
        if len(items) >= MAX_CANDIDATES:
            raise ValueError(f"候选最多 {MAX_CANDIDATES} 条")
        old = next((c for c in load_candidates() if c["value"] == norm[0]), None)
        if ctype not in CANDIDATE_TYPES or ctype.startswith("IP") != norm[1].startswith("IP"):
            ctype = old["type"] if old else norm[1]
        added = old["added"] if old else (now or datetime.now()).strftime(_MINUTE_FMT)
        items.append({"value": norm[0], "type": ctype, "added": added})
    elif action != "remove":
        raise ValueError("未知操作")
    nm_config.update_json_config({"direct_candidates": items})
    return items


def _matches(host: str, c: dict) -> bool:
    host = (host or "").lower()
    return host == c["value"] or (c["type"] == "DOMAIN-SUFFIX" and host.endswith("." + c["value"]))


def _match_sql(c: dict) -> tuple[str, tuple]:
    if c["type"] == "DOMAIN-SUFFIX":
        return "(host = ? OR host LIKE ? ESCAPE '\\')", (c["value"], "%." + _escape_like(c["value"]))
    return "host = ?", (c["value"],)


def rule_line(c: dict) -> str:
    if c["type"] == "IP-CIDR":
        return f"IP-CIDR,{c['value']}/32,DIRECT,no-resolve"
    if c["type"] == "IP-CIDR6":
        return f"IP-CIDR6,{c['value']}/128,DIRECT,no-resolve"
    return f"{c['type']},{c['value']},DIRECT"


def rules_text(candidates: list[dict], now: datetime) -> str:
    lines = [f"# NetMonitor 直连候选（{now.strftime(_MINUTE_FMT)} 导出，{len(candidates)} 条）",
             "# 粘贴到 Clash 配置 rules: 的最前面，或 Clash Verge 订阅的「规则」增强中"]
    lines += [f"- {rule_line(c)}" for c in candidates]
    return "\n".join(lines) + "\n"


# 中国大陆常见服务与提供国内 CDN 的下载/更新服务：走代理通常只是浪费流量
_CN_SUFFIXES = (
    "baidu.com", "bdstatic.com", "bdimg.com", "qq.com", "gtimg.cn", "qpic.cn", "qlogo.cn", "weixin.qq.com",
    "wechat.com", "tencent.com", "tencent-cloud.net", "myqcloud.com", "taobao.com", "tmall.com", "alicdn.com",
    "alipay.com", "aliyun.com", "aliyuncs.com", "alibaba.com", "jd.com", "360buyimg.com", "bilibili.com",
    "hdslb.com", "biliapi.net", "bilivideo.com", "biliapi.com", "163.com", "126.net", "126.com", "netease.com",
    "douyin.com", "douyinpic.com", "douyinvod.com", "bytedance.com", "byteimg.com", "bytecdn.cn", "toutiao.com",
    "zhihu.com", "zhimg.com", "weibo.com", "weibo.cn", "sinaimg.cn", "sina.com", "xiaohongshu.com", "xhscdn.com",
    "meituan.com", "meituan.net", "ctrip.com", "iqiyi.com", "youku.com", "mi.com", "xiaomi.com", "huawei.com",
    "hicloud.com", "dingtalk.com", "feishu.cn", "kuaishou.com", "pinduoduo.com", "csdn.net", "cnblogs.com",
    "gitee.com", "sohu.com", "ifeng.com", "amap.com", "autonavi.com", "kugou.com", "kuwo.cn", "xunlei.com",
    "wps.cn", "wps.com", "ksyun.com", "qiniu.com", "qiniucdn.com", "upyun.com", "jsdelivr.net",
)
_CDN_SUFFIXES = (
    "windowsupdate.com", "delivery.mp.microsoft.com", "dl.delivery.mp.microsoft.com", "officecdn.microsoft.com",
    "download.microsoft.com", "cdn-apple.com", "mzstatic.com", "steamcontent.com", "steamserver.net",
    "steamstatic.com", "xboxlive.com", "nvidia.cn", "msftconnecttest.com", "gvt1.com",
)


def suggest_reason(host: str) -> str | None:
    host = (host or "").lower()
    norm = _candidate_value(host)
    if norm is None:
        return None
    if norm[1].startswith("IP"):
        ip = ipaddress.ip_address(norm[0])
        return "局域网 / 保留地址" if (ip.is_private or ip.is_loopback or ip.is_link_local) else None
    if host.endswith(".cn") or host.endswith(".xn--fiqs8s"):
        return "中国大陆域名后缀"
    if any(host == s or host.endswith("." + s) for s in _CN_SUFFIXES):
        return "国内服务"
    if any(host == s or host.endswith("." + s) for s in _CDN_SUFFIXES):
        return "下载/更新服务，国内有 CDN 节点"
    return None


def _status(conn, c: dict, now: datetime) -> tuple[str, str | None]:
    """近 24 小时（且在加入之后）是否还有走代理的流量：pending 未生效 / active 已直连 / idle 无流量。"""
    since = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
    try:
        added = datetime.strptime(c["added"], _MINUTE_FMT).replace(minute=0)
        since = max(since, added)
    except ValueError:
        pass
    where, params = _hour_where(since, now)
    match, mparams = _match_sql(c)
    px, dr = conn.execute(f"""
        SELECT COALESCE(SUM(proxy_bytes), 0), COALESCE(SUM(direct_bytes), 0)
        FROM process_traffic WHERE {where} AND {match}
    """, (*params, *mparams)).fetchone()
    last = conn.execute(f"""
        SELECT MAX(date_str || ' ' || hour_str) FROM process_traffic WHERE proxy_bytes > 0 AND {match}
    """, mparams).fetchone()[0]
    status = "pending" if px else ("active" if dr else "idle")
    return status, (f"{last}:00" if last else None)


def candidates_view(conn, rng: Range, now: datetime) -> dict:
    candidates = load_candidates()
    tbl, where, params = detail_where(rng, rng.start, rng.end)
    items = []
    for c in candidates:
        match, mparams = _match_sql(c)
        px, dr, tot = conn.execute(f"""
            SELECT COALESCE(SUM(proxy_bytes), 0), COALESCE(SUM(direct_bytes), 0),
                   COALESCE(SUM(download_bytes + upload_bytes), 0)
            FROM {tbl} WHERE {where} AND {match}
        """, (*params, *mparams)).fetchone()
        status, last_proxy = _status(conn, c, now)
        items.append({**c, "rule": rule_line(c), "proxy": px, "direct": dr, "total": tot,
                      "status": status, "last_proxy": last_proxy})
    items.sort(key=lambda x: x["proxy"], reverse=True)

    suggestions = []
    for host, px, tot, proc in conn.execute(f"""
        SELECT host, px, tot, (SELECT process_name FROM {tbl} t2 WHERE t2.host = agg.host AND {where.replace('date_str', 't2.date_str').replace('hour_str', 't2.hour_str')}
                               GROUP BY process_name ORDER BY SUM(download_bytes + upload_bytes) DESC LIMIT 1)
        FROM (SELECT host, SUM(proxy_bytes) AS px, SUM(download_bytes + upload_bytes) AS tot
              FROM {tbl} WHERE {where} AND proxy_bytes > 0 GROUP BY host ORDER BY px DESC LIMIT 3000) agg
    """, (*params, *params)):
        if len(suggestions) >= 40:
            break
        reason = suggest_reason(host)
        if reason and not any(_matches(host, c) for c in candidates):
            suggestions.append({"host": host, "reason": reason, "proxy": px, "total": tot, "top_process": proc or ""})
    return {"range": rng.to_json(), "items": items, "suggestions": suggestions,
            "pending_proxy": sum(i["proxy"] for i in items), "rules_text": rules_text(candidates, now)}


# --- 节省量追踪 ----------------------------------------------------------------

def savings_view(conn, now: datetime, days: int = 30) -> dict:
    """加入候选之后：直连流量 = 已节省，仍走代理的流量 = 待生效（规则还没加到 Clash 里）。"""
    candidates = load_candidates()
    per_host = {}  # (date, host) -> [proxy, direct, candidate index]；重叠的候选只计一次
    for idx, c in enumerate(candidates):
        try:
            added = datetime.strptime(c["added"], _MINUTE_FMT)
        except ValueError:
            added = now
        match, mparams = _match_sql(c)
        added_day = added.strftime("%Y-%m-%d")
        # 加入当天只计加入之后的小时，之后的日期读天汇总（不受小时明细保留期限制）
        rows = conn.execute(f"""
            SELECT date_str, host, SUM(proxy_bytes), SUM(direct_bytes) FROM process_traffic
            WHERE date_str = ? AND hour_str >= ? AND {match} GROUP BY date_str, host
        """, (added_day, added.strftime("%H"), *mparams)).fetchall()
        rows += conn.execute(f"""
            SELECT date_str, host, SUM(proxy_bytes), SUM(direct_bytes) FROM daily_traffic
            WHERE date_str > ? AND {match} GROUP BY date_str, host
        """, (added_day, *mparams)).fetchall()
        for d, host, px, dr in rows:
            per_host.setdefault((d, host), [px or 0, dr or 0, idx])

    items = [{**c, "rule": rule_line(c), "saved": 0, "pending": 0} for c in candidates]
    daily = {}
    for (d, _host), (px, dr, idx) in per_host.items():
        items[idx]["saved"] += dr
        items[idx]["pending"] += px
        day = daily.setdefault(d, [0, 0])
        day[0] += dr
        day[1] += px
    for item, c in zip(items, candidates):
        item["status"], item["last_proxy"] = _status(conn, c, now)
    items.sort(key=lambda x: x["saved"] + x["pending"], reverse=True)

    today = now.date()
    series = []
    for i in range(days - 1, -1, -1):
        d = (today - timedelta(days=i)).isoformat()
        saved, pending = daily.get(d, (0, 0))
        series.append({"date": d, "saved": saved, "pending": pending})
    saved = sum(i["saved"] for i in items)
    pending = sum(i["pending"] for i in items)
    last30 = sum(s["saved"] for s in series)
    return {
        "totals": {"saved": saved, "pending": pending, "saved_30d": last30, "candidates": len(candidates),
                   "active": sum(1 for i in items if i["status"] == "active"),
                   "pending_count": sum(1 for i in items if i["status"] == "pending"),
                   "effective_rate": round(saved / (saved + pending) * 100, 1) if saved + pending else 0,
                   "since": min((c["added"] for c in candidates if c["added"]), default=None)},
        "daily": series,
        "items": items,
    }


__all__ = ["RANGE_KEYS", "DIMENSIONS", "resolve_range", "parse_window", "overview", "table", "candidates_view",
           "savings_view", "update_candidates", "load_candidates", "rules_text", "suggest_reason", "export_csv", "storage"]
