import asyncio
from collections import Counter
import json
import math
import os
import re
import shutil
import threading
from typing import Any, Awaitable, Callable, Dict, List, Optional
from playwright.async_api import async_playwright

from config import load_local_env

load_local_env()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SESSION_ROOT = os.path.expanduser("~/.link_generation/sessions")
AK_SESSION_DIR = os.path.abspath(
    os.path.expanduser(os.getenv("AK_SESSION_DIR") or os.path.join(DEFAULT_SESSION_ROOT, "ak_session"))
)
SCREENSHOTS_DIR = os.path.join(BASE_DIR, "debug_screenshots")


async def _notify(on_progress: Optional[Callable[[str, str], Awaitable[None]]], stage: str, msg: str) -> None:
    print(f"[AK][{stage}] {msg}")
    if on_progress is not None:
        try:
            await on_progress(stage, msg)
        except Exception:
            pass


def normalize_product_image_url(raw: Any) -> str:
    """Normalize an extracted product cover URL (handles protocol-relative alicdn URLs; skips icons/HTML)."""
    txt = str(raw or "").strip()
    if not txt:
        return ""
    if txt.startswith("//"):
        txt = "https:" + txt
    low = txt.lower()
    if not low.startswith(("http://", "https://")):
        return ""
    if any(
        skip in low
        for skip in (
            ".svg",
            "data:image",
            "loading",
            "placeholder",
            "noimg",
            "logo-large",
            "icon_shopify",
            "1688.com/offer",
            "item.taobao.com",
            "detail.tmall.com",
            ".html",
        )
    ):
        return ""
    return txt[:1024]


async def extract_row_product_image(row_locator) -> str:
    """Extract the first genuine product thumbnail URL from a Mabang/AK table row."""
    if row_locator is None:
        return ""
    try:
        candidates = await row_locator.evaluate(
            """(row) => Array.from(row.querySelectorAll('img')).map(im => ({
                src: im.currentSrc || im.getAttribute('src') || im.getAttribute('data-src') || '',
                w: Number(im.naturalWidth || 0)
            }))"""
        )
        for cand in candidates or []:
            norm = normalize_product_image_url(cand.get("src"))
            if norm and (cand.get("w", 0) == 0 or cand.get("w", 0) >= 32):
                return norm
    except Exception:
        pass
    return ""


_SLOT_SEED_LOCK = threading.Lock()


def prepare_slot_session_dir(base_dir: str, worker_slot: int = 0) -> str:
    """
    Return an isolated Chromium user_data_dir per concurrent worker slot so parallel browsers
    never collide on SingletonLock. Non-zero slots inherit cookies/storage from slot 0 when created.
    """
    resolved_base = os.path.abspath(os.path.expanduser(base_dir))
    if worker_slot <= 0:
        os.makedirs(resolved_base, exist_ok=True)
        return resolved_base

    slot_dir = f"{resolved_base}_w{worker_slot}"
    with _SLOT_SEED_LOCK:
        os.makedirs(slot_dir, exist_ok=True)
        slot_cookies = os.path.join(slot_dir, "Default", "Cookies")
        base_default = os.path.join(resolved_base, "Default")
        if not os.path.exists(slot_cookies) and os.path.isdir(base_default):
            slot_default = os.path.join(slot_dir, "Default")
            os.makedirs(slot_default, exist_ok=True)
            base_state = os.path.join(resolved_base, "Local State")
            if os.path.isfile(base_state):
                try:
                    shutil.copy2(base_state, os.path.join(slot_dir, "Local State"))
                except Exception:
                    pass
            for entry in ("Cookies", "Login Data", "Preferences", "Web Data", "Local Storage", "Session Storage", "Network"):
                src = os.path.join(base_default, entry)
                dst = os.path.join(slot_default, entry)
                if os.path.exists(dst) or not os.path.exists(src):
                    continue
                try:
                    if os.path.isdir(src):
                        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("*LOCK*", "Singleton*"))
                    else:
                        shutil.copy2(src, dst)
                except Exception:
                    pass
    return slot_dir


def _clean_locks(session_dir: str) -> None:
    """Remove stale Chromium lock files, iCloud conflict duplicates (e.g. 'LOCK 2'), and crash flags."""
    if not session_dir or not os.path.isdir(session_dir):
        return
    for item in ("SingletonLock", "SingletonCookie", "SingletonSocket", "RunningChromeVersion"):
        p = os.path.join(session_dir, item)
        if os.path.exists(p) or os.path.islink(p):
            try:
                os.remove(p)
            except Exception:
                pass
    # Clean iCloud/sync conflict duplicates like "Local State 2", "RunningChromeVersion 3", "LOCK 2"
    conflict_re = re.compile(r"^(?:Singleton\w+|RunningChromeVersion|Local State|LOCK|.*-(?:wal|shm|journal))\s+\d+$")
    for scan_dir in (session_dir, os.path.join(session_dir, "Default")):
        if not os.path.isdir(scan_dir):
            continue
        try:
            for name in os.listdir(scan_dir):
                if conflict_re.match(name):
                    p = os.path.join(scan_dir, name)
                    if os.path.isfile(p) or os.path.islink(p):
                        try:
                            os.remove(p)
                        except Exception:
                            pass
        except Exception:
            pass
    # Normalize Preferences exit_type so Chrome never shows "Restore pages" or profile warning bubbles
    pref_path = os.path.join(session_dir, "Default", "Preferences")
    if os.path.isfile(pref_path):
        try:
            with open(pref_path, "r", encoding="utf-8") as f:
                prefs = json.load(f)
            prof = prefs.get("profile")
            if isinstance(prof, dict) and (prof.get("exit_type") != "Normal" or prof.get("exited_cleanly") is not True):
                prof["exit_type"] = "Normal"
                prof["exited_cleanly"] = True
                with open(pref_path, "w", encoding="utf-8") as f:
                    json.dump(prefs, f, ensure_ascii=False)
        except Exception:
            pass


async def _find_matching_row(container, main_sku: str, keywords: list, product_id: Optional[str] = None):
    """Locate product row in Arco table using product_id first, then main_sku, then title keywords."""
    rows = container.locator(".arco-table-tr")
    probes = []
    if product_id:
        probes.append(str(product_id).strip())
    if main_sku:
        probes.append(main_sku)
    probes.extend(keywords or [])
    for kw in probes:
        kw_clean = (kw or "").strip()
        if not kw_clean:
            continue
        loc = rows.filter(has_text=kw_clean).first
        if await loc.count() > 0:
            return loc
    return None


async def _wait_table_loaded(page, timeout_ms: int = 18000) -> None:
    """Wait for Arco table loading spinner (.arco-spin-loading) to finish on slow/VPN networks."""
    spinner = page.locator(".arco-table .arco-spin-loading, .arco-spin-loading")
    try:
        deadline = asyncio.get_running_loop().time() + timeout_ms / 1000.0
        while await spinner.count() > 0:
            remaining = max(500, int((deadline - asyncio.get_running_loop().time()) * 1000))
            await spinner.first.wait_for(state="detached", timeout=remaining)
    except Exception:
        pass
    await asyncio.sleep(1.2)


async def _click_ak_reset_or_clear(page) -> None:
    """Click AK '重置' button (or clear filter inputs) and wait for table reload."""
    reset_btn = page.locator('button:has-text("重置"), .arco-btn:has-text("重置")').first
    if await reset_btn.count() > 0:
        try:
            await reset_btn.click()
            await _wait_table_loaded(page)
            return
        except Exception:
            pass
    for ph in ("请输入商品ID", "请输入商品名称"):
        inp = page.locator(f'input[placeholder="{ph}"]').first
        if await inp.count() > 0:
            try:
                await inp.fill("")
            except Exception:
                pass
    query_btn = page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first
    if await query_btn.count() > 0:
        try:
            await query_btn.click()
            await _wait_table_loaded(page)
        except Exception:
            pass


async def _switch_ak_tab(page, tab_name: str, query_marker: str) -> None:
    """Switch AK product-management tab, verify active tab text, and wait for backend query + spinner."""
    tab_loc = page.locator(f'.arco-tabs-tab:has-text("{tab_name}")').first
    for _ in range(2):
        try:
            async with page.expect_response(
                lambda r: "products/query" in r.url and query_marker in r.url,
                timeout=18000,
            ):
                await tab_loc.click()
        except Exception:
            try:
                await tab_loc.click()
            except Exception:
                pass
        await _wait_table_loaded(page)
        active_tab = page.locator(".arco-tabs-tab-active").first
        try:
            if await active_tab.count() > 0 and tab_name in (await active_tab.inner_text() or ""):
                return
        except Exception:
            return
        await asyncio.sleep(1.5)


async def _find_in_ak_tab_with_retries(
    page,
    tab_name: str,
    query_marker: str,
    main_sku: str,
    keywords: list,
    product_id: Optional[str] = None,
    max_rounds: int = 3,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]] = None,
):
    """Find a product row in an AK tab robustly across VPN latency, Arco tab lag, and stale lists."""
    for round_idx in range(max_rounds):
        if round_idx > 0:
            await _notify(on_progress, "AK_RETRY", f"【{tab_name}】未立即刷出商品，第 {round_idx + 1} 次刷新页面重试...")
            await _goto_with_retry(page, "https://ht-web.akdropshipping.com/product/product-management", timeout=45000)
            await asyncio.sleep(4)

        await _switch_ak_tab(page, tab_name, query_marker)
        main_table = page.locator(".arco-table:visible").first

        # Strategy 1: Direct check on default page 1 (newest items usually sit at the top)
        row = await _find_matching_row(main_table, main_sku, keywords, product_id=product_id)
        if row is not None:
            return row

        query_btn = page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first

        # Strategy 2: Exact search by product_id (most reliable when already known)
        id_input = page.locator('input[placeholder="请输入商品ID"]').first
        if product_id and await id_input.count() > 0:
            await _click_ak_reset_or_clear(page)
            await id_input.fill(str(product_id))
            await query_btn.click()
            await _wait_table_loaded(page)
            row = await _find_matching_row(main_table, main_sku, keywords, product_id=product_id)
            if row is not None:
                return row

        # Strategy 3: Search by English title prefix
        name_input = page.locator('input[placeholder="请输入商品名称"]').first
        if keywords and await name_input.count() > 0:
            await _click_ak_reset_or_clear(page)
            await name_input.fill(keywords[0][:18])
            await query_btn.click()
            await _wait_table_loaded(page)
            row = await _find_matching_row(main_table, main_sku, keywords, product_id=product_id)
            if row is not None:
                return row

        # Strategy 4: Reset filters to refresh full list
        await _click_ak_reset_or_clear(page)
        row = await _find_matching_row(main_table, main_sku, keywords, product_id=product_id)
        if row is not None:
            return row

        if round_idx + 1 < max_rounds:
            await asyncio.sleep(3)
    return None


async def _click_publish_and_confirm(page, caiji_row, on_progress=None) -> str:
    """Click '上架' on a 采集商品 row and reliably handle modal/popconfirm + already-online rows."""
    publish_btn = caiji_row.locator('a:has-text("上架"), button:has-text("上架")').first
    if await publish_btn.count() == 0:
        unpublish_btn = caiji_row.locator('a:has-text("下架"), button:has-text("下架")').first
        if await unpublish_btn.count() > 0:
            await _notify(on_progress, "AK_PUBLISH", "检测到该商品已在【上架商品】状态，直接提取前台链接...")
            return "ALREADY_ONLINE"
        raise RuntimeError("当前商品行未找到【上架】按钮（可能页面仍处于加载或状态异常）")

    await publish_btn.scroll_into_view_if_needed(timeout=10000)
    await publish_btn.click()

    # Wait up to 6s for Arco modal or popconfirm confirmation dialog
    confirm_container = page.locator(".arco-modal:visible, .arco-popconfirm:visible").first
    try:
        await confirm_container.wait_for(state="visible", timeout=6000)
        ok_b = confirm_container.locator('button:has-text("确定"), button:has-text("确认"), .arco-btn-primary').last
        if await ok_b.count() > 0:
            await ok_b.click()
            await _notify(on_progress, "AK_PUBLISH", "已点击【上架】确认弹窗，等待 AK 后台完成状态切换...")
    except Exception:
        # Some AK builds publish directly without a modal
        pass

    await asyncio.sleep(4)
    await _wait_table_loaded(page)
    return "PUBLISHED"


AK_SHIPPING_TEMPLATES = [
    "普货 包邮",
    "菜鸟特货包邮",
    "带电包邮模板",
    "巴西仿牌-包邮",
    "普货 运费自动计算",
    "特货 运费自动计算",
    "电池 运费自动计算",
    "美国无忧包邮",
    "智利包邮",
    "法国包邮",
    "西班牙包邮",
]

AK_SHIPPING_ALIASES = {
    "特货包邮": "菜鸟特货包邮",
    "菜鸟特货": "菜鸟特货包邮",
    "带电包邮": "带电包邮模板",
    "电池包邮": "带电包邮模板",
    "仿牌包邮": "巴西仿牌-包邮",
    "巴西仿牌包邮": "巴西仿牌-包邮",
    "普货自动计算": "普货 运费自动计算",
    "特货自动计算": "特货 运费自动计算",
    "电池自动计算": "电池 运费自动计算",
    "带电自动计算": "电池 运费自动计算",
}

AK_CATEGORY_PRESETS = [
    "自动判断",
    "T恤(T-Shirts)",
    "Shirts",
    "女式衬衫（带纽扣）(Women Shirt)",
    "Polo衫(Polo Shirts)",
    "连衣裙(Dresses)",
    "半身裙(Skirts)",
    "休闲短裤(Casual Shorts)",
    "休闲裤(Casual Pants)",
    "牛仔裤(Jeans)",
    "套头衫(Pullovers)",
    "卫衣帽衫(Hoodies & Sweatshirts)",
    "夹克(Jackets)",
    "比基尼套装(Bikinis Set)",
    "沙滩裙/沙滩上衣/披纱(Cover-Ups)",
    "阅读镜(Reading Glasses)",
    "太阳镜(Sunglasses)",
    "戒指(Rings)",
    "项链(Necklace)",
    "耳饰(Earrings)",
    "手链(Bracelets)",
    "厨房收纳用品(Kitchen Storage & Organization)",
    "收纳篮(Storage Baskets)",
    "手机包/手机壳(Mobile Phone Cases & Covers)",
    "桌面装饰灯(Table Lamps)",
    "耳机(Earphones & Headphones)",
    "双肩背包(Backpacks)",
    "Quartz Wristwatches",
    "男士休闲鞋(Men's Casual Shoes)",
    "Makeup Tools & Accessories",
    "养猫用品(Cat Supplies)",
    "养狗用品(Dog Supplies)",
]

_CATEGORY_NOISE_PATTERNS = (
    "urine bag",
    "sex toy",
    "dental storage",
    "shoe film",
    "birdwatching",
    "key rings",
    "car lights",
    "dispenser robot",
    "baby clothing",
    "children's clothing",
    "maternity",
    "muslim fashion",
    "pet products",
    "toy ",
)


def infer_ak_category(zh_title: str = "", en_title: str = "") -> str:
    """Infer a verified AK Dropshipping leaf category name from Chinese/English product titles."""
    zh = (zh_title or "").strip().lower()
    en = (en_title or "").strip().lower()
    combined = f"{zh} {en}"

    # Detect explicit women/men cues for apparel leaves that split by gender in AK
    has_women = any(k in zh for k in ("女装", "女士", "女款", "女式", "女夏", "女冬", "女秋", "女春", "女")) or bool(
        re.search(r"\b(?:women'?s?|ladies|female|girls?)\b", en)
    )
    has_men = any(k in zh for k in ("男装", "男士", "男款", "男式", "短裤男", "男")) or bool(
        re.search(r"\b(?:men'?s?|male)\b", en)
    )
    is_women_only = has_women and not has_men

    zh_en_rules = [
        # 1. Explicit pet products (STRICT pet-only cues; NEVER bare 'collar' which matches shirt stand-collar!)
        (
            ("猫隧道", "猫抓板", "猫窝", "养猫", "猫砂", "猫玩具", "猫咪", "猫爬架", "猫笼", "猫粮", "猫碗", "猫项圈"),
            (r"\bcat\s+(?:toy|bed|tunnel|bowl|tree|collar|litter|cage|scratch|suppl)",),
            "养猫用品(Cat Supplies)",
        ),
        (
            ("宠物用品", "宠物", "牵引绳", "狗窝", "狗链", "养狗", "狗狗", "狗玩具", "狗项圈", "狗衣", "宠物衣"),
            (r"\b(?:pet\s+(?:suppl|toy|bed|collar|leash|harness|bowl|cage|tunnel|clothes)|dog\s+(?:collar|leash|harness|bed|toy|bowl|coat|clothes|suppl)|puppy)\b",),
            "养狗用品(Dog Supplies)",
        ),
        # 2. Eyewear / Electronics / Lighting / Jewelry / Watches
        (("老花", "近视", "防蓝光", "镜片", "眼镜"), (r"\b(?:reading\s+glass|eyeglass|lens\s+patch|lens\s+sticker|spectacle)s?\b",), "阅读镜(Reading Glasses)"),
        (("太阳镜", "墨镜", "偏光镜"), (r"\bsunglass",), "太阳镜(Sunglasses)"),
        (("手机膜", "钢化膜", "屏幕保护膜"), (r"\bscreen\s+protector",), "屏幕保护用品(Screen Protectors)"),
        (("手机壳", "保护壳", "手机套"), (r"\b(?:phone\s+case|iphone\s+case|mobile\s+cover)s?\b",), "手机包/手机壳(Mobile Phone Cases & Covers)"),
        (("台灯", "小夜灯", "吊灯", "壁灯", "灯带", "露营灯", "补光灯"), (r"\b(?:lamp|night\s+light|ring\s+light|lantern|chandelier)s?\b",), "桌面装饰灯(Table Lamps)"),
        (("吊坠",), (r"\bpendants?\b",), "项链吊坠(Pendants)"),
        (("项链", "锁骨链", "颈链"), (r"\b(?:necklace|choker)s?\b",), "项链(Necklace)"),
        (("耳环", "耳钉", "耳坠", "耳夹", "耳饰"), (r"\b(?:earring|ear\s+stud)s?\b",), "耳饰(Earrings)"),
        (("手镯",), (r"\bbangles?\b",), "手镯(Bangles)"),
        (("脚链",), (r"\banklets?\b",), "脚链(Anklets)"),
        (("手链", "手串"), (r"\bbracelets?\b",), "手链(Bracelets)"),
        (("手表", "腕表", "智能表", "石英表", "机械表", "机械机芯"), (r"\b(?:wristwatch|smartwatch|watch(?:es)?)\b",), "Quartz Wristwatches"),
        (("戒指", "指环", "戒圈"), (r"(?<!key\s)\brings?\b", r"\bsignet\b"), "戒指(Rings)"),
        # 3. Apparel & Swimwear (ordered from most specific garment types to general tops)
        (("比基尼", "泳衣", "泳装", "分体泳", "三点式", "连体泳"), (r"\b(?:bikini|swimwear|swimsuit|bathing\s+suit)s?\b",), "比基尼套装(Bikinis Set)"),
        (("沙滩防晒", "防晒衫", "防晒衣", "沙滩裙", "沙滩上衣", "披纱", "罩衫"), (r"\b(?:cover-?ups?|beach\s+(?:shirt|dress|kimono)|sun\s+shirt)\b",), "沙滩裙/沙滩上衣/披纱(Cover-Ups)"),
        (("连衣裙", "吊带裙", "长裙", "晚礼服", "礼服裙"), (r"\bdresses?\b",), "连衣裙(Dresses)"),
        (("半身裙", "短裙", "百褶裙", "包臀裙", "a字裙"), (r"\bskirts?\b",), "半身裙(Skirts)"),
        (("牛仔裤",), (r"\b(?:jeans|denim\s+(?:pants|trousers))\b",), "牛仔裤(Jeans)" if is_women_only else "Jeans"),
        (("沙滩短裤", "沙滩裤", "泳裤"), (r"\b(?:board\s+shorts|swim\s+trunks)\b",), "沙滩短裤(Board Shorts)"),
        (("短裤", "五分裤", "中裤", "热裤", "工装短裤", "休闲短裤", "牛仔短裤"), (r"\bshorts\b",), "短裤(Shorts)" if is_women_only else "休闲短裤(Casual Shorts)"),
        (("阔腿裤", "休闲裤", "工装裤", "西装裤", "卫裤", "运动裤", "长裤", "打底裤", "裤子"), (r"\b(?:pants|trousers|sweatpants|joggers|leggings)\b",), "长裤/九分七分五分裤(Pants & Capris)" if is_women_only else "休闲裤(Casual Pants)"),
        (("polo", "翻领短袖"), (r"\bpolo(?:\s+shirt)?s?\b",), "Polo衫(Polo Shirts)"),
        (("开衫",), (r"\bcardigans?\b",), "开衫(Cardigan)"),
        (("针织衫", "毛衣", "套头衫", "高领针织"), (r"\b(?:sweater|knitwear|pullover)s?\b",), "套头衫(Pullovers)"),
        (("卫衣", "帽衫"), (r"\b(?:hoodie|sweatshirt)s?\b",), "卫衣帽衫(Hoodies & Sweatshirts)"),
        (("羽绒服", "羽绒马甲"), (r"\bdown\s+coats?\b",), "羽绒服/羽绒背心(Down Coats)"),
        (("风衣",), (r"\btrench(?:\s+coat)?s?\b",), "风衣(Trench)"),
        (("棒球服", "夹克", "外套", "皮衣", "牛仔外套", "冲锋衣", "棉服"), (r"\b(?:jacket|coat|bomber|parka|windbreaker|overshirt)s?\b",), "夹克(Jackets)"),
        (("西服", "西装"), (r"\b(?:blazers?|dress\s+suits?|business\s+suits?)\b",), "西服套装(Suits)"),
        (("衬衣", "衬衫", "雪纺衫", "格子衫", "条纹衫"), (r"(?<!t-)(?<!t\s)(?<!sweat)(?<!under)\bshirts?\b", r"\bblouses?\b"), "女式衬衫（带纽扣）(Women Shirt)" if is_women_only else "Shirts"),
        (("内衣", "文胸", "睡衣", "家居服"), (r"\b(?:pajama|lingerie|underwear|bra)s?\b",), "Pajama Sets"),
        (("背心", "吊带"), (r"\b(?:tank\s+top|camisole|cami)s?\b",), "背心，吊带(Tanks & Camis)" if is_women_only else "背心(Tank Tops)"),
        (("t恤", "短袖", "文化衫", "打底衫", "上衣"), (r"\b(?:t-?shirts?|tees?)\b",), "T恤(T-Shirts)"),
        # 4. Shoes / Bags / Beauty
        (("拖鞋",), (r"\bslippers?\b",), "男士拖鞋(Men's Slippers)"),
        (("凉鞋",), (r"\bsandals?\b",), "男士凉鞋(Men's Sandals)"),
        (("运动鞋", "靴子", "皮鞋", "休闲鞋", "板鞋"), (r"\b(?:shoe|sneaker|boot)s?\b",), "男士休闲鞋(Men's Casual Shoes)"),
        (("化妆包",), (r"\bcosmetic\s+bag",), "化妆包(Cosmetic Bags & Cases)"),
        (("钱包", "卡包", "零钱包"), (r"\b(?:wallet|coin\s+purse|card\s+holder)s?\b",), "钱包(Wallets)"),
        (("背包", "双肩包", "斜挎包", "手提包", "女包", "男包", "书包"), (r"\b(?:backpack|handbag|crossbody|tote\s+bag)s?\b",), "双肩背包(Backpacks)"),
        (("化妆", "口红", "眼影", "粉底", "美妆", "粉扑", "美甲"), (r"\b(?:makeup|cosmetic|lipstick|eyeshadow|beauty)\b",), "Makeup Tools & Accessories"),
        # 5. Kitchen / Storage / Audio / Chargers / Toys / Fitness / Tools
        (("沥水", "水槽", "厨房", "碗架", "砧板", "菜板", "餐具", "厨具"), (r"\b(?:kitchen|drain\s+basket|dish\s+rack|sink|cutlery|utensil|cookware)\b",), "厨房收纳用品(Kitchen Storage & Organization)"),
        (("收纳盒", "收纳箱", "整理箱"), (r"\b(?:storage\s+box|storage\s+bin)s?\b",), "Storage Boxes & Bins"),
        (("收纳", "置物", "衣架", "鞋架"), (r"\b(?:storage|organizer|rack|shelf|hanger)s?\b",), "收纳篮(Storage Baskets)"),
        (("音箱", "音响"), (r"\bspeakers?\b",), "扬声器/音箱(Speakers)"),
        (("耳机", "蓝牙耳机", "耳塞"), (r"\b(?:headphone|earphone|earbud)s?\b",), "耳机(Earphones & Headphones)"),
        (("充电器", "充电头", "快充"), (r"\bchargers?\b",), "充电器(Chargers)"),
        (("数据线", "充电线"), (r"\b(?:usb\s+cable|charging\s+cable|data\s+cable)s?\b",), "数码线材(Digital Cables)"),
        (("积木",), (r"\bbuilding\s+blocks?\b",), "积木(Blocks)"),
        (("玩具", "模型", "手办", "玩偶", "毛绒"), (r"\b(?:toy|puzzle|plush|doll)s?\b",), "填充/毛绒动物(Stuffed & Plush Animals)"),
        (("瑜伽",), (r"\byoga\b",), "瑜伽用品(Yoga Equipment)"),
        (("健身器材", "哑铃", "跳绳", "弹力带", "健腹轮", "握力器"), (r"\b(?:fitness\s+equip|dumbbell|jump\s+rope|resistance\s+band|gym\s+equip)s?\b",), "便携健身器材(Portable Fitness Equipment)"),
        (("扳手",), (r"\bwrench(?:es)?\b",), "扳手(Wrench)"),
        (("螺丝刀", "工具", "电钻", "五金"), (r"\b(?:screwdriver|drill|hardware\s+tool)s?\b",), "螺丝刀(Screwdriver)"),
        (("饰品", "首饰", "宝石"), (r"\b(?:jewelry|gemstone)\b",), "首饰套装(Jewelry Sets)"),
    ]
    for zh_kws, en_pats, cat in zh_en_rules:
        if any(k in combined for k in zh_kws):
            return cat
        if any(re.search(pat, en) for pat in en_pats):
            return cat
    return "收纳篮(Storage Baskets)"


async def _wait_modal_loaded(modal, timeout_ms: int = 15000) -> None:
    """Wait for Arco modal table spinner (.arco-spin-loading) to detach before inspecting rows."""
    spinner = modal.locator(".arco-spin-loading")
    try:
        deadline = asyncio.get_running_loop().time() + timeout_ms / 1000.0
        while await spinner.count() > 0:
            remaining = max(500, int((deadline - asyncio.get_running_loop().time()) * 1000))
            await spinner.first.wait_for(state="detached", timeout=remaining)
    except Exception:
        pass
    await asyncio.sleep(0.8)


async def _select_online_title_link(online_row, keywords: list):
    """Pick the AK product title link in 上架商品, excluding 原商品地址 (1688 source link) and row action links."""
    candidates = online_row.locator("a.arco-link")
    for excluded in ("原商品地址", "下架", "编辑", "删除"):
        candidates = candidates.filter(has_not_text=excluded)
    for kw in keywords:
        kw_clean = (kw or "").strip()
        if not kw_clean:
            continue
        matched = candidates.filter(has_text=kw_clean).first
        if await matched.count() > 0:
            return matched
    return candidates.first


def _build_category_search_terms(cat_name: str) -> list:
    """Build ordered search terms supporting bilingual '中文(English)' and plain keywords."""
    raw = (cat_name or "").strip()
    terms = []
    if raw:
        terms.append(raw)
        m_bi = re.match(r"^(.+?)\(([^()]+)\)$", raw)
        if m_bi:
            zh_part = m_bi.group(1).strip()
            en_part = m_bi.group(2).strip()
            if en_part:
                terms.append(en_part)
            if zh_part:
                terms.append(zh_part)
    words = [w for w in re.split(r"[\s&,/()]+", raw) if len(w) >= 3]
    for t in words + ["收纳篮(Storage Baskets)", "Storage Baskets", "Home"]:
        t_clean = (t or "").strip()
        if t_clean and t_clean not in terms:
            terms.append(t_clean)
    return terms


async def _pick_best_visible_category_option(opt_locator, term: str):
    """Pick the best visible option, preferring exact adult leaf matches and avoiding false-positive/baby/pet leaves."""
    cnt = await opt_locator.count()
    if cnt <= 0:
        return None
    term_low = term.lower()
    is_pet_query = any(w in term_low for w in ("cat", "dog", "pet", "猫", "狗", "宠"))
    explicit_noise = {p for p in _CATEGORY_NOISE_PATTERNS if p in term_low}
    if is_pet_query:
        explicit_noise.add("pet products")
    scored = []
    limit = min(cnt, 25)
    for i in range(limit):
        opt = opt_locator.nth(i)
        try:
            txt = (await opt.inner_text() or "").strip()
        except Exception:
            continue
        if not txt:
            continue
        low = txt.lower()
        if term_low not in low:
            continue
        leaf_low = low.split("/")[-1].strip()
        is_noise = any(p in low and p not in explicit_noise for p in _CATEGORY_NOISE_PATTERNS)
        score = 0
        if leaf_low == term_low:
            score += 100
        elif leaf_low.endswith(f"({term_low})") or leaf_low.startswith(f"{term_low}("):
            score += 90
        elif term_low in leaf_low:
            score += 50
        else:
            score += 10
        if is_noise:
            score -= 80
        scored.append((score, -len(leaf_low), i, opt))
    if scored:
        scored.sort(key=lambda item: (item[0], item[1], -item[2]), reverse=True)
        return scored[0][3]
    matched = opt_locator.filter(has_text=term).first
    if await matched.count() > 0:
        return matched
    return None


async def _select_category_option(page, cat_item, cat_name: str) -> str:
    """Search AK category cascader using bilingual/leaf-aware priority and safe disambiguation."""
    candidates = _build_category_search_terms(cat_name)
    opt_locator = page.locator(".arco-select-option:visible, .arco-cascader-option:visible")
    for term in candidates:
        try:
            if hasattr(cat_item, "is_visible") and not await cat_item.is_visible():
                wrapper = page.locator("#categoryId").first
                if await wrapper.count() > 0:
                    await wrapper.click()
                    await asyncio.sleep(0.3)
            await cat_item.click()
        except Exception:
            wrapper = page.locator("#categoryId").first
            if await wrapper.count() > 0:
                await wrapper.click()
                await asyncio.sleep(0.3)
            await cat_item.click(force=True)
        await asyncio.sleep(0.5)
        await cat_item.fill("")
        await cat_item.fill(term)
        await asyncio.sleep(1.0)
        try:
            await opt_locator.first.wait_for(state="visible", timeout=4000)
        except Exception:
            continue
        picked = await _pick_best_visible_category_option(opt_locator, term)
        if picked is not None:
            await picked.click()
            await asyncio.sleep(2.0)
            return term
    # Last-resort fallback: if any visible option remains after trying all candidate terms
    if await opt_locator.count() > 0:
        await opt_locator.first.click()
        await asyncio.sleep(1.5)
        return candidates[-1]
    raise RuntimeError(f"未能在 AK 商品分类下拉列表中匹配到可用分类 (关键词={cat_name})")


async def _pick_shipping_option(page, tpl_name: str):
    """Match AK shipping template option normalizing whitespace and mapping real AK template aliases."""
    raw_name = (tpl_name or "普货 包邮").strip()
    target_norm = re.sub(r"\s+", "", raw_name)
    alias_target = AK_SHIPPING_ALIASES.get(target_norm, "")
    alias_norm = re.sub(r"\s+", "", alias_target) if alias_target else ""

    options = page.locator(".arco-select-option:visible")
    cnt = await options.count()
    if cnt == 0:
        options = page.locator(".arco-select-option")
        cnt = await options.count()

    texts = []
    for i in range(cnt):
        opt = options.nth(i)
        txt = re.sub(r"\s+", "", (await opt.inner_text() or "").strip())
        texts.append((opt, txt))

    # 1. Exact or substring match against requested template name
    for opt, txt in texts:
        if txt == target_norm or (target_norm and target_norm in txt):
            return opt
    # 2. Match against real AK template alias (e.g. 特货包邮 -> 菜鸟特货包邮, 带电包邮 -> 带电包邮模板)
    if alias_norm:
        for opt, txt in texts:
            if txt == alias_norm or alias_norm in txt:
                return opt
    # 3. Safe fallback to default 普货包邮
    for opt, txt in texts:
        if "普货包邮" in txt:
            return opt
    return options.first


async def launch_persistent_browser(p, user_data_dir: str, headless: bool):
    """Launch persistent Chromium/Chrome context cleanly outside iCloud sync with crash-bubble suppression."""
    resolved_dir = os.path.abspath(os.path.expanduser(user_data_dir))
    os.makedirs(resolved_dir, exist_ok=True)
    _clean_locks(resolved_dir)
    args = [
        "--disable-session-crashed-bubble",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if headless:
        args.append("--headless=new")
    kwargs: Dict[str, Any] = dict(
        user_data_dir=resolved_dir,
        headless=headless,
        viewport={"width": 1440, "height": 900},
        args=args,
    )
    try:
        return await p.chromium.launch_persistent_context(**kwargs)
    except Exception as exc:
        if "Executable doesn't exist" in str(exc) or os.path.exists("/Applications/Google Chrome.app"):
            return await p.chromium.launch_persistent_context(channel="chrome", **kwargs)
        raise


async def _launch_ak_context(p, user_data_dir: str, headless: bool):
    return await launch_persistent_browser(p, user_data_dir, headless)


async def _goto_with_retry(page, url: str, timeout: int = 60000, attempts: int = 2) -> None:
    """Navigate with a single retry on transient network/socket timeouts (e.g. Errno 60)."""
    last_exc = None
    for idx in range(attempts):
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            return
        except Exception as exc:
            last_exc = exc
            if idx + 1 < attempts:
                await asyncio.sleep(2)
    raise last_exc  # type: ignore[misc]


async def _ensure_ak_frontend_logged_in(
    new_page,
    product_id: Optional[str] = None,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]] = None,
) -> None:
    """
    Log into https://web.akdropshipping.com via Email login when redirected to /login?redirect=...
    so product landing pages open cleanly as https://web.akdropshipping.com/akproducts/<id>.
    """
    cur_url = (getattr(new_page, "url", "") or "")
    if "/login" not in cur_url.lower():
        return

    load_local_env()
    email = os.getenv("AK_FRONTEND_EMAIL", "").strip()
    pwd = os.getenv("AK_FRONTEND_PASSWORD", "").strip()
    if not email or not pwd:
        return

    await _notify(on_progress, "AK_FRONTEND_LOGIN", "检测到 AK 前台未登录，正在通过邮箱账号自动登录...")
    target_path = f"/akproducts/{product_id}" if product_id else "/"
    login_url = f"https://web.akdropshipping.com/login-by-email?redirect={target_path}"

    try:
        if "/login-by-email" not in cur_url.lower():
            # Try clicking the Email login button first if already on /login, else navigate directly
            tip = new_page.locator('.tipWord:has-text("Email login")').locator("..").first
            if await tip.count() > 0:
                await tip.click()
                await asyncio.sleep(1.5)
            if "/login-by-email" not in (new_page.url or "").lower():
                await _goto_with_retry(new_page, login_url, timeout=45000)
                await asyncio.sleep(2.5)

        # IMPORTANT: Do NOT include bare input[type="password"] before placeholder selector
        # because web.akdropshipping.com puts hidden 8x6px decoy password traps in DOM ahead of the real input!
        email_inp = new_page.locator('input[placeholder*="business email"]:visible').first
        pwd_inp = new_page.locator('input[placeholder="Password"]:visible').first
        login_btn = new_page.locator('button:has-text("Log in"):visible').first

        await email_inp.wait_for(state="visible", timeout=15000)
        await pwd_inp.wait_for(state="visible", timeout=10000)
        await email_inp.fill("")
        await email_inp.fill(email)
        await pwd_inp.fill("")
        await pwd_inp.fill(pwd)
        await asyncio.sleep(0.5)
        await login_btn.click()

        for _ in range(18):
            await asyncio.sleep(1)
            if "/login" not in (new_page.url or "").lower():
                break

        if product_id and "/login" not in (new_page.url or "").lower():
            if f"/{product_id}" not in (new_page.url or ""):
                await _goto_with_retry(new_page, f"https://web.akdropshipping.com/akproducts/{product_id}", timeout=45000)
                await asyncio.sleep(2.5)
    except Exception:
        pass


def format_ak_weight_g(weight_g: Optional[float]) -> str:
    """Format a positive gram weight cleanly for AK '产品参数 -> 重量(g)' batch input."""
    if weight_g is None:
        return ""
    try:
        val = float(weight_g)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(val) or val <= 0:
        return ""
    return f"{val:.2f}".rstrip("0").rstrip(".")


async def _batch_set_ak_param(page, placeholder: str, value_str: str, timeout_ms: int = 15000) -> bool:
    """Fill an AK '产品参数' batch input (e.g. '价格' or '重量') and click its adjacent '批量设置' button."""
    inp = page.locator(f'input[placeholder="{placeholder}"]').first
    await inp.wait_for(state="visible", timeout=timeout_ms)
    await inp.click()
    await inp.fill("")
    await inp.fill(value_str)
    await inp.press("Tab")
    await asyncio.sleep(1.2)

    batch_btn = page.locator(
        f'.arco-input-number:has(input[placeholder="{placeholder}"]) + button, '
        f'.arco-input-wrapper:has(input[placeholder="{placeholder}"]) + button'
    ).first
    await batch_btn.wait_for(state="visible", timeout=10000)
    await batch_btn.click()
    await asyncio.sleep(2.5)
    return True


def _norm_variant_tok(val: Any) -> str:
    return re.sub(r"\s+", " ", str(val or "").strip().lower())


def _compact_variant_tok(val: Any) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(val or "").strip().lower())


def _sku_variant_suffix(sku: str) -> str:
    """Extract the variant portion after the leading product code prefix (e.g. 'DK6BB-Black-2XL' -> 'black-2xl')."""
    clean = str(sku or "").strip().lower()
    if "-" not in clean:
        return ""
    return clean.split("-", 1)[1].strip()


def match_variant_entry(
    row_sku: str,
    row_attrs: List[str],
    variant_entries: List[Dict[str, Any]],
    value_key: str = "quote_usd",
) -> Optional[Dict[str, Any]]:
    """
    Match an AK '产品参数' table row (by 自定义SKU, SKU suffix, ordered attrs, or compact attrs)
    to its corresponding variant dict containing a positive `value_key`.
    """
    if not variant_entries:
        return None
    r_sku = str(row_sku or "").strip().lower()
    r_suffix = _sku_variant_suffix(r_sku)
    r_attrs_ord = tuple(_norm_variant_tok(a) for a in (row_attrs or []) if _norm_variant_tok(a))
    r_attrs_compact = tuple(sorted(_compact_variant_tok(a) for a in (row_attrs or []) if _compact_variant_tok(a)))

    # 1. Exact SKU match
    if r_sku:
        for vp in variant_entries:
            if str(vp.get("sku") or "").strip().lower() == r_sku:
                return vp

    # 2. Exact SKU variant suffix match (AK may shorten the leading product code while keeping '-Color-Size')
    if r_suffix:
        suffix_hits = [
            vp for vp in variant_entries
            if _sku_variant_suffix(str(vp.get("sku") or "")) == r_suffix
        ]
        if len(suffix_hits) == 1:
            return suffix_hits[0]
        if suffix_hits and len({f"{float(x[value_key]):.2f}" for x in suffix_hits if x.get(value_key) is not None}) == 1:
            return suffix_hits[0]

    # 3. Exact ordered attribute tuple match
    if r_attrs_ord:
        for vp in variant_entries:
            v_ord = tuple(_norm_variant_tok(a) for a in (vp.get("attrs") or []) if _norm_variant_tok(a))
            if v_ord and v_ord == r_attrs_ord:
                return vp

    # 4. Unordered compact attribute multiset match (resilient to swapped Color/Size column order or spaces/punctuation)
    if r_attrs_compact:
        for vp in variant_entries:
            v_cmp = tuple(sorted(_compact_variant_tok(a) for a in (vp.get("attrs") or []) if _compact_variant_tok(a)))
            if v_cmp and v_cmp == r_attrs_compact:
                return vp

    return None


def match_variant_price(
    row_sku: str,
    row_attrs: List[str],
    variant_prices: List[Dict[str, Any]],
) -> Optional[str]:
    """
    Match an AK '产品参数' table row (by 自定义SKU or variant attribute columns) to its
    independently calculated USD price string ('XX.XX').
    """
    hit = match_variant_entry(row_sku, row_attrs, variant_prices, value_key="quote_usd")
    if hit is None or hit.get("quote_usd") is None:
        return None
    return f"{float(hit['quote_usd']):.2f}"


async def apply_ak_variant_weights(
    page,
    variant_entries: Optional[List[Dict[str, Any]]],
    fallback_weight_g: Optional[float] = None,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]] = None,
) -> Dict[str, Any]:
    """
    Set weights(g) inside AK '产品参数'.
    - When all variants share one weight (or only fallback_weight_g is given), uses fast 1-click '批量设置'.
    - When variants have different weights, seeds with mode/fallback weight and fills each differing row's
      '重量(g)' input individually, reads back ALL rows, and retries any mismatched row once.
    """
    clean_variants = [
        vp for vp in (variant_entries or [])
        if isinstance(vp, dict) and format_ak_weight_g(vp.get("weight_g"))
    ]
    distinct_target = sorted({format_ak_weight_g(vp.get("weight_g")) for vp in clean_variants})
    fallback_str = format_ak_weight_g(fallback_weight_g)
    if not fallback_str and clean_variants:
        fallback_str = format_ak_weight_g(max(float(vp["weight_g"]) for vp in clean_variants))

    batch_w_inp = page.locator('input[placeholder="重量"]').first
    has_batch_input = await batch_w_inp.count() > 0

    if len(distinct_target) <= 1:
        uniform_w = distinct_target[0] if distinct_target else fallback_str
        if not uniform_w:
            return {"mode": "skipped", "total_rows": 0, "matched_rows": 0, "updated_rows": 0, "mismatched_rows": 0, "distinct_weights": []}
        if has_batch_input:
            await _batch_set_ak_param(page, "重量", uniform_w)
            await _notify(on_progress, "AK_PRICE", f"已批量设置 AK 重量为 {uniform_w}g")
            return {
                "mode": "uniform_batch",
                "total_rows": len(clean_variants),
                "matched_rows": len(clean_variants),
                "updated_rows": len(clean_variants),
                "mismatched_rows": 0,
                "distinct_weights": [uniform_w],
            }
        # SingleSkuTable fallback
        single_w = page.locator('.arco-tabs-content-item-active table.arco-table-element tbody tr:first-child td:nth-child(3) input, table.arco-table-element tbody tr:first-child td:nth-child(3) input').first
        if await single_w.count() > 0:
            await single_w.click()
            await single_w.fill("")
            await single_w.fill(uniform_w)
            await single_w.press("Tab")
            await asyncio.sleep(0.5)
        return {
            "mode": "single_sku",
            "total_rows": 1,
            "matched_rows": 1,
            "updated_rows": 1,
            "mismatched_rows": 0,
            "distinct_weights": [uniform_w],
        }

    table_meta = await page.evaluate(
        """() => {
            const pane = document.querySelector('.arco-tabs-content-item-active') || document.body;
            const tbl = pane.querySelector('table.arco-table-element') || document.querySelector('table.arco-table-element');
            if (!tbl) return null;
            const ths = Array.from(tbl.querySelectorAll('thead th')).map(th => (th.innerText || '').trim());
            const priceIdx = ths.findIndex(h => h.includes('价格'));
            const weightIdx = ths.findIndex(h => h.includes('重量'));
            const skuIdx = ths.findIndex(h => h.toUpperCase().includes('SKU'));
            if (weightIdx < 0) return null;
            const attrEnd = priceIdx >= 0 ? priceIdx : weightIdx;
            const attrIndices = [];
            for (let i = 0; i < attrEnd; i++) attrIndices.push(i);
            const rows = Array.from(tbl.querySelectorAll('tbody tr')).map((tr, rIdx) => {
                const tds = Array.from(tr.querySelectorAll('td'));
                const attrs = attrIndices.map(ci => tds[ci] ? (tds[ci].innerText || '').trim() : '');
                let sku = '';
                if (skuIdx >= 0 && tds[skuIdx]) {
                    const sinp = tds[skuIdx].querySelector('input');
                    sku = sinp ? (sinp.value || '').trim() : (tds[skuIdx].innerText || '').trim();
                }
                return {rIdx, attrs, sku};
            });
            return {weightIdx, skuIdx, totalRows: rows.length, rows};
        }"""
    )
    if not table_meta or not table_meta.get("rows"):
        if has_batch_input and fallback_str:
            await _batch_set_ak_param(page, "重量", fallback_str)
        return {
            "mode": "fallback_batch",
            "total_rows": 0,
            "matched_rows": 0,
            "updated_rows": 0,
            "mismatched_rows": 0,
            "distinct_weights": [fallback_str] if fallback_str else [],
        }

    weight_col_idx = int(table_meta["weightIdx"])
    rows_info = table_meta["rows"]
    total_rows = len(rows_info)
    row_targets: Dict[int, str] = {}
    for r in rows_info:
        hit = match_variant_entry(r.get("sku") or "", r.get("attrs") or [], clean_variants, value_key="weight_g")
        if hit is not None:
            w_str = format_ak_weight_g(hit.get("weight_g"))
            if w_str:
                row_targets[int(r["rIdx"])] = w_str

    if row_targets and len(row_targets) == total_rows:
        seed_weight = Counter(row_targets.values()).most_common(1)[0][0]
    else:
        seed_weight = fallback_str or (Counter(row_targets.values()).most_common(1)[0][0] if row_targets else "")

    if has_batch_input and seed_weight:
        await _batch_set_ak_param(page, "重量", seed_weight)

    table_loc = page.locator(".arco-tabs-content-item-active table.arco-table-element").first
    if await table_loc.count() == 0:
        table_loc = page.locator("table.arco-table-element").first

    async def _fill_row_weight(r_idx: int, target_w: str) -> bool:
        row_w_inp = (
            table_loc.locator("tbody tr")
            .nth(r_idx)
            .locator("td")
            .nth(weight_col_idx)
            .locator("input")
            .first
        )
        if await row_w_inp.count() == 0:
            return False
        await row_w_inp.scroll_into_view_if_needed()
        await row_w_inp.click()
        await row_w_inp.fill("")
        await row_w_inp.fill(target_w)
        await row_w_inp.press("Tab")
        return True

    updated_rows = 0
    for r_idx, target_w in sorted(row_targets.items()):
        if has_batch_input and target_w == seed_weight:
            continue
        if await _fill_row_weight(r_idx, target_w):
            updated_rows += 1

    async def _readback_weights() -> List[str]:
        return await page.evaluate(
            """(wIdx) => {
                const pane = document.querySelector('.arco-tabs-content-item-active') || document.body;
                const tbl = pane.querySelector('table.arco-table-element') || document.querySelector('table.arco-table-element');
                if (!tbl) return [];
                return Array.from(tbl.querySelectorAll('tbody tr')).map(tr => {
                    const td = tr.querySelectorAll('td')[wIdx];
                    if (!td) return '';
                    const inp = td.querySelector('input');
                    return inp ? (inp.value || '').trim() : (td.innerText || '').trim();
                });
            }""",
            weight_col_idx,
        ) or []

    def _weight_matches(actual: str, expected: str) -> bool:
        try:
            return abs(float(actual) - float(expected)) <= 0.05
        except (TypeError, ValueError):
            return False

    await asyncio.sleep(0.6)
    readback_vals = await _readback_weights()
    retry_indices = [
        r_idx for r_idx, target_w in sorted(row_targets.items())
        if r_idx < len(readback_vals) and not _weight_matches(readback_vals[r_idx], target_w)
    ]
    if retry_indices:
        for r_idx in retry_indices:
            await _fill_row_weight(r_idx, row_targets[r_idx])
        await asyncio.sleep(0.5)
        readback_vals = await _readback_weights()

    mismatched_rows = sum(
        1 for r_idx, target_w in row_targets.items()
        if r_idx >= len(readback_vals) or not _weight_matches(readback_vals[r_idx], target_w)
    )
    verified_distinct = sorted({format_ak_weight_g(v) for v in readback_vals if format_ak_weight_g(v)})
    await _notify(
        on_progress,
        "AK_PRICE",
        f"已完成多规格分重：共 {total_rows} 个规格，匹配 {len(row_targets)} 个，逐行写入 {updated_rows} 个差异重 ({', '.join(x + 'g' for x in verified_distinct[:6])})",
    )
    return {
        "mode": "per_variant",
        "total_rows": total_rows,
        "matched_rows": len(row_targets),
        "updated_rows": updated_rows,
        "mismatched_rows": mismatched_rows,
        "seed_weight": seed_weight,
        "distinct_weights": verified_distinct or distinct_target,
        "readback_values": readback_vals[:200],
    }


async def apply_ak_variant_prices(
    page,
    variant_prices: Optional[List[Dict[str, Any]]],
    fallback_price_str: str,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]] = None,
) -> Dict[str, Any]:
    """
    Set prices inside AK '产品参数'.
    - When all variants share one price (or no variant list is given), uses fast 1-click '批量设置'.
    - When variants have different prices, seeds with mode/fallback price and fills each differing row's
      '价格($)' input individually, then reads back the DOM values to verify.
    """
    clean_variants = [
        vp for vp in (variant_prices or [])
        if isinstance(vp, dict) and vp.get("quote_usd") is not None and float(vp["quote_usd"]) > 0
    ]
    distinct_target = sorted({f"{float(vp['quote_usd']):.2f}" for vp in clean_variants})

    batch_price_inp = page.locator('input[placeholder="价格"]').first
    has_batch_input = await batch_price_inp.count() > 0

    # Fast path: single uniform price (or single-SKU product)
    if len(distinct_target) <= 1:
        uniform_price = distinct_target[0] if distinct_target else fallback_price_str
        if has_batch_input:
            await _batch_set_ak_param(page, "价格", uniform_price)
            return {
                "mode": "uniform_batch",
                "total_rows": len(clean_variants),
                "matched_rows": len(clean_variants),
                "updated_rows": len(clean_variants),
                "distinct_prices": [uniform_price],
            }
        # SingleSkuTable fallback (no batch input)
        single_price = page.locator('.arco-tabs-content-item-active table.arco-table-element tbody tr:first-child td:nth-child(2) input, table.arco-table-element tbody tr:first-child td:nth-child(2) input').first
        if await single_price.count() > 0:
            await single_price.click()
            await single_price.fill("")
            await single_price.fill(uniform_price)
            await single_price.press("Tab")
            await asyncio.sleep(0.5)
        return {
            "mode": "single_sku",
            "total_rows": 1,
            "matched_rows": 1,
            "updated_rows": 1,
            "distinct_prices": [uniform_price],
        }

    # Multi-price per-variant path: inspect live AK table rows
    table_meta = await page.evaluate(
        """() => {
            const pane = document.querySelector('.arco-tabs-content-item-active') || document.body;
            const tbl = pane.querySelector('table.arco-table-element') || document.querySelector('table.arco-table-element');
            if (!tbl) return null;
            const ths = Array.from(tbl.querySelectorAll('thead th')).map(th => (th.innerText || '').trim());
            const priceIdx = ths.findIndex(h => h.includes('价格'));
            const skuIdx = ths.findIndex(h => h.toUpperCase().includes('SKU'));
            if (priceIdx < 0) return null;
            const attrIndices = [];
            for (let i = 0; i < priceIdx; i++) attrIndices.push(i);
            const rows = Array.from(tbl.querySelectorAll('tbody tr')).map((tr, rIdx) => {
                const tds = Array.from(tr.querySelectorAll('td'));
                const attrs = attrIndices.map(ci => tds[ci] ? (tds[ci].innerText || '').trim() : '');
                let sku = '';
                if (skuIdx >= 0 && tds[skuIdx]) {
                    const sinp = tds[skuIdx].querySelector('input');
                    sku = sinp ? (sinp.value || '').trim() : (tds[skuIdx].innerText || '').trim();
                }
                return {rIdx, attrs, sku};
            });
            return {priceIdx, skuIdx, totalRows: rows.length, rows};
        }"""
    )

    if not table_meta or not table_meta.get("rows"):
        if has_batch_input:
            await _batch_set_ak_param(page, "价格", fallback_price_str)
        return {
            "mode": "fallback_batch",
            "total_rows": 0,
            "matched_rows": 0,
            "updated_rows": 0,
            "distinct_prices": [fallback_price_str],
        }

    price_col_idx = int(table_meta["priceIdx"])
    rows_info = table_meta["rows"]
    total_rows = len(rows_info)
    row_targets: Dict[int, str] = {}
    for r in rows_info:
        p_str = match_variant_price(r.get("sku") or "", r.get("attrs") or [], clean_variants)
        if p_str:
            row_targets[int(r["rIdx"])] = p_str

    # Choose safest & fastest seed price:
    # - If 100% of AK rows matched, seed with the most frequent variant price to minimize row edits.
    # - If any AK row did not match, seed with fallback (highest price) so unmatched rows never underprice.
    if row_targets and len(row_targets) == total_rows:
        seed_price = Counter(row_targets.values()).most_common(1)[0][0]
    else:
        seed_price = fallback_price_str

    if has_batch_input:
        await _batch_set_ak_param(page, "价格", seed_price)

    table_loc = page.locator(".arco-tabs-content-item-active table.arco-table-element").first
    if await table_loc.count() == 0:
        table_loc = page.locator("table.arco-table-element").first

    async def _fill_row_price(r_idx: int, target_p: str) -> bool:
        row_price_inp = (
            table_loc.locator("tbody tr")
            .nth(r_idx)
            .locator("td")
            .nth(price_col_idx)
            .locator("input")
            .first
        )
        if await row_price_inp.count() == 0:
            return False
        await row_price_inp.scroll_into_view_if_needed()
        await row_price_inp.click()
        await row_price_inp.fill("")
        await row_price_inp.fill(target_p)
        await row_price_inp.press("Tab")
        return True

    updated_rows = 0
    for r_idx, target_p in sorted(row_targets.items()):
        if has_batch_input and target_p == seed_price:
            continue
        if await _fill_row_price(r_idx, target_p):
            updated_rows += 1

    async def _readback_prices() -> List[str]:
        return await page.evaluate(
            """(pIdx) => {
                const pane = document.querySelector('.arco-tabs-content-item-active') || document.body;
                const tbl = pane.querySelector('table.arco-table-element') || document.querySelector('table.arco-table-element');
                if (!tbl) return [];
                return Array.from(tbl.querySelectorAll('tbody tr')).map(tr => {
                    const td = tr.querySelectorAll('td')[pIdx];
                    if (!td) return '';
                    const inp = td.querySelector('input');
                    return inp ? (inp.value || '').trim() : (td.innerText || '').trim();
                });
            }""",
            price_col_idx,
        ) or []

    def _price_matches(actual: str, expected: str) -> bool:
        try:
            return abs(float(actual) - float(expected)) <= 0.005
        except (TypeError, ValueError):
            return False

    await asyncio.sleep(0.8)
    readback_vals = await _readback_prices()

    # Verify every matched row took effect; automatically retry any mismatched row once
    retry_indices = [
        r_idx for r_idx, target_p in sorted(row_targets.items())
        if r_idx < len(readback_vals) and not _price_matches(readback_vals[r_idx], target_p)
    ]
    if retry_indices:
        for r_idx in retry_indices:
            await _fill_row_price(r_idx, row_targets[r_idx])
        await asyncio.sleep(0.6)
        readback_vals = await _readback_prices()

    mismatched_rows = sum(
        1 for r_idx, target_p in row_targets.items()
        if r_idx >= len(readback_vals) or not _price_matches(readback_vals[r_idx], target_p)
    )
    verified_distinct = sorted({f"{float(v):.2f}" for v in readback_vals if v and re.match(r"^\d+(?:\.\d+)?$", v)})
    await _notify(
        on_progress,
        "AK_PRICE",
        f"已完成多规格分价：共 {total_rows} 个规格，匹配 {len(row_targets)} 个，逐行写入 {updated_rows} 个差异价 ({', '.join('$' + x for x in verified_distinct[:6])})",
    )
    return {
        "mode": "per_variant",
        "total_rows": total_rows,
        "matched_rows": len(row_targets),
        "updated_rows": updated_rows,
        "mismatched_rows": mismatched_rows,
        "seed_price": seed_price,
        "distinct_prices": verified_distinct or distinct_target,
        "readback_values": readback_vals[:200],
    }


async def _safe_count(locator) -> int:
    try:
        return await locator.count()
    except Exception:
        return 0


async def _ensure_ak_backend_logged_in(
    page,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]] = None,
) -> bool:
    """
    Handle AK backend session expiry transparently, including the Arco '强制登出 / 您的访问权限已过期'
    modal overlay that stays on /product/product-management and blocks all clicks underneath.
    Safe against full-page redirects / 'Execution context was destroyed' during modal click & login.
    Returns True if a re-login was performed.
    """
    forced_logout_re = re.compile(r"强制登出|访问权限已过期|请重新登录|登录已过期")
    logout_modal = page.locator(".arco-modal:visible").filter(has_text=forced_logout_re).first
    had_logout_modal = await _safe_count(logout_modal) > 0
    if had_logout_modal:
        await _notify(on_progress, "AK_LOGIN", "检测到 AK 后台权限过期（强制登出），正在点击确定并自动重新登录...")
        ok_btn = logout_modal.locator('button:has-text("确定"), button:has-text("重新登录"), .arco-btn-primary').first
        if await _safe_count(ok_btn) > 0:
            try:
                await ok_btn.click(timeout=8000)
            except Exception:
                try:
                    await ok_btn.click(force=True, timeout=5000)
                except Exception:
                    pass
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=12000)
        except Exception:
            pass
        for _ in range(20):
            await asyncio.sleep(0.5)
            if await _safe_count(page.locator('input[placeholder*="用户名"]')) > 0:
                break
        if await _safe_count(page.locator('input[placeholder*="用户名"]')) == 0:
            await _goto_with_retry(page, "https://ht-web.akdropshipping.com/login", timeout=45000)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=12000)
            except Exception:
                pass
            await asyncio.sleep(2.5)

    user_inp = page.locator('input[placeholder*="用户名"]').first
    needs_login = had_logout_modal or ("login" in (page.url or "").lower()) or (await _safe_count(user_inp) > 0)
    if not needs_login:
        return False

    load_local_env()
    ak_user = os.getenv("AK_USERNAME", "").strip()
    ak_pass = os.getenv("AK_PASSWORD", "").strip()
    if not ak_user or not ak_pass:
        raise RuntimeError("AK 后台登录态已过期且未配置账号：请在 .env 中设置 AK_USERNAME 与 AK_PASSWORD 后重试")

    last_wait_err = None
    for _ in range(3):
        try:
            await user_inp.wait_for(state="visible", timeout=20000)
            last_wait_err = None
            break
        except Exception as exc:
            last_wait_err = exc
            if "Execution context was destroyed" in str(exc) or "navigation" in str(exc).lower():
                await asyncio.sleep(1.0)
                continue
            raise
    if last_wait_err is not None:
        raise last_wait_err

    await _notify(on_progress, "AK_LOGIN", "执行 AK 后台自动登录...")
    await user_inp.fill(ak_user)
    await page.locator('input[placeholder*="密码"]').first.fill(ak_pass)
    await asyncio.sleep(0.8)
    await page.locator('button:has-text("登录")').first.click()
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=12000)
    except Exception:
        pass
    for _ in range(20):
        await asyncio.sleep(0.6)
        cur_url = (page.url or "").lower()
        if "login" not in cur_url and await _safe_count(page.locator('input[placeholder*="用户名"]')) == 0:
            break
    await _goto_with_retry(page, "https://ht-web.akdropshipping.com/product/product-management", timeout=45000)
    await asyncio.sleep(4)
    await _wait_table_loaded(page)
    return True


async def execute_ak_pipeline(
    mabang_product_title: str,
    custom_price: str = "9.99",
    main_sku: str = "",
    shipping_template: str = "普货 包邮",
    category: str = "自动判断",
    custom_weight_g: Optional[float] = None,
    variant_prices: Optional[List[Dict[str, Any]]] = None,
    headless: bool = False,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]] = None,
    task_id: str = "",
    worker_slot: int = 0,
) -> Dict[str, Any]:
    """
    全自动执行 AK Dropshipping 后台流程:
    1. 登录与导航至商品列表
    2. 产品库同步刚刚从马帮开发完成的商品
    3. 采集商品编辑: 运费模板 + 分类匹配 + 保存修改
    4. 产品参数: 批量设置计算后的报价($) + 平滑滚动 + 提交
    5. 采集商品 -> 上架
    6. 上架商品 -> 点击商品标题获取真实 AK 前台落地页 URL
    """
    price_str = f"{float(custom_price):.2f}"
    session_dir = prepare_slot_session_dir(AK_SESSION_DIR, worker_slot=worker_slot)
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
    _clean_locks(session_dir)

    # Derive title fallback keywords
    title_clean = (mabang_product_title or "").strip()
    keywords = []
    if title_clean:
        first_seg = title_clean.split(",")[0].strip() if "," in title_clean else title_clean[:24].strip()
        keywords.append(first_seg)
        if len(first_seg) > 12:
            keywords.append(first_seg[:12].strip())
        words = [w for w in re.split(r"\s+", first_seg) if len(w) >= 3]
        if words:
            keywords.append(" ".join(words[:3]))
            if len(words[0]) >= 4:
                keywords.append(words[0])

    search_query = main_sku or (keywords[0][:18] if keywords else "")

    async with async_playwright() as p:
        ctx = await _launch_ak_context(p, session_dir, headless)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()

            # -------------------------------------------------------------
            # 步骤 1: 登录与导航（兼容 token 过期时的「强制登出」全屏弹窗）
            # -------------------------------------------------------------
            await _notify(on_progress, "AK_LOGIN", "正在打开 AK Dropshipping 后台...")
            await _goto_with_retry(page, "https://ht-web.akdropshipping.com/product/product-management", timeout=45000)
            await asyncio.sleep(5)
            await _wait_table_loaded(page)

            await _ensure_ak_backend_logged_in(page, on_progress=on_progress)

            # -------------------------------------------------------------
            # 步骤 2: 产品库同步
            # -------------------------------------------------------------
            await _notify(on_progress, "AK_SYNC", f"点击【产品库同步】，检索 SKU={main_sku or search_query}...")
            sync_btn = page.locator('button:has-text("产品库同步"), .arco-btn:has-text("产品库同步")').first
            await sync_btn.wait_for(state="visible", timeout=25000)
            await sync_btn.click()
            await asyncio.sleep(2.5)

            modal = page.locator(".arco-modal:visible").first
            await modal.wait_for(state="visible", timeout=15000)
            refresh_btn = modal.locator('button:has-text("刷新"), .arco-btn:has-text("刷新")').first
            await refresh_btn.click()
            await _wait_modal_loaded(modal, timeout_ms=20000)
            await asyncio.sleep(1.5)

            target_modal_row = await _find_matching_row(modal, main_sku, keywords)
            if target_modal_row is None:
                await asyncio.sleep(3)
                await refresh_btn.click()
                await _wait_modal_loaded(modal, timeout_ms=20000)
                await asyncio.sleep(1.5)
                target_modal_row = await _find_matching_row(modal, main_sku, keywords)

            if target_modal_row is not None:
                cb = target_modal_row.locator('.arco-checkbox, input[type="checkbox"]').first
                await cb.click()
                await asyncio.sleep(1.5)
                ok_btn = modal.locator('button:has-text("确定"), .arco-btn:has-text("确定")').last
                await ok_btn.click()
                await _notify(on_progress, "AK_SYNC", "产品库同步已确认提交，等待入库...")
                await asyncio.sleep(5)
                await _wait_table_loaded(page)
            else:
                await _notify(on_progress, "AK_SYNC", "产品库弹窗未发现新增记录（可能已同步），继续查找采集商品...")
                close_btn = modal.locator('button:has-text("取消"), .arco-modal-close-btn').first
                if await close_btn.count() > 0:
                    await close_btn.click()
                    await asyncio.sleep(2)

            # -------------------------------------------------------------
            # 步骤 3: 采集商品列表定位与进入编辑
            # -------------------------------------------------------------
            await _notify(on_progress, "AK_EDIT", "切换至【采集商品】并检索目标商品...")
            caiji_row = await _find_in_ak_tab_with_retries(
                page,
                tab_name="采集商品",
                query_marker="type=1",
                main_sku=main_sku,
                keywords=keywords,
                product_id=None,
                max_rounds=3,
                on_progress=on_progress,
            )

            if caiji_row is None:
                raise RuntimeError(f"未在 AK【采集商品】列表中找到待编辑商品 (SKU={main_sku}, Title={title_clean[:30]})，请检查产品库同步是否成功")

            row_text = await caiji_row.inner_text()
            m_id = re.search(r"\b(\d{5,9})\b", row_text)
            product_id = m_id.group(1) if m_id else None
            ak_product_image = await extract_row_product_image(caiji_row)
            await _notify(on_progress, "AK_EDIT", f"在采集列表定位到商品 ID={product_id}，进入编辑填写报价 ${price_str}...")

            edit_link = caiji_row.locator('a:has-text("编辑")').first
            await edit_link.click()
            await page.wait_for_load_state("domcontentloaded")
            await asyncio.sleep(5)
            await _wait_table_loaded(page)

            # 3.1 运费模板
            tpl_name = (shipping_template or "普货 包邮").strip()
            shipping_item = page.locator('.arco-form-item:has-text("运费模板")')
            await shipping_item.wait_for(state="visible", timeout=20000)
            await shipping_item.locator('.arco-select-view, input').first.click()
            await asyncio.sleep(1.5)
            await page.locator(".arco-select-option:visible").first.wait_for(state="visible", timeout=15000)
            shipping_opt = await _pick_shipping_option(page, tpl_name)
            await shipping_opt.click()
            await asyncio.sleep(1.5)

            # 3.2 商品分类
            raw_cat = (category or "").strip()
            if not raw_cat or raw_cat.lower() in ("自动判断", "自动", "auto"):
                cat_name = infer_ak_category("", title_clean)
            else:
                cat_name = raw_cat
            cat_item = page.locator('#categoryId input').first
            if await cat_item.count() > 0:
                chosen_term = await _select_category_option(page, cat_item, cat_name)
                await _notify(on_progress, "AK_EDIT", f"已选定商品分类 ({cat_name} -> {chosen_term})")

            # 点击下方【修改】
            modify_btn = page.locator('button:has-text("修改"), .arco-btn:has-text("修改")').first
            await modify_btn.scroll_into_view_if_needed()
            await asyncio.sleep(1)
            await modify_btn.click()
            await asyncio.sleep(5)
            await _wait_table_loaded(page)

            # 3.3 切换至【产品参数】设置重量(g)与报价($)（均支持多规格逐行写入）并提交
            weight_str = format_ak_weight_g(custom_weight_g)
            has_multi_price = len({f"{float(v['quote_usd']):.2f}" for v in (variant_prices or []) if v.get("quote_usd")}) > 1
            has_multi_weight = len({format_ak_weight_g(v.get("weight_g")) for v in (variant_prices or []) if format_ak_weight_g(v.get("weight_g"))}) > 1
            price_label = "多规格分价" if has_multi_price else f"售价 ${price_str}"
            weight_label = "多规格分重" if has_multi_weight else (f"重量 {weight_str}g" if weight_str else "")
            param_desc = f"{price_label}、{weight_label}" if weight_label else price_label
            await _notify(on_progress, "AK_PRICE", f"设置 AK {param_desc} 并提交...")
            param_tab = page.locator('.arco-tabs-tab:has-text("产品参数")').first
            await param_tab.click()
            await asyncio.sleep(5)
            await _wait_table_loaded(page)

            # 先写入重量(g)（同重批量 / 异重逐行），再写入价格($)并回读校验
            weight_summary = await apply_ak_variant_weights(
                page,
                variant_entries=variant_prices,
                fallback_weight_g=custom_weight_g,
                on_progress=on_progress,
            )

            pricing_summary = await apply_ak_variant_prices(
                page,
                variant_prices=variant_prices,
                fallback_price_str=price_str,
                on_progress=on_progress,
            )

            await page.mouse.move(720, 450)
            for _ in range(10):
                await page.mouse.wheel(0, 420)
                await page.evaluate("window.scrollBy({top: 420, behavior: 'smooth'})")
                await asyncio.sleep(0.6)

            submit_btn = page.locator('button:has-text("提交"), .arco-btn:has-text("提交")').last
            await submit_btn.wait_for(state="visible", timeout=15000)
            await submit_btn.scroll_into_view_if_needed()
            await asyncio.sleep(1)
            await submit_btn.click()
            await asyncio.sleep(6)
            await _wait_table_loaded(page)

            # 导航回商品管理
            await _goto_with_retry(page, "https://ht-web.akdropshipping.com/product/product-management", timeout=60000)
            await asyncio.sleep(4)

            # 3.4 采集列表点击【上架】
            await _notify(on_progress, "AK_PUBLISH", "正在执行【上架】操作...")
            caiji_row = await _find_in_ak_tab_with_retries(
                page,
                tab_name="采集商品",
                query_marker="type=1",
                main_sku=main_sku,
                keywords=keywords,
                product_id=product_id,
                max_rounds=3,
                on_progress=on_progress,
            )

            if caiji_row is None:
                raise RuntimeError(f"编辑报价后未在 AK【采集商品】列表中找到待上架商品 (ID={product_id}, SKU={main_sku})")

            await _click_publish_and_confirm(page, caiji_row, on_progress=on_progress)

            # -------------------------------------------------------------
            # 步骤 4: 上架商品中核验并获取真实前台落地页链接
            # -------------------------------------------------------------
            await _notify(on_progress, "AK_VERIFY", "切换至【上架商品】提取前台商品链接...")
            online_row = await _find_in_ak_tab_with_retries(
                page,
                tab_name="上架商品",
                query_marker="status=2",
                main_sku=main_sku,
                keywords=keywords,
                product_id=product_id,
                max_rounds=2,
                on_progress=on_progress,
            )

            # 若因 VPN 卡顿导致首次【上架】未生效（商品仍停留在【采集商品】），自动补点一次【上架】再核验
            if online_row is None:
                await _notify(on_progress, "AK_RETRY", "【上架商品】暂未查到，检查【采集商品】是否需要补点上架...")
                still_in_caiji = await _find_in_ak_tab_with_retries(
                    page,
                    tab_name="采集商品",
                    query_marker="type=1",
                    main_sku=main_sku,
                    keywords=keywords,
                    product_id=product_id,
                    max_rounds=1,
                    on_progress=on_progress,
                )
                if still_in_caiji is not None:
                    await _click_publish_and_confirm(page, still_in_caiji, on_progress=on_progress)
                online_row = await _find_in_ak_tab_with_retries(
                    page,
                    tab_name="上架商品",
                    query_marker="status=2",
                    main_sku=main_sku,
                    keywords=keywords,
                    product_id=product_id,
                    max_rounds=2,
                    on_progress=on_progress,
                )

            if online_row is None:
                raise RuntimeError(f"未在【上架商品】中找到已上架商品 (ID={product_id}, SKU={main_sku}, Title={title_clean[:30]})")

            await online_row.wait_for(state="visible", timeout=15000)
            row_text_online = await online_row.inner_text()
            if not ak_product_image:
                ak_product_image = await extract_row_product_image(online_row)
            if not product_id:
                m_id2 = re.search(r"\b(\d{5,9})\b", row_text_online)
                if m_id2:
                    product_id = m_id2.group(1)

            title_link = await _select_online_title_link(online_row, keywords)
            async with ctx.expect_page(timeout=20000) as new_page_info:
                await title_link.click()
            new_page = await new_page_info.value
            await new_page.wait_for_load_state("domcontentloaded")
            await asyncio.sleep(3)
            target_url = new_page.url
            if any(src in (target_url or "").lower() for src in ("1688.com", "taobao.com", "tmall.com")):
                raise RuntimeError(f"点击链接后打开了源站地址而非 AK 前台页面 ({target_url})")

            m_url_id = re.search(r"/akproducts/(\d+)", target_url or "", re.IGNORECASE)
            if m_url_id:
                product_id = m_url_id.group(1)

            if "/login" in (target_url or "").lower():
                await _ensure_ak_frontend_logged_in(new_page, product_id=product_id, on_progress=on_progress)
                target_url = new_page.url or target_url
                m_url_id2 = re.search(r"/akproducts/(\d+)", target_url or "", re.IGNORECASE)
                if m_url_id2:
                    product_id = m_url_id2.group(1)

            shot_name = f"ak_frontend_{task_id}.png" if task_id and re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id) else "ak_frontend_product.png"
            await new_page.screenshot(path=os.path.join(SCREENSHOTS_DIR, shot_name))
            canonical_url = f"https://web.akdropshipping.com/akproducts/{product_id}" if product_id else target_url
            final_url = canonical_url if product_id else target_url

            await _notify(on_progress, "AK_DONE", f"已生成 AK 链接: {final_url}")
            return {
                "status": "SUCCESS",
                "product_id": product_id or "",
                "price_usd": price_str,
                "weight_g": float(custom_weight_g) if weight_str else None,
                "variant_pricing": pricing_summary,
                "variant_weighting": weight_summary,
                "frontend_url": final_url,
                "direct_product_url": canonical_url,
                "product_image": ak_product_image,
            }
        except Exception:
            if task_id and re.match(r"^[A-Za-z0-9_-]{3,40}$", task_id):
                try:
                    err_shot = os.path.join(SCREENSHOTS_DIR, f"error_{task_id}.png")
                    if ctx.pages:
                        await ctx.pages[-1].screenshot(path=err_shot, timeout=15000)
                except Exception:
                    pass
            raise
        finally:
            try:
                await asyncio.wait_for(ctx.close(), timeout=6.0)
            except BaseException:
                pass


if __name__ == "__main__":
    title = "Liquid Silicone Reading Glasses Patches, Myopia Lens Stickers, VR Lens Stickers, Diving Mask Lenses, And Plain Sunglasses Lenses, Etc."
    res = asyncio.run(execute_ak_pipeline(title, "9.99"))
    print("\n[+] AK Pipeline Result:", res)
