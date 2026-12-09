import asyncio
import math
import os
import random
import re
import time
import weakref
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse
from playwright.async_api import async_playwright

from ak_publisher import (
    execute_ak_pipeline,
    extract_row_product_image,
    infer_ak_category,
    launch_persistent_browser,
    normalize_product_image_url,
    prepare_slot_session_dir,
)
from config import load_local_env

load_local_env()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SESSION_ROOT = os.path.expanduser("~/.link_generation/sessions")
MABANG_SESSION_DIR = os.path.abspath(
    os.path.expanduser(os.getenv("MABANG_SESSION_DIR") or os.path.join(DEFAULT_SESSION_ROOT, "mabang_session"))
)
DATA_COLLECT_URL = os.getenv("MABANG_COLLECT_URL", "").strip()
SCREENSHOTS_DIR = os.path.join(BASE_DIR, "debug_screenshots")

# 属性选项精简翻译对照字典
OPTION_TRANSLATIONS = {
    "【升级防滑款】沥水篮带杆-枪灰": "Upgraded Non-slip with Rod - Gun Grey",
    "【升级防滑款】沥水篮带杆-白色": "Upgraded Non-slip with Rod - White",
    "【升级防滑款】沥水篮带杆-雅黑": "Upgraded Non-slip with Rod - Matte Black",
    "【升级防滑款】304不锈钢沥水篮带杆": "Upgraded Non-slip 304 Stainless with Rod",
    "【升级款】不锈钢沥水篮带杆-本色": "Upgraded Stainless with Rod - Silver",
    "【升级A款】沥水篮带杆-枪灰": "Upgraded A with Rod - Gun Grey",
    "【豪华防滑款】沥水篮-加高双杆-枪灰": "Deluxe Non-slip High Double Rod - Gun Grey",
    "【豪华防滑款】沥水篮-加高双杆-白色": "Deluxe Non-slip High Double Rod - White",
    "【豪华防滑款】沥水篮-加高双杆-雅黑": "Deluxe Non-slip High Double Rod - Matte Black",
    "【豪华防滑款】304不锈钢沥水篮-加高双杆": "Deluxe Non-slip High Double Rod - 304 Stainless",
    "【豪华款】不锈钢沥水篮-加高双杆-本色": "Deluxe Stainless High Double Rod - Silver",
    "【旗舰防滑款】沥水篮-加高带挂钩-枪灰": "Flagship Non-slip High with Hooks - Gun Grey",
    "【旗舰防滑款】沥水篮-加高带挂钩-雅黑": "Flagship Non-slip High with Hooks - Matte Black",
    "【旗舰防滑款】沥水篮-加高带挂钩-白色": "Flagship Non-slip High with Hooks - White",
    "【经典防滑款】沥水篮-枪灰": "Classic Non-slip - Gun Grey",
    "【经典防滑款】沥水篮-白色": "Classic Non-slip - White",
    "【经典防滑款】沥水篮-雅黑": "Classic Non-slip - Matte Black",
    "【经典防滑款】304不锈钢沥水篮": "Classic Non-slip - 304 Stainless",
    "【经典款】不锈钢沥水篮-本色": "Classic Stainless - Silver",
}

WORD_MAP = {
    # 颜色
    "黑色": "Black", "黑": "Black",
    "白色": "White", "白": "White",
    "灰色": "Grey", "灰": "Grey",
    "枪灰": "Gun Grey", "枪黑": "Gun Black",
    "雅黑": "Matte Black", "磨砂黑": "Matte Black",
    "本色": "Silver", "银色": "Silver", "银": "Silver",
    "金色": "Gold", "金": "Gold", "玫瑰金": "Rose Gold",
    "钢色": "Steel", "钢": "Steel", "白钢": "Silver Steel", "钛钢": "Titanium Steel",
    "粉色": "Pink", "粉": "Pink", "肤色": "Nude",
    "红色": "Red", "红": "Red", "蓝色": "Blue", "蓝": "Blue",
    "绿色": "Green", "绿": "Green", "黄色": "Yellow", "黄": "Yellow",
    "棕色": "Brown", "咖啡色": "Coffee", "卡其色": "Khaki",
    "透明": "Clear", "米色": "Beige", "紫色": "Purple",
    # 宝石/材质
    "红宝石": "Red Gemstone", "蓝宝石": "Blue Gemstone", "绿宝石": "Green Gemstone",
    "黑宝石": "Black Gemstone", "宝石": "Gemstone",
    "304不锈钢": "304 Stainless", "不锈钢": "Stainless Steel", "硅胶": "Silicone",
    "液态硅胶": "Liquid Silicone", "铝合金": "Aluminum", "纯棉": "Cotton", "皮革": "Leather",
    # 款式与常见电商词
    "升级防滑款": "Upgraded Non-slip", "升级A款": "Upgraded A", "升级款": "Upgraded",
    "豪华防滑款": "Deluxe Non-slip", "豪华款": "Deluxe",
    "旗舰防滑款": "Flagship Non-slip", "经典防滑款": "Classic Non-slip", "经典款": "Classic",
    "基础款": "Basic", "标准款": "Standard", "加厚": "Thickened", "加大": "Large",
    "加长": "Extended", "加高双杆": "High Double Rod", "加高带挂钩": "High w/ Hooks",
    "沥水篮带杆": "Drain Basket w/ Rod", "沥水篮": "Drain Basket",
    "单只": "1Pc", "单个": "1Pc", "一对": "1 Pair", "两只": "2Pcs",
    "套装": "Set", "礼盒装": "Gift Box", "散装": "Bulk",
    "方形": "Square", "圆形": "Round", "复古": "Vintage", "时尚": "Fashion",
    "男士": "Men", "女士": "Women", "男": "Men", "女": "Women", "通用": "Universal",
    "均码": "One Size", "大号": "L", "中号": "M", "小号": "S", "特大号": "XL",
    "度": "D",
}

_TRANS_CACHE: Dict[str, str] = {}


def detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if "1688.com" in host:
        return "1688"
    if "taobao.com" in host:
        return "taobao"
    if "tmall.com" in host:
        return "tmall"
    if "aliexpress." in host:
        return "aliexpress"
    if "pinduoduo.com" in host or "yangkeduo.com" in host:
        return "pinduoduo"
    if "amazon." in host:
        return "amazon"
    if "temu.com" in host:
        return "temu"
    return host or "other"


def extract_source_item_id(url: str) -> str:
    patterns = [
        r"offer/(\d+)\.html",
        r"offer/(\d+)",
        r"[?&]id=(\d+)",
        r"item/(\d+)",
        r"goods_id=(\d+)",
        r"/dp/([A-Z0-9]{8,14})",
    ]
    for pat in patterns:
        m = re.search(pat, url, flags=re.IGNORECASE)
        if m:
            return m.group(1)
    return ""


def get_product_initials(zh_title: str, en_title: str = "") -> str:
    """提取产品代表码（不超过5个大写字母）"""
    rules = [
        (("老花", "近视", "镜片", "眼镜"), "LHJ"),
        (("沥水", "置物", "水槽"), "LSJ"),
        (("戒指", "指环"), "JZ"),
        (("项链", "吊坠"), "XL"),
        (("耳环", "耳钉"), "EH"),
        (("手链", "手镯"), "SL"),
        (("手表", "腕表"), "SB"),
        (("耳机", "蓝牙", "音响"), "EJ"),
        (("手机壳", "保护壳", "手机套"), "SJK"),
        (("背包", "双肩包", "斜挎包", "手提包"), "BB"),
        (("台灯", "小夜灯", "灯"), "DJ"),
        (("化妆", "美妆", "口红", "粉底"), "MZ"),
        (("宠物", "猫", "狗"), "CW"),
        (("收纳",), "SNJ"),
        (("衣架",), "YJ"),
        (("鞋架",), "XJ"),
        (("内衣", "文胸"), "NY"),
        (("西服", "西装"), "XZ"),
    ]
    for kws, code in rules:
        if any(k in zh_title for k in kws):
            return code

    # Fallback: derive up to 4 uppercase initials from translated English title
    stop = {"for", "and", "the", "with", "of", "in", "to", "a", "an", "etc"}
    words = [w for w in re.findall(r"[A-Za-z]+", en_title or "") if w.lower() not in stop]
    if words:
        initials = "".join(w[0].upper() for w in words[:4])
        if len(initials) >= 2:
            return initials[:5]
    return "PROD"


def translate_attr_name(name: str) -> str:
    """变体属性名称翻译（保证 100% 纯英文）"""
    name_clean = name.replace("批量修改", "").strip()
    name_map = [
        ("镜框颜色", "Specification"),
        ("度数", "Diopter"),
        ("层数（规格）", "Specification"),
        ("层数", "Tier"),
        ("颜色", "Color"),
        ("色", "Color"),
        ("手寸", "Size"),
        ("尺码", "Size"),
        ("尺寸", "Size"),
        ("号", "Size"),
        ("款式", "Style"),
        ("材质", "Material"),
        ("数量", "Quantity"),
        ("套餐", "Package"),
        ("规格", "Specification"),
    ]
    for k, v in name_map:
        if k in name_clean:
            return v
    ascii_only = re.sub(r"[^A-Za-z0-9\s\-]", "", name_clean).strip()
    return ascii_only if ascii_only else "Specification"


_REMOTE_TRANS_COOLDOWN_UNTIL = 0.0
_REMOTE_TRANS_FAIL_STREAK = 0


def _best_effort_remote_translate(text: str) -> str:
    global _REMOTE_TRANS_COOLDOWN_UNTIL, _REMOTE_TRANS_FAIL_STREAK
    if text in _TRANS_CACHE:
        return _TRANS_CACHE[text]
    now = time.monotonic()
    if now < _REMOTE_TRANS_COOLDOWN_UNTIL:
        return ""
    try:
        import requests
        resp = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": "en", "dt": "t", "q": text},
            timeout=(2.5, 4.0),
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list) and data and isinstance(data[0], list):
                res = "".join(str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]).strip()
                if res and not re.search(r"[\u4e00-\u9fff]", res):
                    _REMOTE_TRANS_FAIL_STREAK = 0
                    _TRANS_CACHE[text] = res
                    return res
    except Exception:
        _REMOTE_TRANS_FAIL_STREAK += 1
        if _REMOTE_TRANS_FAIL_STREAK >= 2:
            _REMOTE_TRANS_COOLDOWN_UNTIL = time.monotonic() + 120.0
    return ""


def translate_option(val: str, fallback_idx: int = 1) -> str:
    """变体属性项翻译，严格保证 100% 纯英文无中文残留"""
    val = (val or "").strip()
    if val in OPTION_TRANSLATIONS:
        return OPTION_TRANSLATIONS[val]

    m_lh = re.search(r"老花(?:贴片)?\+(\d+)度?", val)
    if m_lh:
        deg = int(m_lh.group(1))
        return f"Reading Patch +{deg/100:.2f}D"

    m_js = re.search(r"近视(?:贴片)?\-(\d+)度?", val)
    if m_js:
        deg = int(m_js.group(1))
        return f"Myopia Patch -{deg/100:.2f}D"

    m_size = re.search(r"^(?:美围|美号)?\s*#?\s*(\d+(?:\.\d+)?)\s*(?:号|码|#)?$", val)
    if m_size and (any(k in val for k in ("号", "码", "#", "美")) or val.isdigit()):
        return f"Size {m_size.group(1)}"

    res = val.replace("【", "").replace("】", " - ")
    for k in sorted(WORD_MAP.keys(), key=len, reverse=True):
        if k in res:
            res = res.replace(k, f" {WORD_MAP[k]} ")

    # If Chinese still remains, try best-effort translator before stripping CJK
    if re.search(r"[\u4e00-\u9fff]", res):
        remote = _best_effort_remote_translate(val)
        if remote:
            res = remote

    res = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", "", res)
    res = re.sub(r"[，。！？、【】（）]", " ", res)
    res = re.sub(r"\s+", " ", res).strip(" -_")
    return res if res else f"Option {fallback_idx}"


LOGIN_FATAL_KEYWORDS = (
    "登录", "未登录", "重新登录", "失效", "已过期", "验证码", "滑块",
    "风控", "授权失效", "cookie", "login", "captcha",
)


def detect_login_or_fatal_message(messages: List[str]) -> Optional[str]:
    """Return the first message indicating 1688/platform login or verification interruption."""
    for raw in messages or []:
        txt = str(raw or "").strip()
        if not txt:
            continue
        low = txt.lower()
        if any(kw in low for kw in LOGIN_FATAL_KEYWORDS):
            return txt
    return None


async def _check_mabang_alerts(target_frame, page, context=None) -> str:
    """
    Inspect .el-message-box and .el-message/.el-notification in target_frame and page (plus popup pages).
    Clicks '继续采集' if present; raises RuntimeError immediately if login/verification is required.
    Returns 'CONTINUED' if a continue-collect dialog was handled, else ''.
    """
    if context is not None:
        for open_page in list(getattr(context, "pages", []) or []):
            p_url = (getattr(open_page, "url", "") or "").lower()
            if any(k in p_url for k in ("login.1688", "login.taobao", "login.tmall", "sec.1688", "punish")):
                raise RuntimeError(f"1688 或采集平台弹出登录/验证页面，已停止任务: {p_url}")

    for container in (target_frame, page):
        box = container.locator(".el-message-box")
        cnt = await box.count()
        for idx in range(cnt):
            cand = box.nth(idx) if hasattr(box, "nth") else box.first
            if not await cand.is_visible():
                continue
            box_text = (await cand.inner_text() or "").strip()
            cont_btn = cand.locator('button:has-text("继续采集")')
            if await cont_btn.count() > 0:
                await cont_btn.first.click()
                return "CONTINUED"
            login_msg = detect_login_or_fatal_message([box_text])
            if login_msg:
                raise RuntimeError(f"1688 或采集平台需要登录/验证，已停止任务: {login_msg}")
            if any(err_k in box_text for err_k in ("采集失败", "不支持", "异常", "错误")):
                raise RuntimeError(f"马帮采集弹窗提示异常，已停止任务: {box_text}")

    for container in (target_frame, page):
        try:
            msgs = await container.evaluate(
                """() => Array.from(document.querySelectorAll('.el-message, .el-notification'))
                    .filter(el => getComputedStyle(el).display !== 'none')
                    .map(el => (el.innerText || '').trim()).filter(Boolean)"""
            )
        except Exception:
            msgs = []
        login_msg = detect_login_or_fatal_message(msgs)
        if login_msg:
            raise RuntimeError(f"1688 或采集平台需要登录/验证，已停止任务: {login_msg}")
    return ""


def _select_matched_product(
    captured_products: Dict[str, Dict[str, Any]],
    seen_ids_before_submit: set,
    offer_id: str,
    target_url: str,
    allow_existing: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Prefer newly created product items (pid not in seen_ids_before_submit) matching offer_id/target_url.
    Only fall back to pre-existing items matching offer_id/target_url when allow_existing=True.
    """
    # 1. Exact/offer match among newly created items
    for _key, item in list(captured_products.items()):
        pid = str(item.get("id") or "")
        g_url = str(item.get("gatherUrl") or "")
        item_offer = str(item.get("offerId") or "")
        if pid and pid not in seen_ids_before_submit:
            if (offer_id and (offer_id in g_url or item_offer == offer_id)) or not offer_id or g_url == target_url:
                return item

    # 2. If Mabang omits gatherUrl/offerId in product/list response, still match any brand-new product created after submit
    for _key, item in list(captured_products.items()):
        pid = str(item.get("id") or "")
        g_url = str(item.get("gatherUrl") or "")
        item_offer = str(item.get("offerId") or "")
        if pid and pid not in seen_ids_before_submit and not g_url and not item_offer:
            return item

    if not allow_existing:
        return None

    if offer_id and offer_id in captured_products:
        return captured_products[offer_id]
    if target_url in captured_products:
        return captured_products[target_url]
    if offer_id:
        for _key, item in list(captured_products.items()):
            g_url = str(item.get("gatherUrl") or "")
            if offer_id in g_url or str(item.get("offerId") or "") == offer_id:
                return item
    return None


async def _notify(on_progress: Optional[Callable[[str, str], Awaitable[None]]], stage: str, msg: str) -> None:
    print(f"[Mabang][{stage}] {msg}")
    if on_progress is not None:
        try:
            await on_progress(stage, msg)
        except Exception:
            pass


async def _wait_mabang_idle(frame, timeout_ms: int = 15000, settle_s: float = 1.5) -> None:
    """Wait for ElementUI loading masks/spinners to disappear plus a calm settle pause."""
    mask = frame.locator(".el-loading-mask:visible, .el-loading-spinner:visible")
    try:
        deadline = asyncio.get_running_loop().time() + timeout_ms / 1000.0
        while await mask.count() > 0:
            remaining = max(500, int((deadline - asyncio.get_running_loop().time()) * 1000))
            await mask.first.wait_for(state="hidden", timeout=remaining)
    except Exception:
        pass
    if settle_s > 0:
        await asyncio.sleep(settle_s)


async def _is_mabang_login_page(page) -> bool:
    """Detect Mabang login screen (/index.htm, /login, or visible #login-but)."""
    cur_url = (getattr(page, "url", "") or "").lower()
    path = urlparse(cur_url).path.rstrip("/")
    if "login" in path or path.endswith("/index.htm"):
        return True
    try:
        btn = page.locator('#login-but, button:has-text("用户登录")').first
        if await btn.count() > 0 and await btn.is_visible():
            return True
    except Exception:
        pass
    return False


async def _attempt_mabang_login(
    page,
    collect_url: str,
    headless_mabang: bool,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]],
) -> bool:
    """
    Attempt automatic login on Mabang /index.htm using pre-filled ('记住我') credentials
    or .env MABANG_USERNAME / MABANG_PASSWORD; falls back to manual wait (180s) if SMS/captcha appears.
    Returns True if login completed and page was navigated to collect_url.
    """
    await asyncio.sleep(1.2)
    mb_user = os.getenv("MABANG_USERNAME", "").strip()
    mb_pass = os.getenv("MABANG_PASSWORD", "").strip()

    u_inp = page.locator('#username, input[name="username"], input[placeholder*="手机登陆"], input[placeholder*="账号"]').first
    p_inp = page.locator('#password, input[name="password"], input[placeholder*="登入密码"], input[type="password"]').first
    remember_cb = page.locator('input[name="remember"]').first
    login_btn = page.locator('#login-but, button:has-text("用户登录"), button:has-text("登录"), .el-button--primary').first

    try:
        cur_u = (await u_inp.input_value()).strip() if await u_inp.count() > 0 else ""
        cur_p = (await p_inp.input_value()).strip() if await p_inp.count() > 0 else ""

        if mb_user and not cur_u and await u_inp.count() > 0:
            await u_inp.fill(mb_user)
            cur_u = mb_user
        if mb_pass and not cur_p and await p_inp.count() > 0:
            await p_inp.fill(mb_pass)
            cur_p = mb_pass

        if await remember_cb.count() > 0:
            try:
                if not await remember_cb.is_checked():
                    await remember_cb.check()
            except Exception:
                pass

        if cur_u and cur_p and await login_btn.count() > 0:
            await _notify(on_progress, "MABANG_LOGIN", "检测到马帮会话过期，正在自动点击【用户登录】...")
            await login_btn.click()
            for _ in range(10):
                await asyncio.sleep(1)
                if not await _is_mabang_login_page(page):
                    await _notify(on_progress, "MABANG_OPEN", "马帮自动登录成功，正在跳转到数据采集页面...")
                    await page.goto(collect_url, wait_until="domcontentloaded", timeout=90000)
                    await asyncio.sleep(3)
                    return True
    except Exception:
        pass

    if not await _is_mabang_login_page(page):
        await page.goto(collect_url, wait_until="domcontentloaded", timeout=90000)
        await asyncio.sleep(3)
        return True

    if headless_mabang:
        raise RuntimeError("马帮 ERP 登录态已失效，请临时用 python3 server.py --show-mabang 启动完成登录后再切回无头模式")

    await _notify(
        on_progress,
        "MABANG_LOGIN",
        "马帮需要完成验证或手动登录：请在 Mac 弹出的浏览器窗口中完成登录（最多等待 180 秒，登录后自动保存）...",
    )
    for _wait in range(90):
        await asyncio.sleep(2)
        if not await _is_mabang_login_page(page):
            await _notify(on_progress, "MABANG_OPEN", "马帮登录成功，正在进入数据采集页面...")
            await page.goto(collect_url, wait_until="domcontentloaded", timeout=90000)
            await asyncio.sleep(3)
            return True
    raise RuntimeError("等待马帮手动登录超时（180秒），请重试并在 Mac 窗口中完成登录")


async def _launch_browser_context(p, user_data_dir: str, headless: bool):
    return await launch_persistent_browser(p, user_data_dir, headless)


def format_user_error(exc: Exception) -> str:
    """Convert verbose Playwright stack/call-log exceptions into concise actionable Chinese messages."""
    raw = str(exc or "").strip()
    if not raw:
        return "执行过程中发生未知异常，请点击重试"
    # Keep explicit Chinese domain messages intact (strip noisy Call log tail if appended)
    first_line = raw.split("Call log:")[0].strip().splitlines()[0].strip()
    low = raw.lower()
    if any(k in low for k in ("err_timed_out", "err_connection_reset", "err_connection_refused", "err_name_not_resolved", "errno 60")):
        return f"网络连接异常（请检查 Mac 网络或代理后重试）：{first_line[:160]}"
    if "target page, context or browser has been closed" in low:
        return "浏览器窗口意外关闭，请重新点击重试"
    if "timeout" in low and not re.search(r"[\u4e00-\u9fff]", first_line):
        return f"页面加载或元素等待超时（请检查马帮/AK 登录状态与网络）：{first_line[:160]}"
    return first_line[:300]


def extract_item_cost_cny(item: Optional[Dict[str, Any]]) -> Optional[float]:
    """Extract a valid positive 1688/source purchase price (CNY) from a Mabang product/list item."""
    if not isinstance(item, dict):
        return None
    for key in ("costPrice", "defaultPrice", "price", "purchasePrice", "salePrice"):
        raw = item.get(key)
        if raw is None:
            continue
        m = re.search(r"(\d+(?:\.\d+)?)", str(raw).replace(",", ""))
        if not m:
            continue
        try:
            val = float(m.group(1))
        except ValueError:
            continue
        if math.isfinite(val) and val > 0:
            return round(val, 2)
    return None


def pick_safe_variant_cost_cny(
    list_cost: Optional[float],
    variant_costs: List[Any],
) -> Optional[float]:
    """
    Combine Mabang list costPrice with multi-variant '成本价(RMB)' values.
    Uses the maximum positive SKU cost when variants exist so expensive variants are not underpriced.
    """
    valid: List[float] = []
    for raw in variant_costs or []:
        m = re.search(r"(\d+(?:\.\d+)?)", str(raw or "").replace(",", ""))
        if not m:
            continue
        try:
            v = float(m.group(1))
        except ValueError:
            continue
        if math.isfinite(v) and v > 0:
            valid.append(round(v, 2))
    if valid:
        best = max(valid)
        if list_cost is not None and math.isfinite(list_cost) and list_cost > best:
            return round(float(list_cost), 2)
        return best
    if list_cost is not None and math.isfinite(list_cost) and list_cost > 0:
        return round(float(list_cost), 2)
    return None


def parse_mabang_variant_rows(raw_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Normalize raw rows scraped from Mabang '多属性信息' table into clean
    [{'sku': str, 'attrs': List[str], 'attr_names': List[str], 'cost_cny': float, 'weight_g': Optional[float]}, ...] entries.
    """
    parsed: List[Dict[str, Any]] = []
    for row in raw_rows or []:
        if not isinstance(row, dict):
            continue
        raw_cost = row.get("cost_cny") if row.get("cost_cny") is not None else row.get("cost_raw")
        m = re.search(r"(\d+(?:\.\d+)?)", str(raw_cost or "").replace(",", ""))
        if not m:
            continue
        try:
            cost_val = round(float(m.group(1)), 2)
        except ValueError:
            continue
        if not math.isfinite(cost_val) or cost_val <= 0:
            continue
        raw_w = row.get("weight_g") if row.get("weight_g") is not None else row.get("weight_raw")
        weight_val: Optional[float] = None
        if raw_w is not None and str(raw_w).strip() != "":
            mw = re.search(r"(\d+(?:\.\d+)?)", str(raw_w).replace(",", ""))
            if mw:
                try:
                    wv = round(float(mw.group(1)), 2)
                    if math.isfinite(wv) and wv > 0:
                        weight_val = wv
                except ValueError:
                    pass
        sku = str(row.get("sku") or "").strip()
        attrs = [
            re.sub(r"\s+", " ", str(a or "").strip())
            for a in (row.get("attrs") or [])
            if str(a or "").strip()
        ]
        attr_names = [
            re.sub(r"\s+", " ", str(a or "").strip())
            for a in (row.get("attr_names") or [])
            if str(a or "").strip()
        ]
        entry: Dict[str, Any] = {"sku": sku, "attrs": attrs, "cost_cny": cost_val}
        if weight_val is not None:
            entry["weight_g"] = weight_val
        if attr_names:
            entry["attr_names"] = attr_names
        parsed.append(entry)
    return parsed


_MABANG_DOM_PAGE_SCRAPE_JS = """() => {
    for (const tbl of document.querySelectorAll('.el-table')) {
        const ths = Array.from(tbl.querySelectorAll('.el-table__header th')).map(th => (th.innerText || '').trim());
        const cIdx = ths.findIndex(h => h.includes('成本价'));
        if (cIdx === -1) continue;
        const wIdx = ths.findIndex(h => h.includes('重量'));
        const picIdx = ths.findIndex(h => h.includes('属性图'));
        const skuIdx = ths.findIndex(h => h.toLowerCase().includes('sku编号') || h.toUpperCase().includes('SKU'));
        const attrIndices = [];
        const attr_names = [];
        if (picIdx !== -1 && skuIdx !== -1 && skuIdx > picIdx) {
            for (let i = picIdx + 1; i < skuIdx; i++) {
                attrIndices.push(i);
                attr_names.push((ths[i] || '').replace(/批量修改/g, '').trim() || ('Attr' + (attr_names.length + 1)));
            }
        }
        const rows = [];
        for (const row of tbl.querySelectorAll('.el-table__body-wrapper .el-table__row')) {
            const tds = Array.from(row.querySelectorAll('td'));
            const cTd = tds[cIdx];
            if (!cTd) continue;
            const cInp = cTd.querySelector('input');
            const cost_raw = (cInp ? cInp.value : (cTd.innerText || '')).trim();
            let weight_raw = '';
            if (wIdx >= 0 && tds[wIdx]) {
                const wInp = tds[wIdx].querySelector('input');
                weight_raw = (wInp ? wInp.value : (tds[wIdx].innerText || '')).trim();
            }
            let sku = '';
            if (skuIdx >= 0 && tds[skuIdx]) {
                const sInp = tds[skuIdx].querySelector('input');
                sku = (sInp ? sInp.value : (tds[skuIdx].innerText || '')).trim();
            }
            const attrs = attrIndices.map(ci => {
                const td = tds[ci];
                if (!td) return '';
                const aInp = td.querySelector('input');
                return (aInp ? aInp.value : (td.innerText || '')).trim();
            }).filter(Boolean);
            rows.push({sku, attrs, attr_names, cost_raw, weight_raw});
        }
        let pg = null;
        let anc = tbl.parentElement;
        for (let d = 0; d < 6 && anc; d++, anc = anc.parentElement) {
            const cand = anc.querySelector('.el-pagination');
            if (cand) { pg = cand; break; }
        }
        const nextBtn = pg ? pg.querySelector('.btn-next') : null;
        const hasNext = !!(nextBtn && !nextBtn.disabled && !nextBtn.classList.contains('is-disabled') && nextBtn.getAttribute('disabled') === null);
        return {rows, hasNext};
    }
    return {rows: [], hasNext: false};
}"""


async def extract_all_mabang_variants(detail_frame) -> List[Dict[str, Any]]:
    """
    Extract ALL multi-variant rows from Mabang '多属性信息' even when the table is
    client-side paginated (default 10 rows/page):
      1) Primary: read the unpaginated Vue reactive array `productForm.productPropert`.
      2) Fallback: walk all `.el-pagination` pages via `.btn-next` and collect every page.
    """
    # Tier 1: Direct unpaginated Vue data source (`productForm.productPropert`)
    try:
        vue_raw = await detail_frame.evaluate(
            """() => {
                for (const tbl of document.querySelectorAll('.el-table')) {
                    const ths = Array.from(tbl.querySelectorAll('.el-table__header th')).map(th => (th.innerText || '').trim());
                    if (!ths.some(h => h.includes('成本价'))) continue;
                    let cur = tbl.__vue__;
                    let depth = 0;
                    while (cur && depth < 15) {
                        const pf = cur.productForm || (cur.$data && cur.$data.productForm);
                        if (pf && Array.isArray(pf.productPropert) && pf.productPropert.length > 0) {
                            return pf.productPropert.map(item => {
                                const sku = String((item && item.sku) || '').trim();
                                let attrs = [];
                                let attr_names = [];
                                if (item && Array.isArray(item.property) && item.property.length > 0) {
                                    for (const p of item.property) {
                                        const v = String((p && (p.propertyValue ?? p.value)) ?? '').trim();
                                        if (v) {
                                            attrs.push(v);
                                            attr_names.push(String((p && (p.propertyName ?? p.name)) ?? '').trim());
                                        }
                                    }
                                } else if (item && item.propertyLabel) {
                                    attrs = String(item.propertyLabel)
                                        .split('||')
                                        .map(s => s.trim())
                                        .filter(Boolean);
                                }
                                const rawPrice = (item && item.price !== undefined && item.price !== null && String(item.price).trim() !== '')
                                    ? item.price
                                    : ((item && item.costPrice) ?? '');
                                const rawWeight = (item && item.weight !== undefined && item.weight !== null && String(item.weight).trim() !== '')
                                    ? item.weight
                                    : '';
                                return {
                                    sku,
                                    attrs,
                                    attr_names,
                                    cost_raw: String(rawPrice).trim(),
                                    weight_raw: String(rawWeight).trim(),
                                };
                            });
                        }
                        cur = cur.$parent;
                        depth++;
                    }
                }
                return [];
            }"""
        )
        vue_parsed = parse_mabang_variant_rows(vue_raw)
        if vue_parsed:
            return vue_parsed
    except Exception:
        pass

    # Tier 2: Walk `.el-pagination` pages across the multi-variant table
    collected: List[Dict[str, Any]] = []
    seen_sigs = set()
    walked_pages = 0
    for _page_idx in range(50):
        page_res = await detail_frame.evaluate(_MABANG_DOM_PAGE_SCRAPE_JS)
        page_rows = (page_res or {}).get("rows") or []
        page_sig = tuple(
            (r.get("sku") or "", tuple(r.get("attrs") or []), r.get("cost_raw") or "")
            for r in page_rows
        )
        if not page_rows or page_sig in seen_sigs:
            break
        seen_sigs.add(page_sig)
        collected.extend(page_rows)
        if not (page_res or {}).get("hasNext"):
            break
        clicked = await detail_frame.evaluate(
            """() => {
                for (const tbl of document.querySelectorAll('.el-table')) {
                    const ths = Array.from(tbl.querySelectorAll('.el-table__header th')).map(th => (th.innerText || '').trim());
                    if (!ths.some(h => h.includes('成本价'))) continue;
                    let anc = tbl.parentElement;
                    for (let d = 0; d < 6 && anc; d++, anc = anc.parentElement) {
                        const pg = anc.querySelector('.el-pagination');
                        if (pg) {
                            const btn = pg.querySelector('.btn-next');
                            if (btn && !btn.disabled && !btn.classList.contains('is-disabled')) {
                                btn.click();
                                return true;
                            }
                            return false;
                        }
                    }
                }
                return false;
            }"""
        )
        if not clicked:
            break
        walked_pages += 1
        await asyncio.sleep(0.35)

    # Restore page 1 if we paginated forward
    if walked_pages > 0:
        try:
            await detail_frame.evaluate(
                """() => {
                    for (const tbl of document.querySelectorAll('.el-table')) {
                        const ths = Array.from(tbl.querySelectorAll('.el-table__header th')).map(th => (th.innerText || '').trim());
                        if (!ths.some(h => h.includes('成本价'))) continue;
                        let anc = tbl.parentElement;
                        for (let d = 0; d < 6 && anc; d++, anc = anc.parentElement) {
                            const pg = anc.querySelector('.el-pagination');
                            if (pg) {
                                const firstLi = pg.querySelector('.el-pager li');
                                if (firstLi) firstLi.click();
                                return;
                            }
                        }
                    }
                }"""
            )
            await asyncio.sleep(0.3)
        except Exception:
            pass

    return parse_mabang_variant_rows(collected)


def extract_item_cover_and_title(item: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """Extract the first product image URL (e.g. 1688 picurl) and Chinese title from a Mabang item dict."""
    if not isinstance(item, dict):
        return "", ""
    img = ""
    for key in ("picurl", "picUrl", "mainImg", "mainImage", "imageUrl", "imgUrl", "img", "url"):
        cand = normalize_product_image_url(item.get(key))
        if cand:
            img = cand
            break
    title = ""
    for tkey in ("chineseName", "shortName", "title", "name", "productName"):
        tval = str(item.get(tkey) or "").strip()
        if tval:
            title = tval[:300]
            break
    return img, title


_OFFER_LOCKS: Dict[str, asyncio.Lock] = {}
_MABANG_LOGIN_LOCKS: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def _get_mabang_login_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _MABANG_LOGIN_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _MABANG_LOGIN_LOCKS[loop] = lock
    return lock


def _get_offer_lock(key: str) -> asyncio.Lock:
    lock = _OFFER_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _OFFER_LOCKS[key] = lock
    return lock


async def execute_mabang_pipeline(
    target_url: str,
    quote_usd: float = 9.99,
    shipping_template: str = "普货 包邮",
    category: str = "自动判断",
    weight_g: Optional[float] = None,
    auto_fetch_cost: bool = False,
    stop_before_ak: bool = False,
    resume_mabang_result: Optional[Dict[str, Any]] = None,
    confirmed_variants: Optional[List[Dict[str, Any]]] = None,
    headless_mabang: bool = False,
    headless_ak: bool = False,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]] = None,
    on_metadata: Optional[Callable[[Dict[str, str]], Awaitable[None]]] = None,
    on_source_cost: Optional[Callable[[float], Awaitable[Optional[float]]]] = None,
    on_variant_costs: Optional[Callable[[List[Dict[str, Any]]], Awaitable[Optional[Dict[str, Any]]]]] = None,
    task_id: str = "",
    worker_slot: int = 0,
) -> Dict[str, Any]:
    """全自动采集、翻译、编辑并推送马帮商品，随后同步上架至 AK Dropshipping（支持两阶段分变体重量确认断点续跑）"""
    load_local_env()
    # Stage 2 resume: Mabang already completed & user confirmed per-variant weights/prices -> jump straight to AK
    if isinstance(resume_mabang_result, dict) and resume_mabang_result.get("main_sku"):
        main_sku = str(resume_mabang_result.get("main_sku") or "").strip()
        translated_title = str(resume_mabang_result.get("translated_title") or "").strip()
        product_image = normalize_product_image_url(resume_mabang_result.get("product_image") or "")
        product_title = str(resume_mabang_result.get("product_title") or "").strip()
        raw_info = str(resume_mabang_result.get("raw_info") or "").strip()
        raw_cat = (category or "").strip()
        if not raw_cat or raw_cat.lower() in ("自动判断", "自动", "auto"):
            resolved_category = str(resume_mabang_result.get("resolved_category") or "") or infer_ak_category(raw_info, translated_title)
        else:
            resolved_category = raw_cat

        clean_confirmed = [v for v in (confirmed_variants or []) if isinstance(v, dict)]
        usd_vals = [float(v["quote_usd"]) for v in clean_confirmed if v.get("quote_usd") is not None and float(v["quote_usd"]) > 0]
        wt_vals = [float(v["weight_g"]) for v in clean_confirmed if v.get("weight_g") is not None and float(v["weight_g"]) > 0]
        cost_vals = [float(v["cost_cny"]) for v in clean_confirmed if v.get("cost_cny") is not None and float(v["cost_cny"]) >= 0]

        effective_quote_usd = max(usd_vals) if usd_vals else float(quote_usd or 0.0)
        if effective_quote_usd <= 0:
            raise RuntimeError("确认后的变体报价无效，请重新填写售价后提交")
        fallback_weight = max(wt_vals) if wt_vals else weight_g
        price_str = f"{effective_quote_usd:.2f}"
        min_usd = min(usd_vals) if usd_vals else effective_quote_usd
        max_usd = max(usd_vals) if usd_vals else effective_quote_usd
        price_note = f"多规格分价 ${min_usd:.2f}~${max_usd:.2f}" if min_usd != max_usd else f"报价 ${price_str}"
        weight_note = (
            f" / {min(wt_vals):.0f}~{max(wt_vals):.0f}g"
            if wt_vals and min(wt_vals) != max(wt_vals)
            else (f" / {float(fallback_weight):.0f}g" if fallback_weight and float(fallback_weight) > 0 else "")
        )
        await _notify(on_progress, "AK_START", f"已跳过马帮，按确认后的各规格重价直接上架 AK ({main_sku} · {price_note}{weight_note})...")
        ak_res = await execute_ak_pipeline(
            mabang_product_title=translated_title,
            custom_price=price_str,
            main_sku=main_sku,
            shipping_template=shipping_template,
            category=resolved_category,
            custom_weight_g=fallback_weight,
            variant_prices=clean_confirmed or None,
            headless=headless_ak,
            on_progress=on_progress,
            task_id=task_id,
            worker_slot=worker_slot,
        )
        if not product_image and ak_res.get("product_image"):
            product_image = normalize_product_image_url(ak_res.get("product_image"))
        v_range = None
        if clean_confirmed and usd_vals:
            v_range = {
                "min_cost_cny": min(cost_vals) if cost_vals else None,
                "max_cost_cny": max(cost_vals) if cost_vals else None,
                "min_usd": round(min_usd, 2),
                "max_usd": round(max_usd, 2),
                "min_weight_g": round(min(wt_vals), 2) if wt_vals else None,
                "max_weight_g": round(max(wt_vals), 2) if wt_vals else None,
                "distinct_count": len({f"{x:.2f}" for x in usd_vals}),
                "variant_count": len(clean_confirmed),
            }
        return {
            "main_sku": main_sku,
            "translated_title": translated_title,
            "product_image": product_image,
            "product_title": product_title,
            "source_cost_cny": min(cost_vals) if cost_vals else None,
            "resolved_quote_usd": round(effective_quote_usd, 2),
            "variant_quotes": clean_confirmed,
            "variant_price_range": v_range,
            "resolved_category": resolved_category,
            "raw_info": raw_info,
            "mabang_messages": ["已复用马帮采集结果，跳过马帮直接上架 AK"],
            "ak_result": ak_res,
            "status": "SUCCESS",
        }

    collect_url = (DATA_COLLECT_URL or os.getenv("MABANG_COLLECT_URL", "")).strip()
    if not collect_url:
        raise RuntimeError("未配置马帮数据采集地址：请在 .env 中设置 MABANG_COLLECT_URL")
    base_session_dir = os.path.abspath(os.path.expanduser(os.getenv("MABANG_SESSION_DIR") or MABANG_SESSION_DIR))
    session_dir = prepare_slot_session_dir(base_session_dir, worker_slot=worker_slot)
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)

    offer_id = extract_source_item_id(target_url)
    dedup_key = offer_id or target_url
    async with _get_offer_lock(dedup_key):
        return await _execute_mabang_pipeline_unlocked(
            target_url=target_url,
            quote_usd=quote_usd,
            shipping_template=shipping_template,
            category=category,
            weight_g=weight_g,
            auto_fetch_cost=auto_fetch_cost,
            stop_before_ak=stop_before_ak,
            headless_mabang=headless_mabang,
            headless_ak=headless_ak,
            on_progress=on_progress,
            on_metadata=on_metadata,
            on_source_cost=on_source_cost,
            on_variant_costs=on_variant_costs,
            task_id=task_id,
            worker_slot=worker_slot,
            collect_url=collect_url,
            session_dir=session_dir,
            offer_id=offer_id,
        )


async def _execute_mabang_pipeline_unlocked(
    target_url: str,
    quote_usd: float,
    shipping_template: str,
    category: str,
    weight_g: Optional[float],
    auto_fetch_cost: bool,
    stop_before_ak: bool,
    headless_mabang: bool,
    headless_ak: bool,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]],
    on_metadata: Optional[Callable[[Dict[str, str]], Awaitable[None]]],
    on_source_cost: Optional[Callable[[float], Awaitable[Optional[float]]]],
    on_variant_costs: Optional[Callable[[List[Dict[str, Any]]], Awaitable[Optional[Dict[str, Any]]]]],
    task_id: str,
    worker_slot: int,
    collect_url: str,
    session_dir: str,
    offer_id: str,
) -> Dict[str, Any]:
    target_sku = ""
    target_id = ""
    target_row_text = ""
    translated_title = ""
    main_sku = ""
    product_image = ""
    product_title = ""
    extracted_source_cost: Optional[float] = None
    effective_quote_usd: float = float(quote_usd or 0.0)
    extracted_variants_raw: List[Dict[str, Any]] = []
    resolved_variant_prices: List[Dict[str, Any]] = []
    variant_price_range: Optional[Dict[str, Any]] = None
    messages = []
    dev_msgs = []

    async def _emit_meta(img: str = "", title: str = "") -> None:
        nonlocal product_image, product_title
        changed = False
        clean_img = normalize_product_image_url(img)
        clean_title = str(title or "").strip()[:300]
        if clean_img and clean_img != product_image:
            product_image = clean_img
            changed = True
        if clean_title and clean_title != product_title:
            product_title = clean_title
            changed = True
        if changed and on_metadata is not None:
            try:
                await on_metadata({"product_image": product_image, "product_title": product_title})
            except Exception:
                pass

    async with async_playwright() as p:
        context = await _launch_browser_context(p, session_dir, headless_mabang)
        try:
            # 仅拦截离线会挂起的外部脚本，不再强行覆盖马帮主 JS（由浏览器持久缓存自动匹配最新版本）
            await context.route(re.compile(r"xiuxiu\.js"), lambda r: r.abort())

            page = context.pages[0] if context.pages else await context.new_page()

            captured_products: Dict[str, Dict[str, Any]] = {}
            pre_submit_by_offer: Dict[str, Dict[str, Any]] = {}
            seen_ids_before_submit = set()
            seen_offers_before_submit = set()
            after_submit = False

            async def on_resp(resp):
                if "product/list" in resp.url:
                    try:
                        data = await resp.json()
                        for it in data.get("data", {}).get("list", []):
                            pid = str(it.get("id") or "")
                            if not after_submit:
                                if pid:
                                    seen_ids_before_submit.add(pid)
                                if it.get("offerId"):
                                    oid = str(it["offerId"])
                                    seen_offers_before_submit.add(oid)
                                    pre_submit_by_offer.setdefault(oid, it)
                                if it.get("gatherUrl"):
                                    g_id = extract_source_item_id(str(it["gatherUrl"]))
                                    if g_id:
                                        seen_offers_before_submit.add(g_id)
                                        pre_submit_by_offer.setdefault(g_id, it)
                                continue
                            if it.get("offerId"):
                                captured_products[str(it["offerId"])] = it
                            if it.get("sku"):
                                captured_products[str(it["sku"])] = it
                            if it.get("gatherUrl"):
                                captured_products[str(it["gatherUrl"])] = it
                            if pid:
                                captured_products[f"id:{pid}"] = it
                    except Exception:
                        pass

            page.on("response", on_resp)

            await _notify(on_progress, "MABANG_OPEN", "正在打开马帮数据采集页面...")
            target_frame = None
            textarea = None
            last_nav_err = None
            for nav_try in range(2):
                try:
                    await page.goto(collect_url, wait_until="domcontentloaded", timeout=90000)
                    target_frame = None
                    for _ in range(90):
                        if await _is_mabang_login_page(page):
                            async with _get_mabang_login_lock():
                                if await _is_mabang_login_page(page):
                                    await _attempt_mabang_login(page, collect_url, headless_mabang, on_progress)
                        for f in page.frames:
                            if "datagather" in f.url:
                                target_frame = f
                                break
                        if target_frame:
                            break
                        await asyncio.sleep(1)

                    if not target_frame:
                        raise RuntimeError("无法加载马帮 datagather iframe（请检查马帮登录态或网络延迟）")

                    cand_ta = target_frame.locator(
                        'textarea[placeholder*="批量采集商品链接"], textarea[placeholder*="请填写在线商品链接"], textarea'
                    ).first
                    await cand_ta.wait_for(state="visible", timeout=90000)
                    collect_btn_ready = target_frame.locator('button:has-text("开始采集")').first
                    await collect_btn_ready.wait_for(state="visible", timeout=45000)
                    textarea = cand_ta
                    break
                except Exception as exc:
                    last_nav_err = exc
                    if "登录" in str(exc):
                        raise
                    if nav_try == 0:
                        await _notify(on_progress, "MABANG_OPEN", "马帮页面加载较慢，正在自动重试一次...")
                        await asyncio.sleep(3)
            else:
                raise last_nav_err  # type: ignore[misc]

            # 等待马帮页面、遮罩与初始列表彻底加载完成再输入链接（不抢跑）
            await _notify(on_progress, "MABANG_OPEN", "等待马帮采集页面完全加载就绪...")
            await _wait_mabang_idle(target_frame, timeout_ms=20000, settle_s=1.5)
            try:
                await target_frame.locator(".el-table__body-wrapper .el-table__row, .el-table__empty-text").first.wait_for(
                    state="visible", timeout=15000
                )
            except Exception:
                pass
            await _wait_mabang_idle(target_frame, timeout_ms=10000, settle_s=2.5)
            if offer_id and offer_id in pre_submit_by_offer:
                pre_img, pre_title = extract_item_cover_and_title(pre_submit_by_offer[offer_id])
                await _emit_meta(pre_img, pre_title)

            # ---------------------------------------------------------
            # 步骤 1: 提交采集链接（先稳步填入并确认，再点开始采集）
            # ---------------------------------------------------------
            await _notify(on_progress, "MABANG_COLLECT", f"填入采集链接并准备开始采集: {target_url}")
            await textarea.click()
            await asyncio.sleep(0.6)
            await textarea.fill("")
            await asyncio.sleep(0.4)
            await textarea.fill(target_url)
            await asyncio.sleep(1.5)

            after_submit = True
            collect_btn = target_frame.locator('button:has-text("开始采集")').first
            await collect_btn.wait_for(state="visible", timeout=10000)
            await collect_btn.click()
            await asyncio.sleep(2)

            for _ in range(8):
                alert_res = await _check_mabang_alerts(target_frame, page, context=context)
                if alert_res == "CONTINUED":
                    break
                await asyncio.sleep(1)

            # ---------------------------------------------------------
            # 步骤 2: 轮询等待采集入库并精确定位商品行
            # ---------------------------------------------------------
            await _notify(on_progress, "MABANG_WAIT", "等待商品采集入库并核验列表...")
            all_rows = target_frame.locator(".el-table__body-wrapper .el-table__row")
            try:
                await all_rows.first.wait_for(state="visible", timeout=8000)
            except Exception:
                await _check_mabang_alerts(target_frame, page, context=context)

            target_item = None
            target_row = None

            async def _try_match_row(allow_existing: bool = False):
                nonlocal target_item, target_row, target_sku, target_id
                target_item = _select_matched_product(
                    captured_products,
                    seen_ids_before_submit,
                    offer_id,
                    target_url,
                    allow_existing=allow_existing,
                )

                if target_item:
                    target_sku = str(target_item.get("sku") or "")
                    target_id = str(target_item.get("id") or "")
                    if target_sku:
                        cand = all_rows.filter(has_text=target_sku)
                        if await cand.count() > 0:
                            target_row = cand.first
                            return True
                    if target_id:
                        cand = all_rows.filter(has=target_frame.locator(f'input[value="{target_id}"]'))
                        if await cand.count() > 0:
                            target_row = cand.first
                            return True

                if offer_id and (allow_existing or offer_id not in seen_offers_before_submit):
                    cand = all_rows.filter(has_text=offer_id)
                    if await cand.count() > 0:
                        target_row = cand.first
                        return True
                return False

            async def _reset_and_refresh_mabang_list():
                """Click '重置筛选条件' to refresh the full 待刊登 table without locking a stale keyword filter."""
                reset_btn = target_frame.locator(
                    'button:has-text("重置筛选条件"), a:has-text("重置筛选条件"), span:has-text("重置筛选条件")'
                ).first
                if await reset_btn.count() > 0:
                    try:
                        await reset_btn.click()
                        return
                    except Exception:
                        pass
                # Fallback: clear keyword box and click search icon or press Enter
                search_input = target_frame.locator(
                    'input[placeholder*="sku、标题、采集链接"], input[placeholder*="商品关键词"], input[placeholder*="关键词"], input[placeholder*="搜索"]'
                ).first
                if await search_input.count() > 0:
                    try:
                        await search_input.fill("")
                        await search_input.press("Enter")
                        return
                    except Exception:
                        pass
                icon_btn = target_frame.locator('button:has(.el-icon-search), .el-input-group__append button').first
                if await icon_btn.count() > 0:
                    try:
                        await icon_btn.click()
                    except Exception:
                        pass

            async def _search_mabang_filter(keyword: str):
                if not keyword:
                    return
                search_input = target_frame.locator(
                    'input[placeholder*="sku、标题、采集链接"], input[placeholder*="商品关键词"], input[placeholder*="关键词"], input[placeholder*="搜索"]'
                ).first
                if await search_input.count() > 0:
                    try:
                        await search_input.fill(keyword)
                        await search_input.press("Enter")
                    except Exception:
                        pass
                icon_btn = target_frame.locator('button:has(.el-icon-search), .el-input-group__append button, button:has-text("查询"), button:has-text("搜索")').first
                if await icon_btn.count() > 0:
                    try:
                        await icon_btn.click()
                    except Exception:
                        pass

            for attempt in range(28):
                await _check_mabang_alerts(target_frame, page, context=context)
                if await _try_match_row(allow_existing=(attempt >= 16)):
                    break

                await asyncio.sleep(3)
                # Refresh full list via '重置筛选条件' periodically without locking keyword box
                if attempt in (1, 4, 7, 10, 13, 16, 19, 22, 25):
                    await _reset_and_refresh_mabang_list()

            if not target_row:
                # Try explicit filter search once, then immediately restore full list if not found
                if target_sku or offer_id:
                    await _search_mabang_filter(target_sku or offer_id)
                    await asyncio.sleep(3)
                    await _check_mabang_alerts(target_frame, page, context=context)
                    await _try_match_row(allow_existing=True)
                if not target_row:
                    await _reset_and_refresh_mabang_list()
                    await asyncio.sleep(3)
                    await _try_match_row(allow_existing=True)

            if not target_row:
                body_rows = all_rows
                if not offer_id and target_item is not None and await body_rows.count() > 0:
                    target_row = body_rows.first
                else:
                    raise RuntimeError(f"采集入库超时：未在马帮采集列表中定位到目标商品 (offer_id={offer_id or target_url})")

            target_row_text = await target_row.inner_text()
            item_img, item_title = extract_item_cover_and_title(target_item)
            if not item_img:
                item_img = await extract_row_product_image(target_row)
            await _emit_meta(item_img, item_title)
            extracted_source_cost = extract_item_cost_cny(target_item)
            if auto_fetch_cost and extracted_source_cost is not None and on_source_cost is not None:
                resolved_q = await on_source_cost(extracted_source_cost)
                if resolved_q is not None and resolved_q > 0:
                    effective_quote_usd = float(resolved_q)

            # ---------------------------------------------------------
            # 步骤 3: 点击编辑进入详情
            # ---------------------------------------------------------
            await _notify(on_progress, "MABANG_EDIT", "进入商品详情编辑与英文标题翻译...")
            edit_btn = target_row.locator('button:has-text("编辑"), a:has-text("编辑")').first
            async with context.expect_page(timeout=25000) as new_page_info:
                await edit_btn.click()
            edit_page = await new_page_info.value
            await edit_page.wait_for_load_state("domcontentloaded")

            detail_frame = None
            for _ in range(40):
                for f in edit_page.frames:
                    if "productDetail" in f.url:
                        detail_frame = f
                        break
                if detail_frame:
                    break
                await asyncio.sleep(1)

            if not detail_frame:
                raise RuntimeError("无法打开商品详情 productDetail iframe")

            await detail_frame.locator('.el-form-item:has(label:has-text("产品标题"))').wait_for(state="visible", timeout=45000)
            await _wait_mabang_idle(detail_frame, timeout_ms=25000, settle_s=2.5)
            if not product_image:
                try:
                    detail_img = await detail_frame.evaluate(
                        """() => {
                            const imgs = Array.from(document.querySelectorAll('img[src*="alicdn.com"], img[src*="aliyuncs.com"], .el-upload-list__item img, .pic-list img'));
                            return imgs.map(im => im.currentSrc || im.src || '').find(Boolean) || '';
                        }"""
                    )
                    await _emit_meta(detail_img, "")
                except Exception:
                    pass

            # ---------------------------------------------------------
            # 步骤 4: 标题翻译 (英语)
            # ---------------------------------------------------------
            en_tab = detail_frame.locator('.el-tabs__item:has-text("英语")').first
            await en_tab.click()
            await asyncio.sleep(2)

            trans_btn = detail_frame.locator('button:has-text("标题翻译")').first
            await trans_btn.click()
            await asyncio.sleep(2)
            await _wait_mabang_idle(detail_frame, timeout_ms=20000, settle_s=3.5)

            title_input = detail_frame.locator('.el-form-item:has(label:has-text("产品标题")) input').first
            await title_input.click()
            await title_input.press("End")
            await title_input.press("Space")
            await title_input.press("Backspace")
            await title_input.press("Tab")
            await asyncio.sleep(1)
            translated_title = (await title_input.input_value()).strip()

            # ---------------------------------------------------------
            # 步骤 5: 主SKU编号设置
            # ---------------------------------------------------------
            prefix = get_product_initials(target_row_text, translated_title)
            main_sku = f"{prefix}{random.randint(100000, 999999)}"
            sku_input = detail_frame.locator('.el-form-item:has(label:has-text("主SKU编号")) input').first
            await sku_input.click()
            await sku_input.fill("")
            await sku_input.fill(main_sku)
            await sku_input.press("Tab")
            await asyncio.sleep(1.5)
            await _notify(on_progress, "MABANG_VARIANTS", f"主SKU已设为 {main_sku}，正在清洗多属性为纯英文...")

            # ---------------------------------------------------------
            # 步骤 6: 多属性变体批量翻译（并核验 1688 成本价）
            # ---------------------------------------------------------
            multi_nav = detail_frame.locator('text="多属性信息"').first
            variant_col_indices = []
            try:
                await multi_nav.wait_for(state="visible", timeout=8000)
                await multi_nav.click()
                await asyncio.sleep(2.5)
                if auto_fetch_cost:
                    try:
                        early_variants = await extract_all_mabang_variants(detail_frame)
                        variant_costs = [str(v["cost_cny"]) for v in early_variants]
                        refined_cost = pick_safe_variant_cost_cny(extracted_source_cost, variant_costs)
                        if refined_cost is not None and refined_cost != extracted_source_cost:
                            extracted_source_cost = refined_cost
                            if on_source_cost is not None:
                                resolved_q = await on_source_cost(extracted_source_cost)
                                if resolved_q is not None and resolved_q > 0:
                                    effective_quote_usd = float(resolved_q)
                    except Exception:
                        pass
                variant_col_indices = await detail_frame.evaluate(
                    """() => {
                        const ths = Array.from(document.querySelectorAll('.el-table__header th'));
                        let picIdx = -1;
                        let skuIdx = -1;
                        ths.forEach((th, idx) => {
                            const txt = th.innerText.trim();
                            if (txt.includes('属性图')) picIdx = idx;
                            if (txt.includes('sku编号')) skuIdx = idx;
                        });
                        const indices = [];
                        if (picIdx !== -1 && skuIdx !== -1) {
                            for (let i = picIdx + 1; i < skuIdx; i++) indices.push(i);
                        }
                        return indices;
                    }"""
                )
            except Exception:
                pass

            variant_ths = detail_frame.locator(".el-table__header th")
            for col_idx in variant_col_indices:
                th = variant_ths.nth(col_idx)
                th_text = (await th.inner_text()).strip()
                raw_attr_name = th_text.replace("批量修改", "").strip()
                translated_attr_name = translate_attr_name(raw_attr_name)

                batch_link = th.locator('a:has-text("批量修改")').first
                if await batch_link.count() == 0:
                    continue
                await batch_link.click()
                await asyncio.sleep(2)

                dialog = detail_frame.locator(".el-dialog").filter(has_text="批量修改属性名称")
                await dialog.wait_for(state="visible", timeout=6000)

                attr_name_input = dialog.locator('input[placeholder*="属性名称"]').last
                await attr_name_input.fill(translated_attr_name)

                option_inputs = dialog.locator('input[placeholder="请输入新的属性项名称"]')
                num_opts = await option_inputs.count()
                used_vals: Dict[str, int] = {}
                for opt_idx in range(num_opts):
                    inp = option_inputs.nth(opt_idx)
                    cur_val = await inp.input_value()
                    trans_val = await asyncio.to_thread(translate_option, cur_val, opt_idx + 1)
                    # Guarantee uniqueness across options in the same column
                    if trans_val in used_vals:
                        used_vals[trans_val] += 1
                        trans_val = f"{trans_val} #{used_vals[trans_val]}"
                    else:
                        used_vals[trans_val] = 1
                    await inp.fill(trans_val)

                confirm_btn = dialog.locator('button:has-text("确 定"), button:has-text("确定")').last
                await confirm_btn.click()
                await _wait_mabang_idle(detail_frame, timeout_ms=15000, settle_s=2.5)

            # ---------------------------------------------------------
            # 步骤 7: 三项一键生成
            # ---------------------------------------------------------
            async def click_and_confirm(th_label: str):
                th_loc = detail_frame.locator(f'.el-table__header th:has-text("{th_label}")')
                btn = th_loc.locator('a:has-text("一键生成")').first
                if await btn.count() == 0:
                    return
                await btn.click()
                await asyncio.sleep(2.5)
                for container in (detail_frame, edit_page):
                    confirm_box = container.locator('.el-message-box, .el-dialog:not([style*="display: none"])')
                    if await confirm_box.count() > 0:
                        ok_btn = confirm_box.first.locator('button:has-text("确定"), button:has-text("确 定")')
                        if await ok_btn.count() > 0 and await ok_btn.first.is_visible():
                            await ok_btn.first.click()
                            await _wait_mabang_idle(detail_frame, timeout_ms=15000, settle_s=2.0)
                            break

            await click_and_confirm("sku编号")
            await click_and_confirm("中文标题")
            await click_and_confirm("英文标题")
            await asyncio.sleep(2.5)

            # 按变体提取全部规格（跨分页完整数组）翻译后的属性、生成的 SKU 编号与各自 1688 成本价/原重
            if auto_fetch_cost or stop_before_ak:
                try:
                    parsed_variants = await extract_all_mabang_variants(detail_frame)
                    if parsed_variants:
                        extracted_variants_raw = parsed_variants
                        extracted_source_cost = max(v["cost_cny"] for v in parsed_variants)
                        if not stop_before_ak:
                            if on_variant_costs is not None:
                                vres = await on_variant_costs(parsed_variants)
                                if isinstance(vres, dict):
                                    vquotes = vres.get("variant_quotes") or []
                                    if vquotes:
                                        resolved_variant_prices = vquotes
                                    if vres.get("min_usd") is not None and vres.get("max_usd") is not None:
                                        variant_price_range = {
                                            "min_cost_cny": vres.get("min_cost"),
                                            "max_cost_cny": vres.get("max_cost"),
                                            "min_usd": vres.get("min_usd"),
                                            "max_usd": vres.get("max_usd"),
                                            "distinct_count": vres.get(
                                                "distinct_usd_count",
                                                len({f"{float(x['quote_usd']):.2f}" for x in vquotes if x.get("quote_usd")}),
                                            ),
                                            "variant_count": len(vquotes),
                                        }
                                    fb_usd = vres.get("fallback_usd") or vres.get("max_usd")
                                    if fb_usd is not None and float(fb_usd) > 0:
                                        effective_quote_usd = float(fb_usd)
                            elif on_source_cost is not None:
                                resolved_q = await on_source_cost(extracted_source_cost)
                                if resolved_q is not None and resolved_q > 0:
                                    effective_quote_usd = float(resolved_q)
                except Exception:
                    pass

            # ---------------------------------------------------------
            # 步骤 8: 保存产品与确认弹窗
            # ---------------------------------------------------------
            await _notify(on_progress, "MABANG_SAVE", "正在保存产品并准备推送到马帮产品库...")
            save_btn = detail_frame.locator('button:has-text("保存产品")').first
            await save_btn.scroll_into_view_if_needed()
            await asyncio.sleep(1)
            await save_btn.click()
            await asyncio.sleep(2.5)

            for _ in range(6):
                confirmed = False
                for container in (detail_frame, edit_page):
                    confirm_box = container.locator(".el-message-box")
                    if await confirm_box.count() > 0 and await confirm_box.first.is_visible():
                        ok_b = confirm_box.first.locator('button:has-text("确定"), button:has-text("确 定")')
                        if await ok_b.count() > 0:
                            await ok_b.first.click()
                            await _wait_mabang_idle(detail_frame, timeout_ms=20000, settle_s=3.0)
                            confirmed = True
                            break
                if confirmed:
                    break
                await asyncio.sleep(1.5)

            messages = await detail_frame.evaluate(
                """() => Array.from(document.querySelectorAll('.el-message, .el-notification, .el-message-box__message'))
                    .map(m => m.innerText.trim()).filter(Boolean)"""
            )
            ok_shot = f"pipeline_final_success_{task_id}.png" if task_id and re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id) else "pipeline_final_success.png"
            await edit_page.screenshot(path=os.path.join(SCREENSHOTS_DIR, ok_shot))

            # ---------------------------------------------------------
            # 步骤 9: 关闭编辑页并返回点击【开发完成】
            # ---------------------------------------------------------
            await edit_page.close()
            await _wait_mabang_idle(target_frame, timeout_ms=20000, settle_s=3.0)

            target_dev_row = all_rows.filter(has_text=main_sku).first
            if await target_dev_row.count() == 0 and target_sku:
                target_dev_row = all_rows.filter(has_text=target_sku).first
            if await target_dev_row.count() == 0 and offer_id:
                target_dev_row = all_rows.filter(has_text=offer_id).first
            await target_dev_row.wait_for(state="visible", timeout=25000)

            dev_btn = target_dev_row.locator('button:has-text("开发完成")').first
            await dev_btn.click()
            await asyncio.sleep(2)

            dev_box = target_frame.locator('.el-message-box__wrapper:not([style*="display: none"]), .el-message-box')
            if await dev_box.count() > 0:
                ok_b = dev_box.first.locator('button:has-text("确定"), button:has-text("确 定")')
                if await ok_b.count() > 0:
                    await ok_b.first.click()
                    await _wait_mabang_idle(target_frame, timeout_ms=25000, settle_s=4.0)

            dev_msgs = await target_frame.evaluate(
                """() => Array.from(document.querySelectorAll('.el-message, .el-notification'))
                    .map(m => m.innerText.trim()).filter(Boolean)"""
            )
        except Exception:
            if task_id and re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
                try:
                    err_shot = os.path.join(SCREENSHOTS_DIR, f"error_{task_id}.png")
                    if context.pages:
                        await context.pages[-1].screenshot(path=err_shot, timeout=15000)
                except Exception:
                    pass
            raise
        finally:
            try:
                await asyncio.wait_for(context.close(), timeout=6.0)
            except BaseException:
                pass

    # ---------------------------------------------------------
    # 步骤 10: 流转至 AK Dropshipping 执行同步、填报价与上架
    # ---------------------------------------------------------
    raw_cat = (category or "").strip()
    if not raw_cat or raw_cat.lower() in ("自动判断", "自动", "auto"):
        resolved_category = infer_ak_category(target_row_text, translated_title)
    else:
        resolved_category = raw_cat

    # 两阶段分变体重量确认模式：马帮已完成保存与「开发完成」并释放浏览器，暂停等待用户在页面填各规格重量/改价
    if stop_before_ak:
        pending_variants = list(extracted_variants_raw)
        if not pending_variants:
            single_w = None
            if isinstance(target_item, dict):
                try:
                    w_cand = float(target_item.get("weight") or 0)
                    if math.isfinite(w_cand) and w_cand > 0:
                        single_w = round(w_cand, 2)
                except (TypeError, ValueError):
                    pass
            pending_variants = [{
                "sku": main_sku,
                "attrs": ["默认规格"],
                "attr_names": ["规格"],
                "cost_cny": float(extracted_source_cost or 0.0),
                **({"weight_g": single_w} if single_w is not None else {}),
            }]
        await _notify(on_progress, "WAIT_CONFIRM", f"马帮采集完成 ({main_sku}，共 {len(pending_variants)} 个规格)，请点击「确认重价」填写各规格重量")
        return {
            "status": "WAITING_CONFIRM",
            "main_sku": main_sku,
            "translated_title": translated_title,
            "product_image": product_image,
            "product_title": product_title,
            "source_cost_cny": extracted_source_cost,
            "resolved_category": resolved_category,
            "raw_info": target_row_text[:120].strip(),
            "mabang_messages": messages + dev_msgs,
            "pending_variants": pending_variants,
            "mabang_snapshot": {
                "main_sku": main_sku,
                "translated_title": translated_title,
                "product_image": product_image,
                "product_title": product_title,
                "resolved_category": resolved_category,
                "raw_info": target_row_text[:120].strip(),
            },
        }

    if auto_fetch_cost and effective_quote_usd <= 0:
        if extracted_source_cost is not None and on_source_cost is not None:
            resolved_q = await on_source_cost(extracted_source_cost)
            if resolved_q is not None and resolved_q > 0:
                effective_quote_usd = float(resolved_q)
    if effective_quote_usd <= 0:
        raise RuntimeError("未能从马帮/1688获取到有效进货价，请改用「手动填成本」或「直接填美元」重试")

    price_str = f"{float(effective_quote_usd):.2f}"
    weight_note = f" / {float(weight_g):.0f}g" if weight_g is not None and float(weight_g) > 0 else ""
    if (
        variant_price_range
        and variant_price_range.get("min_usd") is not None
        and variant_price_range.get("max_usd") is not None
        and float(variant_price_range["min_usd"]) != float(variant_price_range["max_usd"])
    ):
        price_note = f"多规格分价 ${float(variant_price_range['min_usd']):.2f}~${float(variant_price_range['max_usd']):.2f}"
    else:
        price_note = f"报价 ${price_str}"
    await _notify(on_progress, "AK_START", f"马帮开发完成 ({main_sku})，进入 AK 自动同步与{price_note}{weight_note} 上架 (分类: {resolved_category})...")
    ak_res = await execute_ak_pipeline(
        mabang_product_title=translated_title,
        custom_price=price_str,
        main_sku=main_sku,
        shipping_template=shipping_template,
        category=resolved_category,
        custom_weight_g=weight_g,
        variant_prices=resolved_variant_prices or None,
        headless=headless_ak,
        on_progress=on_progress,
        task_id=task_id,
        worker_slot=worker_slot,
    )
    if not product_image and ak_res.get("product_image"):
        product_image = normalize_product_image_url(ak_res.get("product_image"))

    return {
        "main_sku": main_sku,
        "translated_title": translated_title,
        "product_image": product_image,
        "product_title": product_title,
        "source_cost_cny": extracted_source_cost,
        "resolved_quote_usd": round(float(effective_quote_usd), 2),
        "variant_quotes": resolved_variant_prices,
        "variant_price_range": variant_price_range,
        "resolved_category": resolved_category,
        "raw_info": target_row_text[:120].strip(),
        "mabang_messages": messages + dev_msgs,
        "ak_result": ak_res,
        "status": "SUCCESS",
    }


if __name__ == "__main__":
    url = "https://detail.1688.com/offer/677369913977.html?sourceId=V1-6ca3ca0b9a96a4312dd10c458eebe07c-S04&spm=a26352.b28411319/2508.0.0"
    res = asyncio.run(execute_mabang_pipeline(url, quote_usd=28.25))
    print("\n[+] 最终执行结果:", res)
