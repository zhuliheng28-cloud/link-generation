import asyncio
import html as _html
import json
import math
import os
import random
import re
import threading
import time
import unicodedata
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
    # 基础与高频跨境电商颜色（优先长词精确匹配）
    "深黑色": "Dark Black", "纯黑色": "Pure Black", "炭黑色": "Charcoal Black",
    "炭黑": "Charcoal Black", "纯黑": "Pure Black", "亮黑": "Glossy Black",
    "哑光黑": "Matte Black", "雾面黑": "Matte Black", "雅黑": "Matte Black", "磨砂黑": "Matte Black",
    "黑色": "Black", "黑": "Black",
    "米白色": "Off White", "米白": "Off White", "乳白色": "Cream White", "乳白": "Cream White",
    "奶白色": "Milk White", "奶白": "Milk White", "象牙白": "Ivory White", "象牙色": "Ivory",
    "纯白色": "Pure White", "纯白": "Pure White", "本白色": "Natural White", "本白": "Natural White",
    "漂白": "Bleached White", "珍珠白": "Pearl White", "月光白": "Moonlight White",
    "白色": "White", "白": "White",
    "深灰色": "Dark Grey", "深灰": "Dark Grey", "浅灰色": "Light Grey", "浅灰": "Light Grey",
    "炭灰色": "Charcoal Grey", "炭灰": "Charcoal Grey", "烟灰色": "Smoke Grey", "烟灰": "Smoke Grey",
    "麻灰色": "Heather Grey", "麻灰": "Heather Grey", "花灰": "Heather Grey",
    "银灰色": "Silver Grey", "银灰": "Silver Grey", "蓝灰色": "Blue Grey", "蓝灰": "Blue Grey",
    "高级灰": "Stone Grey", "水泥灰": "Cement Grey", "铅灰": "Lead Grey",
    "枪灰色": "Gun Grey", "枪灰": "Gun Grey", "枪黑色": "Gun Black", "枪黑": "Gun Black",
    "灰色": "Grey", "灰": "Grey",
    "藏青色": "Navy Blue", "藏青": "Navy Blue", "深藏青": "Dark Navy",
    "藏蓝色": "Navy Blue", "藏蓝": "Navy Blue", "海军蓝": "Navy Blue",
    "深蓝色": "Dark Blue", "深蓝": "Dark Blue", "浅蓝色": "Light Blue", "浅蓝": "Light Blue",
    "宝蓝色": "Royal Blue", "宝蓝": "Royal Blue", "天蓝色": "Sky Blue", "天蓝": "Sky Blue",
    "湖蓝色": "Lake Blue", "湖蓝": "Lake Blue", "孔雀蓝": "Peacock Blue",
    "雾霾蓝": "Haze Blue", "牛仔蓝": "Denim Blue", "复古蓝": "Vintage Blue",
    "水洗蓝": "Washed Blue", "冰蓝色": "Ice Blue", "冰蓝": "Ice Blue", "克莱因蓝": "Klein Blue",
    "钴蓝色": "Cobalt Blue", "湛蓝": "Azure Blue", "海蓝": "Ocean Blue", "灰蓝": "Grey Blue",
    "蓝色": "Blue", "蓝": "Blue",
    "酒红色": "Wine Red", "酒红": "Wine Red", "枣红色": "Maroon", "枣红": "Maroon",
    "砖红色": "Brick Red", "砖红": "Brick Red", "铁锈红": "Rust Red", "锈红": "Rust Red",
    "暗红色": "Dark Red", "暗红": "Dark Red", "深红色": "Dark Red", "深红": "Dark Red",
    "大红色": "Bright Red", "大红": "Bright Red", "正红色": "True Red", "正红": "True Red",
    "中国红": "Crimson Red", "玫红色": "Rose Red", "玫红": "Rose Red", "紫红": "Magenta",
    "西瓜红": "Watermelon Red", "珊瑚红": "Coral Red", "橘红色": "Orange Red", "橘红": "Orange Red",
    "树莓红": "Raspberry Red", "车厘子红": "Cherry Red", "樱桃红": "Cherry Red",
    "红色": "Red", "红": "Red",
    "军绿色": "Army Green", "军绿": "Army Green", "墨绿色": "Dark Green", "墨绿": "Dark Green",
    "深绿色": "Dark Green", "深绿": "Dark Green", "浅绿色": "Light Green", "浅绿": "Light Green",
    "橄榄绿": "Olive Green", "牛油果绿": "Avocado Green", "薄荷绿": "Mint Green",
    "抹茶绿": "Matcha Green", "草绿色": "Grass Green", "草绿": "Grass Green",
    "豆绿色": "Bean Green", "豆绿": "Bean Green", "果绿色": "Apple Green", "果绿": "Apple Green",
    "荧光绿": "Neon Green", "森林绿": "Forest Green", "松石绿": "Turquoise", "青绿色": "Teal",
    "祖母绿": "Emerald Green", "孔雀绿": "Peacock Green", "灰绿": "Sage Green", "鼠尾草绿": "Sage Green",
    "绿色": "Green", "绿": "Green", "青色": "Cyan", "青": "Cyan",
    "姜黄色": "Ginger Yellow", "姜黄": "Ginger Yellow", "鹅黄色": "Pale Yellow", "鹅黄": "Pale Yellow",
    "柠檬黄": "Lemon Yellow", "明黄色": "Bright Yellow", "明黄": "Bright Yellow",
    "浅黄色": "Light Yellow", "浅黄": "Light Yellow", "深黄色": "Dark Yellow", "深黄": "Dark Yellow",
    "土黄色": "Mustard Yellow", "土黄": "Mustard", "芥末黄": "Mustard Yellow",
    "奶黄色": "Butter Yellow", "奶油黄": "Butter Yellow", "荧光黄": "Neon Yellow",
    "黄色": "Yellow", "黄": "Yellow",
    "橙红色": "Orange Red", "橙黄色": "Orange Yellow",
    "橙色": "Orange", "橙": "Orange", "橘色": "Orange", "橘黄色": "Tangerine", "橘": "Orange",
    "脏橘色": "Burnt Orange", "南瓜色": "Pumpkin Orange", "珊瑚橘": "Coral Orange",
    "杏色": "Apricot", "浅杏色": "Light Apricot", "深杏色": "Dark Apricot", "杏": "Apricot",
    "米黄色": "Cream Yellow", "米色": "Beige", "米杏色": "Beige Apricot",
    "燕麦色": "Oatmeal", "燕麦": "Oatmeal", "奶茶色": "Milk Tea", "奶茶": "Milk Tea",
    "卡其色": "Khaki", "浅卡其色": "Light Khaki", "浅卡其": "Light Khaki",
    "深卡其色": "Dark Khaki", "深卡其": "Dark Khaki", "卡其": "Khaki",
    "驼色": "Camel", "浅驼色": "Light Camel", "深驼色": "Dark Camel",
    "焦糖色": "Caramel", "焦糖": "Caramel", "美拉德": "Caramel Brown",
    "深棕色": "Dark Brown", "深棕": "Dark Brown", "浅棕色": "Light Brown", "浅棕": "Light Brown",
    "红棕色": "Reddish Brown", "栗棕色": "Chestnut Brown", "栗色": "Chestnut",
    "棕色": "Brown", "棕": "Brown",
    "深咖啡色": "Dark Coffee", "深咖色": "Dark Coffee", "深咖": "Dark Coffee",
    "浅咖啡色": "Light Coffee", "浅咖色": "Light Coffee", "浅咖": "Light Coffee",
    "咖啡色": "Coffee", "咖啡": "Coffee", "咖色": "Coffee",
    "巧克力色": "Chocolate", "巧克力": "Chocolate", "可可色": "Cocoa", "可可": "Cocoa",
    "樱花粉": "Sakura Pink", "浅粉色": "Light Pink", "浅粉": "Light Pink",
    "深粉色": "Dark Pink", "深粉": "Dark Pink", "裸粉色": "Nude Pink", "裸粉": "Nude Pink",
    "藕粉色": "Dusty Pink", "藕粉": "Dusty Pink", "皮粉色": "Dusty Pink", "皮粉": "Dusty Pink",
    "豆沙粉": "Mauve Pink", "水蜜桃粉": "Peach Pink", "蜜桃粉": "Peach Pink", "桃粉色": "Peach Pink",
    "肉粉色": "Blush Pink", "芭比粉": "Hot Pink", "荧光粉": "Neon Pink", "粉红色": "Pink",
    "粉色": "Pink", "粉": "Pink", "肤色": "Nude", "裸色": "Nude", "肉色": "Nude",
    "香芋紫": "Taro Purple", "薰衣草紫": "Lavender", "淡紫色": "Lavender", "浅紫色": "Light Purple",
    "浅紫": "Light Purple", "深紫色": "Dark Purple", "深紫": "Dark Purple",
    "葡萄紫": "Grape Purple", "紫罗兰": "Violet", "丁香紫": "Lilac", "梅子色": "Plum",
    "紫色": "Purple", "紫": "Purple",
    "香槟金色": "Champagne Gold", "香槟金": "Champagne Gold", "香槟色": "Champagne", "香槟": "Champagne",
    "玫瑰金色": "Rose Gold", "玫瑰金": "Rose Gold", "古铜色": "Bronze", "青铜色": "Bronze",
    "古银色": "Antique Silver", "亮银色": "Bright Silver",
    "本色": "Silver", "银白色": "Silver White", "银色": "Silver", "银": "Silver",
    "金黄色": "Golden Yellow", "金色": "Gold", "金": "Gold",
    "白钢": "Silver Steel", "钛钢": "Titanium Steel", "钢色": "Steel", "钢": "Steel",
    "透明色": "Clear", "透明": "Clear", "磨砂透明": "Frosted Clear",
    "渐变色": "Gradient", "渐变": "Gradient", "彩色": "Colorful", "七彩": "Rainbow",
    "多色": "Multicolor", "混色": "Mixed Color", "拼色": "Colorblock", "撞色": "Contrast Color",
    "主图色": "As Shown", "主图款": "As Shown", "图片色": "As Shown", "同款色": "As Shown",
    "随机色": "Random Color", "颜色随机": "Random Color", "随机发": "Random", "随机": "Random",
    # 图案/纹理/工艺
    "豹纹": "Leopard", "斑马纹": "Zebra", "蛇纹": "Snakeskin", "鳄鱼纹": "Crocodile",
    "雾霾灰": "Haze Grey", "莫兰迪": "Morandi", "荷叶边": "Ruffle",
    "碎花": "Floral", "印花": "Print", "格纹": "Plaid", "格子": "Plaid", "棋盘格": "Checkerboard",
    "条纹": "Striped", "波点": "Polka Dot", "迷彩": "Camouflage", "扎染": "Tie-Dye",
    "刺绣": "Embroidered", "镂空": "Hollow Out", "蕾丝": "Lace", "网纱": "Mesh",
    "拼接": "Patchwork", "纯色": "Solid", "水洗": "Washed", "做旧": "Distressed", "破洞": "Ripped",
    "亮片": "Sequin", "闪钻": "Rhinestone", "满钻": "Full Diamond", "珍珠": "Pearl",
    # 宝石/材质
    "红宝石": "Red Gemstone", "蓝宝石": "Blue Gemstone", "绿宝石": "Green Gemstone",
    "黑宝石": "Black Gemstone", "宝石": "Gemstone", "锆石": "Zircon", "水晶": "Crystal",
    "304不锈钢": "304 Stainless", "不锈钢": "Stainless Steel", "硅胶": "Silicone",
    "液态硅胶": "Liquid Silicone", "铝合金": "Aluminum", "合金": "Alloy",
    "纯棉": "Cotton", "棉麻": "Cotton Linen", "亚麻": "Linen", "冰丝": "Ice Silk",
    "真丝": "Silk", "雪纺": "Chiffon", "牛仔": "Denim", "针织": "Knit", "毛绒": "Plush",
    "加绒加厚": "Fleece Thickened", "加绒": "Fleece Lined", "薄款": "Thin", "常规款": "Regular",
    "厚款": "Thick", "四季款": "All-Season", "春秋款": "Spring/Autumn", "夏季款": "Summer", "冬季款": "Winter",
    "皮革": "Leather", "真皮": "Genuine Leather", "磨砂": "Matte", "漆皮": "Patent Leather", "绒面": "Suede",
    # 款式与常见电商词
    "升级防滑款": "Upgraded Non-slip", "升级A款": "Upgraded A", "升级款": "Upgraded",
    "豪华防滑款": "Deluxe Non-slip", "豪华款": "Deluxe",
    "旗舰防滑款": "Flagship Non-slip", "经典防滑款": "Classic Non-slip", "经典款": "Classic",
    "基础款": "Basic", "标准款": "Standard", "加厚": "Thickened", "加大": "Large",
    "加长": "Extended", "加宽": "Widened", "加高双杆": "High Double Rod", "加高带挂钩": "High w/ Hooks",
    "沥水篮带杆": "Drain Basket w/ Rod", "沥水篮": "Drain Basket",
    "长袖": "Long Sleeve", "短袖": "Short Sleeve", "无袖": "Sleeveless",
    "长裤": "Long Pants", "短裤": "Shorts", "九分裤": "Cropped Pants", "七分裤": "Capri Pants",
    "高腰": "High Waist", "中腰": "Mid Waist", "低腰": "Low Waist",
    "宽松": "Loose", "修身": "Slim", "连帽": "Hooded", "圆领": "Crew Neck", "V领": "V-Neck",
    "单只": "1Pc", "单个": "1Pc", "单件": "1Pc", "一件": "1Pc", "一条": "1Pc",
    "一对": "1 Pair", "一双": "1 Pair", "两只": "2Pcs", "两件": "2Pcs", "三件": "3Pcs",
    "两件套": "2-Piece Set", "三件套": "3-Piece Set", "四件套": "4-Piece Set",
    "套装": "Set", "礼盒装": "Gift Box", "散装": "Bulk", "独立装": "Individual Pack",
    "方形": "Square", "圆形": "Round", "心形": "Heart", "复古": "Vintage", "时尚": "Fashion",
    "男士": "Men", "女士": "Women", "男款": "Men", "女款": "Women",
    "男": "Men", "女": "Women", "通用": "Universal", "男女同款": "Unisex",
    "均码": "One Size", "通码": "One Size", "大号": "L", "中号": "M", "小号": "S", "特大号": "XL",
    "大码": "Plus Size", "标准码": "Standard", "偏小一码": "Runs Small", "偏大一码": "Runs Large",
    "款": "Style", "色": "", "度": "D",
}

TRANSLATION_CACHE_PATH = os.path.join(BASE_DIR, "data", "translation_cache.json")
_TRANS_CACHE: Dict[str, str] = {}
_TRANS_CACHE_LOADED = False
_TRANS_CACHE_LOCK = threading.Lock()
_PROVIDER_COOLDOWN_UNTIL: Dict[str, float] = {}
_PROVIDER_FAIL_STREAK: Dict[str, int] = {}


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


_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_UPPER_KEEP_WORDS = {
    "XS", "S", "M", "L", "XL", "XXL", "XXXL", "2XL", "3XL", "4XL", "5XL", "6XL",
    "USB", "LED", "UV", "PU", "PVC", "ABS", "TPU", "PC", "HD", "RGB", "BT", "EU", "US", "UK",
}
_UNIT_LOWER_RE = re.compile(r"^(\d+(?:\.\d+)?(?:-\d+(?:\.\d+)?)?)(kg|cm|mm|ml|g|m|lb|oz)(\+?)$", re.IGNORECASE)


def _load_trans_cache_locked() -> None:
    global _TRANS_CACHE_LOADED
    if _TRANS_CACHE_LOADED:
        return
    _TRANS_CACHE_LOADED = True
    try:
        if os.path.isfile(TRANSLATION_CACHE_PATH):
            with open(TRANSLATION_CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(k, str) and isinstance(v, str) and v.strip() and not _HAS_CJK_RE.search(v):
                        _TRANS_CACHE.setdefault(k, v.strip())
    except Exception:
        pass


def _save_trans_cache_locked() -> None:
    try:
        os.makedirs(os.path.dirname(TRANSLATION_CACHE_PATH), exist_ok=True)
        tmp_path = f"{TRANSLATION_CACHE_PATH}.tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(_TRANS_CACHE, f, ensure_ascii=False, indent=2, sort_keys=True)
        os.replace(tmp_path, TRANSLATION_CACHE_PATH)
    except Exception:
        pass


def _cache_get(key: str) -> Optional[str]:
    with _TRANS_CACHE_LOCK:
        _load_trans_cache_locked()
        return _TRANS_CACHE.get(key)


def _cache_put_many(mapping: Dict[str, str]) -> None:
    if not mapping:
        return
    with _TRANS_CACHE_LOCK:
        _load_trans_cache_locked()
        changed = False
        for k, v in mapping.items():
            clean_v = str(v or "").strip()
            if k and clean_v and not _HAS_CJK_RE.search(clean_v):
                if _TRANS_CACHE.get(k) != clean_v:
                    _TRANS_CACHE[k] = clean_v
                    changed = True
        if changed:
            _save_trans_cache_locked()


def _provider_available(name: str) -> bool:
    return time.monotonic() >= _PROVIDER_COOLDOWN_UNTIL.get(name, 0.0)


def _provider_mark_ok(name: str) -> None:
    _PROVIDER_FAIL_STREAK[name] = 0


def _provider_mark_fail(name: str) -> None:
    streak = _PROVIDER_FAIL_STREAK.get(name, 0) + 1
    _PROVIDER_FAIL_STREAK[name] = streak
    if streak >= 3:
        _PROVIDER_COOLDOWN_UNTIL[name] = time.monotonic() + 60.0


def _smart_title_case(text: str) -> str:
    """Title-case translated English while preserving units (kg/cm/mm), size codes (XL/2XL), and SKU codes (YR1302)."""
    def _fix_tok(tok: str) -> str:
        if not tok:
            return tok
        m_u = _UNIT_LOWER_RE.match(tok)
        if m_u:
            return f"{m_u.group(1)}{m_u.group(2).lower()}{m_u.group(3)}"
        # Preserve parentheses/brackets wrapping a token, e.g. "(47.5-50kg)" or "(under"
        m_wrap = re.match(r"^([(\[]+)(.*?)([)\],;:]+)?$", tok)
        if m_wrap and (m_wrap.group(1) or m_wrap.group(3)):
            lead, core, trail = m_wrap.group(1) or "", m_wrap.group(2) or "", m_wrap.group(3) or ""
            return f"{lead}{_fix_tok(core)}{trail}"
        if tok.upper() in _UPPER_KEEP_WORDS:
            return tok.upper()
        # Preserve alphanumeric SKU/model tokens with digits & uppercase (e.g. YR1302, 3D, 304)
        if any(c.isdigit() for c in tok) and any(c.isupper() for c in tok):
            return tok
        if tok.lower() in ("w/", "and", "with", "of", "in", "for", "to"):
            return tok.lower()
        if "-" in tok and not re.match(r"^\d", tok):
            return "-".join(_fix_tok(p) for p in tok.split("-"))
        if tok[0].isalpha():
            return tok[0].upper() + tok[1:]
        return tok

    parts = re.split(r"(\s+)", text.strip())
    return "".join(_fix_tok(p) if not p.isspace() else " " for p in parts).strip()


def _clean_remote_translation(raw: str) -> str:
    txt = _html.unescape(str(raw or "")).strip()
    txt = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" -_,;.")
    if not txt or not re.search(r"[A-Za-z0-9]", txt):
        return ""
    return _smart_title_case(txt)


def _translate_batch_volcengine(texts: List[str]) -> Dict[str, str]:
    """Domestic Provider 1: ByteDance Volcengine (火山翻译) batch neural MT."""
    if not texts or not _provider_available("volcengine"):
        return {}
    out: Dict[str, str] = {}
    try:
        import requests
        resp = requests.post(
            "https://translate.volcengine.com/crx/translate/v1/",
            headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"},
            json={"source_language": "zh", "target_language": "en", "text": "\n".join(texts)},
            timeout=(4.0, 8.0),
        )
        if resp.status_code == 200:
            data = resp.json()
            tr = str(data.get("translation") or "")
            lines = [ln.strip() for ln in tr.splitlines()]
            if len(lines) == len(texts):
                for src, dst in zip(texts, lines):
                    cleaned = _clean_remote_translation(dst)
                    if cleaned:
                        out[src] = cleaned
                if out:
                    _provider_mark_ok("volcengine")
                    return out
        _provider_mark_fail("volcengine")
    except Exception:
        _provider_mark_fail("volcengine")
    return out


def _translate_batch_youdao_mobile(texts: List[str]) -> Dict[str, str]:
    """Domestic Provider 2: Youdao (有道翻译) batch neural MT."""
    if not texts or not _provider_available("youdao_m"):
        return {}
    out: Dict[str, str] = {}
    try:
        import requests
        resp = requests.post(
            "https://m.youdao.com/translate",
            headers={"User-Agent": "Mozilla/5.0"},
            data={"inputtext": "\n".join(texts), "type": "ZH_CN2EN"},
            timeout=(4.0, 8.0),
        )
        if resp.status_code == 200:
            m = re.search(r'<ul\s+id="translateResult"[^>]*>(.*?)</ul>', resp.text, re.S)
            if m:
                inner = re.sub(r"</?li[^>]*>", "\n", m.group(1))
                inner = re.sub(r"<[^>]+>", "", inner)
                lines = [ln.strip() for ln in inner.splitlines() if ln.strip()]
                if len(lines) == len(texts):
                    for src, dst in zip(texts, lines):
                        cleaned = _clean_remote_translation(dst)
                        if cleaned:
                            out[src] = cleaned
                    if out:
                        _provider_mark_ok("youdao_m")
                        return out
        _provider_mark_fail("youdao_m")
    except Exception:
        _provider_mark_fail("youdao_m")
    return out


def _translate_single_baidu_sug(text: str) -> str:
    """Domestic Provider 3: Baidu Fanyi dictionary suggest (百度词典)."""
    if not text or not _provider_available("baidu_sug"):
        return ""
    try:
        import requests
        resp = requests.post(
            "https://fanyi.baidu.com/sug",
            headers={"User-Agent": "Mozilla/5.0"},
            data={"kw": text},
            timeout=(3.0, 5.0),
        )
        if resp.status_code == 200:
            data = resp.json()
            for item in data.get("data") or []:
                if str(item.get("k") or "").strip() == text:
                    raw_v = str(item.get("v") or "").strip()
                    # Strip POS prefixes like 'n. ', 'adj. ' and pick primary English meaning
                    raw_v = re.sub(r"^(?:n|v|adj|adv|prep|conj)\.\s*", "", raw_v)
                    first_seg = re.split(r"[;；,，/]", raw_v)[0].strip()
                    cleaned = _clean_remote_translation(first_seg)
                    if cleaned:
                        _provider_mark_ok("baidu_sug")
                        return cleaned
        _provider_mark_fail("baidu_sug")
    except Exception:
        _provider_mark_fail("baidu_sug")
    return ""


def _translate_single_youdao_dict(text: str) -> str:
    """Domestic Provider 4: Youdao dictionary suggest (有道词典)."""
    if not text or not _provider_available("youdao_dict"):
        return ""
    try:
        import requests
        resp = requests.get(
            "https://dict.youdao.com/suggest",
            params={"q": text, "num": 3, "doctype": "json"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=(3.0, 5.0),
        )
        if resp.status_code == 200:
            entries = (resp.json().get("data") or {}).get("entries") or []
            for ent in entries:
                if str(ent.get("entry") or "").strip() == text:
                    raw_exp = str(ent.get("explain") or "").strip()
                    raw_exp = re.sub(r"^(?:n|v|adj|adv|prep|conj)\.\s*", "", raw_exp)
                    first_seg = re.split(r"[;；,，/]", raw_exp)[0].strip()
                    cleaned = _clean_remote_translation(first_seg)
                    if cleaned:
                        _provider_mark_ok("youdao_dict")
                        return cleaned
        _provider_mark_fail("youdao_dict")
    except Exception:
        _provider_mark_fail("youdao_dict")
    return ""


def _batch_remote_translate(texts: List[str]) -> Dict[str, str]:
    """Translate a list of Chinese option strings reliably via domestic providers (Volcengine -> Youdao -> Baidu/Youdao Dict)."""
    unique: List[str] = []
    seen = set()
    resolved: Dict[str, str] = {}
    for t in texts:
        k = (t or "").strip()
        if not k or not _HAS_CJK_RE.search(k) or k in seen:
            continue
        seen.add(k)
        cached = _cache_get(k)
        if cached:
            resolved[k] = cached
        else:
            unique.append(k)

    if not unique:
        return resolved

    newly_learned: Dict[str, str] = {}
    for start in range(0, len(unique), 20):
        chunk = unique[start:start + 20]
        got = _translate_batch_volcengine(chunk)
        newly_learned.update(got)
        missing = [x for x in chunk if x not in got]
        if missing:
            got2 = _translate_batch_youdao_mobile(missing)
            newly_learned.update(got2)
            missing = [x for x in missing if x not in got2]
        # Single-item retry if batch line count mismatched or only 1-2 items failed
        for item in missing:
            res = ""
            if len(chunk) > 1:
                single_v = _translate_batch_volcengine([item])
                res = single_v.get(item, "")
                if not res:
                    single_y = _translate_batch_youdao_mobile([item])
                    res = single_y.get(item, "")
            if not res:
                res = _translate_single_baidu_sug(item)
            if not res:
                res = _translate_single_youdao_dict(item)
            if res:
                newly_learned[item] = res

    if newly_learned:
        _cache_put_many(newly_learned)
        resolved.update(newly_learned)
    return resolved


def _best_effort_remote_translate(text: str) -> str:
    k = (text or "").strip()
    if not k:
        return ""
    cached = _cache_get(k)
    if cached:
        return cached
    got = _batch_remote_translate([k])
    return got.get(k, "")


def _fmt_kg(jin_val: float) -> str:
    kg = round(jin_val * 0.5, 2)
    return f"{kg:g}"


def _convert_cn_measurements(text: str) -> str:
    """
    Normalize full-width punctuation and convert Chinese weight/size hints (斤/公斤/厘米/身高/尺)
    into clean international metric units (kg/cm/mm/g) WITHOUT deleting weight info or gluing numbers.
    """
    if not text:
        return ""
    # Normalize full-width digits/letters/parentheses/dashes BEFORE any regex or CJK handling
    s = unicodedata.normalize("NFKC", text)
    # Normalize Chinese punctuation & range separators
    s = s.replace("【", "(").replace("】", ")").replace("[", "(").replace("]", ")")
    s = s.replace("—", "-").replace("–", "-").replace("～", "-").replace("~", "-")
    s = s.replace("，", ", ").replace("、", ", ").replace("。", " ").replace("；", "; ")
    # Ensure a space before '(' when glued to a preceding size/word (e.g. '33(95-100斤)' -> '33 (95-100斤)')
    s = re.sub(r"([A-Za-z0-9\u4e00-\u9fff])\(", r"\1 (", s)
    s = re.sub(r"\)([A-Za-z0-9\u4e00-\u9fff])", r") \1", s)

    # 1. Chinese waist '尺' (1 尺 = 33.33cm), e.g. '腰围2尺6' / '2尺3' / '2.4尺'
    def _repl_chi(m: re.Match) -> str:
        prefix = "Waist " if m.group(1) else ""
        if m.group(3):
            chi = float(f"{m.group(2)}.{m.group(3)}")
        else:
            chi = float(m.group(2))
        cm = int(round(chi * 33.3333))
        return f" {prefix}{cm}cm "

    s = re.sub(r"(腰围\s*)?(\d+(?:\.\d+)?)尺(\d)?", _repl_chi, s)

    # 2. Height hints: '身高165-175cm' / '身高165-175厘米' / '身高165-175'
    def _repl_height(m: re.Match) -> str:
        rng = re.sub(r"\s*[至到-]\s*", "-", m.group(1))
        return f" Height {rng}cm "

    s = re.sub(
        r"(?:建议|推荐|适合)?\s*身高\s*(\d+(?:\.\d+)?(?:\s*[-至到]\s*\d+(?:\.\d+)?)?)\s*(?:cm|CM|厘米|公分)?(?:左右)?",
        _repl_height,
        s,
    )

    # 3. Weight ranges in 斤 -> kg (1 斤 = 0.5 kg), e.g. '建议95-100斤' -> '47.5-50kg'
    s = re.sub(
        r"(?:建议|推荐|适合|约|大概|体重|拍)?\s*(\d+(?:\.\d+)?)\s*[-至到]\s*(\d+(?:\.\d+)?)\s*市?斤(?:左右|以内|以下|可穿|合适|穿)?",
        lambda m: f" {_fmt_kg(float(m.group(1)))}-{_fmt_kg(float(m.group(2)))}kg ",
        s,
    )
    # 4. Upper-bound 斤 -> Under Xkg, e.g. '90斤以下' / '90斤以内' -> 'Under 45kg'
    s = re.sub(
        r"(?:建议|推荐|适合|体重)?\s*(\d+(?:\.\d+)?)\s*市?斤\s*(?:以内|以下|之内|内)(?:可穿|合适|穿)?",
        lambda m: f" Under {_fmt_kg(float(m.group(1)))}kg ",
        s,
    )
    # 5. Lower-bound 斤 -> Xkg+, e.g. '160斤以上' -> '80kg+'
    s = re.sub(
        r"(?:建议|推荐|适合|体重)?\s*(\d+(?:\.\d+)?)\s*市?斤\s*(?:以上|起)(?:可穿|合适|穿)?",
        lambda m: f" {_fmt_kg(float(m.group(1)))}kg+ ",
        s,
    )
    # 6. Single weight in 斤 -> Xkg, e.g. '约120斤' -> '60kg'
    s = re.sub(
        r"(?:建议|推荐|适合|约|大概|体重)?\s*(\d+(?:\.\d+)?)\s*市?斤(?:左右|可穿|合适|穿)?",
        lambda m: f" {_fmt_kg(float(m.group(1)))}kg ",
        s,
    )

    # 7. Chinese metric units: 公斤/千克/厘米/公分/毫米/毫升/克
    s = re.sub(
        r"(?:建议|推荐|适合|约|体重)?\s*(\d+(?:\.\d+)?)\s*[-至到]\s*(\d+(?:\.\d+)?)\s*(?:公斤|千克|kg|KG)(?:左右|以内|以下|可穿|穿)?",
        r" \1-\2kg ",
        s,
    )
    s = re.sub(
        r"(?:建议|推荐|适合|体重)?\s*(\d+(?:\.\d+)?)\s*(?:公斤|千克)(?:以内|以下|之内|内)",
        r" Under \1kg ",
        s,
    )
    s = re.sub(
        r"(?:建议|推荐|适合|体重)?\s*(\d+(?:\.\d+)?)\s*(?:公斤|千克)(?:以上|起)",
        r" \1kg+ ",
        s,
    )
    s = re.sub(r"(?:建议|推荐|适合|约|体重)?\s*(\d+(?:\.\d+)?)\s*(?:公斤|千克)", r" \1kg ", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*(?:厘米|公分)", r"\1cm", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*毫米", r"\1mm", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*毫升", r"\1ml", s)
    s = re.sub(r"(\d+(?:\.\d+)?)\s*克(?![莱拉])", r"\1g", s)

    # Clean redundant '码' immediately following standard size codes when accompanied by weight/parentheses, e.g. '29码 (47.5-52.5kg)' -> '29 (47.5-52.5kg)'
    s = re.sub(r"\b((?:[2-6]?X{1,3}L|XS|S|M|L|\d{2}(?:\.\d+)?))码(?=\s*\(|\s*$)", r"\1", s, flags=re.IGNORECASE)
    # Remove leftover bare filler prefixes right inside weight parentheses like '(建议 47.5-50kg)'
    s = re.sub(r"\(\s*(?:建议|推荐|适合|体重)\s+", "(", s)
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+\)", ")", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _apply_word_map(text: str) -> str:
    res = text
    for k in sorted(WORD_MAP.keys(), key=len, reverse=True):
        if k in res:
            rep = WORD_MAP[k]
            res = res.replace(k, f" {rep} " if rep else " ")
    return res


def _prepare_option_for_translation(val: str, attr_name: str = "") -> Tuple[Optional[str], str]:
    """
    Return (direct_result, normalized_text_for_lookup).
    If direct_result is not None, no dictionary/remote translation is needed.
    """
    raw = (val or "").strip()
    if not raw:
        return "", ""
    if raw in OPTION_TRANSLATIONS:
        return OPTION_TRANSLATIONS[raw], raw

    m_lh = re.search(r"老花(?:贴片)?\+(\d+)度?", raw)
    if m_lh:
        deg = int(m_lh.group(1))
        return f"Reading Patch +{deg/100:.2f}D", raw

    m_js = re.search(r"近视(?:贴片)?\-(\d+)度?", raw)
    if m_js:
        deg = int(m_js.group(1))
        return f"Myopia Patch -{deg/100:.2f}D", raw

    is_color_col = (attr_name or "").strip().lower() in ("color", "colour", "style")
    m_size = re.search(r"^(?:美围|美号|色号)?\s*#?\s*(\d+(?:\.\d+)?)\s*(?:号|码|#)?$", raw)
    if m_size:
        if is_color_col and not any(k in raw for k in ("码", "美围", "美号")):
            return f"Color {m_size.group(1)}", raw
        if any(k in raw for k in ("号", "码", "#", "美")) or raw.isdigit():
            return f"Size {m_size.group(1)}", raw

    # Handle leading decorative Chinese brackets like '【豪华防滑款】沥水篮-枪灰' without turning them into '(...)'
    if raw.startswith("【") and "】" in raw:
        inner_head = raw[1:raw.index("】")]
        if not re.search(r"\d+\s*(?:斤|公斤|kg|cm|厘米|码)", inner_head, re.IGNORECASE):
            raw = raw.replace("【", "", 1).replace("】", " - ", 1)

    converted = _convert_cn_measurements(raw)
    if not _HAS_CJK_RE.search(converted):
        cleaned = re.sub(r"\(\s*\)", "", converted)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
        return cleaned, converted

    return None, converted


def pretranslate_options(values: List[str], attr_name: str = "") -> None:
    """Batch pre-translate all uncached Chinese option values in a column with 1 domestic API request."""
    need_remote: List[str] = []
    for raw in values or []:
        direct, converted = _prepare_option_for_translation(raw, attr_name=attr_name)
        if direct is not None or not converted:
            continue
        dict_res = _apply_word_map(converted)
        if _HAS_CJK_RE.search(dict_res):
            need_remote.append(converted)
    if need_remote:
        _batch_remote_translate(need_remote)


def translate_option(val: str, fallback_idx: int = 1, attr_name: str = "") -> str:
    """
    变体属性项翻译，严格保证 100% 纯英文无中文残留：
    1. 完整保留并换算国内体重/尺码单位（如 33（95-100斤）-> 33 (47.5-50kg)），绝不吞掉或粘连数字；
    2. 优先走 200+ 词跨境电商专业词典；
    3. 词典未完全覆盖时走多源国内稳定翻译（火山翻译 -> 有道翻译 -> 百度词典 -> 有道词典）并落盘缓存；
    4. 严禁拼音兜底，仅当全部翻译源都不可用且无有效英文时才回退 Option N。
    """
    direct, converted = _prepare_option_for_translation(val, attr_name=attr_name)
    if direct is not None:
        return direct if direct else f"Option {fallback_idx}"

    dict_res = _apply_word_map(converted)
    if not _HAS_CJK_RE.search(dict_res):
        res = dict_res
    else:
        remote = _best_effort_remote_translate(converted)
        res = remote if remote else dict_res

    res = re.sub(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", " ", res)
    res = re.sub(r"\(\s*\)", "", res)
    res = re.sub(r"\(\s+", "(", res)
    res = re.sub(r"\s+\)", ")", res)
    res = re.sub(r"\s*,\s*", ", ", res)
    res = re.sub(r"\s+", " ", res).strip(" -_,;")
    if not res or not re.search(r"[A-Za-z0-9]", res):
        return f"Option {fallback_idx}"
    return _smart_title_case(res)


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
    headless_mabang: bool = True,
    headless_ak: bool = True,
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
                raw_vals: List[str] = []
                for opt_idx in range(num_opts):
                    raw_vals.append(await option_inputs.nth(opt_idx).input_value())
                await asyncio.to_thread(pretranslate_options, raw_vals, translated_attr_name)
                used_vals: Dict[str, int] = {}
                for opt_idx, cur_val in enumerate(raw_vals):
                    inp = option_inputs.nth(opt_idx)
                    trans_val = await asyncio.to_thread(
                        translate_option, cur_val, opt_idx + 1, translated_attr_name
                    )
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
