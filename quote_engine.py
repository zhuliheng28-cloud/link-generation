"""
Quote Calculation, Excel/CSV Parsing, and Export Engine
Matches 《新报价表20230504(3).xlsm》 VBA macro `Sub js()` bit-for-bit.
"""

from __future__ import annotations

import csv
import io
import math
import os
import re
import zipfile
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional, Tuple

import defusedxml
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side

# Harden stdlib XML parsers before openpyxl touches any uploaded workbook XML.
defusedxml.defuse_stdlib()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TEMPLATE_PATH = os.path.join(BASE_DIR, "templates", "新报价表20230504(3).xlsm")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_UNZIPPED_BYTES = 50 * 1024 * 1024  # 50 MB zip-bomb ceiling
ALLOWED_UPLOAD_EXTENSIONS = {".xlsm", ".xlsx", ".csv"}

COUNTRY_ALIASES = {
    "brazil": "巴西",
    "br": "巴西",
    "巴西": "巴西",
}


@dataclass
class QuoteRow:
    quote_usd: float
    freight_cny: float
    profit_cny: float
    channel: str
    logistics_attr: str
    total_cost_cny: float
    weight_tier: str
    country: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "quote_usd": round(self.quote_usd, 2),
            "quote_usd_exact": self.quote_usd,
            "freight_cny": round(self.freight_cny, 2),
            "freight_cny_exact": self.freight_cny,
            "profit_cny": round(self.profit_cny, 2),
            "profit_cny_exact": self.profit_cny,
            "channel": self.channel,
            "logistics_attr": self.logistics_attr,
            "total_cost_cny": round(self.total_cost_cny, 2),
            "weight_tier": self.weight_tier,
            "country": self.country,
        }


def validate_zip_safety(file_bytes: bytes) -> None:
    """Validate uploaded OOXML (.xlsx/.xlsm) archive against path traversal, zip bombs, and DTD/XXE."""
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError(f"上传文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 限制")

    bio = io.BytesIO(file_bytes)
    if not zipfile.is_zipfile(bio):
        raise ValueError("无效的 Excel 文件格式（非有效 OOXML/ZIP 容器）")

    bio.seek(0)
    total_size = 0
    with zipfile.ZipFile(bio, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise ValueError("检测到不安全的压缩包路径")
            total_size += info.file_size
            if total_size > MAX_UNZIPPED_BYTES:
                raise ValueError("Excel 解压体积异常过大，已被安全策略拦截")
            lower = name.lower()
            if lower.endswith(".xml") or lower.endswith(".rels") or lower.endswith(".vml"):
                raw = zf.read(info.filename)
                head = raw[:4096].upper()
                if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
                    raise ValueError("检测到禁止的 XML DTD/ENTITY 声明，已被安全策略拦截")


def decode_csv_bytes(file_bytes: bytes) -> str:
    """Decode CSV bytes safely across UTF-8 BOM, UTF-8, GB18030/GBK (Windows Excel ANSI), UTF-16."""
    if len(file_bytes) > MAX_UPLOAD_BYTES:
        raise ValueError(f"CSV 文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)}MB 限制")
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk", "utf-16"):
        try:
            return file_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("无法识别 CSV 文件编码，请使用 UTF-8 或 GBK 编码保存后重试")


def normalize_country(country: Optional[str]) -> str:
    c = (country or "巴西").strip()
    if not c:
        return "巴西"
    return COUNTRY_ALIASES.get(c.lower(), c)


def _parse_tier_bounds(tier_text: str) -> Optional[Tuple[float, float]]:
    txt = str(tier_text).strip()
    if "~" not in txt:
        return None
    parts = txt.split("~", 1)
    m_low = re.search(r"(\d+(?:\.\d+)?)", parts[0])
    m_high = re.search(r"(\d+(?:\.\d+)?)", parts[1])
    if not m_low or not m_high:
        return None
    return float(m_low.group(1)), float(m_high.group(1))


def load_rate_table(template_path: str = DEFAULT_TEMPLATE_PATH) -> Dict[str, Any]:
    """
    Parse the logistics rate blocks starting at Row 36 of Sheet1 in 《新报价表20230504(3).xlsm》.
    Preserves the exact block structure expected by VBA `Sub js()`.
    """
    if not os.path.exists(template_path):
        raise FileNotFoundError(f"找不到报价表模板: {template_path}")

    wb = openpyxl.load_workbook(template_path, data_only=True, read_only=True)
    try:
        ws = wb["Sheet1"] if "Sheet1" in wb.sheetnames else wb.active
        all_rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    def cell(r1: int, c1: int) -> Any:
        if r1 - 1 < len(all_rows) and c1 - 1 < len(all_rows[r1 - 1]):
            return all_rows[r1 - 1][c1 - 1]
        return None

    defaults = {
        "country": str(cell(3, 1) or "巴西").strip(),
        "exchange_rate": float(cell(3, 2) or 6.66),
        "margin_pct": float(cell(3, 3) or 20.0),
        "sample_cost_cny": float(cell(3, 4) or 65.0),
        "sample_weight_kg": float(cell(3, 5) or 0.68),
    }

    # Extract rows starting at Row 36 (1-based)
    arr = [list(r) for r in all_rows[35:]]
    blocks: List[Dict[str, Any]] = []
    countries_set = set()
    channels_set = set()
    max_weight_g = 0.0

    t = 0
    n = len(arr)
    while t < n:
        s = t
        y = n - 1
        found_end = False
        for j in range(t, n):
            e_val = arr[j][4] if len(arr[j]) > 4 else None
            if e_val is None or str(e_val).strip() == "" or j == n - 1:
                y = j
                t = j + 2
                found_end = True
                break
        if not found_end:
            break

        if s + 1 >= n:
            break

        tier_row = arr[s + 1]
        tiers: List[Dict[str, Any]] = []
        col_idx = 4
        while col_idx < len(tier_row):
            rng_txt = tier_row[col_idx]
            if rng_txt is not None and str(rng_txt).strip() != "":
                bounds = _parse_tier_bounds(str(rng_txt))
                if bounds:
                    m1, m2 = bounds
                    max_weight_g = max(max_weight_g, m2)
                    tiers.append({
                        "col_idx": col_idx,
                        "label": str(rng_txt).strip(),
                        "min_g": m1,
                        "max_g": m2,
                    })
            col_idx += 2

        rows_data: List[Dict[str, Any]] = []
        for f in range(s + 2, min(y + 1, n)):
            row_vals = arr[f]
            if len(row_vals) < 6:
                continue
            attr = str(row_vals[0] or "").strip()
            channel = str(row_vals[1] or "").strip()
            country_en = str(row_vals[2] or "").strip()
            country_zh = str(row_vals[3] or "").strip()
            if not channel or not country_zh:
                continue
            countries_set.add(country_zh)
            channels_set.add(channel)
            fees = {}
            for tier in tiers:
                ci = tier["col_idx"]
                if ci + 1 < len(row_vals) and row_vals[ci] is not None and row_vals[ci + 1] is not None:
                    fees[tier["label"]] = (float(row_vals[ci]), float(row_vals[ci + 1]))
            rows_data.append({
                "attr": attr,
                "channel": channel,
                "country_en": country_en,
                "country_zh": country_zh,
                "fees": fees,
            })

        if tiers and rows_data:
            blocks.append({"tiers": tiers, "rows": rows_data})

    return {
        "defaults": defaults,
        "blocks": blocks,
        "countries": sorted(countries_set) or ["巴西"],
        "channels": sorted(channels_set),
        "max_weight_g": max_weight_g or 2000.0,
    }


def _match_tier(tiers: List[Dict[str, Any]], weight_g: float) -> Optional[Dict[str, Any]]:
    # 1. Exact VBA range check: min_g <= weight_g <= max_g
    for tier in tiers:
        if tier["min_g"] <= weight_g <= tier["max_g"]:
            return tier
    # 2. Handle fractional grams in integer boundary gaps (e.g. 200.5g between 0~200g and 201~300g)
    sorted_tiers = sorted(tiers, key=lambda x: x["max_g"])
    prev_max = 0.0
    for tier in sorted_tiers:
        if prev_max < weight_g <= tier["max_g"]:
            return tier
        prev_max = tier["max_g"]
    return None


def _pick_recommended(rows: List[QuoteRow], preference: str) -> Tuple[QuoteRow, bool]:
    pref = (preference or "Aliexpress 普货").strip()
    if not rows:
        raise ValueError("未匹配到任何物流渠道")

    pref_low = re.sub(r"\s+", "", pref.lower())
    if pref_low in ("aliexpress普货", "ali普货", "速卖通普货"):
        cand = [r for r in rows if r.channel.strip().lower() == "aliexpress 普货"]
        if cand:
            return cand[0], False
        cand2 = [r for r in rows if "aliexpress" in r.channel.lower() and "普货" in r.channel.lower()]
        if cand2:
            return cand2[0], False

    if pref in ("全场最低", "最低", "lowest", "cheapest"):
        return rows[0], False

    if pref in ("普货最低", "普货", "general"):
        cand = [r for r in rows if "普货" in r.logistics_attr]
        if cand:
            return cand[0], False
        return rows[0], True

    if pref in ("带电最低", "带电", "电池", "battery"):
        cand = [r for r in rows if "带电" in r.logistics_attr or "电池" in r.logistics_attr]
        if cand:
            return cand[0], False
        return rows[0], True

    if pref in ("特货最低", "特货", "special"):
        cand = [r for r in rows if "特货" in r.logistics_attr]
        if cand:
            return cand[0], False
        return rows[0], True

    # Specific channel match
    target_name = pref[3:].strip() if pref.startswith("线路:") else pref
    for r in rows:
        if r.channel.lower() == target_name.lower():
            return r, False
    for r in rows:
        if target_name.lower() in r.channel.lower():
            return r, False
    return rows[0], True


def calculate_quote(
    cost_cny: float,
    weight_value: float,
    weight_unit: str = "g",
    exchange_rate: float = 6.66,
    margin_pct: float = 20.0,
    country: str = "巴西",
    preference: str = "Aliexpress 普货",
    template_path: str = DEFAULT_TEMPLATE_PATH,
) -> Dict[str, Any]:
    """
    Calculate quotes across all matching logistics channels using the exact 《新报价表20230504(3).xlsm》 formula:
      freight_cny = fee_per_kg * weight_kg + reg_fee
      quote_usd   = (freight_cny + cost_cny) / 0.95 / ((100 - margin_pct) / 100) / exchange_rate
      profit_cny  = quote_usd * 0.95 * exchange_rate - cost_cny - freight_cny
    """
    cost_cny = float(cost_cny)
    weight_value = float(weight_value)
    exchange_rate = float(exchange_rate)
    margin_pct = float(margin_pct)

    if not all(math.isfinite(x) for x in (cost_cny, weight_value, exchange_rate, margin_pct)):
        raise ValueError("成本、重量、汇率和利润率必须是有效有限数字")
    if cost_cny < 0:
        raise ValueError("产品成本不能为负数")
    if weight_value <= 0:
        raise ValueError("产品克重/重量必须大于 0")
    if exchange_rate <= 0:
        raise ValueError("汇率必须大于 0")
    if not (0 <= margin_pct < 100):
        raise ValueError("利润率必须在 0% ~ 99.99% 之间")

    unit = (weight_unit or "g").strip().lower()
    if unit in ("kg", "千克", "公斤"):
        weight_kg = weight_value
        weight_g = weight_value * 1000.0
    else:
        weight_g = weight_value
        weight_kg = weight_value / 1000.0

    table = load_rate_table(template_path)
    norm_country = normalize_country(country)
    if norm_country not in table["countries"]:
        raise ValueError(f"报价表暂不支持国家 '{country}'（支持: {', '.join(table['countries'])}）")

    max_g = table["max_weight_g"]
    if weight_g > max_g:
        raise ValueError(f"产品重量 {weight_g:.1f}g 超出报价表上限 {max_g:.0f}g（{max_g/1000:.1f}kg），请直接填写报价或调低重量")

    matched: List[QuoteRow] = []
    for block in table["blocks"]:
        tier = _match_tier(block["tiers"], weight_g)
        if not tier:
            continue
        for row in block["rows"]:
            if row["country_zh"] != norm_country and row["country_en"].lower() != norm_country.lower():
                continue
            fee_pair = row["fees"].get(tier["label"])
            if not fee_pair:
                continue
            fee_per_kg, reg_fee = fee_pair
            freight_cny = fee_per_kg * weight_kg + reg_fee
            quote_usd = (freight_cny + cost_cny) / 0.95 / ((100.0 - margin_pct) / 100.0) / exchange_rate
            profit_cny = quote_usd * 0.95 * exchange_rate - cost_cny - freight_cny
            matched.append(
                QuoteRow(
                    quote_usd=quote_usd,
                    freight_cny=freight_cny,
                    profit_cny=profit_cny,
                    channel=row["channel"],
                    logistics_attr=row["attr"],
                    total_cost_cny=cost_cny + freight_cny,
                    weight_tier=tier["label"],
                    country=norm_country,
                )
            )

    if not matched:
        raise ValueError(f"未找到 {norm_country} 在 {weight_g:.1f}g 区间内的匹配物流报价")

    # Sort identically to VBA `Sub js()`: ascending by freight_cny, then logistics_attr
    matched.sort(key=lambda r: (r.freight_cny, r.logistics_attr))

    recommended, fallback_used = _pick_recommended(matched, preference)

    return {
        "input": {
            "country": norm_country,
            "exchange_rate": exchange_rate,
            "margin_pct": margin_pct,
            "cost_cny": cost_cny,
            "weight_g": round(weight_g, 2),
            "weight_kg": round(weight_kg, 4),
            "preference": preference,
        },
        "recommended": recommended.to_dict(),
        "fallback_used": fallback_used,
        "channels": [r.to_dict() for r in matched],
    }


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    s = str(val).strip().replace("$", "").replace("￥", "").replace("¥", "").replace("%", "").replace(",", "")
    if not s:
        return None
    try:
        f = float(s)
        return f if math.isfinite(f) else None
    except ValueError:
        return None


_HTTP_URL_RE = re.compile(r"https?://[^\s<>\"'\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+")
_HYPERLINK_FORMULA_RE = re.compile(r'^\s*=\s*HYPERLINK\s*\(\s*"(https?://[^"]+)"', re.IGNORECASE)


def _extract_http_url_from_text(val: Any) -> str:
    if not val:
        return ""
    s = str(val).strip()
    m_hl = _HYPERLINK_FORMULA_RE.match(s)
    if m_hl:
        return m_hl.group(1).strip()
    m = _HTTP_URL_RE.search(s)
    if not m:
        return ""
    url = m.group(0).rstrip(",;")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1]
    return url


def _is_valid_http_url(val: Any) -> bool:
    return bool(_extract_http_url_from_text(val))


def _extract_first_url_from_sheet(
    rows: List[Tuple[Any, ...]],
    hyperlinks_map: Optional[Dict[Tuple[int, int], str]] = None,
) -> str:
    for r_idx, r in enumerate(rows[:35]):
        for c_idx, cell_val in enumerate(r):
            found = _extract_http_url_from_text(cell_val)
            if found:
                return found
            if hyperlinks_map and (r_idx, c_idx) in hyperlinks_map:
                found_hl = _extract_http_url_from_text(hyperlinks_map[(r_idx, c_idx)])
                if found_hl:
                    return found_hl
    if hyperlinks_map:
        for (_r_idx, _c_idx), target in sorted(hyperlinks_map.items()):
            found_hl = _extract_http_url_from_text(target)
            if found_hl:
                return found_hl
    return ""


def _read_excel_formula_hyperlinks(file_bytes: bytes, max_r: int, max_c: int) -> Dict[Tuple[int, int], str]:
    """Read =HYPERLINK("https://...", "...") formula targets using data_only=False."""
    found: Dict[Tuple[int, int], str] = {}
    wb_f = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=False, read_only=True)
    try:
        ws_f = wb_f["Sheet1"] if "Sheet1" in wb_f.sheetnames else wb_f.active
        for r_idx, row_vals in enumerate(ws_f.iter_rows(max_row=max_r, max_col=max_c, values_only=True)):
            for c_idx, val in enumerate(row_vals):
                if isinstance(val, str) and "HYPERLINK" in val.upper():
                    m_hl = _HYPERLINK_FORMULA_RE.match(val.strip())
                    if m_hl:
                        found[(r_idx, c_idx)] = m_hl.group(1).strip()
    finally:
        wb_f.close()
    return found


def _parse_single_template_sheet(
    rows: List[Tuple[Any, ...]],
    fallback_url: str = "",
    preference: str = "Aliexpress 普货",
    shipping_template: str = "普货 包邮",
    category: str = "自动判断",
    hyperlinks_map: Optional[Dict[Tuple[int, int], str]] = None,
) -> List[Dict[str, Any]]:
    """Parse uploaded 《新报价表20230504(3).xlsm》 single-product quote sheet."""
    def cell(r1: int, c1: int) -> Any:
        if r1 - 1 < len(rows) and c1 - 1 < len(rows[r1 - 1]):
            return rows[r1 - 1][c1 - 1]
        return None

    country = str(cell(3, 1) or "巴西").strip()
    raw_rate = _to_float(cell(3, 2))
    exchange_rate = raw_rate if (raw_rate is not None and raw_rate > 0) else 6.66
    margin_pct = _to_float(cell(3, 3))
    if margin_pct is None:
        margin_pct = 20.0
    cost_cny = _to_float(cell(3, 4))
    raw_weight = _to_float(cell(3, 5))
    pre_quote_usd = _to_float(cell(3, 6))
    pre_freight_cny = _to_float(cell(3, 7))
    pre_profit_cny = _to_float(cell(3, 8))
    pre_channel = str(cell(3, 9) or "").strip()
    pre_attr = str(cell(3, 10) or "").strip()

    found_url = (fallback_url or "").strip() or _extract_first_url_from_sheet(rows, hyperlinks_map=hyperlinks_map)
    pref_val = (preference or "Aliexpress 普货").strip() or "Aliexpress 普货"
    ship_val = (shipping_template or "普货 包邮").strip() or "普货 包邮"
    cat_val = (category or "自动判断").strip() or "自动判断"

    item: Dict[str, Any] = {
        "row_index": 3,
        "url": found_url,
        "country": normalize_country(country),
        "exchange_rate": exchange_rate,
        "margin_pct": margin_pct,
        "cost_cny": cost_cny,
        "weight_g": None,
        "weight_kg": None,
        "preference": pref_val,
        "shipping_template": ship_val,
        "category": cat_val,
        "note": "来自报价表模板(A3:J3)",
        "quote_source": "manual",
        "warnings": [],
    }

    if raw_weight is not None and raw_weight > 0:
        # In 《新报价表20230504(3).xlsm》, E3 is in kg (max tier 2000g = 2.0kg).
        # Values >= 10 are unambiguously grams (e.g. 50g, 680g); 2.0 < val < 10 is ambiguous/over 2kg ceiling.
        if raw_weight >= 10.0:
            item["weight_g"] = round(raw_weight, 2)
            item["weight_kg"] = round(raw_weight / 1000.0, 4)
            item["warnings"].append(f"检测到 E3={raw_weight:g} >= 10，已自动按克 ({raw_weight:g}g) 计算")
        elif raw_weight > 2.0:
            raise ValueError(f"表格 E3 重量 {raw_weight:g}kg 超过报价表 2.0kg (2000g) 上限；若表示克重请直接大于等于 10g 或使用平台算价")
        else:
            item["weight_kg"] = round(raw_weight, 4)
            item["weight_g"] = round(raw_weight * 1000.0, 2)

    if cost_cny is not None and item["weight_g"] is not None:
        calc = calculate_quote(
            cost_cny=cost_cny,
            weight_value=item["weight_g"],
            weight_unit="g",
            exchange_rate=exchange_rate,
            margin_pct=margin_pct,
            country=item["country"],
            preference=pref_val,
        )
        rec = calc["recommended"]
        item["channels"] = calc["channels"]

        # Check whether uploaded F3 matches the template's default cached sample (legacy 6.8 or current 6.66)
        inputs_match_template_defaults = (
            item["country"] == "巴西"
            and (abs(exchange_rate - 6.66) < 1e-6 or abs(exchange_rate - 6.8) < 1e-6)
            and abs(margin_pct - 20.0) < 1e-6
            and abs(cost_cny - 65.0) < 1e-6
            and abs(item["weight_kg"] - 0.68) < 1e-4
        )
        is_stale_template_sample = (
            pre_quote_usd is not None
            and (abs(pre_quote_usd - 28.84463410779199) < 0.01 or abs(pre_quote_usd - 28.25077399380805) < 0.01)
            and not inputs_match_template_defaults
        )

        # Check if uploaded sheet already has a valid matching or custom F3 quote
        if pre_quote_usd is not None and pre_quote_usd > 0 and not is_stale_template_sample:
            matched_channel = next(
                (ch for ch in calc["channels"] if abs(ch["quote_usd_exact"] - pre_quote_usd) < 0.02),
                None,
            )
            if matched_channel and pref_val == "普货最低":
                item["quote_usd"] = round(pre_quote_usd, 2)
                item["freight_cny"] = matched_channel["freight_cny"]
                item["profit_cny"] = matched_channel["profit_cny"]
                item["channel"] = pre_channel or matched_channel["channel"]
                item["logistics_attr"] = pre_attr or matched_channel["logistics_attr"]
                item["quote_source"] = "excel_precalculated"
            elif matched_channel and matched_channel["channel"] == rec["channel"]:
                item["quote_usd"] = round(pre_quote_usd, 2)
                item["freight_cny"] = matched_channel["freight_cny"]
                item["profit_cny"] = matched_channel["profit_cny"]
                item["channel"] = pre_channel or matched_channel["channel"]
                item["logistics_attr"] = pre_attr or matched_channel["logistics_attr"]
                item["quote_source"] = "excel_precalculated"
            elif inputs_match_template_defaults and not matched_channel:
                # Default sample workbook still caches 3CQ ($28.25) while default preference is Aliexpress 普货
                item["quote_usd"] = rec["quote_usd"]
                item["freight_cny"] = rec["freight_cny"]
                item["profit_cny"] = rec["profit_cny"]
                item["channel"] = rec["channel"]
                item["logistics_attr"] = rec["logistics_attr"]
                item["quote_source"] = "auto_calculated"
            elif matched_channel:
                # User explicitly requested another preference (e.g. Aliexpress 普货 or 带电最低) while F3 holds cheapest overall
                item["quote_usd"] = rec["quote_usd"]
                item["freight_cny"] = rec["freight_cny"]
                item["profit_cny"] = rec["profit_cny"]
                item["channel"] = rec["channel"]
                item["logistics_attr"] = rec["logistics_attr"]
                item["quote_source"] = "auto_calculated"
            else:
                # Deliberate custom override in F3
                item["quote_usd"] = round(pre_quote_usd, 2)
                item["freight_cny"] = round(pre_freight_cny, 2) if pre_freight_cny is not None else rec["freight_cny"]
                item["profit_cny"] = round(pre_profit_cny, 2) if pre_profit_cny is not None else rec["profit_cny"]
                item["channel"] = pre_channel or rec["channel"]
                item["logistics_attr"] = pre_attr or rec["logistics_attr"]
                item["quote_source"] = "excel_precalculated"
        else:
            item["quote_usd"] = rec["quote_usd"]
            item["freight_cny"] = rec["freight_cny"]
            item["profit_cny"] = rec["profit_cny"]
            item["channel"] = rec["channel"]
            item["logistics_attr"] = rec["logistics_attr"]
            item["quote_source"] = "auto_recalculated" if is_stale_template_sample else "auto_calculated"
            if is_stale_template_sample:
                item["warnings"].append("检测到表格 F3 仍为示例旧值，已根据最新参数自动重算报价")
    elif pre_quote_usd is not None and pre_quote_usd > 0:
        item["quote_usd"] = round(pre_quote_usd, 2)
        item["freight_cny"] = round(pre_freight_cny, 2) if pre_freight_cny is not None else None
        item["profit_cny"] = round(pre_profit_cny, 2) if pre_profit_cny is not None else None
        item["channel"] = pre_channel or "手工报价"
        item["logistics_attr"] = pre_attr or "普货"
        item["quote_source"] = "excel_precalculated"
    else:
        raise ValueError("报价表缺少有效成本/克重或报价($)")

    return [item]


def _normalize_header(h: str) -> str:
    return (
        str(h or "")
        .strip()
        .lower()
        .replace("（", "(")
        .replace("）", ")")
        .replace("＄", "$")
        .replace("％", "%")
        .replace(" ", "")
    )


def _match_column_index(
    headers: List[str],
    aliases: List[str],
    exclude_substrings: Optional[List[str]] = None,
) -> Optional[int]:
    norm_headers = [_normalize_header(h) for h in headers]
    norm_aliases = [_normalize_header(a) for a in aliases]
    norm_excludes = [_normalize_header(e) for e in (exclude_substrings or []) if e]

    def _is_excluded(h_norm: str) -> bool:
        return any(ex in h_norm for ex in norm_excludes)

    for alias in norm_aliases:
        for idx, h_norm in enumerate(norm_headers):
            if h_norm == alias and not _is_excluded(h_norm):
                return idx
    for alias in norm_aliases:
        if not alias:
            continue
        for idx, h_norm in enumerate(norm_headers):
            if alias in h_norm and not _is_excluded(h_norm):
                return idx
    return None


def _safe_sheet_text(val: Any) -> str:
    """Neutralize spreadsheet formula injection (=, +, -, @, tab, cr) on untrusted text cells."""
    s = str(val or "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _parse_tabular_rows(
    rows: List[Tuple[Any, ...]],
    fallback_url: str = "",
    default_preference: str = "Aliexpress 普货",
    default_shipping_template: str = "普货 包邮",
    default_category: str = "自动判断",
    hyperlinks_map: Optional[Dict[Tuple[int, int], str]] = None,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    if not rows:
        raise ValueError("上传的表格为空")

    is_exported_quote_sheet = (
        len(rows) > 0
        and len(rows[0]) > 0
        and str(rows[0][0] or "").strip() == "任务与AK刊登同步单"
    )

    # Find the most likely header row within first 5 rows (avoids matching 2-cell title banners)
    header_idx = 0
    best_score = (-1, -1)
    for i, r in enumerate(rows[:5]):
        non_empty = [str(c).strip() for c in r if c is not None and str(c).strip() != ""]
        if len(non_empty) < 2:
            continue
        cand_headers = [str(c or "").strip() for c in r]
        field_hits = sum(
            1
            for fn_idx in (
                _match_column_index(
                    cand_headers,
                    ["采集来源链接", "来源链接", "采集地址", "商品链接", "1688链接", "链接", "url", "link"],
                    exclude_substrings=[
                        "ak链接", "ak前台链接", "ak商品链接", "ak产品链接", "ak后台链接", "ak结果链接",
                        "ak_url", "ak_frontend_url", "ak_direct_url", "ak_link", "aklink",
                    ],
                ),
                _match_column_index(cand_headers, ["产品成本", "采购成本", "成本", "cost_cny", "cost"]),
                _match_column_index(cand_headers, ["直接报价($)", "报价($)", "报价$", "报价", "price", "quote_usd", "custom_price"]),
                _match_column_index(cand_headers, ["克重(g)", "重量(g)", "产品克重(g)", "重量(kg)", "克重(kg)", "产品克重(kg)", "产品克重", "克重", "重量", "weight"]),
                _match_column_index(cand_headers, ["国家", "country"]),
                _match_column_index(cand_headers, ["利润率(%)", "利润率", "margin_pct", "margin"]),
                _match_column_index(cand_headers, ["汇率", "exchange_rate", "rate"]),
            )
            if fn_idx is not None
        )
        score = (field_hits, len(non_empty))
        if score > best_score:
            best_score = score
            header_idx = i

    raw_headers = [str(c or "").strip() for c in rows[header_idx]]
    idx_url = _match_column_index(
        raw_headers,
        ["采集来源链接", "来源链接", "采集地址", "商品链接", "1688链接", "链接", "url", "link"],
        exclude_substrings=[
            "ak链接", "ak前台链接", "ak商品链接", "ak产品链接", "ak后台链接", "ak结果链接",
            "ak_url", "ak_frontend_url", "ak_direct_url", "ak_link", "aklink",
        ],
    )
    idx_cost = _match_column_index(raw_headers, ["产品成本", "采购成本", "成本", "cost_cny", "cost"])
    idx_weight_g = _match_column_index(raw_headers, ["克重(g)", "重量(g)", "产品克重(g)", "weight_g"])
    idx_weight_kg = _match_column_index(raw_headers, ["重量(kg)", "克重(kg)", "产品重量(kg)", "产品克重(kg)", "weight_kg"])
    idx_weight_any = _match_column_index(raw_headers, ["产品克重", "克重", "重量", "weight"])
    idx_quote = _match_column_index(raw_headers, ["直接报价($)", "报价($)", "报价$", "报价", "price", "quote_usd", "custom_price"])
    idx_margin = _match_column_index(raw_headers, ["利润率(%)", "利润率", "margin_pct", "margin"])
    idx_rate = _match_column_index(raw_headers, ["汇率", "exchange_rate", "rate"])
    idx_country = _match_column_index(raw_headers, ["国家", "country"])
    idx_pref = _match_column_index(raw_headers, ["物流偏好", "物流属性", "属性", "preference"])
    idx_channel = _match_column_index(raw_headers, ["物流线路", "渠道", "channel"])
    idx_ship_tpl = _match_column_index(raw_headers, ["运费模板", "shipping_template"])
    idx_cat = _match_column_index(raw_headers, ["商品分类", "分类", "category"])
    idx_note = _match_column_index(raw_headers, ["备注", "note", "remark"])

    if idx_url is None and idx_cost is None and idx_quote is None:
        raise ValueError("无法识别表格列头，请使用标准批量模板或《新报价表20230504(3).xlsm》")

    parsed: List[Dict[str, Any]] = []
    skipped_warnings: List[str] = []
    for offset, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue

        def get_cell(i: Optional[int]) -> Any:
            if i is not None and i < len(row):
                return row[i]
            return None

        raw_url_cell = get_cell(idx_url)
        extracted_cell_url = _extract_http_url_from_text(raw_url_cell)
        if not extracted_cell_url and idx_url is not None and hyperlinks_map:
            extracted_cell_url = _extract_http_url_from_text(hyperlinks_map.get((offset - 1, idx_url)))
        cost_val = _to_float(get_cell(idx_cost))

        # Skip secondary channel-comparison rows inside exported 报价单 workbooks
        if (
            is_exported_quote_sheet
            and not extracted_cell_url
            and not str(raw_url_cell or "").strip()
            and cost_val is None
            and get_cell(idx_country) is None
        ):
            continue

        url_val = extracted_cell_url or str(raw_url_cell or "").strip() or (fallback_url or "").strip()
        quote_val = _to_float(get_cell(idx_quote))
        margin_val = _to_float(get_cell(idx_margin))
        if margin_val is None:
            margin_val = 20.0
        raw_rate = _to_float(get_cell(idx_rate))
        rate_val = raw_rate if (raw_rate is not None and raw_rate > 0) else 6.66
        country_val = normalize_country(str(get_cell(idx_country) or "巴西"))
        pref_val = str(get_cell(idx_pref) or default_preference or "Aliexpress 普货").strip() or "Aliexpress 普货"
        ship_tpl = str(get_cell(idx_ship_tpl) or default_shipping_template or "普货 包邮").strip() or "普货 包邮"
        cat_val = str(get_cell(idx_cat) or default_category or "自动判断").strip() or "自动判断"
        note_val = str(get_cell(idx_note) or "").strip()

        weight_g = None
        weight_kg = None
        w_g = _to_float(get_cell(idx_weight_g))
        w_kg = _to_float(get_cell(idx_weight_kg))
        w_any = _to_float(get_cell(idx_weight_any))
        if w_g is not None and w_g > 0:
            weight_g = round(w_g, 2)
            weight_kg = round(w_g / 1000.0, 4)
        elif w_kg is not None and w_kg > 0:
            weight_kg = round(w_kg, 4)
            weight_g = round(w_kg * 1000.0, 2)
        elif w_any is not None and w_any > 0:
            hdr_txt = _normalize_header(raw_headers[idx_weight_any]) if idx_weight_any is not None else ""
            if "kg" in hdr_txt or "千克" in hdr_txt or (w_any <= 2.5 and "(g" not in hdr_txt):
                weight_kg = round(w_any, 4)
                weight_g = round(w_any * 1000.0, 2)
            else:
                weight_g = round(w_any, 2)
                weight_kg = round(w_any / 1000.0, 4)

        item: Dict[str, Any] = {
            "row_index": offset,
            "url": url_val,
            "country": country_val,
            "exchange_rate": rate_val,
            "margin_pct": margin_val,
            "cost_cny": cost_val,
            "weight_g": weight_g,
            "weight_kg": weight_kg,
            "preference": pref_val,
            "shipping_template": ship_tpl,
            "category": cat_val,
            "note": note_val,
            "warnings": [],
        }

        if quote_val is not None and quote_val > 0:
            raw_ch = str(get_cell(idx_channel) or "").strip()
            item["quote_usd"] = round(quote_val, 2)
            item["quote_source"] = "uploaded_quote"
            item["channel"] = raw_ch or "已算好报价"
            item["logistics_attr"] = pref_val
            if cost_val is not None and weight_g is not None:
                try:
                    calc = calculate_quote(
                        cost_cny=cost_val,
                        weight_value=weight_g,
                        weight_unit="g",
                        exchange_rate=rate_val,
                        margin_pct=margin_val,
                        country=country_val,
                        preference=pref_val,
                    )
                    item["channels"] = calc["channels"]
                    item["freight_cny"] = calc["recommended"]["freight_cny"]
                    item["profit_cny"] = round(quote_val * 0.95 * rate_val - cost_val - calc["recommended"]["freight_cny"], 2)
                except Exception:
                    pass
        elif cost_val is not None and weight_g is not None:
            calc = calculate_quote(
                cost_cny=cost_val,
                weight_value=weight_g,
                weight_unit="g",
                exchange_rate=rate_val,
                margin_pct=margin_val,
                country=country_val,
                preference=pref_val,
            )
            rec = calc["recommended"]
            item["quote_usd"] = rec["quote_usd"]
            item["freight_cny"] = rec["freight_cny"]
            item["profit_cny"] = rec["profit_cny"]
            item["channel"] = rec["channel"]
            item["logistics_attr"] = rec["logistics_attr"]
            item["channels"] = calc["channels"]
            item["quote_source"] = "auto_calculated"
        else:
            skipped_warnings.append(f"第 {offset} 行缺少有效报价($)或成本/克重，已跳过")
            continue

        parsed.append(item)

    if not parsed:
        raise ValueError("未从文件中解析到任何有效商品行" + (f"（{'; '.join(skipped_warnings)}）" if skipped_warnings else ""))
    return parsed, skipped_warnings


def parse_uploaded_file(
    filename: str,
    file_bytes: bytes,
    fallback_url: str = "",
    preference: str = "Aliexpress 普货",
    shipping_template: str = "普货 包邮",
    category: str = "自动判断",
) -> Dict[str, Any]:
    """Parse uploaded .xlsm / .xlsx / .csv quote or collection file."""
    safe_name = os.path.basename(filename or "upload.xlsx")
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise ValueError(f"不支持的文件类型 '{ext}'，仅支持 .xlsm / .xlsx / .csv")

    if ext == ".csv":
        text = decode_csv_bytes(file_bytes)
        reader = csv.reader(io.StringIO(text))
        rows = [tuple(r) for r in reader]
        items, warnings = _parse_tabular_rows(
            rows,
            fallback_url=fallback_url,
            default_preference=preference,
            default_shipping_template=shipping_template,
            default_category=category,
        )
        return {"filename": safe_name, "format": "csv_batch", "items": items, "warnings": warnings}

    validate_zip_safety(file_bytes)
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=False)
    rows: List[Tuple[Any, ...]] = []
    hyperlinks_map: Dict[Tuple[int, int], str] = {}
    try:
        ws = wb["Sheet1"] if "Sheet1" in wb.sheetnames else wb.active
        max_r = min(ws.max_row or 1, 10000)
        max_c = min(ws.max_column or 1, 100)
        for r_idx, row_cells in enumerate(ws.iter_rows(max_row=max_r, max_col=max_c)):
            row_vals = []
            for c_idx, cell in enumerate(row_cells):
                row_vals.append(cell.value)
                if cell.hyperlink and cell.hyperlink.target:
                    hyperlinks_map[(r_idx, c_idx)] = str(cell.hyperlink.target)
            rows.append(tuple(row_vals))
    finally:
        wb.close()

    # Check if this is the single-product 《新报价表20230504(3).xlsm》 template layout
    is_quote_template = (
        len(rows) >= 3
        and len(rows[1]) >= 6
        and str(rows[1][0] or "").strip() == "国家"
        and str(rows[1][3] or "").strip() == "产品成本"
        and str(rows[1][4] or "").strip() == "产品克重"
    )
    if is_quote_template:
        if not (fallback_url or "").strip() and not _extract_first_url_from_sheet(rows, hyperlinks_map=hyperlinks_map):
            hyperlinks_map.update(_read_excel_formula_hyperlinks(file_bytes, min(max_r, 35), max_c))
        items = _parse_single_template_sheet(
            rows,
            fallback_url=fallback_url,
            preference=preference,
            shipping_template=shipping_template,
            category=category,
            hyperlinks_map=hyperlinks_map,
        )
        warnings = []
        for it in items:
            warnings.extend(it.get("warnings") or [])
        return {"filename": safe_name, "format": "quote_template", "items": items, "warnings": warnings}

    items, warnings = _parse_tabular_rows(
        rows,
        fallback_url=fallback_url,
        default_preference=preference,
        default_shipping_template=shipping_template,
        default_category=category,
        hyperlinks_map=hyperlinks_map,
    )
    if any(not _is_valid_http_url(it.get("url")) for it in items):
        formula_links = _read_excel_formula_hyperlinks(file_bytes, max_r, max_c)
        if formula_links:
            hyperlinks_map.update(formula_links)
            items, warnings = _parse_tabular_rows(
                rows,
                fallback_url=fallback_url,
                default_preference=preference,
                default_shipping_template=shipping_template,
                default_category=category,
                hyperlinks_map=hyperlinks_map,
            )
    return {"filename": safe_name, "format": "excel_batch", "items": items, "warnings": warnings}


def build_task_quote_workbook(task: Dict[str, Any]) -> openpyxl.Workbook:
    """
    Create a clean, Excel-safe .xlsx quote workbook matching 《新报价表20230504(3)》 structure
    plus full task & AK link metadata so Mac & Windows open it with zero corruption.
    Row 3 always reflects the actual selected/submitted quote & channel.
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    header_fill = PatternFill(start_color="1D4ED8", end_color="1D4ED8", fill_type="solid")
    sub_fill = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
    bold_white = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    bold_dark = Font(name="Microsoft YaHei", size=10, bold=True, color="0F172A")
    regular = Font(name="Microsoft YaHei", size=10, color="0F172A")
    thin_border = Border(
        left=Side(style="thin", color="CBD5E1"),
        right=Side(style="thin", color="CBD5E1"),
        top=Side(style="thin", color="CBD5E1"),
        bottom=Side(style="thin", color="CBD5E1"),
    )

    ws["A1"] = "任务与AK刊登同步单"
    ws["A1"].font = Font(name="Microsoft YaHei", size=12, bold=True, color="1D4ED8")
    ws["G1"] = "自动计算（与《新报价表20230504(3)》一致）"
    ws["G1"].font = bold_dark

    headers = [
        "国家", "汇率", "利润率(%)", "产品成本(CNY)", "产品克重(kg)",
        "报价($)", "运费(CNY)", "利润(CNY)", "物流线路", "物流属性",
        "总费用(CNY)", "核算利润(CNY)", "任务编号", "主SKU", "AK链接", "采集来源链接"
    ]
    for c_idx, title in enumerate(headers, start=1):
        cell = ws.cell(2, c_idx, title)
        cell.fill = header_fill
        cell.font = bold_white
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = thin_border

    cost = task.get("cost_cny")
    weight_kg = task.get("weight_kg")
    weight_g = task.get("weight_g")
    if weight_kg is None and weight_g is not None:
        weight_kg = round(float(weight_g) / 1000.0, 4)
    rate = float(task.get("exchange_rate") or 6.66)
    margin = float(task.get("margin_pct") if task.get("margin_pct") is not None else 20.0)
    country = task.get("country") or "巴西"
    selected_channel = (task.get("channel") or "").strip()
    quote_source = (task.get("quote_source") or "").strip()

    channels_rows: List[Dict[str, Any]] = []
    if cost is not None and weight_kg is not None and float(weight_kg) > 0:
        try:
            calc = calculate_quote(
                cost_cny=float(cost),
                weight_value=float(weight_kg),
                weight_unit="kg",
                exchange_rate=rate,
                margin_pct=margin,
                country=country,
                preference=task.get("preference") or "Aliexpress 普货",
            )
            channels_rows = list(calc["channels"])
            rec = calc["recommended"]
            # Move the actually selected channel to Row 3 if auto-calculated
            if quote_source not in ("direct_quote", "uploaded_quote"):
                target_ch_name = selected_channel or rec["channel"]
                match_idx = next((i for i, c in enumerate(channels_rows) if c["channel"] == target_ch_name), None)
                if match_idx is not None and match_idx > 0:
                    chosen = channels_rows.pop(match_idx)
                    channels_rows.insert(0, chosen)
            elif task.get("quote_usd") is not None:
                channels_rows.insert(0, {
                    "quote_usd_exact": float(task["quote_usd"]),
                    "freight_cny_exact": float(task.get("freight_cny") if task.get("freight_cny") is not None else rec["freight_cny"]),
                    "profit_cny_exact": float(task.get("profit_cny") if task.get("profit_cny") is not None else (float(task["quote_usd"]) * 0.95 * rate - float(cost) - rec["freight_cny"])),
                    "channel": selected_channel or "直接报价",
                    "logistics_attr": task.get("logistics_attr") or "普货",
                })
        except Exception:
            channels_rows = []

    if not channels_rows:
        channels_rows = [{
            "quote_usd_exact": task.get("quote_usd") or 0.0,
            "freight_cny_exact": task.get("freight_cny") or 0.0,
            "profit_cny_exact": task.get("profit_cny") or 0.0,
            "channel": selected_channel or "直接报价",
            "logistics_attr": task.get("logistics_attr") or "普货",
        }]

    for idx, ch in enumerate(channels_rows):
        r = 3 + idx
        if idx == 0:
            ws.cell(r, 1, _safe_sheet_text(country))
            ws.cell(r, 2, rate)
            ws.cell(r, 3, margin)
            ws.cell(r, 4, float(cost) if cost is not None else None)
            ws.cell(r, 5, float(weight_kg) if weight_kg is not None else None)
            ws.cell(r, 13, _safe_sheet_text(task.get("task_id") or ""))
            ws.cell(r, 14, _safe_sheet_text(task.get("main_sku") or ""))
            ws.cell(r, 15, task.get("ak_frontend_url") or task.get("ak_direct_url") or "")
            ws.cell(r, 16, task.get("url") or "")

        ws.cell(r, 6, round(float(ch.get("quote_usd_exact") or ch.get("quote_usd") or 0.0), 4))
        ws.cell(r, 7, round(float(ch.get("freight_cny_exact") or ch.get("freight_cny") or 0.0), 4))
        ws.cell(r, 8, round(float(ch.get("profit_cny_exact") or ch.get("profit_cny") or 0.0), 4))
        ws.cell(r, 9, _safe_sheet_text(ch.get("channel") or ""))
        ws.cell(r, 10, _safe_sheet_text(ch.get("logistics_attr") or ""))
        if cost is not None:
            ws.cell(r, 11, f"=D$3+G{r}")
            ws.cell(r, 12, f"=F{r}*B$3*0.95-K{r}")
        else:
            ws.cell(r, 11, None)
            ws.cell(r, 12, None)

        for c in range(1, 17):
            c_obj = ws.cell(r, c)
            c_obj.font = regular
            c_obj.border = thin_border
            if idx == 0:
                c_obj.fill = sub_fill

    widths = [10, 8, 10, 14, 14, 12, 12, 12, 20, 12, 12, 14, 18, 14, 46, 50]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    return wb


def export_task_quote_xlsx(task: Dict[str, Any], output_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb = build_task_quote_workbook(task)
    wb.save(output_path)
    wb.close()
    return output_path


def export_task_quote_xlsx_bytes(task: Dict[str, Any]) -> bytes:
    wb = build_task_quote_workbook(task)
    bio = io.BytesIO()
    wb.save(bio)
    wb.close()
    return bio.getvalue()


def export_batch_results_xlsx(tasks: List[Dict[str, Any]], output_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "采集与AK上架结果汇总"

    headers = [
        "任务编号", "状态", "提交终端", "采集地址", "国家", "汇率", "利润率(%)",
        "产品成本(CNY)", "产品克重(g)", "产品重量(kg)", "报价($)", "运费(CNY)", "利润(CNY)",
        "物流线路", "物流属性", "主SKU", "英文标题", "AK商品ID", "AK前台链接", "更新时间"
    ]
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")

    for c_idx, h in enumerate(headers, start=1):
        cell = ws.cell(1, c_idx, h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for r_idx, t in enumerate(tasks, start=2):
        row_vals = [
            _safe_sheet_text(t.get("task_id")),
            _safe_sheet_text(t.get("status")),
            _safe_sheet_text(t.get("client_name")),
            t.get("url"),
            _safe_sheet_text(t.get("country")),
            t.get("exchange_rate"),
            t.get("margin_pct"),
            t.get("cost_cny"),
            t.get("weight_g"),
            t.get("weight_kg"),
            t.get("quote_usd"),
            t.get("freight_cny"),
            t.get("profit_cny"),
            _safe_sheet_text(t.get("channel")),
            _safe_sheet_text(t.get("logistics_attr")),
            _safe_sheet_text(t.get("main_sku")),
            _safe_sheet_text(t.get("translated_title")),
            _safe_sheet_text(t.get("ak_product_id")),
            t.get("ak_frontend_url") or t.get("ak_direct_url"),
            _safe_sheet_text(t.get("updated_at")),
        ]
        for c_idx, v in enumerate(row_vals, start=1):
            ws.cell(r_idx, c_idx, v)

    for i in range(1, len(headers) + 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = 18
    ws.column_dimensions["D"].width = 45
    ws.column_dimensions["Q"].width = 40
    ws.column_dimensions["S"].width = 45

    wb.save(output_path)
    wb.close()
    return output_path


def export_results_csv_utf8_bom(tasks: List[Dict[str, Any]]) -> bytes:
    """Export results as UTF-8 with BOM so Windows Excel opens Chinese with zero mojibake."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "任务编号", "状态", "提交终端", "采集地址", "产品成本(CNY)", "产品克重(g)",
        "利润率(%)", "汇率", "报价($)", "运费(CNY)", "利润(CNY)", "物流线路", "物流属性",
        "主SKU", "AK商品ID", "AK前台链接", "更新时间"
    ])
    for t in tasks:
        writer.writerow([
            _safe_sheet_text(t.get("task_id")),
            _safe_sheet_text(t.get("status")),
            _safe_sheet_text(t.get("client_name")),
            t.get("url") or "",
            t.get("cost_cny") if t.get("cost_cny") is not None else "",
            t.get("weight_g") if t.get("weight_g") is not None else "",
            t.get("margin_pct") if t.get("margin_pct") is not None else "",
            t.get("exchange_rate") if t.get("exchange_rate") is not None else "",
            t.get("quote_usd") if t.get("quote_usd") is not None else "",
            t.get("freight_cny") if t.get("freight_cny") is not None else "",
            t.get("profit_cny") if t.get("profit_cny") is not None else "",
            _safe_sheet_text(t.get("channel")),
            _safe_sheet_text(t.get("logistics_attr")),
            _safe_sheet_text(t.get("main_sku")),
            _safe_sheet_text(t.get("ak_product_id")),
            t.get("ak_frontend_url") or t.get("ak_direct_url") or "",
            _safe_sheet_text(t.get("updated_at")),
        ])
    return buf.getvalue().encode("utf-8-sig")


def generate_batch_template_csv_utf8_bom() -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "采集地址", "产品成本(CNY)", "克重(g)", "利润率(%)", "汇率", "国家",
        "物流偏好", "直接报价($)", "运费模板", "商品分类", "备注"
    ])
    writer.writerow([
        "https://detail.1688.com/offer/677369913977.html",
        "65", "680", "20", "6.66", "巴西", "Aliexpress 普货", "", "普货 包邮", "自动判断", "按克重和成本自动计算示例"
    ])
    writer.writerow([
        "https://detail.1688.com/offer/897028855732.html",
        "", "", "", "", "巴西", "Aliexpress 普货", "19.99", "普货 包邮", "自动判断", "直接填写已算好报价示例"
    ])
    return buf.getvalue().encode("utf-8-sig")


def generate_batch_template_xlsx_bytes() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "批量采集与算价上传模板"
    headers = [
        "采集地址", "产品成本(CNY)", "克重(g)", "利润率(%)", "汇率", "国家",
        "物流偏好", "直接报价($)", "运费模板", "商品分类", "备注"
    ]
    fill = PatternFill(start_color="1D4ED8", end_color="1D4ED8", fill_type="solid")
    font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    for idx, h in enumerate(headers, start=1):
        c = ws.cell(1, idx, h)
        c.fill = fill
        c.font = font
    ws.append([
        "https://detail.1688.com/offer/677369913977.html",
        65, 680, 20, 6.66, "巴西", "Aliexpress 普货", "", "普货 包邮", "自动判断", "留空直接报价则按成本和克重自动套用报价表"
    ])
    ws.append([
        "https://detail.1688.com/offer/897028855732.html",
        "", "", "", "", "巴西", "Aliexpress 普货", 19.99, "普货 包邮", "自动判断", "填写直接报价则直接使用该价格"
    ])
    ws.column_dimensions["A"].width = 48
    for col in ("B", "C", "D", "E", "F", "G", "H", "I", "J"):
        ws.column_dimensions[col].width = 16
    ws.column_dimensions["K"].width = 36
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()
