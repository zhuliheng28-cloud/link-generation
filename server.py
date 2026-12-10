"""
Mac Central LAN Hub & Terminal Console for Cross-Border Collection, Quote Calculation,
Mabang ERP Automation, and AK Dropshipping Publishing.
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import uuid
from datetime import datetime
from email.header import decode_header
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import quote, urljoin, urlparse

import aiohttp
from aiohttp import web

from ak_publisher import AK_CATEGORY_PRESETS, AK_SHIPPING_TEMPLATES, SCREENSHOTS_DIR, normalize_product_image_url
from config import load_local_env
from pipeline_worker import detect_platform, execute_mabang_pipeline, extract_source_item_id, format_user_error

load_local_env()
from quote_engine import (
    ALLOWED_UPLOAD_EXTENSIONS,
    DEFAULT_TEMPLATE_PATH,
    MAX_UPLOAD_BYTES,
    calculate_quote,
    export_batch_results_xlsx,
    export_results_csv_utf8_bom,
    export_task_quote_xlsx,
    export_task_quote_xlsx_bytes,
    generate_batch_template_csv_utf8_bom,
    generate_batch_template_xlsx_bytes,
    load_rate_table,
    normalize_country,
    parse_uploaded_file,
)
from storage import TaskStore
from win_client_builder import build_client_zip_bytes, sync_dist_client_dir

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")
DATA_DIR = os.path.join(BASE_DIR, "data")
UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
QUOTES_OUT_DIR = os.path.join(DATA_DIR, "quotes")

# TODO(security): Designed for trusted same-subnet home/office LAN workflows for frictionless
# Windows <-> Mac collaboration. If exposed outside a private LAN, enable HUB_ACCESS_TOKEN and TLS.
HUB_ACCESS_TOKEN = os.getenv("HUB_ACCESS_TOKEN", "").strip()


def detect_lan_ips() -> List[str]:
    ips: List[str] = []
    try:
        out = subprocess.check_output(["ifconfig"], text=True, errors="replace", timeout=3)
        for block in re.split(r"(?=^[a-z0-9]+:)", out, flags=re.M):
            for ip in re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", block):
                if not ip.startswith("127.") and not ip.startswith("198.18.") and ip not in ips:
                    ips.append(ip)
    except Exception:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            cand = s.getsockname()[0]
            s.close()
            if cand and not cand.startswith("127."):
                ips.append(cand)
        except Exception:
            pass
    return ips or ["127.0.0.1"]


def validate_http_url(url: Any) -> str:
    if not isinstance(url, str):
        raise ValueError("采集地址必须是字符串")
    clean = url.strip()
    if not clean or len(clean) > 2048:
        raise ValueError("采集地址不能为空且长度不能超过 2048")
    parsed = urlparse(clean)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("请提供合法的 http:// 或 https:// 商品采集地址")
    return clean


def json_utf8(data: Any, status: int = 200) -> web.Response:
    return web.Response(
        text=json.dumps(data, ensure_ascii=False),
        status=status,
        content_type="application/json",
        charset="utf-8",
    )


def content_disposition_utf8(filename: str) -> str:
    ascii_fallback = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "download.bin"
    encoded = quote(filename)
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def decode_mime_filename(raw_name: Optional[str]) -> str:
    """Decode RFC 2047 (=?utf-8?b?...?=) filenames produced by .NET/PowerShell HttpClient."""
    name = (raw_name or "").strip()
    if not name:
        return "upload.xlsx"
    if "=?" in name and "?=" in name:
        try:
            parts = decode_header(name)
            decoded_chunks: List[str] = []
            for chunk, charset in parts:
                if isinstance(chunk, bytes):
                    decoded_chunks.append(chunk.decode(charset or "utf-8", errors="replace"))
                else:
                    decoded_chunks.append(chunk)
            joined = "".join(decoded_chunks).strip()
            if joined:
                name = joined
        except Exception:
            pass
    # Strip both Unix and Windows path separators before taking basename
    name = name.replace("\\", "/")
    return os.path.basename(name) or "upload.xlsx"


def _finite_float(val: Any, name: str) -> float:
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"{name} 必须是有效有限数字")
    return f


def safe_path_inside(base_dir: str, target_path: str) -> str:
    real_base = os.path.realpath(base_dir)
    real_target = os.path.realpath(target_path)
    if not real_target.startswith(real_base + os.sep):
        raise web.HTTPForbidden(text="Forbidden path")
    return real_target


_THUMB_EXT_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _detect_image_extension(raw: bytes) -> Optional[str]:
    if len(raw) >= 3 and raw[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if len(raw) >= 8 and raw[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if len(raw) >= 6 and raw[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    return None


_FAKE_IP_VPN_NETS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("::ffff:198.18.0.0/111"),
    ipaddress.ip_network("::ffff:0:198.18.0.0/111"),
    ipaddress.ip_network("5368:6164:6f77:726f:636b:6574:f000::/104"),
)


def _is_forbidden_ip_str(ip_str: str, allow_fake_ip_vpn: bool = False) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    if allow_fake_ip_vpn and any(addr.version == net.version and addr in net for net in _FAKE_IP_VPN_NETS):
        return False
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


async def _validate_remote_image_host(url: str, allow_private_urls: bool = False) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().rstrip(".")
    if parsed.scheme not in ("http", "https") or not host:
        return False
    if allow_private_urls:
        return True
    low_host = host.lower()
    if low_host in ("localhost", "localhost.localdomain") or low_host.endswith((".local", ".localhost", ".internal", ".lan")):
        return False
    # Direct IP literal: strictly forbid private, loopback, link-local, and 198.18.0.0/15
    try:
        ipaddress.ip_address(host)
        return not _is_forbidden_ip_str(host, allow_fake_ip_vpn=False)
    except ValueError:
        pass
    # Require a multi-label public domain name before tolerating TUN Fake-IP (198.18.0.0/15) DNS answers
    if "." not in low_host:
        return False
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except Exception:
        return False
    if not infos:
        return False
    return all(
        not _is_forbidden_ip_str(info[4][0], allow_fake_ip_vpn=True)
        for info in infos
        if info and info[4]
    )


async def download_safe_image_bytes(
    image_url: str,
    allow_private_urls: bool = False,
    max_bytes: int = 5 * 1024 * 1024,
) -> Optional[Tuple[bytes, str]]:
    """Download an extracted cover image safely (SSRF host checks + manual redirects + magic-byte validation)."""
    initial_url = normalize_product_image_url(image_url)
    if not initial_url:
        return None
    timeout = aiohttp.ClientTimeout(total=12)
    headers = {"User-Agent": "Mozilla/5.0"}
    # Try direct first (works with TUN Fake-IP & loopback tests); fall back to system proxy for public URLs if needed
    proxy_modes = (False,) if allow_private_urls else (False, True)
    for use_env_proxy in proxy_modes:
        cur_url = initial_url
        try:
            async with aiohttp.ClientSession(timeout=timeout, trust_env=use_env_proxy) as session:
                for _hop in range(3):
                    if not await _validate_remote_image_host(cur_url, allow_private_urls=allow_private_urls):
                        return None
                    async with session.get(cur_url, headers=headers, allow_redirects=False) as resp:
                        if resp.status in (301, 302, 303, 307, 308):
                            loc = resp.headers.get("Location")
                            if not loc:
                                break
                            cur_url = normalize_product_image_url(urljoin(cur_url, loc))
                            if not cur_url:
                                return None
                            continue
                        if resp.status != 200:
                            break
                        chunks: List[bytes] = []
                        total = 0
                        too_big = False
                        while True:
                            chunk = await resp.content.read(65536)
                            if not chunk:
                                break
                            total += len(chunk)
                            if total > max_bytes:
                                too_big = True
                                break
                            chunks.append(chunk)
                        if too_big:
                            return None
                        raw = b"".join(chunks)
                        ext = _detect_image_extension(raw)
                        if not ext:
                            return None
                        return raw, ext
        except Exception:
            continue
    return None


def prepare_task_payload(raw: Dict[str, Any], default_client: str = "Win-Workstation") -> Dict[str, Any]:
    url = validate_http_url(raw.get("url"))
    client_name = str(raw.get("client_name") or default_client).strip()[:64] or "Win-Workstation"
    shipping_template = str(raw.get("shipping_template") or "普货 包邮").strip() or "普货 包邮"
    category = str(raw.get("category") or "自动判断").strip() or "自动判断"
    note = str(raw.get("note") or "").strip()[:300]
    country = str(raw.get("country") or "巴西").strip() or "巴西"
    preference = str(raw.get("preference") or "Aliexpress 普货").strip() or "Aliexpress 普货"
    exchange_rate = _finite_float(raw.get("exchange_rate") if raw.get("exchange_rate") is not None else 6.66, "汇率")
    if exchange_rate <= 0:
        raise ValueError("汇率必须大于 0")
    margin_pct = _finite_float(raw["margin_pct"] if raw.get("margin_pct") is not None else 20.0, "利润率")
    if not (0 <= margin_pct < 100):
        raise ValueError("利润率必须在 0% ~ 99.99% 之间")

    cost_raw = raw.get("cost_cny")
    weight_raw = raw.get("weight_value") if raw.get("weight_value") is not None else raw.get("weight_g")
    weight_unit = str(raw.get("weight_unit") or "g").strip().lower()
    if raw.get("weight_value") is None and raw.get("weight_g") is None and raw.get("weight_kg") is not None:
        weight_raw = raw.get("weight_kg")
        weight_unit = "kg"

    raw_mode = str(raw.get("quote_mode") or "").strip().lower()
    confirm_variants = bool(raw.get("confirm_variants")) or raw_mode == "auto_source_confirm"
    auto_source_cost = (
        bool(raw.get("auto_source_cost"))
        or raw_mode == "auto_source"
        or confirm_variants
    )
    raw_express = raw.get("domestic_shipping_cny")
    if raw_express is not None and str(raw_express).strip() != "":
        domestic_shipping_cny = round(_finite_float(raw_express, "国内快递费"), 2)
        if not (0 <= domestic_shipping_cny <= 500):
            raise ValueError("国内快递费必须在 0 ~ 500 元之间")
    else:
        domestic_shipping_cny = 3.0 if auto_source_cost else 0.0

    source_cost_cny: Optional[float] = None
    direct_quote = raw.get("quote_usd")
    if direct_quote is not None and str(direct_quote).strip() != "":
        quote_usd = round(_finite_float(direct_quote, "报价($)"), 2)
        if quote_usd <= 0:
            raise ValueError("报价($)必须大于 0")
        cost_cny = _finite_float(cost_raw, "成本") if cost_raw is not None and str(cost_raw).strip() != "" else None
        if cost_cny is not None and cost_cny < 0:
            raise ValueError("产品成本不能为负数")
        weight_g = None
        weight_kg = None
        if weight_raw is not None and str(weight_raw).strip() != "":
            wv = _finite_float(weight_raw, "重量")
            if wv > 0:
                if weight_unit in ("kg", "千克", "公斤"):
                    weight_kg = round(wv, 4)
                    weight_g = round(wv * 1000.0, 2)
                else:
                    weight_g = round(wv, 2)
                    weight_kg = round(wv / 1000.0, 4)
        freight_cny = _finite_float(raw["freight_cny"], "运费") if raw.get("freight_cny") is not None else None
        profit_cny = _finite_float(raw["profit_cny"], "利润") if raw.get("profit_cny") is not None else None
        channel = str(raw.get("channel") or "已算好报价")
        logistics_attr = str(raw.get("logistics_attr") or preference)
        quote_source = str(raw.get("quote_source") or "direct_quote")
    elif confirm_variants:
        table = load_rate_table()
        norm_country = normalize_country(country)
        if norm_country not in table["countries"]:
            raise ValueError(f"报价表暂不支持国家 '{country}'（支持: {', '.join(table['countries'])}）")
        cost_cny = None
        quote_usd = 0.0
        freight_cny = None
        profit_cny = None
        channel = preference
        logistics_attr = ""
        weight_g = None
        weight_kg = None
        country = norm_country
        quote_source = "auto_1688_confirm_pending"
    elif auto_source_cost and (cost_raw is None or str(cost_raw).strip() == ""):
        if weight_raw is None or str(weight_raw).strip() == "":
            raise ValueError("自动获取1688价格模式请填写产品重量")
        # Validate weight/country/channel upfront so invalid requests fail immediately with 400
        preview_calc = calculate_quote(
            cost_cny=0.0,
            weight_value=_finite_float(weight_raw, "重量"),
            weight_unit=weight_unit,
            exchange_rate=exchange_rate,
            margin_pct=margin_pct,
            country=country,
            preference=preference,
        )
        rec = preview_calc["recommended"]
        inp = preview_calc["input"]
        cost_cny = None
        quote_usd = 0.0
        freight_cny = rec["freight_cny"]
        profit_cny = None
        channel = rec["channel"]
        logistics_attr = rec["logistics_attr"]
        weight_g = inp["weight_g"]
        weight_kg = inp["weight_kg"]
        country = inp["country"]
        quote_source = "auto_1688_pending"
    else:
        if cost_raw is None or weight_raw is None or str(cost_raw).strip() == "" or str(weight_raw).strip() == "":
            raise ValueError("请提供已算好的报价($)，或提供产品成本(CNY)与产品重量以便自动套用报价表计算")
        base_cost = _finite_float(cost_raw, "成本")
        cost_cny = round(base_cost + domestic_shipping_cny, 2)
        if domestic_shipping_cny > 0:
            source_cost_cny = round(base_cost, 2)
        calc = calculate_quote(
            cost_cny=cost_cny,
            weight_value=_finite_float(weight_raw, "重量"),
            weight_unit=weight_unit,
            exchange_rate=exchange_rate,
            margin_pct=margin_pct,
            country=country,
            preference=preference,
        )
        rec = calc["recommended"]
        inp = calc["input"]
        quote_usd = rec["quote_usd"]
        freight_cny = rec["freight_cny"]
        profit_cny = rec["profit_cny"]
        channel = rec["channel"]
        logistics_attr = rec["logistics_attr"]
        weight_g = inp["weight_g"]
        weight_kg = inp["weight_kg"]
        country = inp["country"]
        quote_source = "auto_calculated"

    return {
        "client_name": client_name,
        "url": url,
        "platform": detect_platform(url),
        "country": country,
        "exchange_rate": exchange_rate,
        "margin_pct": margin_pct,
        "cost_cny": cost_cny,
        "source_cost_cny": source_cost_cny,
        "domestic_shipping_cny": domestic_shipping_cny,
        "weight_g": weight_g,
        "weight_kg": weight_kg,
        "preference": preference,
        "quote_usd": quote_usd,
        "freight_cny": freight_cny,
        "profit_cny": profit_cny,
        "channel": channel,
        "logistics_attr": logistics_attr,
        "quote_source": quote_source,
        "shipping_template": shipping_template,
        "category": category,
        "note": note,
    }


@web.middleware
async def security_headers_middleware(request: web.Request, handler):
    if HUB_ACCESS_TOKEN and request.path.startswith("/api/"):
        auth_hdr = request.headers.get("Authorization", "")
        if auth_hdr != f"Bearer {HUB_ACCESS_TOKEN}":
            return json_utf8({"error": "未授权访问，请配置正确的访问令牌"}, status=401)

    resp = await handler(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if resp.content_type == "text/html":
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'self'"
        )
    return resp


# AppKey instances to avoid aiohttp NotAppKeyWarning
KEY_STORE = web.AppKey("store", TaskStore)
KEY_WORKER_FN = web.AppKey("worker_fn", object)
KEY_PORT = web.AppKey("port", int)
KEY_HEADLESS_MABANG = web.AppKey("headless_mabang", bool)
KEY_HEADLESS_AK = web.AppKey("headless_ak", bool)
KEY_TASK_QUEUE = web.AppKey("task_queue", asyncio.Queue)
KEY_SSE_SUBS = web.AppKey("sse_subscribers", set)
KEY_WORKER_TASKS = web.AppKey("worker_tasks", list)
KEY_RUNTIME = web.AppKey("runtime", dict)
KEY_MAX_WORKERS = web.AppKey("max_workers", int)

NON_RETRYABLE_KEYWORDS = ("请在 .env 中设置", "验证码", "滑块", "风控")


def is_auto_retryable_error(err_msg: str) -> bool:
    """Return True for transient timeout/network/DOM glitches that should auto-retry once."""
    low = (err_msg or "").lower()
    return not any(k in low for k in NON_RETRYABLE_KEYWORDS)


def create_app(
    store: Optional[TaskStore] = None,
    worker_fn: Optional[Callable[..., Awaitable[Dict[str, Any]]]] = None,
    port: int = 8888,
    headless_mabang: bool = True,
    headless_ak: bool = True,
    data_dir: Optional[str] = None,
    sync_dist_on_startup: Optional[bool] = None,
    max_workers: Optional[int] = None,
    allow_private_image_urls: bool = False,
) -> web.Application:
    load_local_env()
    resolved_data_dir = (
        data_dir
        or (os.path.dirname(os.path.abspath(store.db_path)) if store is not None else DATA_DIR)
    )
    uploads_dir = os.path.join(resolved_data_dir, "uploads")
    quotes_out_dir = os.path.join(resolved_data_dir, "quotes")
    thumbnails_dir = os.path.join(resolved_data_dir, "thumbnails")
    os.makedirs(resolved_data_dir, exist_ok=True)
    os.makedirs(uploads_dir, exist_ok=True)
    os.makedirs(quotes_out_dir, exist_ok=True)
    os.makedirs(thumbnails_dir, exist_ok=True)

    should_sync_dist = (port > 0) if sync_dist_on_startup is None else bool(sync_dist_on_startup)
    if max_workers is not None:
        worker_count = max(1, min(int(max_workers), 3))
    else:
        try:
            worker_count = max(1, min(int(os.getenv("MAX_CONCURRENT_WORKERS", "3")), 3))
        except ValueError:
            worker_count = 3

    app = web.Application(
        middlewares=[security_headers_middleware],
        client_max_size=12 * 1024 * 1024,
    )
    task_store = store or TaskStore()
    pipeline_runner = worker_fn or execute_mabang_pipeline

    app[KEY_STORE] = task_store
    app[KEY_WORKER_FN] = pipeline_runner
    app[KEY_PORT] = port
    app[KEY_HEADLESS_MABANG] = headless_mabang
    app[KEY_HEADLESS_AK] = headless_ak
    app[KEY_MAX_WORKERS] = worker_count
    app[KEY_TASK_QUEUE] = asyncio.Queue()
    app[KEY_SSE_SUBS] = set()
    app[KEY_WORKER_TASKS] = []
    app[KEY_RUNTIME] = {
        "shutting_down": False,
        "active_runners": {},
        "cancelled_ids": set(),
        "auto_retry_counts": {},
    }

    async def broadcast_event(event_kind: str, task: Dict[str, Any]) -> None:
        subs: Set[asyncio.Queue] = app[KEY_SSE_SUBS]
        payload = json.dumps({"event": event_kind, "task": task}, ensure_ascii=False)
        stale = []
        for q in list(subs):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                stale.append(q)
        for q in stale:
            subs.discard(q)

    async def _requeue_later(task_id: str, delay_s: float = 3.0) -> None:
        await asyncio.sleep(delay_s)
        runtime = app[KEY_RUNTIME]
        if not runtime["shutting_down"] and task_id not in runtime["cancelled_ids"]:
            await app[KEY_TASK_QUEUE].put(task_id)

    async def _apply_task_metadata(task_id: str, img_url: str = "", title: str = "", emit_sse: bool = True) -> Optional[Dict[str, Any]]:
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return None
        cur = task_store.get_task(task_id)
        if not cur:
            return None
        clean_img = normalize_product_image_url(img_url)
        clean_title = str(title or "").strip()[:300]
        updates: Dict[str, Any] = {}
        if clean_img and clean_img != (cur.get("product_image") or ""):
            updates["product_image"] = clean_img
        if clean_title and clean_title != (cur.get("product_title") or ""):
            updates["product_title"] = clean_title
        cur_thumb = os.path.basename(str(cur.get("thumbnail_file") or "").strip())
        cur_thumb_exists = bool(
            cur_thumb and os.path.exists(safe_path_inside(thumbnails_dir, os.path.join(thumbnails_dir, cur_thumb)))
        )
        if clean_img and (not cur_thumb_exists or clean_img != (cur.get("product_image") or "")):
            dl = await download_safe_image_bytes(clean_img, allow_private_urls=allow_private_image_urls)
            if dl is not None:
                raw_bytes, ext = dl
                fname = f"{task_id}{ext}"
                out_path = safe_path_inside(thumbnails_dir, os.path.join(thumbnails_dir, fname))
                with open(out_path, "wb") as f_out:
                    f_out.write(raw_bytes)
                updates["thumbnail_file"] = fname
            else:
                print(f"[Mac-Terminal] [WARN] 任务 [{task_id}] 1688 首图缓存失败: {clean_img}")
        if not updates:
            return cur
        updated = task_store.update_task(task_id, **updates)
        if updated and emit_sse:
            await broadcast_event("progress", updated)
        return updated

    async def _create_and_enqueue_task(prepared: Dict[str, Any]) -> Dict[str, Any]:
        cached = task_store.find_cached_thumbnail_for_source(
            prepared["url"],
            extract_source_item_id(prepared["url"]),
        )
        task = task_store.create_task(prepared)
        if cached and cached.get("thumbnail_file"):
            try:
                src_path = safe_path_inside(thumbnails_dir, os.path.join(thumbnails_dir, cached["thumbnail_file"]))
                if os.path.exists(src_path):
                    ext = os.path.splitext(cached["thumbnail_file"])[1] or ".jpg"
                    if ext not in _THUMB_EXT_CONTENT_TYPES:
                        ext = ".jpg"
                    new_fname = f"{task['task_id']}{ext}"
                    dst_path = safe_path_inside(thumbnails_dir, os.path.join(thumbnails_dir, new_fname))
                    shutil.copyfile(src_path, dst_path)
                    updated = task_store.update_task(
                        task["task_id"],
                        thumbnail_file=new_fname,
                        product_image=cached.get("product_image") or "",
                        product_title=cached.get("product_title") or "",
                    )
                    if updated:
                        task = updated
            except Exception:
                pass
        await app[KEY_TASK_QUEUE].put(task["task_id"])
        await broadcast_event("created", task)
        return task

    async def background_worker(worker_slot: int) -> None:
        queue: asyncio.Queue = app[KEY_TASK_QUEUE]
        runtime = app[KEY_RUNTIME]
        active_runners: Dict[str, asyncio.Task] = runtime["active_runners"]
        cancelled_ids: Set[str] = runtime["cancelled_ids"]
        retry_counts: Dict[str, int] = runtime["auto_retry_counts"]
        print(f"[Mac-Terminal] 并发采集工位 #{worker_slot + 1} 已就绪，等待队列任务...")
        while True:
            task_id = await queue.get()
            runner_task: Optional[asyncio.Task] = None
            scheduled_auto_retry = False
            try:
                task = task_store.get_task(task_id)
                if not task or task["status"] in ("SUCCESS", "CANCELLED", "WAITING_CONFIRM") or task_id in cancelled_ids:
                    cancelled_ids.discard(task_id)
                    continue

                attempt_num = retry_counts.get(task_id, 0) + 1
                start_msg = (
                    f"[工位#{worker_slot + 1}] 正在启动浏览器执行采集..."
                    if attempt_num == 1
                    else f"[工位#{worker_slot + 1}] 正在自动重试第 {attempt_num} 次..."
                )
                task = task_store.update_task(
                    task_id,
                    status="PROCESSING",
                    stage_message=start_msg,
                    error=None,
                )
                if task:
                    await broadcast_event("progress", task)
                quote_disp = f"${task['quote_usd']}" if float(task.get("quote_usd") or 0) > 0 else f"待取1688价(+¥{task.get('domestic_shipping_cny', 0):g})"
                print(f"\n[Mac-Terminal] >>> [工位#{worker_slot + 1}] 开始处理 [{task_id}] 来源:{task['client_name']} 报价:{quote_disp} URL:{task['url']}")

                async def on_progress(stage: str, msg: str) -> None:
                    if task_id in cancelled_ids:
                        return
                    updated = task_store.update_task(task_id, stage_message=f"[工位#{worker_slot + 1}][{stage}] {msg}")
                    if updated:
                        await broadcast_event("progress", updated)

                async def on_metadata(meta: Dict[str, Any]) -> None:
                    if task_id in cancelled_ids or not isinstance(meta, dict):
                        return
                    await _apply_task_metadata(
                        task_id,
                        img_url=str(meta.get("product_image") or ""),
                        title=str(meta.get("product_title") or ""),
                        emit_sse=True,
                    )

                async def on_source_cost(source_price_cny: float) -> Optional[float]:
                    if task_id in cancelled_ids:
                        return None
                    cur_t = task_store.get_task(task_id) or task
                    if cur_t.get("weight_g") is None:
                        return None
                    src_cost = round(float(source_price_cny), 2)
                    if not math.isfinite(src_cost) or src_cost <= 0:
                        return None
                    express_fee = round(float(cur_t.get("domestic_shipping_cny") or 0.0), 2)
                    total_cost = round(src_cost + express_fee, 2)
                    calc = calculate_quote(
                        cost_cny=total_cost,
                        weight_value=float(cur_t["weight_g"]),
                        weight_unit="g",
                        exchange_rate=float(cur_t.get("exchange_rate") or 6.66),
                        margin_pct=float(cur_t.get("margin_pct") if cur_t.get("margin_pct") is not None else 20.0),
                        country=str(cur_t.get("country") or "巴西"),
                        preference=str(cur_t.get("preference") or "Aliexpress 普货"),
                    )
                    rec = calc["recommended"]
                    fee_txt = f" + 快递 ¥{express_fee:g}" if express_fee > 0 else ""
                    updated = task_store.update_task(
                        task_id,
                        source_cost_cny=src_cost,
                        cost_cny=total_cost,
                        quote_usd=rec["quote_usd"],
                        freight_cny=rec["freight_cny"],
                        profit_cny=rec["profit_cny"],
                        channel=rec["channel"],
                        logistics_attr=rec["logistics_attr"],
                        quote_source="auto_1688_calculated",
                        stage_message=f"[工位#{worker_slot + 1}][PRICE] 1688 进货价 ¥{src_cost:g}{fee_txt} → 报价 ${rec['quote_usd']:.2f}",
                    )
                    if updated:
                        await broadcast_event("progress", updated)
                    print(f"[Mac-Terminal] [PRICE] [工位#{worker_slot + 1}] 任务 [{task_id}] 1688原价 ¥{src_cost:g}{fee_txt} = ¥{total_cost:g} → 售价 ${rec['quote_usd']:.2f} ({rec['channel']})")
                    return float(rec["quote_usd"])

                latest_variant_data: Dict[str, Any] = {}

                async def on_variant_costs(entries: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
                    if task_id in cancelled_ids or not entries:
                        return None
                    cur_t = task_store.get_task(task_id) or task
                    if cur_t.get("weight_g") is None:
                        return None
                    express_fee = round(float(cur_t.get("domestic_shipping_cny") or 0.0), 2)
                    weight_val = float(cur_t["weight_g"])
                    ex_rate = float(cur_t.get("exchange_rate") or 6.66)
                    m_pct = float(cur_t.get("margin_pct") if cur_t.get("margin_pct") is not None else 20.0)
                    ctry = str(cur_t.get("country") or "巴西")
                    pref = str(cur_t.get("preference") or "Aliexpress 普货")

                    calc_cache: Dict[float, Dict[str, Any]] = {}
                    variant_quotes: List[Dict[str, Any]] = []
                    for ent in entries:
                        if not isinstance(ent, dict):
                            continue
                        try:
                            src_c = round(float(ent.get("cost_cny") or 0.0), 2)
                        except (TypeError, ValueError):
                            continue
                        if not math.isfinite(src_c) or src_c <= 0:
                            continue
                        if src_c not in calc_cache:
                            total_c = round(src_c + express_fee, 2)
                            calc_cache[src_c] = calculate_quote(
                                cost_cny=total_c,
                                weight_value=weight_val,
                                weight_unit="g",
                                exchange_rate=ex_rate,
                                margin_pct=m_pct,
                                country=ctry,
                                preference=pref,
                            )
                        rec = calc_cache[src_c]["recommended"]
                        variant_quotes.append(
                            {
                                "sku": str(ent.get("sku") or "").strip(),
                                "attrs": [str(a).strip() for a in (ent.get("attrs") or []) if str(a).strip()],
                                "cost_cny": src_c,
                                "total_cost_cny": round(src_c + express_fee, 2),
                                "quote_usd": round(float(rec["quote_usd"]), 2),
                                "freight_cny": round(float(rec["freight_cny"]), 2),
                                "profit_cny": round(float(rec["profit_cny"]), 2),
                                "channel": str(rec["channel"]),
                                "logistics_attr": str(rec["logistics_attr"]),
                            }
                        )
                    if not variant_quotes:
                        return None

                    min_cost = min(v["cost_cny"] for v in variant_quotes)
                    max_cost = max(v["cost_cny"] for v in variant_quotes)
                    min_usd = min(v["quote_usd"] for v in variant_quotes)
                    max_usd = max(v["quote_usd"] for v in variant_quotes)
                    distinct_usd_count = len({f"{v['quote_usd']:.2f}" for v in variant_quotes})
                    min_rec = calc_cache[min_cost]["recommended"]
                    fee_txt = f" + 快递 ¥{express_fee:g}" if express_fee > 0 else ""

                    variant_price_range = {
                        "min_cost_cny": min_cost,
                        "max_cost_cny": max_cost,
                        "min_usd": min_usd,
                        "max_usd": max_usd,
                        "distinct_count": distinct_usd_count,
                        "variant_count": len(variant_quotes),
                    }
                    latest_variant_data["variant_quotes"] = variant_quotes
                    latest_variant_data["variant_price_range"] = variant_price_range

                    merged_preview = dict(cur_t.get("result") or {}) if isinstance(cur_t.get("result"), dict) else {}
                    merged_preview["variant_quotes"] = variant_quotes
                    merged_preview["variant_price_range"] = variant_price_range

                    if distinct_usd_count > 1:
                        stage_msg = (
                            f"[工位#{worker_slot + 1}][PRICE] 1688 多规格分价 "
                            f"(¥{min_cost:g}~¥{max_cost:g}{fee_txt}，{len(variant_quotes)} 规格/{distinct_usd_count} 档) "
                            f"→ ${min_usd:.2f}~${max_usd:.2f}"
                        )
                    else:
                        stage_msg = (
                            f"[工位#{worker_slot + 1}][PRICE] 1688 进货价 ¥{min_cost:g}{fee_txt} "
                            f"→ 报价 ${min_usd:.2f}"
                        )

                    updated = task_store.update_task(
                        task_id,
                        source_cost_cny=min_cost,
                        cost_cny=round(min_cost + express_fee, 2),
                        quote_usd=min_usd,
                        freight_cny=min_rec["freight_cny"],
                        profit_cny=min_rec["profit_cny"],
                        channel=min_rec["channel"],
                        logistics_attr=min_rec["logistics_attr"],
                        quote_source="auto_1688_calculated",
                        result_json=json.dumps(merged_preview, ensure_ascii=False),
                        stage_message=stage_msg,
                    )
                    if updated:
                        await broadcast_event("progress", updated)
                    print(
                        f"[Mac-Terminal] [PRICE] [工位#{worker_slot + 1}] 任务 [{task_id}] "
                        f"多规格算价: {len(variant_quotes)} 规格/{distinct_usd_count} 档 "
                        f"¥{min_cost:g}~¥{max_cost:g}{fee_txt} → ${min_usd:.2f}~${max_usd:.2f} ({min_rec['channel']})"
                    )
                    return {
                        "variant_quotes": variant_quotes,
                        "min_cost": min_cost,
                        "max_cost": max_cost,
                        "min_usd": min_usd,
                        "max_usd": max_usd,
                        "distinct_usd_count": distinct_usd_count,
                        "fallback_usd": max_usd,
                    }

                existing_res = task.get("result") if isinstance(task.get("result"), dict) else {}
                is_stage2_resume = bool(
                    existing_res.get("confirmed_ready")
                    and isinstance(existing_res.get("mabang_snapshot"), dict)
                    and existing_res["mabang_snapshot"].get("main_sku")
                )
                stop_before_ak = (not is_stage2_resume) and (task.get("quote_source") == "auto_1688_confirm_pending")
                auto_fetch_cost = (not is_stage2_resume) and (
                    task.get("quote_source") in ("auto_1688_pending", "auto_1688_calculated", "auto_1688_confirm_pending")
                    or (float(task.get("quote_usd") or 0) <= 0 and task.get("cost_cny") is None)
                )
                runner_kwargs: Dict[str, Any] = {
                    "target_url": task["url"],
                    "quote_usd": float(task.get("quote_usd") or 0.0),
                    "shipping_template": task.get("shipping_template") or "普货 包邮",
                    "category": task.get("category") or "自动判断",
                    "headless_mabang": app[KEY_HEADLESS_MABANG],
                    "headless_ak": app[KEY_HEADLESS_AK],
                    "on_progress": on_progress,
                }
                try:
                    sig = inspect.signature(pipeline_runner)
                    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                    if "task_id" in sig.parameters or has_var_kw:
                        runner_kwargs["task_id"] = task_id
                    if "worker_slot" in sig.parameters or has_var_kw:
                        runner_kwargs["worker_slot"] = worker_slot
                    if "weight_g" in sig.parameters or has_var_kw:
                        runner_kwargs["weight_g"] = float(task["weight_g"]) if task.get("weight_g") is not None else None
                    if "auto_fetch_cost" in sig.parameters or has_var_kw:
                        runner_kwargs["auto_fetch_cost"] = auto_fetch_cost
                    if "stop_before_ak" in sig.parameters or has_var_kw:
                        runner_kwargs["stop_before_ak"] = stop_before_ak
                    if is_stage2_resume and ("resume_mabang_result" in sig.parameters or has_var_kw):
                        runner_kwargs["resume_mabang_result"] = existing_res["mabang_snapshot"]
                    if is_stage2_resume and ("confirmed_variants" in sig.parameters or has_var_kw):
                        runner_kwargs["confirmed_variants"] = existing_res.get("variant_quotes") or []
                    if "on_metadata" in sig.parameters or has_var_kw:
                        runner_kwargs["on_metadata"] = on_metadata
                    if "on_source_cost" in sig.parameters or has_var_kw:
                        runner_kwargs["on_source_cost"] = on_source_cost
                    if "on_variant_costs" in sig.parameters or has_var_kw:
                        runner_kwargs["on_variant_costs"] = on_variant_costs
                except Exception:
                    pass

                runner_task = asyncio.create_task(pipeline_runner(**runner_kwargs))
                active_runners[task_id] = runner_task
                result = await runner_task

                if task_id in cancelled_ids:
                    cancelled_task = task_store.update_task(
                        task_id,
                        status="CANCELLED",
                        stage_message="已手动取消任务",
                        error=None,
                    )
                    if cancelled_task:
                        await broadcast_event("cancelled", cancelled_task)
                    continue

                # Save product cover image thumbnail if returned in final result
                ak_res = result.get("ak_result") or {}
                final_img = str(result.get("product_image") or ak_res.get("product_image") or "")
                final_title = str(result.get("product_title") or "")
                if final_img or final_title:
                    meta_task = await _apply_task_metadata(task_id, img_url=final_img, title=final_title, emit_sse=False)
                    if meta_task:
                        task = meta_task

                # Stage 1 pause: release worker slot cleanly and wait for user to confirm per-variant weights & prices
                if result.get("status") == "WAITING_CONFIRM":
                    pending_vars = result.get("pending_variants") or []
                    pos_costs = [float(v["cost_cny"]) for v in pending_vars if isinstance(v, dict) and float(v.get("cost_cny") or 0) > 0]
                    min_src_c = min(pos_costs) if pos_costs else result.get("source_cost_cny")
                    retry_counts.pop(task_id, None)
                    waiting_task = task_store.update_task(
                        task_id,
                        status="WAITING_CONFIRM",
                        main_sku=result.get("main_sku") or "",
                        translated_title=result.get("translated_title") or "",
                        source_cost_cny=min_src_c,
                        result_json=json.dumps(result, ensure_ascii=False),
                        stage_message=f"马帮采集完成（共 {len(pending_vars)} 个规格），请点击「确认重价」填重量并上架",
                        error=None,
                    )
                    if waiting_task:
                        await broadcast_event("waiting_confirm", waiting_task)
                        print(f"[Mac-Terminal] [WAIT_CONFIRM] [工位#{worker_slot + 1}] 任务 [{task_id}] SKU={waiting_task.get('main_sku')} 共 {len(pending_vars)} 规格，等待确认重量与价格")
                    continue

                # Refresh task after any on_source_cost / on_variant_costs / on_metadata updates before exporting quote workbook
                if latest_variant_data:
                    if not result.get("variant_quotes"):
                        result["variant_quotes"] = latest_variant_data["variant_quotes"]
                    if not result.get("variant_price_range"):
                        result["variant_price_range"] = latest_variant_data["variant_price_range"]
                if auto_fetch_cost and result.get("source_cost_cny") is not None:
                    cur_check = task_store.get_task(task_id) or task
                    if float(cur_check.get("quote_usd") or 0) <= 0:
                        await on_source_cost(float(result["source_cost_cny"]))
                task = task_store.get_task(task_id) or task

                # Save filled quote workbook (.xlsx)
                prelim_task = dict(task)
                prelim_task["main_sku"] = result.get("main_sku")
                prelim_task["translated_title"] = result.get("translated_title")
                prelim_task["ak_product_id"] = ak_res.get("product_id")
                prelim_task["ak_frontend_url"] = ak_res.get("frontend_url") or ak_res.get("direct_product_url")
                prelim_task["ak_direct_url"] = ak_res.get("direct_product_url")

                quote_file = safe_path_inside(quotes_out_dir, os.path.join(quotes_out_dir, f"{task_id}.xlsx"))
                export_task_quote_xlsx(prelim_task, quote_file)

                retry_counts.pop(task_id, None)
                completed_task = task_store.mark_completed(task_id, result, quote_xlsx_path=quote_file)
                if completed_task:
                    await broadcast_event("completed", completed_task)
                    ak_url = completed_task.get("ak_frontend_url") or completed_task.get("ak_direct_url")
                    print(f"[Mac-Terminal] [OK] [工位#{worker_slot + 1}] 任务完成 [{task_id}] SKU={completed_task.get('main_sku')} AK链接={ak_url}")

            except asyncio.CancelledError:
                if runner_task is not None and not runner_task.done():
                    runner_task.cancel()
                    try:
                        await runner_task
                    except BaseException:
                        pass
                if not runtime["shutting_down"] and task_id in cancelled_ids:
                    cancelled_ids.discard(task_id)
                    retry_counts.pop(task_id, None)
                    print(f"[Mac-Terminal] [CANCELLED] 任务 [{task_id}] 已手动取消")
                    cancelled_task = task_store.update_task(
                        task_id,
                        status="CANCELLED",
                        stage_message="已手动取消任务",
                        error=None,
                    )
                    if cancelled_task:
                        await broadcast_event("cancelled", cancelled_task)
                    continue
                raise
            except Exception as exc:
                if task_id in cancelled_ids:
                    cancelled_ids.discard(task_id)
                    retry_counts.pop(task_id, None)
                    cancelled_task = task_store.update_task(
                        task_id,
                        status="CANCELLED",
                        stage_message="已手动取消任务",
                        error=None,
                    )
                    if cancelled_task:
                        await broadcast_event("cancelled", cancelled_task)
                    continue

                err_msg = format_user_error(exc)
                cur_retries = retry_counts.get(task_id, 0)
                if cur_retries < 1 and is_auto_retryable_error(err_msg):
                    retry_counts[task_id] = cur_retries + 1
                    scheduled_auto_retry = True
                    print(f"[Mac-Terminal] [AUTO-RETRY] [工位#{worker_slot + 1}] 任务 [{task_id}] 首次异常({err_msg})，3秒后自动重试一次...")
                    requeued = task_store.update_task(
                        task_id,
                        status="QUEUED",
                        stage_message="首次执行遇到卡顿，系统自动重试一次 (第 2/2 次)...",
                        error=None,
                    )
                    if requeued:
                        await broadcast_event("progress", requeued)
                    asyncio.create_task(_requeue_later(task_id, delay_s=1.0 if port == 0 else 3.0))
                    continue

                retry_counts.pop(task_id, None)
                print(f"[Mac-Terminal] [ERR] 任务 [{task_id}] 异常: {err_msg}")
                failed_task = task_store.update_task(
                    task_id,
                    status="FAILED",
                    stage_message="执行失败，可点击重试",
                    error=err_msg,
                )
                if failed_task:
                    await broadcast_event("failed", failed_task)
            finally:
                active_runners.pop(task_id, None)
                if not scheduled_auto_retry:
                    cancelled_ids.discard(task_id)
                queue.task_done()

    async def on_startup(the_app: web.Application) -> None:
        # Restore pending tasks from SQLite
        for pending in task_store.list_pending_tasks():
            await the_app[KEY_TASK_QUEUE].put(pending["task_id"])
        # Pre-generate dist_client files & zip using primary LAN IP (never overwrite with port 0 during tests)
        if should_sync_dist and the_app[KEY_PORT] > 0:
            primary_ip = detect_lan_ips()[0]
            try:
                sync_dist_client_dir(f"http://{primary_ip}:{the_app[KEY_PORT]}")
            except Exception as e:
                print(f"[!] 初始化 Windows 分发包提示: {e}")
        the_app[KEY_WORKER_TASKS].extend(
            asyncio.create_task(background_worker(slot)) for slot in range(the_app[KEY_MAX_WORKERS])
        )

    async def on_shutdown(the_app: web.Application) -> None:
        the_app[KEY_RUNTIME]["shutting_down"] = True
        for wt in list(the_app[KEY_WORKER_TASKS]):
            wt.cancel()
            try:
                await wt
            except asyncio.CancelledError:
                pass
        for q in list(the_app[KEY_SSE_SUBS]):
            try:
                q.put_nowait(None)
            except Exception:
                pass

    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)

    # ---------------- Route Handlers ----------------
    async def handle_favicon(_request: web.Request) -> web.Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="#1d4ed8">'
            '<rect width="24" height="24" rx="5"/>'
            '<path d="M12 4L4 8l8 4 8-4-8-4zm-8 8l8 4 8-4M4 16l8 4 8-4" '
            'stroke="#fff" stroke-width="1.8" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
            "</svg>"
        )
        return web.Response(text=svg, content_type="image/svg+xml", charset="utf-8")

    async def handle_index(_request: web.Request) -> web.Response:
        index_path = safe_path_inside(WEB_DIR, os.path.join(WEB_DIR, "index.html"))
        with open(index_path, "r", encoding="utf-8") as f:
            html = f.read()
        return web.Response(text=html, content_type="text/html", charset="utf-8")

    async def handle_info(request: web.Request) -> web.Response:
        load_local_env()
        ips = detect_lan_ips()
        effective_port = app[KEY_PORT]
        if not effective_port and request.host and ":" in request.host:
            try:
                effective_port = int(request.host.rsplit(":", 1)[1])
            except ValueError:
                effective_port = 8888
        lan_urls = [f"http://{ip}:{effective_port or 8888}" for ip in ips]
        table = load_rate_table()
        return json_utf8({
            "service": "mac-central-collection-hub",
            "hostname": socket.gethostname(),
            "lan_ips": ips,
            "lan_urls": lan_urls,
            "port": effective_port or 8888,
            "template_name": os.path.basename(DEFAULT_TEMPLATE_PATH),
            "countries": table["countries"],
            "sse_clients": len(app[KEY_SSE_SUBS]),
            "request_host": request.host,
            "mabang_configured": bool(os.getenv("MABANG_COLLECT_URL", "").strip()),
            "ak_configured": bool(os.getenv("AK_USERNAME", "").strip() and os.getenv("AK_PASSWORD", "").strip()),
            "ak_frontend_configured": bool(os.getenv("AK_FRONTEND_EMAIL", "").strip() and os.getenv("AK_FRONTEND_PASSWORD", "").strip()),
            "max_concurrent_workers": app[KEY_MAX_WORKERS],
            "default_preference": "Aliexpress 普货",
            "shipping_templates": AK_SHIPPING_TEMPLATES,
            "category_presets": AK_CATEGORY_PRESETS,
        })

    async def handle_quote_config(_request: web.Request) -> web.Response:
        table = load_rate_table()
        return json_utf8({
            "defaults": table["defaults"],
            "countries": table["countries"],
            "channels": table["channels"],
            "max_weight_g": table["max_weight_g"],
        })

    async def handle_quote_calculate(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            result = calculate_quote(
                cost_cny=_finite_float(body["cost_cny"], "成本"),
                weight_value=_finite_float(body["weight_value"], "重量"),
                weight_unit=str(body.get("weight_unit") or "g"),
                exchange_rate=_finite_float(body.get("exchange_rate") if body.get("exchange_rate") is not None else 6.66, "汇率"),
                margin_pct=_finite_float(body["margin_pct"] if body.get("margin_pct") is not None else 20.0, "利润率"),
                country=str(body.get("country") or "巴西"),
                preference=str(body.get("preference") or "Aliexpress 普货"),
            )
            return json_utf8(result)
        except KeyError as e:
            return json_utf8({"error": f"缺少必填参数: {e}"}, status=400)
        except Exception as e:
            return json_utf8({"error": str(e)}, status=400)

    async def handle_quote_calculate_batch(request: web.Request) -> web.Response:
        """Batch quote preview for the per-variant weight/price confirmation modal (1 round-trip)."""
        try:
            body = await request.json()
            items = body.get("items")
            if not isinstance(items, list):
                return json_utf8({"error": "items 必须是数组"}, status=400)
            ex_rate = _finite_float(body.get("exchange_rate") if body.get("exchange_rate") is not None else 6.66, "汇率")
            m_pct = _finite_float(body["margin_pct"] if body.get("margin_pct") is not None else 20.0, "利润率")
            ctry = str(body.get("country") or "巴西")
            pref = str(body.get("preference") or "Aliexpress 普货")
            max_g = float(load_rate_table().get("max_weight_g") or 2000.0)
            results: List[Dict[str, Any]] = []
            batch_cache: Dict[Tuple[float, float], Dict[str, Any]] = {}
            for it in items[:2000]:
                if not isinstance(it, dict):
                    results.append({"ok": False, "error": "无效条目"})
                    continue
                try:
                    c_val = round(_finite_float(it.get("cost_cny"), "成本"), 4)
                    w_val = round(_finite_float(it.get("weight_g"), "重量"), 4)
                    if c_val < 0 or w_val <= 0:
                        raise ValueError("成本须 ≥ 0 且重量须 > 0")
                    cache_key = (c_val, w_val)
                    if cache_key not in batch_cache:
                        calc = calculate_quote(
                            cost_cny=c_val,
                            weight_value=w_val,
                            weight_unit="g",
                            exchange_rate=ex_rate,
                            margin_pct=m_pct,
                            country=ctry,
                            preference=pref,
                        )
                        rec = calc["recommended"]
                        batch_cache[cache_key] = {
                            "ok": True,
                            "quote_usd": round(float(rec["quote_usd"]), 2),
                            "freight_cny": round(float(rec["freight_cny"]), 2),
                            "profit_cny": round(float(rec["profit_cny"]), 2),
                            "channel": rec["channel"],
                            "logistics_attr": rec["logistics_attr"],
                        }
                    results.append(dict(batch_cache[cache_key]))
                except Exception as exc:
                    overweight = False
                    try:
                        overweight = float(it.get("weight_g") or 0) > max_g
                    except (TypeError, ValueError):
                        pass
                    results.append({"ok": False, "overweight": overweight, "error": str(exc)})
            return json_utf8({"results": results, "max_weight_g": max_g})
        except Exception as e:
            return json_utf8({"error": str(e)}, status=400)

    async def handle_export_preview_xlsx(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            direct_quote = body.get("quote_usd")
            if direct_quote is not None and str(direct_quote).strip() != "":
                q_usd = round(_finite_float(direct_quote, "报价($)"), 2)
                if q_usd <= 0:
                    raise ValueError("报价($)必须大于 0")
                task_stub: Dict[str, Any] = {
                    "task_id": "PREVIEW",
                    "url": str(body.get("url") or "").strip(),
                    "country": str(body.get("country") or "巴西").strip() or "巴西",
                    "exchange_rate": _finite_float(body.get("exchange_rate") if body.get("exchange_rate") is not None else 6.66, "汇率"),
                    "margin_pct": _finite_float(body["margin_pct"] if body.get("margin_pct") is not None else 20.0, "利润率"),
                    "quote_usd": q_usd,
                    "channel": "已算好报价",
                    "logistics_attr": str(body.get("preference") or "普货"),
                    "quote_source": "direct_quote",
                }
            else:
                calc = calculate_quote(
                    cost_cny=_finite_float(body["cost_cny"], "成本"),
                    weight_value=_finite_float(body["weight_value"], "重量"),
                    weight_unit=str(body.get("weight_unit") or "g"),
                    exchange_rate=_finite_float(body.get("exchange_rate") if body.get("exchange_rate") is not None else 6.66, "汇率"),
                    margin_pct=_finite_float(body["margin_pct"] if body.get("margin_pct") is not None else 20.0, "利润率"),
                    country=str(body.get("country") or "巴西"),
                    preference=str(body.get("preference") or "Aliexpress 普货"),
                )
                rec = calc["recommended"]
                inp = calc["input"]
                task_stub = {
                    "task_id": "PREVIEW",
                    "url": str(body.get("url") or "").strip(),
                    "country": inp["country"],
                    "exchange_rate": inp["exchange_rate"],
                    "margin_pct": inp["margin_pct"],
                    "cost_cny": inp["cost_cny"],
                    "weight_g": inp["weight_g"],
                    "weight_kg": inp["weight_kg"],
                    "preference": inp["preference"],
                    "quote_usd": rec["quote_usd"],
                    "freight_cny": rec["freight_cny"],
                    "profit_cny": rec["profit_cny"],
                    "channel": rec["channel"],
                    "logistics_attr": rec["logistics_attr"],
                    "quote_source": "auto_calculated",
                }
            xlsx_bytes = export_task_quote_xlsx_bytes(task_stub)
            return web.Response(
                body=xlsx_bytes,
                headers={
                    "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "Content-Disposition": content_disposition_utf8("自动填充报价单_新报价表.xlsx"),
                },
            )
        except KeyError as e:
            return json_utf8({"error": f"缺少必填参数: {e}"}, status=400)
        except Exception as e:
            return json_utf8({"error": str(e)}, status=400)

    async def handle_parse_file(request: web.Request) -> web.Response:
        try:
            reader = await request.multipart()
            file_bytes = None
            raw_filename = ""
            original_filename = ""
            fallback_url = ""
            preference = "Aliexpress 普货"
            shipping_template = "普货 包邮"
            category = "自动判断"
            while True:
                part = await reader.next()
                if part is None:
                    break
                if part.name == "fallback_url":
                    fallback_url = (await part.text(encoding="utf-8")).strip()
                elif part.name == "original_filename":
                    original_filename = (await part.text(encoding="utf-8")).strip()
                elif part.name == "preference":
                    preference = (await part.text(encoding="utf-8")).strip() or preference
                elif part.name == "shipping_template":
                    shipping_template = (await part.text(encoding="utf-8")).strip() or shipping_template
                elif part.name == "category":
                    category = (await part.text(encoding="utf-8")).strip() or category
                elif part.name == "file":
                    raw_filename = decode_mime_filename(part.filename)
                    chunks = bytearray()
                    while True:
                        chunk = await part.read_chunk(65536)
                        if not chunk:
                            break
                        chunks.extend(chunk)
                        if len(chunks) > MAX_UPLOAD_BYTES:
                            return json_utf8({"error": "上传文件超过 10MB 上限"}, status=400)
                    file_bytes = bytes(chunks)

            if file_bytes is None:
                return json_utf8({"error": "未检测到上传文件字段 'file'"}, status=400)

            final_filename = decode_mime_filename(original_filename or raw_filename)
            ext = os.path.splitext(final_filename)[1].lower()
            if ext not in ALLOWED_UPLOAD_EXTENSIONS:
                return json_utf8({"error": f"仅支持 .xlsm / .xlsx / .csv 文件（收到 {ext or final_filename}）"}, status=400)

            if fallback_url:
                fallback_url = validate_http_url(fallback_url)

            # Archive uploaded file safely outside web root with UUID name
            stored_name = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
            stored_path = safe_path_inside(uploads_dir, os.path.join(uploads_dir, stored_name))
            with open(stored_path, "wb") as f:
                f.write(file_bytes)

            parsed = parse_uploaded_file(
                final_filename,
                file_bytes,
                fallback_url=fallback_url,
                preference=preference,
                shipping_template=shipping_template,
                category=category,
            )
            return json_utf8(parsed)
        except Exception as e:
            return json_utf8({"error": str(e)}, status=400)

    async def handle_create_task(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            prepared = prepare_task_payload(body)
            task = await _create_and_enqueue_task(prepared)
            return json_utf8({"code": 200, "task": task}, status=200)
        except Exception as e:
            return json_utf8({"error": str(e)}, status=400)

    async def handle_create_batch(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            default_client = str(body.get("client_name") or "Win-Workstation").strip()
            raw_items = body.get("items")
            # PowerShell 5.1 ConvertTo-Json edge case: single-element array may arrive as dict
            if isinstance(raw_items, dict):
                raw_items = [raw_items]
            if not isinstance(raw_items, list) or len(raw_items) == 0:
                return json_utf8({"error": "批量列表 items 不能为空"}, status=400)

            # Validate all items upfront before creating any task (atomic all-or-nothing validation)
            prepared_list = [prepare_task_payload(raw_item, default_client=default_client) for raw_item in raw_items]

            created = [await _create_and_enqueue_task(prepared) for prepared in prepared_list]
            return json_utf8({"code": 200, "created": created})
        except Exception as e:
            return json_utf8({"error": str(e)}, status=400)

    async def handle_list_tasks(request: web.Request) -> web.Response:
        try:
            limit = max(1, min(int(request.query.get("limit", "200")), 500))
        except ValueError:
            limit = 200
        arch_q = (request.query.get("archived") or "").strip().lower()
        archived_filter: Optional[bool] = None
        if arch_q in ("1", "true", "yes"):
            archived_filter = True
        elif arch_q in ("0", "false", "no"):
            archived_filter = False
        return json_utf8(task_store.list_tasks(limit=limit, archived=archived_filter))

    async def handle_get_task(request: web.Request) -> web.Response:
        task_id = request.match_info["task_id"]
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "未找到任务"}, status=404)
        return json_utf8(task)

    async def handle_retry_task(request: web.Request) -> web.Response:
        task_id = request.match_info["task_id"]
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "未找到任务"}, status=404)
        if task["status"] == "PROCESSING":
            return json_utf8({"error": "任务正在执行中，无需重复提交"}, status=409)
        if task["status"] == "WAITING_CONFIRM":
            return json_utf8({"error": "该任务正在等待确认各规格重量与价格，请点击「确认重价」"}, status=409)
        app[KEY_RUNTIME]["cancelled_ids"].discard(task_id)
        app[KEY_RUNTIME]["auto_retry_counts"].pop(task_id, None)
        updated = task_store.requeue_task(task_id)
        await app[KEY_TASK_QUEUE].put(task_id)
        if updated:
            await broadcast_event("progress", updated)
        return json_utf8({"code": 200, "task": updated})

    async def handle_confirm_variants(request: web.Request) -> web.Response:
        """Accept user-confirmed per-variant weights & prices and resume directly to AK publishing."""
        task_id = os.path.basename(request.match_info["task_id"])
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return json_utf8({"error": "非法任务编号"}, status=400)
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "未找到任务"}, status=404)
        existing_res = task.get("result") if isinstance(task.get("result"), dict) else {}
        mabang_snap = existing_res.get("mabang_snapshot") if isinstance(existing_res.get("mabang_snapshot"), dict) else None
        if task["status"] not in ("WAITING_CONFIRM", "FAILED") or not mabang_snap or not mabang_snap.get("main_sku"):
            return json_utf8({"error": "当前任务不在待确认重价状态，无法提交规格重价"}, status=409)

        try:
            body = await request.json()
            raw_variants = body.get("variants")
            if not isinstance(raw_variants, list) or len(raw_variants) == 0:
                raise ValueError("请至少确认一个规格的重量与售价")

            express_fee = round(float(task.get("domestic_shipping_cny") or 0.0), 2)
            ex_rate = float(task.get("exchange_rate") or 6.66)
            m_pct = float(task.get("margin_pct") if task.get("margin_pct") is not None else 20.0)
            ctry = str(task.get("country") or "巴西")
            pref = str(task.get("preference") or "Aliexpress 普货")
            max_g = float(load_rate_table().get("max_weight_g") or 2000.0)

            confirmed: List[Dict[str, Any]] = []
            for idx, v in enumerate(raw_variants):
                if not isinstance(v, dict):
                    raise ValueError(f"第 {idx + 1} 行规格数据无效")
                sku = str(v.get("sku") or "").strip()
                attrs = [str(a).strip() for a in (v.get("attrs") or []) if str(a).strip()]
                attr_names = [str(a).strip() for a in (v.get("attr_names") or []) if str(a).strip()]
                label = " / ".join(attrs) or sku or f"第 {idx + 1} 行"

                cost_cny = round(_finite_float(v.get("cost_cny") if v.get("cost_cny") is not None else 0.0, f"{label} 进货价"), 2)
                if cost_cny < 0:
                    raise ValueError(f"{label} 进货价不能为负数")
                weight_g = round(_finite_float(v.get("weight_g"), f"{label} 重量(g)"), 2)
                if weight_g <= 0:
                    raise ValueError(f"{label} 重量(g)必须大于 0")
                total_cost = round(cost_cny + express_fee, 2)
                manual_price = bool(v.get("manual_price"))

                if manual_price:
                    q_usd = round(_finite_float(v.get("quote_usd"), f"{label} AK售价($)"), 2)
                    if q_usd <= 0:
                        raise ValueError(f"{label} 手动填写的 AK 售价($)必须大于 0")
                    freight_cny = None
                    profit_cny = None
                    ch_name = pref
                    log_attr = ""
                    if weight_g <= max_g:
                        try:
                            calc = calculate_quote(
                                cost_cny=total_cost,
                                weight_value=weight_g,
                                weight_unit="g",
                                exchange_rate=ex_rate,
                                margin_pct=m_pct,
                                country=ctry,
                                preference=pref,
                            )
                            rec = calc["recommended"]
                            freight_cny = round(float(rec["freight_cny"]), 2)
                            profit_cny = round(q_usd * 0.95 * ex_rate - total_cost - freight_cny, 2)
                            ch_name = str(rec["channel"])
                            log_attr = str(rec["logistics_attr"])
                        except Exception:
                            pass
                else:
                    if weight_g > max_g:
                        raise ValueError(f"{label} 重量 {weight_g:g}g 超过报价表上限 {max_g:g}g，请直接手填该行的 AK 售价($)")
                    calc = calculate_quote(
                        cost_cny=total_cost,
                        weight_value=weight_g,
                        weight_unit="g",
                        exchange_rate=ex_rate,
                        margin_pct=m_pct,
                        country=ctry,
                        preference=pref,
                    )
                    rec = calc["recommended"]
                    q_usd = round(float(rec["quote_usd"]), 2)
                    freight_cny = round(float(rec["freight_cny"]), 2)
                    profit_cny = round(float(rec["profit_cny"]), 2)
                    ch_name = str(rec["channel"])
                    log_attr = str(rec["logistics_attr"])

                entry: Dict[str, Any] = {
                    "sku": sku,
                    "attrs": attrs,
                    "cost_cny": cost_cny,
                    "total_cost_cny": total_cost,
                    "weight_g": weight_g,
                    "quote_usd": q_usd,
                    "manual_price": manual_price,
                    "freight_cny": freight_cny,
                    "profit_cny": profit_cny,
                    "channel": ch_name,
                    "logistics_attr": log_attr,
                }
                if attr_names:
                    entry["attr_names"] = attr_names
                confirmed.append(entry)

            min_cost = min(x["cost_cny"] for x in confirmed)
            max_cost = max(x["cost_cny"] for x in confirmed)
            min_usd = min(x["quote_usd"] for x in confirmed)
            max_usd = max(x["quote_usd"] for x in confirmed)
            min_w = min(x["weight_g"] for x in confirmed)
            max_w = max(x["weight_g"] for x in confirmed)
            distinct_usd = len({f"{x['quote_usd']:.2f}" for x in confirmed})
            first_with_freight = next((x for x in confirmed if x.get("freight_cny") is not None), confirmed[0])

            v_range = {
                "min_cost_cny": min_cost,
                "max_cost_cny": max_cost,
                "min_usd": min_usd,
                "max_usd": max_usd,
                "min_weight_g": min_w,
                "max_weight_g": max_w,
                "distinct_count": distinct_usd,
                "variant_count": len(confirmed),
            }
            merged_res = dict(existing_res)
            merged_res["pending_variants"] = confirmed
            merged_res["variant_quotes"] = confirmed
            merged_res["variant_price_range"] = v_range
            merged_res["confirmed_ready"] = True

            app[KEY_RUNTIME]["cancelled_ids"].discard(task_id)
            app[KEY_RUNTIME]["auto_retry_counts"].pop(task_id, None)
            updated = task_store.update_task(
                task_id,
                status="QUEUED",
                source_cost_cny=min_cost,
                cost_cny=round(min_cost + express_fee, 2),
                weight_g=min_w,
                weight_kg=round(min_w / 1000.0, 4),
                quote_usd=min_usd,
                freight_cny=first_with_freight.get("freight_cny"),
                profit_cny=first_with_freight.get("profit_cny"),
                channel=first_with_freight.get("channel") or pref,
                logistics_attr=first_with_freight.get("logistics_attr") or "",
                quote_source="auto_1688_confirmed",
                result_json=json.dumps(merged_res, ensure_ascii=False),
                stage_message=f"已确认 {len(confirmed)} 规格重价 (${min_usd:.2f}~${max_usd:.2f} / {min_w:g}~{max_w:g}g)，排队跳过马帮直接上架 AK...",
                error=None,
            )
            await app[KEY_TASK_QUEUE].put(task_id)
            if updated:
                await broadcast_event("progress", updated)
            return json_utf8({"code": 200, "task": updated})
        except Exception as e:
            return json_utf8({"error": str(e)}, status=400)

    async def handle_cancel_task(request: web.Request) -> web.Response:
        task_id = os.path.basename(request.match_info["task_id"])
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return json_utf8({"error": "非法任务编号"}, status=400)
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "未找到任务"}, status=404)
        if task["status"] not in ("QUEUED", "PROCESSING", "WAITING_CONFIRM"):
            return json_utf8({"error": "当前任务状态无需取消"}, status=409)

        runtime = app[KEY_RUNTIME]
        runtime["cancelled_ids"].add(task_id)
        runner = runtime["active_runners"].get(task_id)
        msg = "正在取消任务并关闭采集窗口..." if runner is not None else "已手动取消任务"
        updated = task_store.update_task(task_id, status="CANCELLED", stage_message=msg, error=None)
        if runner is not None and not runner.done():
            runner.cancel()
        if updated:
            await broadcast_event("cancelled", updated)
        return json_utf8({"code": 200, "task": updated})

    async def handle_delete_task(request: web.Request) -> web.Response:
        task_id = os.path.basename(request.match_info["task_id"])
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return json_utf8({"error": "非法任务编号"}, status=400)
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "未找到任务"}, status=404)
        if task["status"] == "PROCESSING":
            return json_utf8({"error": "任务正在执行中，无法删除"}, status=409)
        deleted = task_store.delete_task(task_id)
        cleanup_targets = [
            (quotes_out_dir, f"{task_id}.xlsx"),
            (SCREENSHOTS_DIR, f"error_{task_id}.png"),
        ]
        if deleted and deleted.get("thumbnail_file"):
            cleanup_targets.append((thumbnails_dir, deleted["thumbnail_file"]))
        for base_d, fname in cleanup_targets:
            try:
                p = safe_path_inside(base_d, os.path.join(base_d, fname))
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        if deleted:
            await broadcast_event("deleted", deleted)
        return json_utf8({"code": 200, "deleted": task_id})

    async def handle_archive_task(request: web.Request) -> web.Response:
        task_id = os.path.basename(request.match_info["task_id"])
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return json_utf8({"error": "非法任务编号"}, status=400)
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "未找到任务"}, status=404)
        if task["status"] in ("QUEUED", "PROCESSING", "WAITING_CONFIRM"):
            return json_utf8({"error": "进行中或待确认的任务不能归档，请先完成或取消"}, status=409)
        updated = task_store.set_archived(task_id, True)
        if updated:
            await broadcast_event("archived", updated)
        return json_utf8({"code": 200, "task": updated})

    async def handle_unarchive_task(request: web.Request) -> web.Response:
        task_id = os.path.basename(request.match_info["task_id"])
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return json_utf8({"error": "非法任务编号"}, status=400)
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "未找到任务"}, status=404)
        updated = task_store.set_archived(task_id, False)
        if updated:
            await broadcast_event("unarchived", updated)
        return json_utf8({"code": 200, "task": updated})

    async def handle_archive_batch(request: web.Request) -> web.Response:
        try:
            body = await request.json() if request.can_read_body else {}
        except Exception:
            body = {}
        raw_statuses = body.get("statuses") if isinstance(body, dict) else None
        statuses = [str(s).strip().upper() for s in raw_statuses] if isinstance(raw_statuses, list) and raw_statuses else ["SUCCESS"]
        client_name = str(body.get("client_name") or "").strip() if isinstance(body, dict) else ""
        archived_tasks = task_store.archive_batch(statuses=statuses, client_name=client_name or None)
        for t in archived_tasks:
            await broadcast_event("archived", t)
        return json_utf8({
            "code": 200,
            "archived_count": len(archived_tasks),
            "task_ids": [t["task_id"] for t in archived_tasks],
        })

    async def handle_task_thumbnail(request: web.Request) -> web.Response:
        task_id = os.path.basename(request.match_info["task_id"])
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return json_utf8({"error": "非法任务编号"}, status=400)
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "暂无商品首图"}, status=404)
        fname = os.path.basename(str(task.get("thumbnail_file") or "").strip())
        thumb_path = safe_path_inside(thumbnails_dir, os.path.join(thumbnails_dir, fname)) if fname else ""
        if (not fname or not os.path.exists(thumb_path)) and task.get("product_image"):
            refreshed = await _apply_task_metadata(task_id, img_url=str(task["product_image"]), emit_sse=False)
            if refreshed:
                fname = os.path.basename(str(refreshed.get("thumbnail_file") or "").strip())
                thumb_path = safe_path_inside(thumbnails_dir, os.path.join(thumbnails_dir, fname)) if fname else ""
        if not fname or not thumb_path or not os.path.exists(thumb_path):
            return json_utf8({"error": "暂无商品首图"}, status=404)
        ext = os.path.splitext(fname)[1].lower()
        ct = _THUMB_EXT_CONTENT_TYPES.get(ext, "image/jpeg")
        with open(thumb_path, "rb") as f:
            return web.Response(
                body=f.read(),
                content_type=ct,
                headers={"Cache-Control": "public, max-age=86400"},
            )

    async def handle_error_screenshot(request: web.Request) -> web.Response:
        task_id = os.path.basename(request.match_info["task_id"])
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return json_utf8({"error": "非法任务编号"}, status=400)
        shot_path = safe_path_inside(SCREENSHOTS_DIR, os.path.join(SCREENSHOTS_DIR, f"error_{task_id}.png"))
        if not os.path.exists(shot_path):
            return json_utf8({"error": "暂无故障截图"}, status=404)
        with open(shot_path, "rb") as f:
            return web.Response(body=f.read(), content_type="image/png")

    async def handle_sync_completed(request: web.Request) -> web.Response:
        try:
            since_seq = int(request.query.get("since_seq", "0"))
        except ValueError:
            since_seq = 0
        tasks = task_store.list_completed_since(since_seq=since_seq)
        latest_seq = max((t.get("completed_seq", 0) for t in tasks), default=since_seq)
        return json_utf8({"since_seq": since_seq, "latest_seq": latest_seq, "tasks": tasks})

    async def handle_events(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        await resp.prepare(request)
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        app[KEY_SSE_SUBS].add(q)
        try:
            await resp.write(b": connected\n\n")
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    if msg is None:
                        break
                    chunk = f"event: task_update\ndata: {msg}\n\n".encode("utf-8")
                    await resp.write(chunk)
                except asyncio.TimeoutError:
                    await resp.write(b": heartbeat\n\n")
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        finally:
            app[KEY_SSE_SUBS].discard(q)
        return resp

    async def handle_download_task_quote(request: web.Request) -> web.Response:
        task_id = os.path.basename(request.match_info["task_id"])
        if not re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
            return json_utf8({"error": "非法任务编号"}, status=400)
        task = task_store.get_task(task_id)
        if not task:
            return json_utf8({"error": "未找到任务"}, status=404)
        out_path = safe_path_inside(quotes_out_dir, os.path.join(quotes_out_dir, f"{task_id}.xlsx"))
        if not os.path.exists(out_path):
            export_task_quote_xlsx(task, out_path)
        with open(out_path, "rb") as f:
            data = f.read()
        return web.Response(
            body=data,
            headers={
                "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "Content-Disposition": content_disposition_utf8(f"报价单_{task_id}.xlsx"),
            },
        )

    async def handle_export_csv(_request: web.Request) -> web.Response:
        tasks = task_store.list_tasks(limit=500)
        csv_bytes = export_results_csv_utf8_bom(tasks)
        return web.Response(
            body=csv_bytes,
            headers={
                "Content-Type": "text/csv; charset=utf-8",
                "Content-Disposition": content_disposition_utf8("AK上架结果汇总_UTF8.csv"),
            },
        )

    async def handle_export_xlsx(_request: web.Request) -> web.Response:
        tasks = task_store.list_tasks(limit=500)
        out_path = safe_path_inside(quotes_out_dir, os.path.join(quotes_out_dir, "batch_summary.xlsx"))
        export_batch_results_xlsx(tasks, out_path)
        with open(out_path, "rb") as f:
            data = f.read()
        return web.Response(
            body=data,
            headers={
                "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "Content-Disposition": content_disposition_utf8("AK上架结果汇总.xlsx"),
            },
        )

    async def handle_template_xlsm(_request: web.Request) -> web.Response:
        if not os.path.exists(DEFAULT_TEMPLATE_PATH):
            return json_utf8({"error": "报价表模板不存在"}, status=404)
        with open(DEFAULT_TEMPLATE_PATH, "rb") as f:
            data = f.read()
        return web.Response(
            body=data,
            headers={
                "Content-Type": "application/vnd.ms-excel.sheet.macroEnabled.12",
                "Content-Disposition": content_disposition_utf8("新报价表20230504(3).xlsm"),
            },
        )

    async def handle_template_batch_csv(_request: web.Request) -> web.Response:
        return web.Response(
            body=generate_batch_template_csv_utf8_bom(),
            headers={
                "Content-Type": "text/csv; charset=utf-8",
                "Content-Disposition": content_disposition_utf8("批量采集上传模板.csv"),
            },
        )

    async def handle_template_batch_xlsx(_request: web.Request) -> web.Response:
        return web.Response(
            body=generate_batch_template_xlsx_bytes(),
            headers={
                "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "Content-Disposition": content_disposition_utf8("批量采集上传模板.xlsx"),
            },
        )

    async def handle_download_client(request: web.Request) -> web.Response:
        # Infer the LAN URL so ZIPs downloaded from Windows OR Mac localhost both point to Mac's LAN IP!
        host_header = request.host or f"{detect_lan_ips()[0]}:{app[KEY_PORT] or 8888}"
        host_only = host_header.split(":")[0].strip("[]").lower()
        if host_only in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
            port_part = host_header.rsplit(":", 1)[1] if ":" in host_header else str(app[KEY_PORT] or 8888)
            host_header = f"{detect_lan_ips()[0]}:{port_part}"
        scheme = request.scheme or "http"
        server_url = f"{scheme}://{host_header}"
        zip_bytes = build_client_zip_bytes(server_url)
        return web.Response(
            body=zip_bytes,
            headers={
                "Content-Type": "application/zip",
                "Content-Disposition": content_disposition_utf8("1688采集报价同步客户端_Windows免安装版.zip"),
            },
        )

    app.router.add_get("/", handle_index)
    app.router.add_get("/favicon.ico", handle_favicon)
    app.router.add_static("/static", WEB_DIR, show_index=False)
    app.router.add_get("/api/info", handle_info)
    app.router.add_get("/api/quote/config", handle_quote_config)
    app.router.add_post("/api/quote/calculate", handle_quote_calculate)
    app.router.add_post("/api/quote/calculate-batch", handle_quote_calculate_batch)
    app.router.add_post("/api/quote/export-preview.xlsx", handle_export_preview_xlsx)
    app.router.add_post("/api/quote/parse-file", handle_parse_file)
    app.router.add_post("/api/tasks", handle_create_task)
    app.router.add_post("/api/tasks/batch", handle_create_batch)
    app.router.add_post("/api/tasks/archive-batch", handle_archive_batch)
    app.router.add_get("/api/tasks", handle_list_tasks)
    app.router.add_get("/api/tasks/{task_id}", handle_get_task)
    app.router.add_delete("/api/tasks/{task_id}", handle_delete_task)
    app.router.add_post("/api/tasks/{task_id}/cancel", handle_cancel_task)
    app.router.add_post("/api/tasks/{task_id}/retry", handle_retry_task)
    app.router.add_post("/api/tasks/{task_id}/confirm-variants", handle_confirm_variants)
    app.router.add_post("/api/tasks/{task_id}/archive", handle_archive_task)
    app.router.add_post("/api/tasks/{task_id}/unarchive", handle_unarchive_task)
    app.router.add_get("/api/tasks/{task_id}/quote.xlsx", handle_download_task_quote)
    app.router.add_get("/api/tasks/{task_id}/thumbnail", handle_task_thumbnail)
    app.router.add_get("/api/tasks/{task_id}/error-screenshot", handle_error_screenshot)
    app.router.add_get("/api/sync/completed", handle_sync_completed)
    app.router.add_get("/api/events", handle_events)
    app.router.add_get("/api/export/results.csv", handle_export_csv)
    app.router.add_get("/api/export/results.xlsx", handle_export_xlsx)
    app.router.add_get("/api/template/quote.xlsm", handle_template_xlsm)
    app.router.add_get("/api/template/batch.csv", handle_template_batch_csv)
    app.router.add_get("/api/template/batch.xlsx", handle_template_batch_xlsx)
    app.router.add_get("/download/client.zip", handle_download_client)

    return app


async def terminal_console_loop(app: web.Application) -> None:
    """Interactive Mac terminal console when running in a live TTY."""
    if not sys.stdin or not sys.stdin.isatty():
        return
    loop = asyncio.get_running_loop()
    store: TaskStore = app[KEY_STORE]
    print("[Mac-Terminal] 输入指令可快速操作: status | price <成本> <克重g> | add <url> <成本> <克重g> | help | quit")
    while True:
        try:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            cmd = line.strip()
            if not cmd:
                continue
            parts = cmd.split()
            op = parts[0].lower()
            if op in ("quit", "exit", "q"):
                print("[Mac-Terminal] 正在停止服务...")
                raise KeyboardInterrupt
            elif op in ("status", "list", "ls"):
                tasks = store.list_tasks(limit=15)
                if not tasks:
                    print("  (当前队列为空)")
                for t in tasks:
                    ak = t.get("ak_frontend_url") or "-"
                    print(f"  {t['task_id']} | {t['status']:10s} | ${t['quote_usd']} | SKU={t.get('main_sku') or '-'} | AK={ak}")
            elif op == "price" and len(parts) >= 3:
                try:
                    res = calculate_quote(float(parts[1]), float(parts[2]), "g")
                    rec = res["recommended"]
                    print(f"  -> 推荐报价: ${rec['quote_usd']} | 渠道: {rec['channel']} ({rec['logistics_attr']}) | 运费: ¥{rec['freight_cny']} | 利润: ¥{rec['profit_cny']}")
                except Exception as e:
                    print(f"  [!] 算价失败: {e}")
            elif op == "add" and len(parts) >= 4:
                try:
                    prepared = prepare_task_payload({
                        "client_name": "Mac-Terminal",
                        "url": parts[1],
                        "cost_cny": float(parts[2]),
                        "weight_value": float(parts[3]),
                        "weight_unit": "g",
                    })
                    task = store.create_task(prepared)
                    await app[KEY_TASK_QUEUE].put(task["task_id"])
                    print(f"  -> 已入队: {task['task_id']} | 报价 ${task['quote_usd']} ({task['channel']})")
                except Exception as e:
                    print(f"  [!] 入队失败: {e}")
            else:
                print("  指令: status | price <成本> <克重g> | add <url> <成本> <克重g> | quit")
        except KeyboardInterrupt:
            raise
        except Exception:
            break


async def run_server(host: str, port: int, headless_mabang: bool, headless_ak: bool) -> None:
    app = create_app(port=port, headless_mabang=headless_mabang, headless_ak=headless_ak)
    runner = web.AppRunner(app)
    await runner.setup()
    bind_host = None if host in ("0.0.0.0", "", "*") else host
    try:
        site = web.TCPSite(runner, host=bind_host, port=port)
        await site.start()
    except OSError:
        if bind_host is None:
            site = web.TCPSite(runner, host="0.0.0.0", port=port)
            await site.start()
        else:
            raise

    lan_ips = detect_lan_ips()
    host_local = socket.gethostname()
    if not host_local.endswith(".local"):
        host_local = f"{host_local}.local"
    print("\n============================================================")
    print("  Mac 中央协同服务端已启动 (UTF-8 / LAN 实时同步)")
    print("============================================================")
    print(f"  Mac/Win 统一固定网址     : http://{host_local}:{port}")
    for ip in lan_ips:
        print(f"  局域网 IP 备用地址       : http://{ip}:{port}")
        print(f"  Windows 客户端安装包下载 : http://{ip}:{port}/download/client.zip")
    print(f"  本机调试地址             : http://localhost:{port}")
    print(f"  本地客户端同步目录       : {os.path.join(BASE_DIR, 'dist_client')}")
    mb_mode = "无头隐藏" if headless_mabang else "显示窗口"
    ak_mode = "无头隐藏" if headless_ak else "显示窗口"
    print(f"  浏览器运行模式           : 马帮={mb_mode} / AK={ak_mode}")
    print("============================================================\n")

    try:
        console_task = asyncio.create_task(terminal_console_loop(app))
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        if "console_task" in locals():
            console_task.cancel()
        await runner.cleanup()


def main() -> None:
    parser = argparse.ArgumentParser(description="Mac Central Collection & Quote Sync Server")
    parser.add_argument("--host", default=os.getenv("SERVER_HOST", "0.0.0.0"), help="Bind host (use 127.0.0.1 for local-only tests)")
    parser.add_argument("--port", type=int, default=int(os.getenv("SERVER_PORT", "8888")), help="Port number")
    parser.add_argument("--headless-mabang", action="store_true", help="(Deprecated: Mabang is headless by default)")
    parser.add_argument("--headless-ak", action="store_true", help="(Deprecated: AK is headless by default)")
    parser.add_argument("--show-mabang", action="store_true", help="Show Mabang browser window for debugging/login")
    parser.add_argument("--show-ak", action="store_true", help="Show AK browser window for debugging/login")
    args = parser.parse_args()

    headless_mabang = not args.show_mabang
    headless_ak = not args.show_ak
    try:
        asyncio.run(run_server(args.host, args.port, headless_mabang, headless_ak))
    except KeyboardInterrupt:
        print("\n[Mac-Terminal] 服务已安全退出。")


if __name__ == "__main__":
    main()
