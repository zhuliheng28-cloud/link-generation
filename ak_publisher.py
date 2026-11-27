import asyncio
import os
import re
from typing import Any, Awaitable, Callable, Dict, Optional
from playwright.async_api import async_playwright

from config import load_local_env

load_local_env()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
AK_SESSION_DIR = os.path.abspath(os.getenv("AK_SESSION_DIR") or os.path.join(BASE_DIR, "ak_session"))
SCREENSHOTS_DIR = os.path.join(BASE_DIR, "debug_screenshots")


async def _notify(on_progress: Optional[Callable[[str, str], Awaitable[None]]], stage: str, msg: str) -> None:
    print(f"[AK][{stage}] {msg}")
    if on_progress is not None:
        try:
            await on_progress(stage, msg)
        except Exception:
            pass


def _clean_locks(session_dir: str) -> None:
    for item in ["SingletonLock", "SingletonCookie", "SingletonSocket"]:
        p = os.path.join(session_dir, item)
        if os.path.exists(p) or os.path.islink(p):
            try:
                os.remove(p)
            except Exception:
                pass


async def _find_matching_row(container, main_sku: str, keywords: list):
    """Locate product row in Arco table using main_sku first, then title keywords (safe against quotes)."""
    rows = container.locator(".arco-table-tr")
    for kw in ([main_sku] if main_sku else []) + keywords:
        kw_clean = (kw or "").strip()
        if not kw_clean:
            continue
        loc = rows.filter(has_text=kw_clean).first
        if await loc.count() > 0:
            return loc
    return None


def infer_ak_category(zh_title: str = "", en_title: str = "") -> str:
    """Infer an English AK Dropshipping category search keyword from Chinese/English product titles."""
    zh = (zh_title or "").strip().lower()
    en = (en_title or "").strip().lower()
    combined = f"{zh} {en}"

    zh_en_rules = [
        (("老花", "近视", "防蓝光", "镜片", "眼镜"), (r"\b(?:reading\s+glass|eyeglass|lens\s+patch|lens\s+sticker|spectacle)s?\b",), "Reading Glasses"),
        (("太阳镜", "墨镜", "偏光镜"), (r"\bsunglass",), "Sunglasses"),
        (("台灯", "小夜灯", "吊灯", "壁灯", "灯带", "露营灯", "补光灯"), (r"\b(?:lamp|night\s+light|ring\s+light|lantern|chandelier)s?\b",), "Lighting"),
        (("手机壳", "保护壳", "手机套", "手机膜"), (r"\b(?:phone\s+case|iphone\s+case|mobile\s+cover|screen\s+protector)\b",), "Phone Cases"),
        (("项链", "吊坠", "锁骨链", "颈链"), (r"\b(?:necklace|pendant|choker)s?\b",), "Necklaces"),
        (("耳环", "耳钉", "耳坠", "耳夹"), (r"\b(?:earring|ear\s+stud)s?\b",), "Earrings"),
        (("手链", "手镯", "手串", "脚链"), (r"\b(?:bracelet|bangle|anklet)s?\b",), "Bracelets"),
        (("手表", "腕表", "智能表"), (r"\b(?:wristwatch|smartwatch|watch(?:es)?)\b",), "Watches"),
        (("戒指", "指环", "戒圈"), (r"(?<!key\s)\brings?\b", r"\bsignet\b"), "Rings"),
        (("沥水", "水槽", "厨房", "碗架", "砧板", "菜板", "餐具", "厨具"), (r"\b(?:kitchen|drain\s+basket|dish\s+rack|sink|cutlery|utensil|cookware)\b",), "Kitchen Storage"),
        (("收纳", "置物", "衣架", "鞋架", "整理箱"), (r"\b(?:storage|organizer|rack|shelf|hanger)s?\b",), "Home Storage"),
        (("耳机", "蓝牙耳机", "音响", "音箱", "麦克风"), (r"\b(?:headphone|earphone|earbud|speaker)s?\b",), "Headphones"),
        (("背包", "双肩包", "斜挎包", "手提包", "钱包", "女包", "男包"), (r"\b(?:backpack|handbag|crossbody|tote\s+bag|wallet)s?\b",), "Bags"),
        (("化妆", "口红", "眼影", "粉底", "美妆", "粉扑", "美甲"), (r"\b(?:makeup|cosmetic|lipstick|eyeshadow|beauty)\b",), "Makeup"),
        (("宠物", "猫抓板", "牵引绳", "猫窝", "狗窝"), (r"\b(?:pet\s+suppl|dog|cat|leash|collar)\b",), "Pet Supplies"),
        (("连衣裙", "t恤", "外套", "衬衫", "西服", "西装", "裤子", "内衣", "文胸", "卫衣"), (r"\b(?:dress|shirt|t-shirt|jacket|hoodie|suit|pants|lingerie|underwear|bra)s?\b",), "Clothing"),
        (("运动鞋", "凉鞋", "拖鞋", "靴子", "皮鞋"), (r"\b(?:shoe|sneaker|boot|slipper|sandal)s?\b",), "Shoes"),
        (("玩具", "积木", "模型", "手办", "玩偶"), (r"\b(?:toy|puzzle|building\s+block|plush)s?\b",), "Toys"),
        (("瑜伽", "健身", "哑铃", "跳绳"), (r"\b(?:fitness|yoga|gym|dumbbell|sport)s?\b",), "Sports & Outdoors"),
        (("工具", "螺丝", "扳手", "电钻", "五金"), (r"\b(?:wrench|screwdriver|drill|hardware\s+tool)s?\b",), "Tools"),
        (("饰品", "首饰", "宝石"), (r"\b(?:jewelry|gemstone)\b",), "Jewelry"),
    ]
    for zh_kws, en_pats, cat in zh_en_rules:
        if any(k in combined for k in zh_kws):
            return cat
        if any(re.search(pat, en) for pat in en_pats):
            return cat
    return "Home & Garden"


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


async def _select_category_option(page, cat_item, cat_name: str) -> str:
    """Search AK category cascader with full phrase first, then multi-word keyword fallback (visible options only)."""
    words = [w for w in re.split(r"[\s&,/]+", (cat_name or "").strip()) if len(w) >= 3]
    candidates = []
    for term in [cat_name] + words + ["Home", "Accessories"]:
        t = (term or "").strip()
        if t and t not in candidates:
            candidates.append(t)

    opt_locator = page.locator(".arco-select-option:visible, .arco-cascader-option:visible")
    for term in candidates:
        await cat_item.click()
        await asyncio.sleep(0.3)
        await cat_item.fill("")
        await cat_item.fill(term)
        await asyncio.sleep(0.4)
        try:
            await opt_locator.first.wait_for(state="visible", timeout=2500)
        except Exception:
            continue
        matched = opt_locator.filter(has_text=term).first
        if await matched.count() > 0:
            await matched.click()
            await asyncio.sleep(1.5)
            return term
    # Last-resort fallback: if any visible option remains after trying all candidate terms
    if await opt_locator.count() > 0:
        await opt_locator.first.click()
        await asyncio.sleep(1.5)
        return candidates[-1]
    raise RuntimeError(f"未能在 AK 商品分类下拉列表中匹配到可用分类 (关键词={cat_name})")


async def _pick_shipping_option(page, tpl_name: str):
    """Match AK shipping template option normalizing whitespace (e.g. 普货包邮 <-> 普货 包邮)."""
    target_norm = re.sub(r"\s+", "", (tpl_name or "普货 包邮").strip())
    options = page.locator(".arco-select-option:visible")
    cnt = await options.count()
    if cnt == 0:
        options = page.locator(".arco-select-option")
        cnt = await options.count()
    for i in range(cnt):
        opt = options.nth(i)
        txt = re.sub(r"\s+", "", (await opt.inner_text() or "").strip())
        if txt == target_norm or (target_norm and target_norm in txt):
            return opt
    for i in range(cnt):
        opt = options.nth(i)
        txt = re.sub(r"\s+", "", (await opt.inner_text() or "").strip())
        if "普货包邮" in txt:
            return opt
    return options.first


async def launch_persistent_browser(p, user_data_dir: str, headless: bool):
    """Launch persistent Chromium/Chrome context cleanly; pass --headless=new for modern Chrome compatibility."""
    os.makedirs(user_data_dir, exist_ok=True)
    _clean_locks(user_data_dir)
    kwargs: Dict[str, Any] = dict(
        user_data_dir=user_data_dir,
        headless=headless,
        viewport={"width": 1440, "height": 900},
    )
    if headless:
        kwargs["args"] = ["--headless=new"]
    try:
        return await p.chromium.launch_persistent_context(**kwargs)
    except Exception as exc:
        if "Executable doesn't exist" in str(exc) or os.path.exists("/Applications/Google Chrome.app"):
            return await p.chromium.launch_persistent_context(channel="chrome", **kwargs)
        raise


async def _launch_ak_context(p, user_data_dir: str, headless: bool):
    return await launch_persistent_browser(p, user_data_dir, headless)


async def _goto_with_retry(page, url: str, timeout: int = 45000, attempts: int = 2) -> None:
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


async def execute_ak_pipeline(
    mabang_product_title: str,
    custom_price: str = "9.99",
    main_sku: str = "",
    shipping_template: str = "普货 包邮",
    category: str = "自动判断",
    headless: bool = True,
    on_progress: Optional[Callable[[str, str], Awaitable[None]]] = None,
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
    os.makedirs(AK_SESSION_DIR, exist_ok=True)
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
    _clean_locks(AK_SESSION_DIR)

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
        ctx = await _launch_ak_context(p, AK_SESSION_DIR, headless)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()

            # -------------------------------------------------------------
            # 步骤 1: 登录与导航
            # -------------------------------------------------------------
            await _notify(on_progress, "AK_LOGIN", "正在打开 AK Dropshipping 后台...")
            await _goto_with_retry(page, "https://ht-web.akdropshipping.com/product/product-management", timeout=45000)
            await asyncio.sleep(4)

            if "login" in page.url or await page.locator('input[placeholder*="用户名"]').count() > 0:
                load_local_env()
                ak_user = os.getenv("AK_USERNAME", "").strip()
                ak_pass = os.getenv("AK_PASSWORD", "").strip()
                if not ak_user or not ak_pass:
                    raise RuntimeError("AK 后台登录态已过期且未配置账号：请在 .env 中设置 AK_USERNAME 与 AK_PASSWORD 后重试")
                await _notify(on_progress, "AK_LOGIN", "执行 AK 后台登录...")
                await page.locator('input[placeholder*="用户名"]').fill(ak_user)
                await page.locator('input[placeholder*="密码"]').fill(ak_pass)
                await page.locator('button:has-text("登录")').first.click()
                await asyncio.sleep(4)
                await _goto_with_retry(page, "https://ht-web.akdropshipping.com/product/product-management", timeout=45000)
                await asyncio.sleep(4)

            # -------------------------------------------------------------
            # 步骤 2: 产品库同步
            # -------------------------------------------------------------
            await _notify(on_progress, "AK_SYNC", f"点击【产品库同步】，检索 SKU={main_sku or search_query}...")
            sync_btn = page.locator('button:has-text("产品库同步"), .arco-btn:has-text("产品库同步")').first
            await sync_btn.wait_for(state="visible", timeout=20000)
            await sync_btn.click()
            await asyncio.sleep(2)

            modal = page.locator(".arco-modal:visible").first
            await modal.wait_for(state="visible", timeout=10000)
            refresh_btn = modal.locator('button:has-text("刷新"), .arco-btn:has-text("刷新")').first
            await refresh_btn.click()
            await _wait_modal_loaded(modal)

            target_modal_row = await _find_matching_row(modal, main_sku, keywords)
            if target_modal_row is None:
                await asyncio.sleep(2)
                await refresh_btn.click()
                await _wait_modal_loaded(modal)
                target_modal_row = await _find_matching_row(modal, main_sku, keywords)

            if target_modal_row is not None:
                cb = target_modal_row.locator('.arco-checkbox, input[type="checkbox"]').first
                await cb.click()
                await asyncio.sleep(1)
                ok_btn = modal.locator('button:has-text("确定"), .arco-btn:has-text("确定")').last
                await ok_btn.click()
                await _notify(on_progress, "AK_SYNC", "产品库同步已确认提交")
                await asyncio.sleep(4)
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
            try:
                async with page.expect_response(lambda r: "products/query" in r.url and "type=1" in r.url, timeout=10000):
                    await page.locator('.arco-tabs-tab:has-text("采集商品")').click()
            except Exception:
                await page.locator('.arco-tabs-tab:has-text("采集商品")').click()
            await asyncio.sleep(2)

            name_input = page.locator('input[placeholder="请输入商品名称"]').first
            main_table = page.locator(".arco-table:visible").first
            if search_query and await name_input.count() > 0:
                await name_input.fill(keywords[0][:18] if keywords else search_query)
                query_btn = page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first
                await query_btn.click()
                await asyncio.sleep(2)

            caiji_row = await _find_matching_row(main_table, main_sku, keywords)
            if caiji_row is None and main_sku and await name_input.count() > 0:
                await name_input.fill(main_sku)
                await page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first.click()
                await asyncio.sleep(2)
                caiji_row = await _find_matching_row(main_table, main_sku, keywords)
            if caiji_row is None and search_query:
                # Clear search filter and search in full list
                if await name_input.count() > 0:
                    await name_input.fill("")
                    await page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first.click()
                    await asyncio.sleep(2)
                caiji_row = await _find_matching_row(main_table, main_sku, keywords)

            if caiji_row is None:
                raise RuntimeError(f"未在 AK【采集商品】列表中找到待编辑商品 (SKU={main_sku}, Title={title_clean[:30]})，请检查产品库同步是否成功")

            row_text = await caiji_row.inner_text()
            m_id = re.search(r"\b(\d{5,9})\b", row_text)
            product_id = m_id.group(1) if m_id else None
            await _notify(on_progress, "AK_EDIT", f"在采集列表定位到商品 ID={product_id}，进入编辑填写报价 ${price_str}...")

            edit_link = caiji_row.locator('a:has-text("编辑")').first
            await edit_link.click()
            await asyncio.sleep(5)
            await page.wait_for_load_state("domcontentloaded")

            # 3.1 运费模板
            tpl_name = (shipping_template or "普货 包邮").strip()
            shipping_item = page.locator('.arco-form-item:has-text("运费模板")')
            await shipping_item.locator('.arco-select-view, input').first.click()
            await asyncio.sleep(1)
            await page.locator(".arco-select-option:visible").first.wait_for(state="visible", timeout=10000)
            shipping_opt = await _pick_shipping_option(page, tpl_name)
            await shipping_opt.click()
            await asyncio.sleep(1)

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
            await modify_btn.click()
            await asyncio.sleep(4)

            # 3.3 切换至【产品参数】批量设置报价($)并提交
            await _notify(on_progress, "AK_PRICE", f"设置 AK 售价为 ${price_str} 并提交...")
            param_tab = page.locator('.arco-tabs-tab:has-text("产品参数")').first
            await param_tab.click()
            await asyncio.sleep(4)

            price_input = page.locator('input[placeholder="价格"]').first
            await price_input.wait_for(state="visible", timeout=10000)
            await price_input.click()
            await price_input.fill("")
            await price_input.fill(price_str)
            await asyncio.sleep(1)

            batch_price_btn = page.locator('.arco-input-number:has(input[placeholder="价格"]) + button, button:has-text("批量设置")').first
            await batch_price_btn.click()
            await asyncio.sleep(2)

            await page.mouse.move(720, 450)
            for _ in range(10):
                await page.mouse.wheel(0, 420)
                await page.evaluate("window.scrollBy({top: 420, behavior: 'smooth'})")
                await asyncio.sleep(0.5)

            submit_btn = page.locator('button:has-text("提交"), .arco-btn:has-text("提交")').last
            await submit_btn.wait_for(state="visible", timeout=10000)
            await submit_btn.scroll_into_view_if_needed()
            await submit_btn.click()
            await asyncio.sleep(5)

            # 导航回商品管理
            await page.goto("https://ht-web.akdropshipping.com/product/product-management", wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(4)

            # 3.4 采集列表点击【上架】
            await _notify(on_progress, "AK_PUBLISH", "正在执行【上架】操作...")
            try:
                async with page.expect_response(lambda r: "products/query" in r.url and "type=1" in r.url, timeout=10000):
                    await page.locator('.arco-tabs-tab:has-text("采集商品")').click()
            except Exception:
                await page.locator('.arco-tabs-tab:has-text("采集商品")').click()
            await asyncio.sleep(2)

            name_input = page.locator('input[placeholder="请输入商品名称"]').first
            if keywords and await name_input.count() > 0:
                await name_input.fill(keywords[0][:18])
                await page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first.click()
                await asyncio.sleep(2)

            caiji_row = await _find_matching_row(main_table, main_sku, keywords)
            if caiji_row is None and main_sku and await name_input.count() > 0:
                await name_input.fill(main_sku)
                await page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first.click()
                await asyncio.sleep(2)
                caiji_row = await _find_matching_row(main_table, main_sku, keywords)
            if caiji_row is None and await name_input.count() > 0:
                await name_input.fill("")
                await page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first.click()
                await asyncio.sleep(2)
                caiji_row = await _find_matching_row(main_table, main_sku, keywords)

            if caiji_row is None:
                raise RuntimeError(f"编辑报价后未在 AK【采集商品】列表中找到待上架商品 (SKU={main_sku})")

            publish_btn = caiji_row.locator('a:has-text("上架")').first
            await publish_btn.click()
            await asyncio.sleep(2)

            confirm_modal = page.locator(".arco-modal:visible").first
            if await confirm_modal.count() > 0 and await confirm_modal.is_visible():
                ok_b = confirm_modal.locator('button:has-text("确定"), .arco-btn:has-text("确定")').first
                if await ok_b.count() > 0:
                    await ok_b.click()
                    await asyncio.sleep(3)

            # -------------------------------------------------------------
            # 步骤 4: 上架商品中核验并获取真实前台落地页链接
            # -------------------------------------------------------------
            await _notify(on_progress, "AK_VERIFY", "切换至【上架商品】提取前台商品链接...")
            try:
                async with page.expect_response(lambda r: "products/query" in r.url and "status=2" in r.url, timeout=10000):
                    await page.locator('.arco-tabs-tab:has-text("上架商品")').click()
            except Exception:
                await page.locator('.arco-tabs-tab:has-text("上架商品")').click()
            await asyncio.sleep(2)

            name_input = page.locator('input[placeholder="请输入商品名称"]').first
            if keywords and await name_input.count() > 0:
                await name_input.fill(keywords[0][:18])
                await page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first.click()
                await asyncio.sleep(3)

            online_row = await _find_matching_row(main_table, main_sku, keywords)
            if online_row is None and await name_input.count() > 0:
                await name_input.fill("")
                await page.locator('button:has-text("查询"), .arco-btn:has-text("查询")').first.click()
                await asyncio.sleep(3)
                online_row = await _find_matching_row(main_table, main_sku, keywords)

            if online_row is None:
                raise RuntimeError(f"未在【上架商品】中找到已上架商品 (SKU={main_sku}, Title={title_clean[:30]})")

            await online_row.wait_for(state="visible", timeout=15000)
            row_text_online = await online_row.inner_text()
            if not product_id:
                m_id2 = re.search(r"\b(\d{5,9})\b", row_text_online)
                if m_id2:
                    product_id = m_id2.group(1)

            title_link = await _select_online_title_link(online_row, keywords)
            async with ctx.expect_page(timeout=15000) as new_page_info:
                await title_link.click()
            new_page = await new_page_info.value
            await new_page.wait_for_load_state("domcontentloaded")
            await asyncio.sleep(3)
            target_url = new_page.url
            if any(src in (target_url or "").lower() for src in ("1688.com", "taobao.com", "tmall.com")):
                raise RuntimeError(f"点击链接后打开了源站地址而非 AK 前台页面 ({target_url})")

            m_url_id = re.search(r"/akProducts/(\d+)", target_url or "")
            if m_url_id:
                product_id = m_url_id.group(1)

            await new_page.screenshot(path=os.path.join(SCREENSHOTS_DIR, "ak_frontend_product.png"))
            direct_url = f"https://web.akdropshipping.com/akProducts/{product_id}" if product_id else target_url

            await _notify(on_progress, "AK_DONE", f"已生成 AK 链接: {target_url}")
            return {
                "status": "SUCCESS",
                "product_id": product_id or "",
                "price_usd": price_str,
                "frontend_url": target_url,
                "direct_product_url": direct_url,
            }
        finally:
            try:
                await ctx.close()
            except Exception:
                pass


if __name__ == "__main__":
    title = "Liquid Silicone Reading Glasses Patches, Myopia Lens Stickers, VR Lens Stickers, Diving Mask Lenses, And Plain Sunglasses Lenses, Etc."
    res = asyncio.run(execute_ak_pipeline(title, "9.99"))
    print("\n[+] AK Pipeline Result:", res)
