import ast
import asyncio
import io
import json
import os
import re
import sys
import tempfile
import unittest
import zipfile

import aiohttp
from aiohttp.test_utils import AioHTTPTestCase, TestClient, TestServer
import openpyxl

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import pipeline_worker
import quote_engine
import server
import storage
import win_client_builder


class QuoteEngineTests(unittest.TestCase):
    def test_exact_parity_with_excel_macro(self):
        wb = openpyxl.load_workbook(quote_engine.DEFAULT_TEMPLATE_PATH, data_only=True)
        ws = wb["Sheet1"]
        expected = []
        for r in range(3, 14):
            expected.append((
                float(ws.cell(r, 6).value),
                float(ws.cell(r, 7).value),
                float(ws.cell(r, 8).value),
                str(ws.cell(r, 9).value),
                str(ws.cell(r, 10).value),
            ))
        wb.close()

        calc = quote_engine.calculate_quote(
            cost_cny=65,
            weight_value=680,
            weight_unit="g",
            exchange_rate=6.66,
            margin_pct=20,
            country="巴西",
            preference="普货最低",
        )
        channels = calc["channels"]
        self.assertEqual(len(channels), len(expected))
        for ch, exp in zip(channels, expected):
            self.assertAlmostEqual(ch["quote_usd_exact"], exp[0], places=9)
            self.assertAlmostEqual(ch["freight_cny_exact"], exp[1], places=9)
            self.assertAlmostEqual(ch["profit_cny_exact"], exp[2], places=9)
            self.assertEqual(ch["channel"], exp[3])
            self.assertEqual(ch["logistics_attr"], exp[4])

        # Recommended 普货最低 should be 3CQ-普货 ($28.84 at 6.66)
        self.assertEqual(calc["recommended"]["channel"], "3CQ-普货")
        self.assertEqual(calc["recommended"]["quote_usd"], 28.84)

    def test_weight_units_and_fractional_gap(self):
        c_g = quote_engine.calculate_quote(cost_cny=50, weight_value=500, weight_unit="g")
        c_kg = quote_engine.calculate_quote(cost_cny=50, weight_value=0.5, weight_unit="kg")
        self.assertEqual(c_g["recommended"]["quote_usd"], c_kg["recommended"]["quote_usd"])

        # Fractional gram between 200 and 201 should match 201~300 / 201~500 tier cleanly
        c_gap = quote_engine.calculate_quote(cost_cny=50, weight_value=200.5, weight_unit="g", country="Brazil")
        self.assertEqual(len(c_gap["channels"]), 11)

    def test_channel_preferences(self):
        c_def = quote_engine.calculate_quote(65, 680)
        self.assertEqual(c_def["recommended"]["channel"], "Aliexpress 普货")
        self.assertEqual(c_def["recommended"]["quote_usd"], 31.76)
        c_gen = quote_engine.calculate_quote(65, 680, preference="普货最低")
        self.assertEqual(c_gen["recommended"]["channel"], "3CQ-普货")
        self.assertEqual(c_gen["recommended"]["quote_usd"], 28.84)
        c_bat = quote_engine.calculate_quote(65, 680, preference="带电最低")
        self.assertTrue("带电" in c_bat["recommended"]["logistics_attr"] or "电池" in c_bat["recommended"]["logistics_attr"])
        c_spc = quote_engine.calculate_quote(65, 680, preference="特货最低")
        self.assertIn("特货", c_spc["recommended"]["logistics_attr"])
        c_named = quote_engine.calculate_quote(65, 680, preference="线路:ED巴西专线")
        self.assertEqual(c_named["recommended"]["channel"], "ED巴西专线")

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(-1, 500)
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(50, 0)
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(50, 2500, "g")
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(50, 500, margin_pct=100)
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(50, 500, exchange_rate=0)
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(50, 500, country="Mars")

    def test_parse_uploaded_xlsm_template_and_gbk_csv(self):
        with open(quote_engine.DEFAULT_TEMPLATE_PATH, "rb") as f:
            raw_xlsm = f.read()
        parsed = quote_engine.parse_uploaded_file("新报价表20230504(3).xlsm", raw_xlsm, fallback_url="https://detail.1688.com/offer/123456.html")
        self.assertEqual(parsed["format"], "quote_template")
        self.assertEqual(len(parsed["items"]), 1)
        self.assertEqual(parsed["items"][0]["quote_usd"], 31.76)
        self.assertEqual(parsed["items"][0]["channel"], "Aliexpress 普货")
        self.assertEqual(parsed["items"][0]["weight_g"], 680.0)

        parsed_gen = quote_engine.parse_uploaded_file(
            "新报价表20230504(3).xlsm",
            raw_xlsm,
            fallback_url="https://detail.1688.com/offer/123456.html",
            preference="普货最低",
        )
        self.assertEqual(parsed_gen["items"][0]["quote_usd"], 28.84)

        # Modify ONLY C3 (margin_pct=30) without running Excel macro -> engine must detect stale F3 and recalculate!
        wb_margin = openpyxl.load_workbook(io.BytesIO(raw_xlsm), keep_vba=True)
        wb_margin["Sheet1"]["C3"] = 30
        out_m = io.BytesIO()
        wb_margin.save(out_m)
        wb_margin.close()
        parsed_margin = quote_engine.parse_uploaded_file("margin_only.xlsm", out_m.getvalue(), fallback_url="https://detail.1688.com/offer/777.html")
        self.assertEqual(parsed_margin["items"][0]["quote_source"], "auto_recalculated")
        self.assertGreater(parsed_margin["items"][0]["quote_usd"], 28.84)

        # Ambiguous E3=3.0kg (>2.0kg ceiling and <10g) must fail cleanly instead of treating as 3g
        wb_3kg = openpyxl.load_workbook(io.BytesIO(raw_xlsm), keep_vba=True)
        wb_3kg["Sheet1"]["E3"] = 3.0
        out_3kg = io.BytesIO()
        wb_3kg.save(out_3kg)
        wb_3kg.close()
        with self.assertRaises(ValueError):
            quote_engine.parse_uploaded_file("too_heavy.xlsm", out_3kg.getvalue())

        # GBK CSV from Windows Excel with full-width Chinese parens `克重（g）` and weight 2.0g must NOT become 2000g
        csv_text = (
            "采集地址,产品成本(CNY),克重（g）,利润率(%),汇率,国家,直接报价($),备注\r\n"
            "https://detail.1688.com/offer/111.html,40,2.0,20,6.8,巴西,,中文测试产品A\r\n"
            "https://item.taobao.com/item.htm?id=222,,,,,巴西,19.99,=HYPERLINK(\"http://evil\")\r\n"
        )
        parsed_gbk = quote_engine.parse_uploaded_file("win_gbk.csv", csv_text.encode("gb18030"))
        self.assertEqual(len(parsed_gbk["items"]), 2)
        self.assertEqual(parsed_gbk["items"][0]["weight_g"], 2.0)
        self.assertEqual(parsed_gbk["items"][0]["note"], "中文测试产品A")
        self.assertEqual(parsed_gbk["items"][1]["quote_usd"], 19.99)

    def test_upload_security_guards(self):
        # Unsupported extension
        with self.assertRaises(ValueError):
            quote_engine.parse_uploaded_file("evil.exe", b"MZ")

        # File size > 10MB rejected
        with self.assertRaises(ValueError):
            quote_engine.parse_uploaded_file("huge.csv", b"a" * (quote_engine.MAX_UPLOAD_BYTES + 10))

        # Exact upper weight boundary 2000g succeeds; 2000.1g fails
        c_max = quote_engine.calculate_quote(65, 2000, "g")
        self.assertGreater(len(c_max["channels"]), 0)
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(65, 2000.1, "g")

        # NaN / Infinity must be rejected
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(float("nan"), 500)
        with self.assertRaises(ValueError):
            quote_engine.calculate_quote(50, float("inf"))

        # Zip path traversal
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w") as zf:
            zf.writestr("../../evil.xml", "<root/>")
        with self.assertRaises(ValueError):
            quote_engine.validate_zip_safety(bio.getvalue())

        # XML DTD / XXE payload inside xlsx
        bio2 = io.BytesIO()
        with zipfile.ZipFile(bio2, "w") as zf:
            zf.writestr("xl/workbook.xml", '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><workbook/>')
        with self.assertRaises(ValueError):
            quote_engine.validate_zip_safety(bio2.getvalue())

    def test_utf8_bom_csv_and_xlsx_export(self):
        csv_bytes = quote_engine.export_results_csv_utf8_bom([
            {
                "task_id": "T001",
                "status": "SUCCESS",
                "client_name": "Win-中文台",
                "url": "https://detail.1688.com/offer/1.html",
                "cost_cny": 65,
                "weight_g": 680,
                "margin_pct": 20,
                "exchange_rate": 6.8,
                "quote_usd": 28.25,
                "freight_cny": 81.0,
                "profit_cny": 36.5,
                "channel": "3CQ-普货",
                "logistics_attr": "普货",
                "main_sku": "LHJ123456",
                "ak_product_id": "556677",
                "ak_frontend_url": "https://web.akdropshipping.com/akProducts/556677",
                "updated_at": "2026-11-26 23:00:00",
            }
        ])
        self.assertTrue(csv_bytes.startswith(b"\xef\xbb\xbf"))
        decoded = csv_bytes.decode("utf-8-sig")
        self.assertIn("3CQ-普货", decoded)
        self.assertIn("Win-中文台", decoded)

        with tempfile.TemporaryDirectory() as tmp:
            out_xlsx = os.path.join(tmp, "q.xlsx")
            quote_engine.export_task_quote_xlsx(
                {
                    "task_id": "T001",
                    "cost_cny": 65,
                    "weight_g": 680,
                    "weight_kg": 0.68,
                    "exchange_rate": 6.8,
                    "margin_pct": 20,
                    "country": "巴西",
                    "main_sku": "LHJ123456",
                    "ak_frontend_url": "https://web.akdropshipping.com/akProducts/556677",
                    "url": "https://detail.1688.com/offer/1.html",
                },
                out_xlsx,
            )
            wb = openpyxl.load_workbook(out_xlsx)
            ws = wb["Sheet1"]
            self.assertAlmostEqual(float(ws["F3"].value), 31.1097, places=3)
            self.assertEqual(ws["I3"].value, "Aliexpress 普货")
            self.assertEqual(ws["O3"].value, "https://web.akdropshipping.com/akProducts/556677")
            wb.close()

            # Specific channel selection (e.g. ED巴西专线) should place that channel in Row 3
            out_ed = os.path.join(tmp, "q_ed.xlsx")
            quote_engine.export_task_quote_xlsx(
                {
                    "task_id": "T002",
                    "cost_cny": 65,
                    "weight_g": 680,
                    "weight_kg": 0.68,
                    "exchange_rate": 6.8,
                    "margin_pct": 20,
                    "country": "巴西",
                    "preference": "线路:ED巴西专线",
                    "channel": "ED巴西专线",
                    "quote_usd": 29.61,
                    "quote_source": "auto_calculated",
                },
                out_ed,
            )
            wb2 = openpyxl.load_workbook(out_ed)
            self.assertEqual(wb2["Sheet1"]["I3"].value, "ED巴西专线")
            self.assertAlmostEqual(float(wb2["Sheet1"]["F3"].value), 29.6053, places=3)
            wb2.close()

            # CSV formula injection neutralization on client_name
            inj_csv = quote_engine.export_results_csv_utf8_bom([{"task_id": "T003", "client_name": "=CMD|'/C calc'!A0"}]).decode("utf-8-sig")
            self.assertIn("'=CMD|", inj_csv)

    def test_match_column_excludes_ak_and_reupload_exported_quote_xlsx(self):
        headers = [
            "国家", "汇率", "利润率(%)", "产品成本(CNY)", "产品克重(kg)",
            "报价($)", "运费(CNY)", "利润(CNY)", "物流线路", "物流属性",
            "总费用(CNY)", "核算利润(CNY)", "任务编号", "主SKU", "AK链接", "采集来源链接",
        ]
        idx_url = quote_engine._match_column_index(
            headers,
            ["采集来源链接", "来源链接", "采集地址", "商品链接", "1688链接", "链接", "url", "link"],
            exclude_substrings=["ak链接", "ak前台链接", "ak商品链接"],
        )
        self.assertEqual(idx_url, 15)

        # Even if only AK链接 + 自定义来源链接 exist, outer alias loop + exclusion prevents matching AK链接
        headers2 = ["AK链接", "AK前台链接", "来源链接", "报价($)"]
        self.assertEqual(
            quote_engine._match_column_index(
                headers2,
                ["采集来源链接", "来源链接", "链接"],
                exclude_substrings=["ak链接", "ak前台链接"],
            ),
            2,
        )
        self.assertIsNone(
            quote_engine._match_column_index(
                ["AK链接", "AK前台链接"],
                ["采集来源链接", "来源链接", "链接"],
                exclude_substrings=["ak链接", "ak前台链接"],
            )
        )

        # Export 报价单_Txxxx.xlsx and re-upload without fallback_url -> must extract source 1688 URL, NOT AK链接
        with tempfile.TemporaryDirectory() as tmp:
            out_xlsx = os.path.join(tmp, "报价单_T999.xlsx")
            quote_engine.export_task_quote_xlsx(
                {
                    "task_id": "T999",
                    "cost_cny": 65,
                    "weight_g": 680,
                    "weight_kg": 0.68,
                    "exchange_rate": 6.8,
                    "margin_pct": 20,
                    "country": "巴西",
                    "main_sku": "LHJ123456",
                    "ak_frontend_url": "https://web.akdropshipping.com/akProducts/556677",
                    "url": "https://detail.1688.com/offer/123456789.html",
                },
                out_xlsx,
            )
            with open(out_xlsx, "rb") as f:
                raw_bytes = f.read()
            parsed = quote_engine.parse_uploaded_file("报价单_T999.xlsx", raw_bytes)
            self.assertEqual(len(parsed["items"]), 1)
            self.assertEqual(parsed["items"][0]["url"], "https://detail.1688.com/offer/123456789.html")

    def test_xlsm_inline_url_and_excel_hyperlink_extraction(self):
        with open(quote_engine.DEFAULT_TEMPLATE_PATH, "rb") as f:
            raw_xlsm = f.read()

        # Case 1: Inline text like "链接: https://..." inside a cell
        wb1 = openpyxl.load_workbook(io.BytesIO(raw_xlsm), keep_vba=True)
        wb1["Sheet1"]["K3"] = "链接: https://detail.1688.com/offer/677369913977.html （已核对）"
        out1 = io.BytesIO()
        wb1.save(out1)
        wb1.close()
        parsed1 = quote_engine.parse_uploaded_file("inline_url.xlsm", out1.getvalue())
        self.assertEqual(parsed1["items"][0]["url"], "https://detail.1688.com/offer/677369913977.html")

        # Case 2: Clickable Excel cell.hyperlink.target with Chinese display text
        wb2 = openpyxl.load_workbook(io.BytesIO(raw_xlsm), keep_vba=True)
        wb2["Sheet1"]["K3"] = "点击查看1688源商品"
        wb2["Sheet1"]["K3"].hyperlink = "https://detail.1688.com/offer/99887766.html"
        out2 = io.BytesIO()
        wb2.save(out2)
        wb2.close()
        parsed2 = quote_engine.parse_uploaded_file("hyperlink_url.xlsm", out2.getvalue())
        self.assertEqual(parsed2["items"][0]["url"], "https://detail.1688.com/offer/99887766.html")

        # Case 3: Tabular xlsx where 采集地址 cell holds a hyperlink target
        wb3 = openpyxl.Workbook()
        ws3 = wb3.active
        ws3.append(["采集地址", "直接报价($)"])
        ws3.append(["1688商品链接", 16.5])
        ws3["A2"].hyperlink = "https://detail.1688.com/offer/55443322.html"
        out3 = io.BytesIO()
        wb3.save(out3)
        wb3.close()
        parsed3 = quote_engine.parse_uploaded_file("tabular_hl.xlsx", out3.getvalue())
        self.assertEqual(parsed3["items"][0]["url"], "https://detail.1688.com/offer/55443322.html")

        # Case 4: =HYPERLINK("https://...", "点击") formula in .xlsm (row 24) and tabular .xlsx
        wb4 = openpyxl.load_workbook(io.BytesIO(raw_xlsm), keep_vba=True)
        wb4["Sheet1"]["A24"] = '=HYPERLINK("https://detail.1688.com/offer/77889900.html", "查看1688")'
        out4 = io.BytesIO()
        wb4.save(out4)
        wb4.close()
        parsed4 = quote_engine.parse_uploaded_file("formula_hl.xlsm", out4.getvalue())
        self.assertEqual(parsed4["items"][0]["url"], "https://detail.1688.com/offer/77889900.html")

        wb5 = openpyxl.Workbook()
        ws5 = wb5.active
        ws5.append(["采集地址", "直接报价($)"])
        ws5.append(['=HYPERLINK("https://detail.1688.com/offer/11220099.html", "商品")', 21.5])
        out5 = io.BytesIO()
        wb5.save(out5)
        wb5.close()
        parsed5 = quote_engine.parse_uploaded_file("formula_tabular.xlsx", out5.getvalue())
        self.assertEqual(parsed5["items"][0]["url"], "https://detail.1688.com/offer/11220099.html")


class PipelineHelpersTests(unittest.TestCase):
    def test_url_and_translation_helpers(self):
        self.assertEqual(pipeline_worker.detect_platform("https://detail.1688.com/offer/677369913977.html"), "1688")
        self.assertEqual(pipeline_worker.detect_platform("https://item.taobao.com/item.htm?id=987654321"), "taobao")
        self.assertEqual(pipeline_worker.extract_source_item_id("https://item.taobao.com/item.htm?id=987654321"), "987654321")
        self.assertEqual(pipeline_worker.extract_source_item_id("https://www.amazon.com/dp/B09V3KXJPB"), "B09V3KXJPB")

        samples = [
            "老花贴片+150度",
            "【豪华防滑款】沥水篮-加高双杆-枪灰",
            "美围7#",
            "未知中文规格词",
            "纯中文测试",
        ]
        for idx, s in enumerate(samples, start=1):
            out = pipeline_worker.translate_option(s, fallback_idx=idx)
            self.assertFalse(re.search(r"[\u4e00-\u9fff]", out), f"Chinese leaked in {out}")
            self.assertTrue(len(out) > 0)

        # Weight/size unit conversion (斤 -> kg, 身高 -> Height cm, 尺 -> Waist cm), never deleting or gluing numbers
        self.assertEqual(pipeline_worker.translate_option("33（95-100斤）", 1, "Size"), "33 (47.5-50kg)")
        self.assertEqual(pipeline_worker.translate_option("29（95-105斤）", 1, "Size"), "29 (47.5-52.5kg)")
        self.assertEqual(pipeline_worker.translate_option("30（建议105-115斤）", 1, "Size"), "30 (52.5-57.5kg)")
        self.assertEqual(pipeline_worker.translate_option("XL【推荐130-145斤穿】", 1, "Size"), "XL (65-72.5kg)")
        self.assertEqual(pipeline_worker.translate_option("S（90斤以下）", 1, "Size"), "S (Under 45kg)")
        self.assertEqual(pipeline_worker.translate_option("3XL（160斤以上）", 1, "Size"), "3XL (80kg+)")
        self.assertEqual(pipeline_worker.translate_option("均码（80-130斤）", 1, "Size"), "One Size (40-65kg)")
        self.assertEqual(pipeline_worker.translate_option("M（身高165-170 体重110-125斤）", 1, "Size"), "M (Height 165-170cm 55-62.5kg)")
        self.assertEqual(pipeline_worker.translate_option("33（腰围2尺6 140-155斤）", 1, "Size"), "33 (Waist 87cm 70-77.5kg)")

        # Expanded dictionary colors & column-aware color vs size handling
        self.assertEqual(pipeline_worker.translate_option("杏色", 2, "Color"), "Apricot")
        self.assertEqual(pipeline_worker.translate_option("藏青色", 2, "Color"), "Navy Blue")
        self.assertEqual(pipeline_worker.translate_option("牛油果绿", 2, "Color"), "Avocado Green")
        self.assertEqual(pipeline_worker.translate_option("莫兰迪雾霾灰", 2, "Color"), "Morandi Haze Grey")
        self.assertEqual(pipeline_worker.translate_option("1号", 1, "Color"), "Color 1")
        self.assertEqual(pipeline_worker.translate_option("38码", 1, "Size"), "Size 38")

        # Multi-provider domestic fallback chain (Volcengine fails -> Youdao succeeds; all fail -> Option N, never pinyin)
        orig_volc = pipeline_worker._translate_batch_volcengine
        orig_yd = pipeline_worker._translate_batch_youdao_mobile
        orig_bd = pipeline_worker._translate_single_baidu_sug
        orig_ydd = pipeline_worker._translate_single_youdao_dict
        orig_save = pipeline_worker._save_trans_cache_locked
        orig_cache = dict(pipeline_worker._TRANS_CACHE)
        try:
            pipeline_worker._save_trans_cache_locked = lambda: None
            pipeline_worker._TRANS_CACHE.pop("测试罕见色名甲", None)
            pipeline_worker._TRANS_CACHE.pop("测试断网无解词", None)
            pipeline_worker._translate_batch_volcengine = lambda texts: {}
            pipeline_worker._translate_batch_youdao_mobile = lambda texts: {t: "Emerald Mist" for t in texts}
            self.assertEqual(pipeline_worker.translate_option("测试罕见色名甲", 4, "Color"), "Emerald Mist")

            pipeline_worker._TRANS_CACHE.pop("测试断网无解词", None)
            pipeline_worker._translate_batch_youdao_mobile = lambda texts: {}
            pipeline_worker._translate_single_baidu_sug = lambda t: ""
            pipeline_worker._translate_single_youdao_dict = lambda t: ""
            self.assertEqual(pipeline_worker.translate_option("测试断网无解词", 4, "Color"), "Option 4")
        finally:
            pipeline_worker._translate_batch_volcengine = orig_volc
            pipeline_worker._translate_batch_youdao_mobile = orig_yd
            pipeline_worker._translate_single_baidu_sug = orig_bd
            pipeline_worker._translate_single_youdao_dict = orig_ydd
            pipeline_worker._save_trans_cache_locked = orig_save
            pipeline_worker._TRANS_CACHE.clear()
            pipeline_worker._TRANS_CACHE.update(orig_cache)

        sku_prefix = pipeline_worker.get_product_initials("测试无线耳机", "Wireless Bluetooth Earbuds")
        self.assertTrue(1 <= len(sku_prefix) <= 5)
        self.assertTrue(sku_prefix.isascii() and sku_prefix.isupper())
        self.assertEqual(sku_prefix, "EJ")

    def test_ak_helpers_quote_safe_and_whitespace_shipping(self):
        import ak_publisher

        class FakeOpt:
            def __init__(self, txt):
                self._txt = txt
            async def inner_text(self):
                return self._txt

        class FakeLocator:
            def __init__(self, items):
                self._items = items
            async def count(self):
                return len(self._items)
            def nth(self, i):
                return self._items[i]
            @property
            def first(self):
                return self._items[0]

        class FakePage:
            def locator(self, _sel):
                return FakeLocator([FakeOpt("普货 包邮"), FakeOpt("特货 包邮")])

        class FakeRealAkPage:
            def locator(self, _sel):
                return FakeLocator([FakeOpt("普货 包邮"), FakeOpt("菜鸟特货包邮"), FakeOpt("带电包邮模板")])

        async def _check():
            chosen = await ak_publisher._pick_shipping_option(FakePage(), "特货包邮")
            self.assertEqual(await chosen.inner_text(), "特货 包邮")
            chosen2 = await ak_publisher._pick_shipping_option(FakePage(), "普货包邮")
            self.assertEqual(await chosen2.inner_text(), "普货 包邮")
            # On real AK dropdown where only 菜鸟特货包邮 / 带电包邮模板 exist, aliases must resolve cleanly
            chosen_real_sp = await ak_publisher._pick_shipping_option(FakeRealAkPage(), "特货 包邮")
            self.assertEqual(await chosen_real_sp.inner_text(), "菜鸟特货包邮")
            chosen_real_bat = await ak_publisher._pick_shipping_option(FakeRealAkPage(), "带电包邮")
            self.assertEqual(await chosen_real_bat.inner_text(), "带电包邮模板")

        asyncio.run(_check())

        # Verify human-readable error formatting strips noisy Playwright call logs
        raw_pw_err = RuntimeError("Locator.wait_for: Timeout 20000ms exceeded.\nCall log:\n  - waiting for locator('#foo')")
        fmt_pw = pipeline_worker.format_user_error(raw_pw_err)
        self.assertIn("超时", fmt_pw)
        self.assertNotIn("Call log", fmt_pw)
        zh_err = RuntimeError("1688 需要登录验证，已停止任务")
        self.assertEqual(pipeline_worker.format_user_error(zh_err), "1688 需要登录验证，已停止任务")

    def test_category_inference_and_ak_online_link_excludes_source_url(self):
        import ak_publisher

        # Verify verified real AK leaf category inference (both ak_publisher and pipeline_worker)
        self.assertEqual(pipeline_worker.infer_ak_category("液态硅胶老花镜片贴片", ""), "阅读镜(Reading Glasses)")
        self.assertEqual(
            ak_publisher.infer_ak_category(
                "",
                "Liquid Silicone Reading Glasses Patches, Myopia Lens Stickers, VR Lens Stickers, Diving Mask Lenses, And Plain Sunglasses Lenses, Etc.",
            ),
            "阅读镜(Reading Glasses)",
        )
        self.assertEqual(ak_publisher.infer_ak_category("", "Polarized UV400 Sunglasses"), "太阳镜(Sunglasses)")
        self.assertEqual(ak_publisher.infer_ak_category("纯棉男士T恤", ""), "T恤(T-Shirts)")
        self.assertEqual(ak_publisher.infer_ak_category("", "LED Ring Light"), "桌面装饰灯(Table Lamps)")
        self.assertEqual(ak_publisher.infer_ak_category("男士钛钢宝石戒指", "Men Gemstone Ring"), "戒指(Rings)")
        self.assertEqual(ak_publisher.infer_ak_category("925纯银耳环", "Silver Hoop Earrings"), "耳饰(Earrings)")
        self.assertEqual(ak_publisher.infer_ak_category("304不锈钢水槽沥水篮", "Stainless Drain Basket"), "厨房收纳用品(Kitchen Storage & Organization)")
        self.assertEqual(ak_publisher.infer_ak_category("", "Shockproof iPhone Case"), "手机包/手机壳(Mobile Phone Cases & Covers)")
        self.assertEqual(ak_publisher.infer_ak_category("双肩背包", "Travel Backpack"), "双肩背包(Backpacks)")
        self.assertEqual(ak_publisher.infer_ak_category("未知小百货", "Generic Item"), "收纳篮(Storage Baskets)")
        # Regression: stand-collar / short-sleeve shirts must NEVER misclassify as Dog Supplies or Shorts
        self.assertEqual(
            ak_publisher.infer_ak_category("男士涤纶条纹衬衣休闲舒适短袖纽扣立领衬衣", "Men's Polyester Striped Short-Sleeved Stand Collar Shirt"),
            "Shirts",
        )
        self.assertEqual(
            ak_publisher.infer_ak_category("2026夏装休闲短裤男潮牌五分裤", "2026 Summer Casual Shorts Men"),
            "休闲短裤(Casual Shorts)",
        )
        self.assertEqual(
            ak_publisher.infer_ak_category("2027泳装新款户外运动女性感比基尼泳衣", "2027 Swimwear Sport Bikini Set"),
            "比基尼套装(Bikinis Set)",
        )
        self.assertEqual(ak_publisher.infer_ak_category("沙滩防晒衫", "Beach Sun Shirt"), "沙滩裙/沙滩上衣/披纱(Cover-Ups)")
        self.assertEqual(ak_publisher.infer_ak_category("男装加厚高领针织衫毛衣", "Men's Knitted Sweater"), "套头衫(Pullovers)")
        self.assertEqual(ak_publisher.infer_ak_category("女式条纹雪纺衬衫", "Women Striped Button Shirt"), "女式衬衫（带纽扣）(Women Shirt)")
        self.assertEqual(ak_publisher.infer_ak_category("跨境猫隧道可折叠猫窝宠物用品", "Cat Tunnel Bed Pet Supplies"), "养猫用品(Cat Supplies)")
        self.assertEqual(ak_publisher.infer_ak_category("宠物牵引绳狗项圈", "Dog Collar Leash"), "养狗用品(Dog Supplies)")

        # Verify _select_online_title_link excludes "原商品地址" and picks the AK product link
        class FakeLink:
            def __init__(self, text, href):
                self.text = text
                self.href = href

        class FakeLinkLocator:
            def __init__(self, links):
                self._links = links
            def filter(self, has_text=None, has_not_text=None):
                res = list(self._links)
                if has_not_text:
                    res = [x for x in res if has_not_text not in x.text]
                if has_text:
                    res = [x for x in res if has_text.lower() in x.text.lower()]
                return FakeLinkLocator(res)
            async def count(self):
                return len(self._links)
            @property
            def first(self):
                return FakeLinkLocator(self._links[:1])
            @property
            def target_link(self):
                return self._links[0] if self._links else None

        class FakeOnlineRow:
            def __init__(self, links):
                self._links = links
            def locator(self, _sel):
                return FakeLinkLocator(self._links)

        # Verify _select_category_option multi-word fallback when full phrase has 0 matches
        class FakeCatInput:
            def __init__(self, state):
                self._state = state
            async def click(self):
                pass
            async def fill(self, val):
                self._state["query"] = val

        class FakeOptItem:
            def __init__(self, state, text):
                self._state = state
                self._text = text
            async def inner_text(self):
                return self._text
            async def click(self):
                self._state["clicked"] = self._text

        class FakeOptLocator:
            def __init__(self, state, filter_txt=None, is_first=False, available=None):
                self._state = state
                self._filter_txt = filter_txt
                self._is_first = is_first
                self._available = available or ["Kitchen & Dining", "Home Appliances"]
            def _matches(self):
                q = (self._state.get("query") or "").strip().lower()
                if not q:
                    return []
                items = [o for o in self._available if q in o.lower()]
                if self._filter_txt:
                    items = [o for o in items if self._filter_txt.lower() in o.lower()]
                return items[:1] if self._is_first else items
            async def wait_for(self, state="visible", timeout=2000):
                if not self._matches():
                    raise TimeoutError("no match")
            def filter(self, has_text=None):
                return FakeOptLocator(self._state, filter_txt=has_text, available=self._available)
            async def count(self):
                return len(self._matches())
            def nth(self, idx):
                m = self._matches()
                return FakeOptItem(self._state, m[idx])
            @property
            def first(self):
                return FakeOptLocator(self._state, filter_txt=self._filter_txt, is_first=True, available=self._available)
            async def click(self):
                m = self._matches()
                self._state["clicked"] = m[0] if m else None

        class FakeCatPage:
            def __init__(self, available=None):
                self.state = {"query": "", "clicked": None}
                self._available = available
            def locator(self, _sel):
                return FakeOptLocator(self.state, available=self._available)

        async def _run_checks():
            row = FakeOnlineRow([
                FakeLink("原商品地址", "https://detail.1688.com/offer/677369913977.html"),
                FakeLink("Men Gemstone Ring Titanium Steel", "https://web.akdropshipping.com/akProducts/112233"),
            ])
            picked_loc = await ak_publisher._select_online_title_link(row, ["NoMatchKeyword"])
            picked = picked_loc.target_link
            self.assertIsNotNone(picked)
            self.assertEqual(picked.href, "https://web.akdropshipping.com/akProducts/112233")
            self.assertNotEqual(picked.text, "原商品地址")

            picked_kw_loc = await ak_publisher._select_online_title_link(row, ["Men Gemstone Ring"])
            self.assertEqual(picked_kw_loc.target_link.href, "https://web.akdropshipping.com/akProducts/112233")

            cat_page = FakeCatPage()
            chosen_term = await ak_publisher._select_category_option(cat_page, FakeCatInput(cat_page.state), "Kitchen Storage")
            self.assertEqual(chosen_term, "Kitchen")
            self.assertEqual(cat_page.state["clicked"], "Kitchen & Dining")

            # Verify false-positive avoidance: querying "Rings" picks 戒指(Rings), NEVER 钥匙环(Key Rings)
            ring_page = FakeCatPage(available=[
                "Automobiles / 汽车内饰用品 / 钥匙环(Key Rings)",
                "Jewelry & Accessories / 流行饰品 / 戒指(Rings)",
            ])
            await ak_publisher._select_category_option(ring_page, FakeCatInput(ring_page.state), "Rings")
            self.assertEqual(ring_page.state["clicked"], "Jewelry & Accessories / 流行饰品 / 戒指(Rings)")

            # Verify adult clothing beats Mother & Kids / Baby Clothing when selecting T-Shirts
            tee_page = FakeCatPage(available=[
                "Mother & Kids / 婴儿服装/配件（0-2岁）(Baby Clothing) / T恤(T-Shirts)",
                "Men's Clothing / 上衣，T恤(Tops & Tees) / T恤(T-Shirts)",
            ])
            await ak_publisher._select_category_option(tee_page, FakeCatInput(tee_page.state), "T恤(T-Shirts)")
            self.assertEqual(tee_page.state["clicked"], "Men's Clothing / 上衣，T恤(Tops & Tees) / T恤(T-Shirts)")

            # Verify detect_login_or_fatal_message stops on 1688 login/captcha alerts and ignores success messages
            self.assertIsNone(pipeline_worker.detect_login_or_fatal_message(["采集任务已提交", "保存成功"]))
            self.assertIn("登录", pipeline_worker.detect_login_or_fatal_message(["请先登录1688账号后再采集"]))
            self.assertIn("验证码", pipeline_worker.detect_login_or_fatal_message(["触发安全验证码，请手动验证"]))

            # Verify _wait_modal_loaded waits for .arco-spin-loading to detach
            spinner_state = {"detached_waited": False, "count_calls": 0}
            class FakeSpinnerFirst:
                async def wait_for(self, state="detached", timeout=15000):
                    self.assert_state = state
                    spinner_state["detached_waited"] = (state == "detached")
                    spinner_state["count_calls"] = 0
            class FakeSpinnerLoc:
                async def count(self):
                    if not spinner_state["detached_waited"]:
                        return 1
                    return 0
                @property
                def first(self):
                    return FakeSpinnerFirst()
            class FakeModal:
                def locator(self, _sel):
                    return FakeSpinnerLoc()
            await ak_publisher._wait_modal_loaded(FakeModal(), timeout_ms=2000)
            self.assertTrue(spinner_state["detached_waited"])

            # Verify _check_mabang_alerts raises immediately when login is required in .el-message-box
            class FakeBoxBtn:
                async def count(self):
                    return 0
            class FakeBoxFirst:
                async def is_visible(self):
                    return True
                async def inner_text(self):
                    return "请先登录1688账号后再试"
                def locator(self, _sel):
                    return FakeBoxBtn()
            class FakeBoxLoc:
                async def count(self):
                    return 1
                @property
                def first(self):
                    return FakeBoxFirst()
            class FakeEmptyLoc:
                async def count(self):
                    return 0
            class FakeAlertFrame:
                def locator(self, sel):
                    if "el-message-box" in sel:
                        return FakeBoxLoc()
                    return FakeEmptyLoc()
                async def evaluate(self, _js):
                    return []
            class FakeAlertPage:
                def locator(self, _sel):
                    return FakeEmptyLoc()
                async def evaluate(self, _js):
                    return []
            with self.assertRaises(RuntimeError) as ctx_err:
                await pipeline_worker._check_mabang_alerts(FakeAlertFrame(), FakeAlertPage())
            self.assertIn("登录", str(ctx_err.exception))

            # Verify popup login page in context.pages triggers immediate stop
            class FakePopupPage:
                url = "https://login.1688.com/member/signin.htm"
            class FakePopupCtx:
                pages = [FakePopupPage()]
            with self.assertRaises(RuntimeError) as ctx_pop:
                await pipeline_worker._check_mabang_alerts(FakeAlertPage(), FakeAlertPage(), context=FakePopupCtx())
            self.assertIn("登录", str(ctx_pop.exception))

            # Verify _select_matched_product ignores stale pre-submit item when allow_existing=False
            captured = {
                "677369913977": {"id": "1001", "offerId": "677369913977", "sku": "OLD1001", "gatherUrl": "https://detail.1688.com/offer/677369913977.html"}
            }
            self.assertIsNone(
                pipeline_worker._select_matched_product(
                    captured,
                    seen_ids_before_submit={"1001"},
                    offer_id="677369913977",
                    target_url="https://detail.1688.com/offer/677369913977.html",
                    allow_existing=False,
                )
            )
            captured["id:1002"] = {"id": "1002", "offerId": "677369913977", "sku": "NEW1002", "gatherUrl": "https://detail.1688.com/offer/677369913977.html"}
            picked_new = pipeline_worker._select_matched_product(
                captured,
                seen_ids_before_submit={"1001"},
                offer_id="677369913977",
                target_url="https://detail.1688.com/offer/677369913977.html",
                allow_existing=False,
            )
            self.assertIsNotNone(picked_new)
            self.assertEqual(picked_new["id"], "1002")

        asyncio.run(_run_checks())

    def test_ak_playwright_visible_dropdown_and_modal_guards(self):
        from playwright.async_api import async_playwright
        import ak_publisher

        html = """
        <!doctype html><html><body>
          <div class="arco-trigger-popup" style="display:none">
            <div class="arco-select-option">普货 包邮</div>
            <div class="arco-select-option">特货 包邮</div>
          </div>
          <div id="categoryId"><input id="cat-inp" type="text"></div>
          <div class="arco-trigger-popup" style="display:block">
            <div class="arco-select-option" onclick="window.__picked=this.innerText">Kitchen &amp; Dining</div>
          </div>
          <table>
            <tr class="arco-table-tr">
              <td><a class="arco-link" href="https://detail.1688.com/offer/677369913977.html">原商品地址</a></td>
              <td><a class="arco-link" href="https://web.akdropshipping.com/akProducts/554433">Stainless Drain Basket</a></td>
              <td><a class="arco-link" href="javascript:void(0)">下架</a></td>
            </tr>
          </table>
        </body></html>
        """

        async def _run():
            async with async_playwright() as p:
                try:
                    browser = await p.chromium.launch(headless=True)
                except Exception:
                    browser = await p.chromium.launch(channel="chrome", headless=True)
                page = await browser.new_page()
                await page.set_content(html)

                chosen = await ak_publisher._select_category_option(page, page.locator("#cat-inp"), "Kitchen Storage")
                self.assertEqual(chosen, "Kitchen")
                self.assertEqual(await page.evaluate("window.__picked"), "Kitchen & Dining")

                link_loc = await ak_publisher._select_online_title_link(page.locator(".arco-table-tr").first, ["NoMatchKeyword"])
                self.assertEqual(await link_loc.get_attribute("href"), "https://web.akdropshipping.com/akProducts/554433")

                # Verify 1688 cover image normalization and table row DOM extraction
                self.assertEqual(
                    ak_publisher.normalize_product_image_url("//cbu01.alicdn.com/img/ibank/demo.jpg"),
                    "https://cbu01.alicdn.com/img/ibank/demo.jpg",
                )
                self.assertEqual(ak_publisher.normalize_product_image_url("https://detail.1688.com/offer/123.html"), "")
                cov_img, cov_title = pipeline_worker.extract_item_cover_and_title({
                    "picurl": "//cbu01.alicdn.com/img/ibank/cover1.jpg",
                    "url": "https://detail.1688.com/offer/123.html",
                    "chineseName": "夏季防晒冰丝袖套",
                })
                self.assertEqual(cov_img, "https://cbu01.alicdn.com/img/ibank/cover1.jpg")
                self.assertEqual(cov_title, "夏季防晒冰丝袖套")

                await page.set_content("""
                    <!doctype html><html><body><table><tbody>
                      <tr class="el-table__row">
                        <td><img src="//cbu01.alicdn.com/img/ibank/row_first.jpg"></td>
                        <td>2371C9190639B86</td>
                      </tr>
                    </tbody></table></body></html>
                """)
                row_img = await ak_publisher.extract_row_product_image(page.locator(".el-table__row").first)
                self.assertEqual(row_img, "https://cbu01.alicdn.com/img/ibank/row_first.jpg")

                # Verify AK 产品参数 batch price & batch weight(g) formatting and sibling button targeting
                self.assertEqual(ak_publisher.format_ak_weight_g(680.0), "680")
                self.assertEqual(ak_publisher.format_ak_weight_g(125.5), "125.5")
                self.assertEqual(ak_publisher.format_ak_weight_g(None), "")
                self.assertEqual(ak_publisher.format_ak_weight_g(0), "")
                await page.set_content("""
                    <!doctype html><html><body>
                      <div style="display:flex;">
                        <span class="arco-input-wrapper arco-input-number"><input id="p-inp" placeholder="价格" type="text"></span>
                        <button type="button" onclick="window.__priceBatch=document.getElementById('p-inp').value">批量设置</button>
                        <span class="arco-input-wrapper arco-input-number"><input id="w-inp" placeholder="重量" type="text"></span>
                        <button type="button" onclick="window.__weightBatch=document.getElementById('w-inp').value">批量设置</button>
                      </div>
                    </body></html>
                """)
                await ak_publisher._batch_set_ak_param(page, "价格", "31.11")
                await ak_publisher._batch_set_ak_param(page, "重量", "680")
                self.assertEqual(await page.evaluate("() => window.__priceBatch"), "31.11")
                self.assertEqual(await page.evaluate("() => window.__weightBatch"), "680")

                # Verify 1688 costPrice & multi-variant cost extraction helpers
                self.assertEqual(
                    pipeline_worker.extract_item_cost_cny({"price": "0.00", "defaultPrice": "57.00", "costPrice": "57.00"}),
                    57.0,
                )
                self.assertEqual(
                    pipeline_worker.extract_item_cost_cny({"price": "19.92", "defaultPrice": "0.00", "costPrice": "0"}),
                    19.92,
                )
                self.assertIsNone(pipeline_worker.extract_item_cost_cny({"price": "0.00", "costPrice": ""}))
                self.assertEqual(pipeline_worker.pick_safe_variant_cost_cny(25.0, ["25", "32.5", "45"]), 45.0)
                self.assertEqual(pipeline_worker.pick_safe_variant_cost_cny(57.0, []), 57.0)
                self.assertIsNone(pipeline_worker.pick_safe_variant_cost_cny(None, ["", "0"]))

                # Verify Mabang per-variant row parser & AK row matcher (exact SKU, shortened prefix, ordered & swapped attrs)
                parsed_rows = pipeline_worker.parse_mabang_variant_rows([
                    {"sku": "SB960455-Black-M", "attrs": ["Black", "M"], "cost_raw": "25.00"},
                    {"sku": "SB960455-Black-2XL", "attrs": ["Black", "2XL"], "cost_raw": "¥62.5"},
                    {"sku": "SB960455-Bad", "attrs": ["Red"], "cost_raw": "0"},
                ])
                self.assertEqual(len(parsed_rows), 2)
                self.assertEqual(parsed_rows[0]["cost_cny"], 25.0)
                self.assertEqual(parsed_rows[1]["cost_cny"], 62.5)

                v_prices = [
                    {"sku": "SB960455-Black-M", "attrs": ["Black", "M"], "quote_usd": 24.10},
                    {"sku": "SB960455-Black-2XL", "attrs": ["Black", "2XL"], "quote_usd": 31.11},
                    {"sku": "SB960455-DarkBlue-L", "attrs": ["Dark-Blue", "L"], "quote_usd": 27.80},
                ]
                self.assertEqual(ak_publisher.match_variant_price("SB960455-Black-M", ["Black", "M"], v_prices), "24.10")
                self.assertEqual(ak_publisher.match_variant_price("DK6BB-Black-2XL", ["Black", "2XL"], v_prices), "31.11")
                self.assertEqual(ak_publisher.match_variant_price("", ["L", "dark blue"], v_prices), "27.80")
                self.assertIsNone(ak_publisher.match_variant_price("DK6BB-Red-3XL", ["Red", "3XL"], v_prices))

                # Verify apply_ak_variant_prices writes distinct per-row prices & protects unmatched rows with fallback max
                await page.set_content("""
                    <!doctype html><html><body>
                      <div class="arco-tabs-content-item-active">
                        <div>
                          <span class="arco-input-wrapper arco-input-number"><input id="batch-p" placeholder="价格" type="text"></span>
                          <button type="button" onclick="
                            const v = document.getElementById('batch-p').value;
                            document.querySelectorAll('table.arco-table-element tbody tr td:nth-child(3) input').forEach(i => i.value = v);
                          ">批量设置</button>
                        </div>
                        <table class="arco-table-element">
                          <thead><tr><th>Color</th><th>Size</th><th>价格($)</th><th>重量(g)</th><th>自定义SKU</th></tr></thead>
                          <tbody>
                            <tr><td>Black</td><td>M</td><td><input type="text" value="10.00"></td><td><input type="text" value="500"></td><td><input type="text" value="DK6BB-Black-M"></td></tr>
                            <tr><td>Black</td><td>L</td><td><input type="text" value="10.00"></td><td><input type="text" value="500"></td><td><input type="text" value="DK6BB-Black-L"></td></tr>
                            <tr><td>Black</td><td>2XL</td><td><input type="text" value="10.00"></td><td><input type="text" value="500"></td><td><input type="text" value="DK6BB-Black-2XL"></td></tr>
                            <tr><td>Red</td><td>3XL</td><td><input type="text" value="10.00"></td><td><input type="text" value="500"></td><td><input type="text" value="DK6BB-Red-3XL"></td></tr>
                          </tbody>
                        </table>
                      </div>
                    </body></html>
                """)
                vp_partial = [
                    {"sku": "SB1-Black-M", "attrs": ["Black", "M"], "quote_usd": 24.10},
                    {"sku": "SB1-Black-L", "attrs": ["Black", "L"], "quote_usd": 24.10},
                    {"sku": "SB1-Black-2XL", "attrs": ["Black", "2XL"], "quote_usd": 31.11},
                ]
                res_partial = await ak_publisher.apply_ak_variant_prices(page, vp_partial, fallback_price_str="31.11")
                self.assertEqual(res_partial["mode"], "per_variant")
                self.assertEqual(res_partial["matched_rows"], 3)
                self.assertEqual(res_partial["seed_price"], "31.11")
                self.assertEqual(res_partial["readback_values"], ["24.10", "24.10", "31.11", "31.11"])

                # 100% matched -> seeds with most common price (24.10) so only differing row(s) are edited
                vp_full = vp_partial + [{"sku": "SB1-Red-3XL", "attrs": ["Red", "3XL"], "quote_usd": 24.10}]
                res_full = await ak_publisher.apply_ak_variant_prices(page, vp_full, fallback_price_str="31.11")
                self.assertEqual(res_full["matched_rows"], 4)
                self.assertEqual(res_full["mismatched_rows"], 0)
                self.assertEqual(res_full["seed_price"], "24.10")
                self.assertEqual(res_full["updated_rows"], 1)
                self.assertEqual(res_full["readback_values"], ["24.10", "24.10", "31.11", "24.10"])

                # Verify apply_ak_variant_weights writes distinct per-row weights & protects unmatched rows
                await page.set_content("""
                    <!doctype html><html><body>
                      <div class="arco-tabs-content-item-active">
                        <div>
                          <span class="arco-input-wrapper arco-input-number"><input id="batch-w" placeholder="重量" type="text"></span>
                          <button type="button" onclick="
                            const v = document.getElementById('batch-w').value;
                            document.querySelectorAll('table.arco-table-element tbody tr td:nth-child(4) input').forEach(i => i.value = v);
                          ">批量设置</button>
                        </div>
                        <table class="arco-table-element">
                          <thead><tr><th>Color</th><th>Size</th><th>价格($)</th><th>重量(g)</th><th>自定义SKU</th></tr></thead>
                          <tbody>
                            <tr><td>Grey</td><td>50*80cm</td><td><input type="text" value="23.60"></td><td><input type="text" value="500"></td><td><input type="text" value="DK1-Grey-50*80cm"></td></tr>
                            <tr><td>Grey</td><td>80*120cm</td><td><input type="text" value="29.89"></td><td><input type="text" value="500"></td><td><input type="text" value="DK1-Grey-80*120cm"></td></tr>
                            <tr><td>Grey</td><td>120*180cm</td><td><input type="text" value="43.35"></td><td><input type="text" value="500"></td><td><input type="text" value="DK1-Grey-120*180cm"></td></tr>
                            <tr><td>Blue</td><td>120*180cm</td><td><input type="text" value="43.35"></td><td><input type="text" value="500"></td><td><input type="text" value="DK1-Blue-120*180cm"></td></tr>
                          </tbody>
                        </table>
                      </div>
                    </body></html>
                """)
                vw_rows = [
                    {"sku": "MB1-Grey-50*80cm", "attrs": ["Grey", "50*80cm"], "weight_g": 350},
                    {"sku": "MB1-Grey-80*120cm", "attrs": ["Grey", "80*120cm"], "weight_g": 750},
                    {"sku": "MB1-Grey-120*180cm", "attrs": ["Grey", "120*180cm"], "weight_g": 1800},
                ]
                res_w = await ak_publisher.apply_ak_variant_weights(page, vw_rows, fallback_weight_g=1800)
                self.assertEqual(res_w["mode"], "per_variant")
                self.assertEqual(res_w["matched_rows"], 3)
                self.assertEqual(res_w["mismatched_rows"], 0)
                self.assertEqual(res_w["readback_values"], ["350", "750", "1800", "1800"])

                # Regression test for 30-variant Mabang paginated table (5 colors x 6 sizes = 30 rows, 10/page):
                # Tier 1 (Vue productForm.productPropert holds all 30 with weights while DOM only shows 10)
                await page.set_content("""
                    <!doctype html><html><body>
                      <div class="mb-wrap">
                        <div class="el-table" id="mb-tbl">
                          <div class="el-table__header"><table><thead><tr>
                            <th>属性图</th><th>Color</th><th>Size</th><th>sku编号</th><th>成本价(RMB)</th><th>重量(g)</th>
                          </tr></thead></table></div>
                          <div class="el-table__body-wrapper"><table><tbody id="mb-body"></tbody></table></div>
                        </div>
                        <div class="el-pagination">
                          <ul class="el-pager"><li class="active">1</li><li>2</li><li>3</li></ul>
                          <button type="button" class="btn-next">&gt;</button>
                        </div>
                      </div>
                      <script>
                        const colors = ['Grey', 'Red', 'Red #2', 'Blue', 'Yellow'];
                        const sizes = [
                          ['50*80cm', 23.2, 350], ['60*90cm', 31.32, 480], ['80*120cm', 55.68, 750],
                          ['90*120cm', 62.64, 920], ['90*150cm', 78.3, 1150], ['120*180cm', 125.28, 1800]
                        ];
                        window.__all30 = [];
                        for (const c of colors) {
                          for (const [s, p, w] of sizes) {
                            window.__all30.push({
                              sku: 'VEDH994601-' + c + '-' + s,
                              price: p,
                              weight: w,
                              propertyLabel: c + '||' + s,
                              property: [{propertyName: 'Color', propertyValue: c}, {propertyName: 'Size', propertyValue: s}]
                            });
                          }
                        }
                        let curPage = 1;
                        function renderPage(pg) {
                          curPage = pg;
                          const tb = document.getElementById('mb-body');
                          tb.innerHTML = '';
                          const slice = window.__all30.slice((pg - 1) * 10, pg * 10);
                          for (const it of slice) {
                            const tr = document.createElement('tr');
                            tr.className = 'el-table__row';
                            tr.innerHTML = '<td></td><td>' + it.property[0].propertyValue + '</td><td>' + it.property[1].propertyValue + '</td><td><input value="' + it.sku + '"></td><td><input value="' + it.price + '"></td><td><input value="' + it.weight + '"></td>';
                            tb.appendChild(tr);
                          }
                          document.querySelector('.btn-next').disabled = (curPage >= 3);
                        }
                        document.querySelector('.btn-next').addEventListener('click', () => { if (curPage < 3) renderPage(curPage + 1); });
                        document.querySelector('.el-pager li').addEventListener('click', () => renderPage(1));
                        renderPage(1);
                        document.getElementById('mb-tbl').__vue__ = { $parent: { productForm: { productPropert: window.__all30 } } };
                      </script>
                    </body></html>
                """)
                all_via_vue = await pipeline_worker.extract_all_mabang_variants(page)
                self.assertEqual(len(all_via_vue), 30)
                self.assertEqual({v["attrs"][0] for v in all_via_vue}, {"Grey", "Red", "Red #2", "Blue", "Yellow"})
                self.assertEqual(max(v["cost_cny"] for v in all_via_vue), 125.28)
                self.assertEqual(min(v["cost_cny"] for v in all_via_vue), 23.2)
                self.assertEqual(all_via_vue[0]["weight_g"], 350.0)
                self.assertEqual(all_via_vue[0]["attr_names"], ["Color", "Size"])

                # Tier 2 (DOM pagination fallback when Vue __vue__ is absent: walks all 3 pages -> 30 rows with weight)
                await page.evaluate("() => { delete document.getElementById('mb-tbl').__vue__; }")
                all_via_pages = await pipeline_worker.extract_all_mabang_variants(page)
                self.assertEqual(len(all_via_pages), 30)
                self.assertEqual({v["attrs"][0] for v in all_via_pages}, {"Grey", "Red", "Red #2", "Blue", "Yellow"})
                self.assertEqual(len({v["sku"] for v in all_via_pages}), 30)
                self.assertEqual(all_via_pages[-1]["weight_g"], 1800.0)

                # Verify Mabang /index.htm login detection + auto-click on #login-but with saved credentials
                await page.set_content("""
                    <!doctype html><html><body>
                      <input id="username" name="username" value="13800000000">
                      <input id="password" name="password" type="password" value="secret123">
                      <input type="checkbox" name="remember" checked>
                      <button id="login-but" onclick="window.__mabangLoggedIn=true; document.getElementById('login-but').remove()">用户登录</button>
                    </body></html>
                """)
                self.assertTrue(await pipeline_worker._is_mabang_login_page(page))
                orig_goto = page.goto
                async def fake_goto(u, **_kw):
                    return None
                page.goto = fake_goto
                try:
                    ok = await pipeline_worker._attempt_mabang_login(page, "https://example.com/#/datagather", True, None)
                    self.assertTrue(ok)
                    self.assertTrue(await page.evaluate("window.__mabangLoggedIn === true"))
                finally:
                    page.goto = orig_goto

                # Verify AK forced-logout modal ('强制登出 / 您的访问权限已过期') auto-clicks 确定 and logs back in
                await page.set_content("""
                    <!doctype html><html><body>
                      <div id="logout-modal" class="arco-modal" style="display:block">
                        <div>强制登出</div>
                        <div>您的访问权限已过期,请重新登录</div>
                        <button type="button" class="arco-btn-primary" onclick="
                          document.getElementById('logout-modal').remove();
                          document.getElementById('login-box').style.display='block';
                        ">确定</button>
                      </div>
                      <div id="login-box" style="display:none">
                        <input id="ak-u" placeholder="请输入用户名">
                        <input id="ak-p" placeholder="请输入密码" type="password">
                        <button type="button" onclick="
                          window.__akReloggedIn = document.getElementById('ak-u').value + ':' + document.getElementById('ak-p').value;
                          document.getElementById('login-box').remove();
                        ">登录</button>
                      </div>
                    </body></html>
                """)
                orig_goto_ak = ak_publisher._goto_with_retry
                orig_u, orig_p = os.environ.get("AK_USERNAME"), os.environ.get("AK_PASSWORD")
                os.environ["AK_USERNAME"] = "ak_test_user"
                os.environ["AK_PASSWORD"] = "ak_test_pass"
                async def fake_ak_goto(_pg, _url, **_kw):
                    return None
                ak_publisher._goto_with_retry = fake_ak_goto
                try:
                    relogged = await ak_publisher._ensure_ak_backend_logged_in(page)
                    self.assertTrue(relogged)
                    self.assertEqual(await page.evaluate("() => window.__akReloggedIn"), "ak_test_user:ak_test_pass")
                finally:
                    ak_publisher._goto_with_retry = orig_goto_ak
                    if orig_u is None:
                        os.environ.pop("AK_USERNAME", None)
                    else:
                        os.environ["AK_USERNAME"] = orig_u
                    if orig_p is None:
                        os.environ.pop("AK_PASSWORD", None)
                    else:
                        os.environ["AK_PASSWORD"] = orig_p

                await browser.close()

        asyncio.run(_run())

    def test_headless_new_flag_and_no_stale_app_js_route(self):
        import ak_publisher

        captured_calls = []

        class FakeChromium:
            async def launch_persistent_context(self, **kwargs):
                captured_calls.append(kwargs)
                return "FAKE_CTX"

        class FakePlaywright:
            chromium = FakeChromium()

        async def _check():
            with tempfile.TemporaryDirectory() as tmp:
                # Verify _clean_locks removes iCloud conflict duplicates like "LOCK 2" and "Local State 2"
                os.makedirs(os.path.join(tmp, "Default"), exist_ok=True)
                for junk in ("SingletonLock", "Local State 2", os.path.join("Default", "LOCK 2")):
                    with open(os.path.join(tmp, junk), "w", encoding="utf-8") as jf:
                        jf.write("stale")
                ctx = await ak_publisher.launch_persistent_browser(FakePlaywright(), tmp, headless=True)
                self.assertEqual(ctx, "FAKE_CTX")
                self.assertIn("--headless=new", captured_calls[-1].get("args", []))
                self.assertIn("--disable-session-crashed-bubble", captured_calls[-1].get("args", []))
                self.assertFalse(os.path.exists(os.path.join(tmp, "Local State 2")))
                self.assertFalse(os.path.exists(os.path.join(tmp, "Default", "LOCK 2")))
                ctx2 = await ak_publisher.launch_persistent_browser(FakePlaywright(), tmp, headless=False)
                self.assertEqual(ctx2, "FAKE_CTX")
                self.assertNotIn("--headless=new", captured_calls[-1].get("args", []))
                self.assertIn("--disable-session-crashed-bubble", captured_calls[-1].get("args", []))

                # Verify isolated slot directories for concurrent workers & cookie seeding
                base_slot = os.path.join(tmp, "slot_base")
                os.makedirs(os.path.join(base_slot, "Default"), exist_ok=True)
                with open(os.path.join(base_slot, "Default", "Cookies"), "wb") as cf:
                    cf.write(b"cookie_seed")
                self.assertEqual(ak_publisher.prepare_slot_session_dir(base_slot, 0), os.path.abspath(base_slot))
                slot1 = ak_publisher.prepare_slot_session_dir(base_slot, 1)
                self.assertEqual(slot1, os.path.abspath(f"{base_slot}_w1"))
                self.assertTrue(os.path.isfile(os.path.join(slot1, "Default", "Cookies")))

        asyncio.run(_check())
        # Ensure pipeline_worker does not hijack app.<hash>.js with stale cached JS and defaults both browsers to headless mode
        import inspect
        pw_sig = inspect.signature(pipeline_worker.execute_mabang_pipeline)
        self.assertIs(pw_sig.parameters["headless_mabang"].default, True)
        self.assertIs(pw_sig.parameters["headless_ak"].default, True)
        srv_sig = inspect.signature(server.create_app)
        self.assertIs(srv_sig.parameters["headless_mabang"].default, True)
        self.assertIs(srv_sig.parameters["headless_ak"].default, True)
        with open(os.path.join(ROOT_DIR, "pipeline_worker.py"), encoding="utf-8") as f:
            pw_src = f.read()
        self.assertNotIn("app_cached.js", pw_src)
        self.assertNotIn(r"app\.[a-f0-9]+\.js", pw_src)


class WindowsBuilderTests(unittest.TestCase):
    def test_utf8_bom_and_zip_flags(self):
        files = win_client_builder.get_client_files_map("http://192.0.2.10:8888")
        # .bat files must be pure ASCII + CRLF
        for bat_name in ("1_打开工作台并开启自动同步.bat", "2_独立桌面窗口客户端.bat"):
            raw = files[bat_name]
            raw.decode("ascii")
            self.assertIn(b"\r\n", raw)

        # .ps1 and .txt and .csv must have UTF-8 BOM
        for bom_name in ("win_sync_agent.ps1", "win_client_ui.ps1", "使用说明.txt", "批量采集上传模板.csv"):
            self.assertTrue(files[bom_name].startswith(b"\xef\xbb\xbf"), f"Missing UTF-8 BOM on {bom_name}")

        # client_gui.py must be valid Python AST and include auto-sync
        py_src = files["client_gui.py"].decode("utf-8")
        ast.parse(py_src)
        self.assertIn("/api/sync/completed", py_src)

        # PS1 scripts must include UTF-8 original_filename, PS 5.1 $null array guards, non-BOM append, and auto category
        sync_ps1 = files["win_sync_agent.ps1"].decode("utf-8-sig")
        ui_ps1 = files["win_client_ui.ps1"].decode("utf-8-sig")
        self.assertIn("original_filename", sync_ps1)
        self.assertIn("original_filename", ui_ps1)
        self.assertIn("BackgroundWorker", ui_ps1)
        self.assertIn("AK链接汇总.csv", ui_ps1)
        self.assertIn("UTF8Encoding($false)", sync_ps1)
        self.assertIn("UTF8Encoding($false)", ui_ps1)
        self.assertIn("Where-Object { $null -ne $_ -and $_.task_id }", sync_ps1)
        self.assertIn("Where-Object { $null -ne $_ -and $_.task_id }", ui_ps1)
        self.assertIn("Where-Object { $null -ne $_ }", sync_ps1)
        self.assertIn("Where-Object { $null -ne $_ }", ui_ps1)
        self.assertIn("${env:ProgramFiles(x86)}", sync_ps1)
        self.assertIn("IsSuccessStatusCode", ui_ps1)
        self.assertIn("自动判断", ui_ps1)
        self.assertIn('newline=""', py_src)

        # ZIP archive must set UTF-8 flag bit 0x800 on all non-ASCII entries
        z_bytes = win_client_builder.build_client_zip_bytes("http://192.0.2.10:8888")
        with zipfile.ZipFile(io.BytesIO(z_bytes), "r") as zf:
            names = zf.namelist()
            self.assertIn("win_sync_agent.ps1", names)
            self.assertIn("模板_新报价表20230504(3).xlsm", names)
            for info in zf.infolist():
                if not info.filename.isascii():
                    self.assertTrue(info.flag_bits & 0x800, f"Missing UTF-8 flag on zip entry {info.filename}")

    def test_repo_engineering_and_no_hardcoded_secrets(self):
        import config

        with tempfile.TemporaryDirectory() as tmp:
            env_file = os.path.join(tmp, ".env")
            with open(env_file, "w", encoding="utf-8") as f:
                f.write('# comment\nTEST_CFG_KEY="hello_utf8_中文"\n')
            os.environ.pop("TEST_CFG_KEY", None)
            try:
                config.load_local_env(env_file)
                self.assertEqual(os.environ.get("TEST_CFG_KEY"), "hello_utf8_中文")
            finally:
                os.environ.pop("TEST_CFG_KEY", None)

        for fname in ("config.py", "ak_publisher.py", "pipeline_worker.py", "server.py", "quote_engine.py", "storage.py", "win_client_builder.py", ".env.example"):
            with open(os.path.join(ROOT_DIR, fname), encoding="utf-8") as f:
                src = f.read()
            self.assertNotIn("@@123456", src, f"Hardcoded password leaked in {fname}")
            self.assertIsNone(re.search(r"\d+@qq\.com", src), f"Personal email leaked in {fname}")
            self.assertNotIn("a171325.", src, f"Local machine username leaked in {fname}")
            self.assertNotIn("901067.private.mabangerp.com", src, f"Private tenant URL leaked in {fname}")


class StorageAndRecoveryTests(unittest.TestCase):
    def test_sql_injection_safety_and_restart_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "sqli.db")
            st = storage.TaskStore(db_path=db_path)
            t = st.create_task({
                "client_name": "'; DROP TABLE tasks; --",
                "url": "https://detail.1688.com/offer/123.html",
                "quote_usd": 18.88,
            })
            self.assertEqual(t["client_name"], "'; DROP TABLE tasks; --")
            st.update_task(t["task_id"], status="PROCESSING")
            pending = st.list_pending_tasks()
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["status"], "QUEUED")

            # Verify seamless ALTER TABLE migration on legacy SQLite DB missing new thumbnail columns
            import sqlite3
            legacy_db = os.path.join(tmp, "legacy.db")
            with sqlite3.connect(legacy_db) as conn:
                conn.execute("""
                    CREATE TABLE tasks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        task_id TEXT UNIQUE NOT NULL,
                        client_name TEXT NOT NULL DEFAULT 'Win',
                        url TEXT NOT NULL,
                        platform TEXT NOT NULL DEFAULT '1688',
                        quote_usd REAL NOT NULL,
                        status TEXT NOT NULL DEFAULT 'SUCCESS',
                        completed_seq INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                """)
                conn.execute(
                    "INSERT INTO tasks (task_id, url, quote_usd, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    ("T-OLD-1", "https://detail.1688.com/offer/888888.html", 12.34, "2026-12-01 00:00:00", "2026-12-01 00:00:00"),
                )
            migrated = storage.TaskStore(db_path=legacy_db)
            old_row = migrated.get_task("T-OLD-1")
            self.assertIsNotNone(old_row)
            self.assertEqual(old_row["thumbnail_file"], "")
            self.assertEqual(old_row["product_image"], "")
            migrated.update_task("T-OLD-1", product_image="https://cbu01.alicdn.com/img/a.jpg", thumbnail_file="T-OLD-1.jpg", product_title="旧任务标题")
            cached_hit = migrated.find_cached_thumbnail_for_source("https://detail.1688.com/offer/888888.html?spm=1", "888888")
            self.assertIsNotNone(cached_hit)
            self.assertEqual(cached_hit["thumbnail_file"], "T-OLD-1.jpg")
            self.assertFalse(old_row["archived"])
            arch_row = migrated.set_archived("T-OLD-1", True)
            self.assertTrue(arch_row["archived"])
            self.assertEqual(len(migrated.list_tasks(archived=False)), 0)
            self.assertEqual(len(migrated.list_tasks(archived=True)), 1)
            unarch_row = migrated.set_archived("T-OLD-1", False)
            self.assertFalse(unarch_row["archived"])
            batch_arch = migrated.archive_batch(statuses=["SUCCESS"], client_name="Win")
            self.assertEqual(len(batch_arch), 1)
            self.assertEqual(len(migrated.list_tasks(archived=True)), 1)


class ServerApiAndBrowserTests(AioHTTPTestCase):
    async def get_application(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmp_dir.name, "test.db")
        self.store = storage.TaskStore(db_path=db_path)
        self.fail_once = {"flag": False}
        self.fail_always_calls = 0
        self.unblock_fail_always = False
        self.cancel_cleanup_observed = False
        self.active_concurrent = 0
        self.peak_concurrent = 0
        self.seen_weights = {}
        self.seen_stage2_variants = {}

        async def fake_worker(
            target_url,
            quote_usd=9.99,
            shipping_template="普货 包邮",
            category="Reading Glasses",
            weight_g=None,
            auto_fetch_cost=False,
            stop_before_ak=False,
            resume_mabang_result=None,
            confirmed_variants=None,
            headless_mabang=False,
            headless_ak=True,
            on_progress=None,
            on_source_cost=None,
            on_variant_costs=None,
            worker_slot=0,
        ):
            self.seen_weights[target_url] = weight_g
            self.active_concurrent += 1
            if self.active_concurrent > self.peak_concurrent:
                self.peak_concurrent = self.active_concurrent
            try:
                if resume_mabang_result and confirmed_variants:
                    self.seen_stage2_variants[target_url] = confirmed_variants
                    max_usd = max(float(v["quote_usd"]) for v in confirmed_variants)
                    return {
                        "main_sku": resume_mabang_result["main_sku"],
                        "translated_title": resume_mabang_result.get("translated_title", ""),
                        "variant_quotes": confirmed_variants,
                        "variant_price_range": {
                            "min_cost_cny": min(float(v["cost_cny"]) for v in confirmed_variants),
                            "max_cost_cny": max(float(v["cost_cny"]) for v in confirmed_variants),
                            "min_usd": min(float(v["quote_usd"]) for v in confirmed_variants),
                            "max_usd": max_usd,
                            "min_weight_g": min(float(v["weight_g"]) for v in confirmed_variants),
                            "max_weight_g": max(float(v["weight_g"]) for v in confirmed_variants),
                            "distinct_count": len({f"{float(v['quote_usd']):.2f}" for v in confirmed_variants}),
                            "variant_count": len(confirmed_variants),
                        },
                        "ak_result": {
                            "status": "SUCCESS",
                            "product_id": "998878",
                            "price_usd": f"{max_usd:.2f}",
                            "frontend_url": "https://web.akdropshipping.com/akproducts/998878",
                            "direct_product_url": "https://web.akdropshipping.com/akproducts/998878",
                        },
                        "status": "SUCCESS",
                    }
                if stop_before_ak:
                    pending = [
                        {"sku": "DM100-Grey-50*80cm", "attrs": ["Grey", "50*80cm"], "attr_names": ["Color", "Size"], "cost_cny": 23.2, "weight_g": 350.0},
                        {"sku": "DM100-Grey-120*180cm", "attrs": ["Grey", "120*180cm"], "attr_names": ["Color", "Size"], "cost_cny": 125.28, "weight_g": 2500.0},
                        {"sku": "DM100-Blue-50*80cm", "attrs": ["Blue", "50*80cm"], "attr_names": ["Color", "Size"], "cost_cny": 23.2, "weight_g": 350.0},
                        {"sku": "DM100-Blue-120*180cm", "attrs": ["Blue", "120*180cm"], "attr_names": ["Color", "Size"], "cost_cny": 125.28, "weight_g": 2500.0},
                    ]
                    return {
                        "status": "WAITING_CONFIRM",
                        "main_sku": "DM100",
                        "translated_title": "Elastic Entrance Mat",
                        "source_cost_cny": 23.2,
                        "resolved_category": "Mats",
                        "pending_variants": pending,
                        "mabang_snapshot": {
                            "main_sku": "DM100",
                            "translated_title": "Elastic Entrance Mat",
                            "resolved_category": "Mats",
                        },
                    }
                if "parallel-" in target_url:
                    await asyncio.sleep(0.25)
                if "slow-cancel" in target_url:
                    try:
                        if on_progress:
                            await on_progress("MABANG_COLLECT", "正在缓慢采集中")
                        await asyncio.sleep(5)
                    finally:
                        self.cancel_cleanup_observed = True
                if "fail-once" in target_url and not self.fail_once["flag"]:
                    self.fail_once["flag"] = True
                    raise RuntimeError("模拟瞬时网络超时")
                if "fail-always" in target_url and not self.unblock_fail_always:
                    self.fail_always_calls += 1
                    raise RuntimeError("模拟持续网络超时")
                resolved_price = float(quote_usd or 0.0)
                v_quotes = []
                v_range = None
                if "multi-variant" in target_url and auto_fetch_cost and on_variant_costs is not None:
                    vres = await on_variant_costs([
                        {"sku": "MV888-Black-M", "attrs": ["Black", "M"], "cost_cny": 25.0},
                        {"sku": "MV888-Black-L", "attrs": ["Black", "L"], "cost_cny": 45.0},
                        {"sku": "MV888-Black-2XL", "attrs": ["Black", "2XL"], "cost_cny": 62.0},
                    ])
                    if vres:
                        v_quotes = vres["variant_quotes"]
                        resolved_price = float(vres["fallback_usd"])
                        v_range = {
                            "min_cost_cny": vres["min_cost"],
                            "max_cost_cny": vres["max_cost"],
                            "min_usd": vres["min_usd"],
                            "max_usd": vres["max_usd"],
                            "distinct_count": vres["distinct_usd_count"],
                            "variant_count": len(v_quotes),
                        }
                elif auto_fetch_cost and on_source_cost is not None:
                    got = await on_source_cost(60.0)
                    if got:
                        resolved_price = float(got)
                if on_progress:
                    await on_progress("MABANG_COLLECT", "测试采集入库中")
                await asyncio.sleep(0.05)
                return {
                    "main_sku": "LHJ888666",
                    "translated_title": "Test Product Title",
                    "source_cost_cny": 62.0 if "multi-variant" in target_url else (60.0 if auto_fetch_cost else None),
                    "variant_quotes": v_quotes,
                    "variant_price_range": v_range,
                    "ak_result": {
                        "status": "SUCCESS",
                        "product_id": "998877",
                        "price_usd": f"{resolved_price:.2f}",
                        "frontend_url": "https://web.akdropshipping.com/akproducts/998877",
                        "direct_product_url": "https://web.akdropshipping.com/akproducts/998877",
                    },
                    "status": "SUCCESS",
                }
            finally:
                self.active_concurrent -= 1

        return server.create_app(
            store=self.store,
            worker_fn=fake_worker,
            port=0,
            data_dir=self.tmp_dir.name,
            sync_dist_on_startup=False,
            max_workers=3,
        )

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self.tmp_dir.cleanup()

    async def test_api_flow_utf8_and_security(self):
        # 1. Verify HTML & CSP & UTF-8 headers
        r_idx = await self.client.get("/")
        self.assertEqual(r_idx.status, 200)
        self.assertIn("charset=utf-8", r_idx.headers.get("Content-Type", "").lower())
        self.assertEqual(r_idx.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(r_idx.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("default-src 'self'", r_idx.headers.get("Content-Security-Policy", ""))

        # 2. Reject javascript: URL
        r_bad = await self.client.post("/api/tasks", json={"url": "javascript:alert(1)", "quote_usd": 10})
        self.assertEqual(r_bad.status, 400)

        # 3. Submit Taobao URL with default Aliexpress 普货 calc (cost=65, weight=680g, rate=6.66 -> $31.76)
        r_sub = await self.client.post(
            "/api/tasks",
            json={
                "client_name": "Win-测试机器",
                "url": "https://item.taobao.com/item.htm?id=776655",
                "cost_cny": 65,
                "weight_value": 680,
                "weight_unit": "g",
                "note": "<script>alert(1)</script>",
            },
        )
        self.assertEqual(r_sub.status, 200)
        sub_json = await r_sub.json()
        task_id = sub_json["task"]["task_id"]
        self.assertEqual(sub_json["task"]["quote_usd"], 31.76)
        self.assertEqual(sub_json["task"]["channel"], "Aliexpress 普货")
        self.assertEqual(sub_json["task"]["platform"], "taobao")

        # Wait for fake_worker completion
        completed_task = None
        for _ in range(40):
            r_get = await self.client.get(f"/api/tasks/{task_id}")
            t = await r_get.json()
            if t["status"] == "SUCCESS":
                completed_task = t
                break
            await asyncio.sleep(0.05)
        self.assertIsNotNone(completed_task)
        self.assertEqual(completed_task["main_sku"], "LHJ888666")
        self.assertEqual(completed_task["ak_frontend_url"], "https://web.akdropshipping.com/akproducts/998877")

        # 4. Incremental sync endpoint for Windows agent
        r_sync = await self.client.get("/api/sync/completed?since_seq=0")
        sync_json = await r_sync.json()
        self.assertEqual(len(sync_json["tasks"]), 1)
        self.assertEqual(sync_json["tasks"][0]["task_id"], task_id)

        # 5. Export UTF-8 BOM CSV and filled quote.xlsx
        r_csv = await self.client.get("/api/export/results.csv")
        self.assertEqual(r_csv.status, 200)
        raw_csv = await r_csv.read()
        self.assertTrue(raw_csv.startswith(b"\xef\xbb\xbf"))
        self.assertIn("Win-测试机器", raw_csv.decode("utf-8-sig"))

        r_xlsx = await self.client.get(f"/api/tasks/{task_id}/quote.xlsx")
        self.assertEqual(r_xlsx.status, 200)
        wb = openpyxl.load_workbook(io.BytesIO(await r_xlsx.read()))
        self.assertEqual(wb["Sheet1"]["O3"].value, "https://web.akdropshipping.com/akproducts/998877")
        wb.close()

        # 6. Path traversal rejection
        r_trav = await self.client.get("/api/tasks/..%2F..%2Fetc%2Fpasswd/quote.xlsx")
        self.assertIn(r_trav.status, (400, 403, 404))

        # 7. Single-item dict batch normalization (PS 5.1 edge case)
        r_batch = await self.client.post(
            "/api/tasks/batch",
            json={
                "client_name": "Win-PS",
                "items": {"url": "https://detail.1688.com/offer/555.html", "quote_usd": 12.5},
            },
        )
        self.assertEqual(r_batch.status, 200)
        self.assertEqual(len((await r_batch.json())["created"]), 1)

        # 8. Download client.zip resolves localhost to LAN IP (never 127.0.0.1)
        r_zip = await self.client.get("/download/client.zip", headers={"Host": "127.0.0.1:8888"})
        self.assertEqual(r_zip.status, 200)
        with zipfile.ZipFile(io.BytesIO(await r_zip.read())) as zf:
            self.assertIn("win_sync_agent.ps1", zf.namelist())
            cfg_obj = json.loads(zf.read("config.json").decode("utf-8"))
            self.assertNotIn("127.0.0.1", cfg_obj["server_url"])
            self.assertTrue(cfg_obj["server_url"].endswith(":8888"))

        # 9. Multipart upload /api/quote/parse-file with GBK CSV AND RFC2047 .NET filename encoding
        form = aiohttp.FormData()
        csv_gbk = "采集地址,产品成本(CNY),克重(g)\r\nhttps://detail.1688.com/offer/333.html,65,680\r\n".encode("gb18030")
        form.add_field("file", csv_gbk, filename="batch_gbk.csv", content_type="text/csv")
        r_up = await self.client.post("/api/quote/parse-file", data=form)
        self.assertEqual(r_up.status, 200)
        up_json = await r_up.json()
        self.assertEqual(up_json["items"][0]["quote_usd"], 31.76)
        self.assertEqual(up_json["items"][0]["channel"], "Aliexpress 普货")

        from email.header import Header
        b64_fn = Header("新报价表20230504(3).xlsm", "utf-8").encode()
        with open(quote_engine.DEFAULT_TEMPLATE_PATH, "rb") as tf:
            xlsm_bytes = tf.read()
        raw_mp = (
            b"--winboundary\r\n"
            + f'Content-Disposition: form-data; name="file"; filename="{b64_fn}"\r\n\r\n'.encode("ascii")
            + xlsm_bytes
            + b"\r\n--winboundary\r\n"
            + b'Content-Disposition: form-data; name="category"\r\n\r\nKitchen Rack'
            + b"\r\n--winboundary--\r\n"
        )
        r_win_mp = await self.client.post(
            "/api/quote/parse-file",
            data=raw_mp,
            headers={"Content-Type": "multipart/form-data; boundary=winboundary"},
        )
        self.assertEqual(r_win_mp.status, 200)
        win_json = await r_win_mp.json()
        self.assertEqual(win_json["filename"], "新报价表20230504(3).xlsm")
        self.assertEqual(win_json["items"][0]["category"], "Kitchen Rack")

        # 9b. Atomic batch validation (item 2 invalid -> 0 tasks added) + limit=abc safety + NaN rejection + export preview
        before_cnt = len(await (await self.client.get("/api/tasks?limit=abc")).json())
        r_atomic = await self.client.post(
            "/api/tasks/batch",
            json={
                "items": [
                    {"url": "https://detail.1688.com/offer/999.html", "quote_usd": 12.0},
                    {"url": "javascript:alert(1)", "quote_usd": 12.0},
                ]
            },
        )
        self.assertEqual(r_atomic.status, 400)
        after_cnt = len(await (await self.client.get("/api/tasks")).json())
        self.assertEqual(before_cnt, after_cnt)

        r_nan = await self.client.post(
            "/api/quote/calculate",
            data='{"cost_cny": NaN, "weight_value": 500}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(r_nan.status, 400)

        r_prev = await self.client.post(
            "/api/quote/export-preview.xlsx",
            json={"cost_cny": 65, "weight_value": 680, "weight_unit": "g"},
        )
        self.assertEqual(r_prev.status, 200)
        wb_prev = openpyxl.load_workbook(io.BytesIO(await r_prev.read()))
        self.assertAlmostEqual(float(wb_prev["Sheet1"]["F3"].value), 31.7636, places=3)
        wb_prev.close()

        # 10. Auto-retry once on transient failure + persistent Failure & manual Retry + 3-worker parallelism + /api/info
        r_info = await self.client.get("/api/info")
        self.assertEqual(r_info.status, 200)
        info_json = await r_info.json()
        self.assertIn("mabang_configured", info_json)
        self.assertIn("ak_frontend_configured", info_json)
        self.assertEqual(info_json["max_concurrent_workers"], 3)
        self.assertEqual(info_json["default_preference"], "Aliexpress 普货")
        self.assertIn("shipping_templates", info_json)
        self.assertIn("菜鸟特货包邮", info_json["shipping_templates"])
        self.assertIn("category_presets", info_json)
        self.assertIn("戒指(Rings)", info_json["category_presets"])

        # fail-once recovers automatically without manual retry
        r_fo = await self.client.post("/api/tasks", json={"url": "https://detail.1688.com/offer/fail-once.html", "quote_usd": 15})
        fo_tid = (await r_fo.json())["task"]["task_id"]
        for _ in range(60):
            t_fo = await (await self.client.get(f"/api/tasks/{fo_tid}")).json()
            if t_fo["status"] == "SUCCESS":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(t_fo["status"], "SUCCESS")

        # fail-always auto-retries once (2 calls total), then marks FAILED, then manual /retry succeeds
        r_f = await self.client.post("/api/tasks", json={"url": "https://detail.1688.com/offer/fail-always.html", "quote_usd": 15})
        fail_tid = (await r_f.json())["task"]["task_id"]
        for _ in range(80):
            t_cur = await (await self.client.get(f"/api/tasks/{fail_tid}")).json()
            if t_cur["status"] == "FAILED":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(t_cur["status"], "FAILED")
        self.assertEqual(self.fail_always_calls, 2)
        self.unblock_fail_always = True
        r_ret = await self.client.post(f"/api/tasks/{fail_tid}/retry")
        self.assertEqual(r_ret.status, 200)
        for _ in range(40):
            t_cur = await (await self.client.get(f"/api/tasks/{fail_tid}")).json()
            if t_cur["status"] == "SUCCESS":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(t_cur["status"], "SUCCESS")

        # Delete completed task & confirm 404 afterwards
        r_del = await self.client.delete(f"/api/tasks/{fail_tid}")
        self.assertEqual(r_del.status, 200)
        r_gone = await self.client.get(f"/api/tasks/{fail_tid}")
        self.assertEqual(r_gone.status, 404)
        # Verify weight_g=680.0 was forwarded to pipeline_runner for AK batch weight update
        self.assertEqual(self.seen_weights.get("https://item.taobao.com/item.htm?id=776655"), 680.0)

        # Verify 1688 auto-fetch cost mode + domestic express fee (+5 -> 60+5=65 -> $31.76 at 6.66, default +3)
        r_auto1688 = await self.client.post(
            "/api/tasks",
            json={
                "url": "https://detail.1688.com/offer/auto-price-5yuan.html",
                "auto_source_cost": True,
                "domestic_shipping_cny": 5,
                "weight_value": 680,
                "weight_unit": "g",
            },
        )
        self.assertEqual(r_auto1688.status, 200)
        auto_created = (await r_auto1688.json())["task"]
        self.assertEqual(auto_created["quote_source"], "auto_1688_pending")
        self.assertEqual(auto_created["domestic_shipping_cny"], 5.0)
        auto_tid = auto_created["task_id"]
        for _ in range(40):
            auto_cur = await (await self.client.get(f"/api/tasks/{auto_tid}")).json()
            if auto_cur["status"] == "SUCCESS":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(auto_cur["status"], "SUCCESS")
        self.assertEqual(auto_cur["source_cost_cny"], 60.0)
        self.assertEqual(auto_cur["domestic_shipping_cny"], 5.0)
        self.assertEqual(auto_cur["cost_cny"], 65.0)
        self.assertEqual(auto_cur["quote_usd"], 31.76)
        self.assertEqual(auto_cur["quote_source"], "auto_1688_calculated")
        r_auto_xlsx = await self.client.get(f"/api/tasks/{auto_tid}/quote.xlsx")
        self.assertEqual(r_auto_xlsx.status, 200)
        wb_auto = openpyxl.load_workbook(io.BytesIO(await r_auto_xlsx.read()))
        self.assertAlmostEqual(float(wb_auto["Sheet1"]["F3"].value), 31.7636, places=3)
        wb_auto.close()

        # Verify default domestic express fee is 3.0 when omitted in auto_source_cost mode
        prep_def = server.prepare_task_payload({
            "url": "https://detail.1688.com/offer/default-3yuan.html",
            "auto_source_cost": True,
            "weight_value": 500,
        })
        self.assertEqual(prep_def["domestic_shipping_cny"], 3.0)
        self.assertEqual(prep_def["quote_source"], "auto_1688_pending")

        # Verify per-variant independent pricing (¥25 / ¥45 / ¥62 + ¥3 express -> 3 distinct USD prices up to $31.76)
        r_mv = await self.client.post(
            "/api/tasks",
            json={
                "url": "https://detail.1688.com/offer/multi-variant-99.html",
                "auto_source_cost": True,
                "domestic_shipping_cny": 3,
                "weight_value": 680,
                "weight_unit": "g",
            },
        )
        self.assertEqual(r_mv.status, 200)
        mv_tid = (await r_mv.json())["task"]["task_id"]
        for _ in range(40):
            mv_cur = await (await self.client.get(f"/api/tasks/{mv_tid}")).json()
            if mv_cur["status"] == "SUCCESS":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(mv_cur["status"], "SUCCESS")
        mv_res = mv_cur["result"]
        self.assertEqual(len(mv_res["variant_quotes"]), 3)
        self.assertEqual(mv_res["variant_price_range"]["min_cost_cny"], 25.0)
        self.assertEqual(mv_res["variant_price_range"]["max_cost_cny"], 62.0)
        self.assertEqual(mv_res["variant_price_range"]["max_usd"], 31.76)
        self.assertLess(mv_res["variant_price_range"]["min_usd"], 31.76)
        self.assertEqual(mv_res["variant_price_range"]["distinct_count"], 3)
        self.assertEqual(len({v["quote_usd"] for v in mv_res["variant_quotes"]}), 3)

        # Verify 4th mode: auto_source_confirm (no weight upfront -> WAITING_CONFIRM -> confirm-variants -> Stage 2 AK)
        r_batch_q = await self.client.post(
            "/api/quote/calculate-batch",
            json={
                "items": [
                    {"cost_cny": 26.2, "weight_g": 350},
                    {"cost_cny": 128.28, "weight_g": 2500},
                ],
            },
        )
        self.assertEqual(r_batch_q.status, 200)
        bq_res = (await r_batch_q.json())["results"]
        self.assertTrue(bq_res[0]["ok"])
        self.assertGreater(bq_res[0]["quote_usd"], 0)
        self.assertFalse(bq_res[1]["ok"])
        self.assertTrue(bq_res[1]["overweight"])

        r_cv = await self.client.post(
            "/api/tasks",
            json={
                "url": "https://detail.1688.com/offer/confirm-variants-test.html",
                "quote_mode": "auto_source_confirm",
                "confirm_variants": True,
                "domestic_shipping_cny": 3,
            },
        )
        self.assertEqual(r_cv.status, 200)
        cv_created = (await r_cv.json())["task"]
        self.assertEqual(cv_created["quote_source"], "auto_1688_confirm_pending")
        self.assertIsNone(cv_created["weight_g"])
        cv_tid = cv_created["task_id"]
        for _ in range(40):
            cv_cur = await (await self.client.get(f"/api/tasks/{cv_tid}")).json()
            if cv_cur["status"] == "WAITING_CONFIRM":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(cv_cur["status"], "WAITING_CONFIRM")
        self.assertEqual(len(cv_cur["result"]["pending_variants"]), 4)
        # Overweight (>2000g) without manual_price must be rejected with clear 400
        r_cv_bad = await self.client.post(
            f"/api/tasks/{cv_tid}/confirm-variants",
            json={"variants": [{"sku": "DM100-Grey-120*180cm", "attrs": ["Grey", "120*180cm"], "cost_cny": 125.28, "weight_g": 2500, "manual_price": False}]},
        )
        self.assertEqual(r_cv_bad.status, 400)
        # Confirm with auto-calculated 350g + manual-override $55.00 for 2500g overweight variant
        r_cv_ok = await self.client.post(
            f"/api/tasks/{cv_tid}/confirm-variants",
            json={
                "variants": [
                    {"sku": "DM100-Grey-50*80cm", "attrs": ["Grey", "50*80cm"], "cost_cny": 23.2, "weight_g": 350, "manual_price": False},
                    {"sku": "DM100-Grey-120*180cm", "attrs": ["Grey", "120*180cm"], "cost_cny": 125.28, "weight_g": 2500, "quote_usd": 55.0, "manual_price": True},
                    {"sku": "DM100-Blue-50*80cm", "attrs": ["Blue", "50*80cm"], "cost_cny": 23.2, "weight_g": 350, "manual_price": False},
                    {"sku": "DM100-Blue-120*180cm", "attrs": ["Blue", "120*180cm"], "cost_cny": 125.28, "weight_g": 2500, "quote_usd": 55.0, "manual_price": True},
                ]
            },
        )
        self.assertEqual(r_cv_ok.status, 200)
        for _ in range(40):
            cv_done = await (await self.client.get(f"/api/tasks/{cv_tid}")).json()
            if cv_done["status"] == "SUCCESS":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(cv_done["status"], "SUCCESS")
        self.assertEqual(cv_done["ak_frontend_url"], "https://web.akdropshipping.com/akproducts/998878")
        self.assertEqual(len(self.seen_stage2_variants["https://detail.1688.com/offer/confirm-variants-test.html"]), 4)
        self.assertEqual(cv_done["result"]["variant_price_range"]["max_usd"], 55.0)
        self.assertEqual(cv_done["result"]["variant_price_range"]["min_weight_g"], 350.0)
        self.assertEqual(cv_done["result"]["variant_price_range"]["max_weight_g"], 2500.0)

        # Missing screenshot & missing thumbnail return 404 cleanly; SSRF & Fake-IP VPN host rules
        r_shot = await self.client.get(f"/api/tasks/{task_id}/error-screenshot")
        self.assertEqual(r_shot.status, 404)
        r_thumb_404 = await self.client.get(f"/api/tasks/{task_id}/thumbnail")
        self.assertEqual(r_thumb_404.status, 404)
        ssrf_blocked = await server.download_safe_image_bytes("http://127.0.0.1:8888/favicon.ico", allow_private_urls=False)
        self.assertIsNone(ssrf_blocked)
        # Direct 198.18.x.x IP literal is rejected, while domain DNS answer in 198.18.0.0/15 (Clash Fake-IP) is allowed
        self.assertFalse(await server._validate_remote_image_host("http://198.18.0.32/a.jpg", allow_private_urls=False))
        self.assertFalse(await server._validate_remote_image_host("http://192.168.1.1/a.jpg", allow_private_urls=False))
        self.assertFalse(await server._validate_remote_image_host("http://host.local/a.jpg", allow_private_urls=False))
        self.assertTrue(server._is_forbidden_ip_str("198.18.0.32", allow_fake_ip_vpn=False))
        self.assertFalse(server._is_forbidden_ip_str("198.18.0.32", allow_fake_ip_vpn=True))
        self.assertTrue(server._is_forbidden_ip_str("::ffff:0:c612:2a", allow_fake_ip_vpn=False))
        self.assertFalse(server._is_forbidden_ip_str("::ffff:0:c612:2a", allow_fake_ip_vpn=True))
        self.assertFalse(server._is_forbidden_ip_str("::ffff:198.18.0.42", allow_fake_ip_vpn=True))
        self.assertTrue(server._is_forbidden_ip_str("::ffff:0:127.0.0.1", allow_fake_ip_vpn=True))
        self.assertTrue(server._is_forbidden_ip_str("::ffff:192.168.1.5", allow_fake_ip_vpn=True))
        self.assertTrue(server._is_forbidden_ip_str("127.0.0.1", allow_fake_ip_vpn=True))
        self.assertTrue(server._is_forbidden_ip_str("192.168.1.5", allow_fake_ip_vpn=True))

        # Verify 3 parallel workers actually execute >= 2 (up to 3) tasks concurrently
        self.peak_concurrent = 0
        r_par = await self.client.post(
            "/api/tasks/batch",
            json={
                "items": [
                    {"url": "https://detail.1688.com/offer/parallel-1.html", "quote_usd": 11},
                    {"url": "https://detail.1688.com/offer/parallel-2.html", "quote_usd": 12},
                    {"url": "https://detail.1688.com/offer/parallel-3.html", "quote_usd": 13},
                ]
            },
        )
        self.assertEqual(r_par.status, 200)
        par_ids = [x["task_id"] for x in (await r_par.json())["created"]]
        for _ in range(50):
            statuses = [(await (await self.client.get(f"/api/tasks/{pid}")).json())["status"] for pid in par_ids]
            if all(s == "SUCCESS" for s in statuses):
                break
            await asyncio.sleep(0.05)
        self.assertGreaterEqual(self.peak_concurrent, 2)
        self.assertLessEqual(self.peak_concurrent, 3)

        # 11. In-flight task cancellation (PROCESSING -> CANCELLED) & worker loop survives for next task
        r_slow = await self.client.post("/api/tasks", json={"url": "https://detail.1688.com/offer/slow-cancel.html", "quote_usd": 18})
        slow_tid = (await r_slow.json())["task"]["task_id"]
        for _ in range(40):
            cur = await (await self.client.get(f"/api/tasks/{slow_tid}")).json()
            if cur["status"] == "PROCESSING":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(cur["status"], "PROCESSING")

        r_can = await self.client.post(f"/api/tasks/{slow_tid}/cancel")
        self.assertEqual(r_can.status, 200)
        for _ in range(40):
            cur = await (await self.client.get(f"/api/tasks/{slow_tid}")).json()
            if cur["status"] == "CANCELLED" and self.cancel_cleanup_observed:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(cur["status"], "CANCELLED")
        self.assertTrue(self.cancel_cleanup_observed)

        # Cannot cancel an already cancelled task (409)
        r_can2 = await self.client.post(f"/api/tasks/{slow_tid}/cancel")
        self.assertEqual(r_can2.status, 409)

        # Subsequent task processes normally (background_worker survived cancellation)
        r_after = await self.client.post("/api/tasks", json={"url": "https://detail.1688.com/offer/after-cancel.html", "quote_usd": 20})
        after_tid = (await r_after.json())["task"]["task_id"]
        for _ in range(40):
            cur_after = await (await self.client.get(f"/api/tasks/{after_tid}")).json()
            if cur_after["status"] == "SUCCESS":
                break
            await asyncio.sleep(0.05)
        self.assertEqual(cur_after["status"], "SUCCESS")

        # 12. Archive / unarchive single task & scoped batch archive (active task rejected with 409)
        r_arch = await self.client.post(f"/api/tasks/{after_tid}/archive")
        self.assertEqual(r_arch.status, 200)
        self.assertTrue((await r_arch.json())["task"]["archived"])
        active_ids = [t["task_id"] for t in await (await self.client.get("/api/tasks?archived=0")).json()]
        archived_ids = [t["task_id"] for t in await (await self.client.get("/api/tasks?archived=1")).json()]
        self.assertNotIn(after_tid, active_ids)
        self.assertIn(after_tid, archived_ids)
        r_unarch = await self.client.post(f"/api/tasks/{after_tid}/unarchive")
        self.assertEqual(r_unarch.status, 200)
        self.assertFalse((await r_unarch.json())["task"]["archived"])
        r_batch_arch = await self.client.post(
            "/api/tasks/archive-batch",
            json={"statuses": ["SUCCESS"], "client_name": "Win-测试机器"},
        )
        self.assertEqual(r_batch_arch.status, 200)
        ba_json = await r_batch_arch.json()
        self.assertIn(task_id, ba_json["task_ids"])
        self.assertNotIn(after_tid, ba_json["task_ids"])


class PlaywrightWebUITests(unittest.TestCase):
    def test_web_ui_end_to_end_with_real_browser(self):
        from playwright.async_api import async_playwright

        async def _run():
            with tempfile.TemporaryDirectory() as tmp:
                db_path = os.path.join(tmp, "ui.db")
                store = storage.TaskStore(db_path=db_path)
                port_ref = {"port": 0}
                tiny_png = (
                    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
                    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00"
                    b"\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
                )

                async def ui_fake_worker(**kwargs):
                    target_u = kwargs.get("target_url") or ""
                    if kwargs.get("resume_mabang_result") and kwargs.get("confirmed_variants"):
                        cvars = kwargs["confirmed_variants"]
                        max_u = max(float(v["quote_usd"]) for v in cvars)
                        return {
                            "main_sku": kwargs["resume_mabang_result"]["main_sku"],
                            "translated_title": "Elastic Mat Confirmed",
                            "variant_quotes": cvars,
                            "variant_price_range": {
                                "min_cost_cny": min(float(v["cost_cny"]) for v in cvars),
                                "max_cost_cny": max(float(v["cost_cny"]) for v in cvars),
                                "min_usd": min(float(v["quote_usd"]) for v in cvars),
                                "max_usd": max_u,
                                "min_weight_g": min(float(v["weight_g"]) for v in cvars),
                                "max_weight_g": max(float(v["weight_g"]) for v in cvars),
                                "distinct_count": len({f"{float(v['quote_usd']):.2f}" for v in cvars}),
                                "variant_count": len(cvars),
                            },
                            "ak_result": {
                                "status": "SUCCESS",
                                "product_id": "889901",
                                "price_usd": f"{max_u:.2f}",
                                "frontend_url": "https://web.akdropshipping.com/akproducts/889901",
                                "direct_product_url": "https://web.akdropshipping.com/akproducts/889901",
                            },
                        }
                    if kwargs.get("stop_before_ak"):
                        return {
                            "status": "WAITING_CONFIRM",
                            "main_sku": "DMUI888",
                            "translated_title": "Elastic Entrance Mat",
                            "product_title": "弹力王进门垫",
                            "source_cost_cny": 23.2,
                            "resolved_category": "Mats",
                            "pending_variants": [
                                {"sku": "DMUI888-Grey-50*80cm", "attrs": ["Grey", "50*80cm"], "attr_names": ["Color", "Size"], "cost_cny": 23.2, "weight_g": 300},
                                {"sku": "DMUI888-Grey-80*120cm", "attrs": ["Grey", "80*120cm"], "attr_names": ["Color", "Size"], "cost_cny": 55.68, "weight_g": 750},
                                {"sku": "DMUI888-Grey-120*180cm", "attrs": ["Grey", "120*180cm"], "attr_names": ["Color", "Size"], "cost_cny": 125.28, "weight_g": ""},
                                {"sku": "DMUI888-Blue-50*80cm", "attrs": ["Blue", "50*80cm"], "attr_names": ["Color", "Size"], "cost_cny": 23.2, "weight_g": 300},
                                {"sku": "DMUI888-Blue-80*120cm", "attrs": ["Blue", "80*120cm"], "attr_names": ["Color", "Size"], "cost_cny": 55.68, "weight_g": 750},
                                {"sku": "DMUI888-Blue-120*180cm", "attrs": ["Blue", "120*180cm"], "attr_names": ["Color", "Size"], "cost_cny": 125.28, "weight_g": ""},
                            ],
                            "mabang_snapshot": {
                                "main_sku": "DMUI888",
                                "translated_title": "Elastic Entrance Mat",
                                "product_title": "弹力王进门垫",
                                "resolved_category": "Mats",
                            },
                        }
                    if "slow-ui-cancel" in target_u:
                        if kwargs.get("on_progress"):
                            await kwargs["on_progress"]("MABANG_WAIT", "采集等待中")
                        await asyncio.sleep(5)
                    if "cover-test" in target_u and kwargs.get("on_metadata"):
                        await kwargs["on_metadata"]({
                            "product_image": f"http://127.0.0.1:{port_ref['port']}/test-assets/1688-cover.png",
                            "product_title": "1688 极简银饰戒指",
                        })
                    resolved_q = float(kwargs.get("quote_usd") or 0.0)
                    ui_v_quotes = []
                    ui_v_range = None
                    if "multi-variant-ui" in target_u and kwargs.get("auto_fetch_cost") and kwargs.get("on_variant_costs"):
                        vres = await kwargs["on_variant_costs"]([
                            {"sku": "UI1-Black-M", "attrs": ["Black", "M"], "cost_cny": 30.0},
                            {"sku": "UI1-Black-2XL", "attrs": ["Black", "2XL"], "cost_cny": 62.0},
                        ])
                        if vres:
                            ui_v_quotes = vres["variant_quotes"]
                            resolved_q = float(vres["fallback_usd"])
                            ui_v_range = {
                                "min_cost_cny": vres["min_cost"],
                                "max_cost_cny": vres["max_cost"],
                                "min_usd": vres["min_usd"],
                                "max_usd": vres["max_usd"],
                                "distinct_count": vres["distinct_usd_count"],
                                "variant_count": len(ui_v_quotes),
                            }
                    elif kwargs.get("auto_fetch_cost") and kwargs.get("on_source_cost"):
                        got_q = await kwargs["on_source_cost"](62.0)
                        if got_q:
                            resolved_q = float(got_q)
                    if kwargs.get("on_progress"):
                        await kwargs["on_progress"]("AK_DONE", "完成")
                    await asyncio.sleep(0.1)
                    return {
                        "main_sku": "LHJ999111",
                        "translated_title": "UI Verified Product",
                        "source_cost_cny": 62.0 if kwargs.get("auto_fetch_cost") else None,
                        "variant_quotes": ui_v_quotes,
                        "variant_price_range": ui_v_range,
                        "ak_result": {
                            "status": "SUCCESS",
                            "product_id": "889900",
                            "price_usd": f"{resolved_q:.2f}",
                            "frontend_url": "https://web.akdropshipping.com/akProducts/889900",
                            "direct_product_url": "https://web.akdropshipping.com/akProducts/889900",
                        },
                    }

                app = server.create_app(
                    store=store,
                    worker_fn=ui_fake_worker,
                    port=0,
                    data_dir=tmp,
                    sync_dist_on_startup=False,
                    allow_private_image_urls=True,
                )

                async def _serve_cover(_req):
                    return aiohttp.web.Response(body=tiny_png, content_type="image/png")

                app.router.add_get("/test-assets/1688-cover.png", _serve_cover)
                runner = aiohttp.web.AppRunner(app)
                await runner.setup()
                site = aiohttp.web.TCPSite(runner, host="127.0.0.1", port=0)
                await site.start()
                port = site._server.sockets[0].getsockname()[1]
                port_ref["port"] = port
                base_url = f"http://127.0.0.1:{port}"

                console_errors = []
                page_errors = []

                async with async_playwright() as p:
                    try:
                        browser = await p.chromium.launch(headless=True)
                    except Exception:
                        browser = await p.chromium.launch(channel="chrome", headless=True)
                    page = await browser.new_page(viewport={"width": 1366, "height": 860})
                    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
                    page.on("pageerror", lambda err: page_errors.append(str(err)))

                    await page.goto(base_url, wait_until="domcontentloaded")
                    await page.locator("#sse-pill[data-state='connected']").wait_for(state="visible", timeout=5000)

                    # Verify default mode is 1688 auto-price with +3 express fee, cost field hidden, and fee switch updates preview
                    await page.locator("#preview-quote-usd").wait_for(state="visible")
                    await asyncio.sleep(0.4)
                    self.assertTrue(await page.locator('input[name="quote_mode"][value="auto_source"]').is_checked())
                    self.assertTrue(await page.locator('input[name="express_fee"][value="3"]').is_checked())
                    self.assertTrue(await page.locator("#express-fee-field").is_visible())
                    self.assertFalse(await page.locator("#cost-cny-field").is_visible())
                    self.assertFalse(await page.locator("#direct-quote-section").is_visible())
                    self.assertEqual((await page.locator("#preview-quote-usd").inner_text()).strip(), "自动取价")
                    self.assertIn("+¥3", await page.locator("#preview-profit").inner_text())
                    await page.locator('.fee-pill:has-text("+5元")').click()
                    await asyncio.sleep(0.3)
                    self.assertIn("+¥5", await page.locator("#preview-profit").inner_text())
                    await page.locator('.fee-pill:has-text("+3元")').click()
                    await asyncio.sleep(0.2)

                    # Switch to manual cost mode: express fee hidden, cost input visible, live quote $31.76 (rate 6.66)
                    await page.locator('input[name="quote_mode"][value="auto"]').check()
                    await asyncio.sleep(0.4)
                    self.assertFalse(await page.locator("#express-fee-field").is_visible())
                    self.assertTrue(await page.locator("#cost-cny-field").is_visible())
                    self.assertEqual((await page.locator("#preview-quote-usd").inner_text()).strip(), "$31.76")

                    # Verify weight > 2000g marks aria-invalid=true and clears when valid
                    await page.locator("#weight-val").fill("2500")
                    await page.locator("#weight-val").blur()
                    self.assertEqual(await page.locator("#weight-val").get_attribute("aria-invalid"), "true")

                    # Change cost & weight and verify live preview updates
                    await page.locator("#cost-cny").fill("100")
                    await page.locator("#weight-val").fill("300")
                    await page.locator("#weight-val").blur()
                    await asyncio.sleep(0.5)
                    self.assertEqual(await page.locator("#weight-val").get_attribute("aria-invalid"), "false")
                    updated_price = (await page.locator("#preview-quote-usd").inner_text()).strip()
                    self.assertNotEqual(updated_price, "$31.76")
                    self.assertTrue(updated_price.startswith("$"))

                    # Verify above-the-fold ergonomics: submit button visible without scrolling at 1366x860 & advanced options collapsed
                    submit_box = await page.locator("#btn-submit-manual").bounding_box()
                    self.assertIsNotNone(submit_box)
                    self.assertLessEqual(submit_box["y"] + submit_box["height"], 860)
                    self.assertFalse(await page.locator("#advanced-options").evaluate("el => el.open"))

                    # Verify native popover tools menu opens within viewport
                    await page.locator("#btn-tools-menu").click()
                    await page.locator("#tools-popover:popover-open").wait_for(state="visible", timeout=2000)
                    pop_box = await page.locator("#tools-popover").bounding_box()
                    self.assertIsNotNone(pop_box)
                    self.assertGreater(pop_box["x"], 800)
                    self.assertLess(pop_box["y"], 200)
                    await page.keyboard.press("Escape")

                    # Submit task with XSS payload in note (inside collapsible <details id="advanced-options">)
                    await page.locator("#advanced-options > summary").click()
                    await page.locator("#source-urls").fill("https://detail.1688.com/offer/677369913977.html")
                    await page.locator("#task-note").fill('<img src="x" onerror="window.__xss=1">')
                    await page.locator("#btn-submit-manual").click()

                    # Wait for SSE live sync to render AK link without page reload
                    ak_link = page.locator('a[href="https://web.akdropshipping.com/akProducts/889900"]').first
                    await ak_link.wait_for(state="visible", timeout=8000)

                    # Verify zero horizontal clipping on task table at 1366x860
                    table_overflow = await page.evaluate("""() => {
                        const c = document.getElementById('tasks-table-container');
                        return {scrollWidth: c.scrollWidth, clientWidth: c.clientWidth};
                    }""")
                    self.assertLessEqual(table_overflow["scrollWidth"], table_overflow["clientWidth"] + 2)

                    # Verify popover toast appears in bottom-right (NOT stranded at 0,0) and stacks without overlap
                    await page.locator("#tasks-tbody button:has-text('复制 AK 链接')").first.click()
                    await asyncio.sleep(0.2)
                    toast_rects = await page.evaluate("""() => {
                        return Array.from(document.querySelectorAll('.toast-item')).map(n => {
                            const r = n.getBoundingClientRect();
                            return {x: r.x, y: r.y, bottom: r.bottom, right: r.right};
                        });
                    }""")
                    self.assertGreaterEqual(len(toast_rects), 2)
                    for tr in toast_rects:
                        self.assertGreater(tr["x"], 800)
                        self.assertGreater(tr["y"], 400)
                    self.assertGreater(abs(toast_rects[0]["y"] - toast_rects[1]["y"]), 30)

                    # Verify switching to direct mode submits even if auto-calc inputs were invalid before switch
                    await page.locator("#cost-cny").fill("abc")
                    await page.locator('input[name="quote_mode"][value="direct"]').check()
                    await page.locator("#direct-price").fill("19.99")
                    await page.locator("#source-urls").fill("https://detail.1688.com/offer/112233.html")
                    await page.locator("#btn-submit-manual").click()
                    await asyncio.sleep(0.5)
                    self.assertGreaterEqual(await page.locator("#tasks-tbody tr").count(), 2)

                    # Verify XSS never executed and no injected img elements exist
                    self.assertIsNone(await page.evaluate("() => window.__xss || null"))
                    self.assertEqual(await page.locator("#tasks-tbody img").count(), 0)

                    # Verify single <h1> per page and <h2> inside <dialog id="detail-dialog">, plus default "自动判断"
                    self.assertEqual(await page.locator("h1").count(), 1)
                    self.assertEqual(await page.locator("#detail-dialog h2#detail-title").count(), 1)
                    self.assertEqual(await page.locator("#ak-category").input_value(), "自动判断")
                    self.assertEqual(await page.locator("#upload-category").input_value(), "自动判断")

                    # Open detail <dialog> and close via close button
                    await page.locator('#tasks-tbody button:has-text("明细")').first.click()
                    await page.locator("#detail-dialog[open]").wait_for(state="visible")
                    await page.locator('#detail-dialog button:has-text("关闭")').click()
                    await asyncio.sleep(0.2)
                    self.assertEqual(await page.locator("#detail-dialog[open]").count(), 0)

                    # Verify inline two-click task deletion (no window.confirm)
                    before_del_cnt = await page.locator("#tasks-tbody tr").count()
                    del_btn = page.locator('#tasks-tbody button:has-text("删除")').first
                    await del_btn.click()
                    await page.locator('#tasks-tbody button:has-text("确认删除")').first.click()
                    await asyncio.sleep(0.4)
                    self.assertEqual(await page.locator("#tasks-tbody tr").count(), before_del_cnt - 1)

                    # Switch to Tab 2: Upload 《新报价表20230504(3).xlsm》 with fallback URL & custom category, preview & batch submit
                    await page.locator("#tab-upload").click()
                    await page.locator("#upload-file-input").set_input_files(quote_engine.DEFAULT_TEMPLATE_PATH)
                    await page.locator("#upload-fallback-url").fill("https://detail.1688.com/offer/897028855732.html")
                    await page.locator("#upload-advanced-options > summary").click()
                    await page.locator("#upload-category").fill("厨房收纳用品(Kitchen Storage & Organization)")
                    await page.locator("#upload-shipping-template").fill("菜鸟特货包邮")
                    await page.locator("#btn-parse-file").click()
                    await page.locator("#upload-preview-area:not([hidden])").wait_for(state="visible", timeout=5000)
                    # Choosing a different file must reset stale parsed preview & disable batch submit
                    diff_csv = os.path.join(tmp, "other_batch.csv")
                    with open(diff_csv, "w", encoding="utf-8-sig") as f_csv:
                        f_csv.write("采集地址,直接报价($)\r\nhttps://detail.1688.com/offer/123.html,15.5\r\n")
                    await page.locator("#upload-file-input").set_input_files(diff_csv)
                    self.assertTrue(await page.locator("#btn-submit-batch").is_disabled())
                    self.assertTrue(await page.locator("#upload-preview-area").is_hidden())

                    # Re-select original xlsm, re-parse, and submit batch
                    await page.locator("#upload-file-input").set_input_files(quote_engine.DEFAULT_TEMPLATE_PATH)
                    await page.locator("#btn-parse-file").click()
                    await page.locator("#upload-preview-area:not([hidden])").wait_for(state="visible", timeout=5000)
                    await page.locator("#btn-submit-batch").click()
                    await asyncio.sleep(0.5)
                    self.assertGreaterEqual(await page.locator("#tasks-tbody tr").count(), 2)
                    cats = await page.evaluate("async () => (await (await fetch('/api/tasks')).json()).map(t => t.category)")
                    self.assertIn("自动判断", cats)
                    self.assertIn("厨房收纳用品(Kitchen Storage & Organization)", cats)

                    # Verify mobile viewport 360x740 has zero page-level horizontal overflow
                    await page.set_viewport_size({"width": 360, "height": 740})
                    await asyncio.sleep(0.2)
                    mob_overflow = await page.evaluate("() => ({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
                    self.assertLessEqual(mob_overflow["sw"], mob_overflow["cw"] + 2)

                    # Restore desktop viewport, test default 1688 auto-price (+3 express fee -> 62+3=65 -> $31.76 at 6.66) + thumbnail + owner filter
                    await page.set_viewport_size({"width": 1366, "height": 860})
                    await page.locator("#tab-manual").click()
                    await page.locator('input[name="quote_mode"][value="auto_source"]').check()
                    await page.locator("#weight-val").fill("680")
                    await page.locator("#device-name-input").fill("小王-Win")
                    await page.locator("#device-name-input").dispatch_event("change")
                    await page.locator("#source-urls").fill("https://detail.1688.com/offer/cover-test-9988.html")
                    await page.locator("#btn-submit-manual").click()
                    thumb_img = page.locator("#tasks-tbody img.task-thumb-img").first
                    await thumb_img.wait_for(state="visible", timeout=6000)
                    await asyncio.sleep(0.4)
                    self.assertTrue(await thumb_img.evaluate("img => img.complete && img.naturalWidth > 0"))
                    tbody_text = await page.locator("#tasks-tbody").inner_text()
                    self.assertIn("1688 极简银饰戒指", tbody_text)
                    self.assertIn("¥62+¥3", tbody_text)
                    self.assertIn("$31.76", tbody_text)
                    self.assertIn("小王-Win", await page.locator("#tasks-tbody .owner-tag.is-mine").first.inner_text())

                    # Verify owner filter isolates current device's tasks cleanly
                    total_before_filter = await page.locator("#tasks-tbody tr").count()
                    self.assertGreaterEqual(total_before_filter, 2)
                    await page.locator("#owner-filter").select_option("__MINE__")
                    await asyncio.sleep(0.15)
                    self.assertEqual(await page.locator("#tasks-tbody tr").count(), 1)
                    await page.locator("#owner-filter").select_option("ALL")
                    await asyncio.sleep(0.15)
                    self.assertEqual(await page.locator("#tasks-tbody tr").count(), total_before_filter)

                    # Verify lazy on-demand thumbnail backfill when DB has product_image but missing cached file
                    lazy_task = store.create_task({
                        "client_name": "老记录-设备",
                        "url": "https://detail.1688.com/offer/lazy-thumb-1.html",
                        "quote_usd": 22.0,
                        "product_image": f"http://127.0.0.1:{port}/test-assets/1688-cover.png",
                    })
                    lazy_status = await page.evaluate(
                        "async (tid) => (await fetch('/api/tasks/' + encodeURIComponent(tid) + '/thumbnail')).status",
                        lazy_task["task_id"],
                    )
                    self.assertEqual(lazy_status, 200)

                    # Click thumbnail to open enlarged hero preview in detail dialog
                    await page.locator("#tasks-tbody .task-thumb-btn").first.click()
                    await page.locator("#detail-dialog[open] img.detail-hero-img").wait_for(state="visible", timeout=3000)
                    await page.locator('#detail-dialog button:has-text("关闭")').click()

                    # Verify multi-variant per-SKU price range display in task table & breakdown table in detail dialog
                    await page.locator("#source-urls").fill("https://detail.1688.com/offer/multi-variant-ui.html")
                    await page.locator("#btn-submit-manual").click()
                    await asyncio.sleep(0.6)
                    mv_row_text = await page.locator("#tasks-tbody tr").first.inner_text()
                    self.assertIn("~$31.76", mv_row_text)
                    self.assertIn("¥30~¥62+¥3", mv_row_text)
                    await page.locator('#tasks-tbody tr:first-child button:has-text("明细")').click()
                    await page.locator("#detail-dialog[open]").wait_for(state="visible", timeout=3000)
                    dlg_text = await page.locator("#detail-dialog").inner_text()
                    self.assertIn("各规格分开报价", dlg_text)
                    self.assertIn("Black / M (UI1-Black-M)", dlg_text)
                    self.assertIn("Black / 2XL (UI1-Black-2XL)", dlg_text)
                    self.assertIn("$31.76", dlg_text)
                    await page.locator('#detail-dialog button:has-text("关闭")').click()

                    # Verify 4th mode (自动取价+分变体重量) end-to-end: hides weight/cost, pauses at WAITING_CONFIRM,
                    # opens smart-grouped modal (6 SKUs -> 3 size rows), left edits auto-calc right, right supports direct override & >2000g manual price,
                    # expand toggle preserves edits across all 6 SKUs, submit resumes Stage 2 directly to SUCCESS!
                    await page.locator('input[name="quote_mode"][value="auto_source_confirm"]').check()
                    await asyncio.sleep(0.25)
                    self.assertTrue(await page.locator("#express-fee-field").is_visible())
                    self.assertFalse(await page.locator("#weight-field").is_visible())
                    self.assertFalse(await page.locator("#cost-cny-field").is_visible())
                    self.assertEqual((await page.locator("#preview-quote-usd").inner_text()).strip(), "分变体定重")
                    await page.locator("#source-urls").fill("https://detail.1688.com/offer/confirm-ui-flow.html")
                    await page.locator("#btn-submit-manual").click()
                    confirm_btn = page.locator('#tasks-tbody button:has-text("确认重价")').first
                    await confirm_btn.wait_for(state="visible", timeout=6000)
                    await confirm_btn.click()
                    await page.locator("#confirm-variants-dialog[open]").wait_for(state="visible", timeout=4000)
                    await asyncio.sleep(0.4)
                    # Smart grouping collapses 6 SKUs (2 colors x 3 sizes) into 3 rows
                    self.assertEqual(await page.locator("#confirm-variants-tbody tr").count(), 3)
                    # Row 0 (50*80cm): change weight 300 -> 450 and verify right-hand AK price updates live
                    r0_price_before = await page.locator('#confirm-variants-tbody tr:nth-child(1) input[data-col="price"]').input_value()
                    await page.locator('#confirm-variants-tbody tr:nth-child(1) input[data-col="weight"]').fill("450")
                    await asyncio.sleep(0.45)
                    r0_price_after = await page.locator('#confirm-variants-tbody tr:nth-child(1) input[data-col="price"]').input_value()
                    self.assertTrue(float(r0_price_after) > float(r0_price_before))
                    # Row 1 (80*120cm): directly override right-hand AK price to 39.99 -> '已手改' tag appears
                    await page.locator('#confirm-variants-tbody tr:nth-child(2) input[data-col="price"]').fill("39.99")
                    await asyncio.sleep(0.15)
                    self.assertIn("已手改", await page.locator("#confirm-variants-tbody tr:nth-child(2)").inner_text())
                    # Row 2 (120*180cm): enter 2500g (>2000g limit) -> amber hint appears -> manually fill $55.00
                    await page.locator('#confirm-variants-tbody tr:nth-child(3) input[data-col="weight"]').fill("2500")
                    await asyncio.sleep(0.45)
                    self.assertIn("超2000g", await page.locator("#confirm-variants-tbody tr:nth-child(3)").inner_text())
                    await page.locator('#confirm-variants-tbody tr:nth-child(3) input[data-col="price"]').fill("55.00")
                    await asyncio.sleep(0.15)
                    # Uncheck smart grouping -> expands to all 6 SKUs with edits propagated to both Grey & Blue
                    await page.locator("#confirm-group-toggle").uncheck()
                    await asyncio.sleep(0.15)
                    self.assertEqual(await page.locator("#confirm-variants-tbody tr").count(), 6)
                    self.assertEqual(await page.locator('#confirm-variants-tbody tr:nth-child(4) input[data-col="weight"]').input_value(), "450")
                    self.assertEqual(await page.locator('#confirm-variants-tbody tr:nth-child(5) input[data-col="price"]').input_value(), "39.99")
                    self.assertEqual(await page.locator('#confirm-variants-tbody tr:nth-child(6) input[data-col="price"]').input_value(), "55.00")
                    # Submit confirmed variants -> modal closes & Stage 2 publishes directly to AK
                    await page.locator("#btn-confirm-variants-submit").click()
                    await page.locator('a[href="https://web.akdropshipping.com/akproducts/889901"]').first.wait_for(state="visible", timeout=6000)
                    cv_row_txt = await page.locator("#tasks-tbody tr").first.inner_text()
                    self.assertIn("$55.00", cv_row_txt)
                    self.assertIn("450~2500g", cv_row_txt)
                    # Switch back to auto_source for subsequent cancel test
                    await page.locator('input[name="quote_mode"][value="auto_source"]').check()
                    await page.locator("#weight-val").fill("680")

                    await page.locator("#source-urls").fill("https://detail.1688.com/offer/slow-ui-cancel.html")
                    await page.locator("#btn-submit-manual").click()
                    cancel_btn = page.locator('#tasks-tbody button:has-text("取消")').first
                    await cancel_btn.wait_for(state="visible", timeout=5000)
                    await cancel_btn.click()
                    await page.locator('#tasks-tbody .status-CANCELLED:has-text("已取消")').first.wait_for(state="visible", timeout=5000)

                    # Verify single-task archive, 已归档 tab view, restore (还原), and batch archive (归档已上架)
                    before_arch_rows = await page.locator("#tasks-tbody tr").count()
                    await page.locator('#tasks-tbody button:has-text("归档")').first.click()
                    await asyncio.sleep(0.35)
                    self.assertEqual(await page.locator("#tasks-tbody tr").count(), before_arch_rows - 1)
                    self.assertIn("已归档 (1)", await page.locator("#filter-chip-archived").inner_text())
                    await page.locator("#filter-chip-archived").click()
                    await asyncio.sleep(0.2)
                    self.assertEqual(await page.locator("#tasks-tbody tr").count(), 1)
                    await page.locator('#tasks-tbody button:has-text("还原")').first.click()
                    await asyncio.sleep(0.35)
                    await page.locator('.filter-chip[data-status="ALL"]').click()
                    await asyncio.sleep(0.2)
                    self.assertEqual(await page.locator("#tasks-tbody tr").count(), before_arch_rows)
                    # Batch archive all completed tasks via two-click inline confirm
                    arch_batch_btn = page.locator("#btn-archive-completed")
                    await arch_batch_btn.wait_for(state="visible", timeout=3000)
                    await arch_batch_btn.click()
                    self.assertIn("确认归档", await arch_batch_btn.inner_text())
                    await arch_batch_btn.click()
                    await asyncio.sleep(0.4)
                    self.assertTrue(await arch_batch_btn.is_hidden())
                    self.assertIn("已归档 (", await page.locator("#filter-chip-archived").inner_text())

                    await browser.close()
                await runner.cleanup()

                self.assertEqual(console_errors, [], f"Browser console errors: {console_errors}")
                self.assertEqual(page_errors, [], f"Browser page errors: {page_errors}")

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main(verbosity=2)
