# sites/base.py - 农场站点配置基类
import html as html_lib
import re
from typing import Any, Dict, List, Optional, Tuple
from abc import ABC, abstractmethod
from urllib.parse import parse_qs, urljoin, urlparse

try:
    from app.log import logger
except Exception:  # 便于离线单元测试
    import logging
    logger = logging.getLogger(__name__)

_HREF_RE = re.compile(r'''\bhref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))''', re.I)

# 明确的失败措辞。旧版把「失败」「错误」「不足」当裸词全页匹配，
# 只要页面任何角落（导航、模板提示、JS 文案）出现这几个字，整次操作就被判成失败，
# 于是「收获了却报收获失败」「种上了却报种植失败」。这里一律要求带上动作或原因。
_FAILURE_PATTERNS = (
    r"收获失败", r"种植失败", r"养殖失败", r"出售失败", r"补种失败",
    r"无法收获", r"无法种植", r"无法养殖", r"无法出售", r"无法购买",
    r"不能收获", r"不能种植", r"不能养殖", r"不可收获", r"不可种植",
    r"未成熟", r"尚未成熟", r"还没成熟", r"没有成熟",
    r"魔力不足", r"余额不足", r"资金不足", r"金币不足", r"积分不足", r"仓库已满",
    r"已达上限", r"达到上限", r"超出上限", r"数量上限",
    r"土壤不存在", r"地块不存在", r"物品不存在", r"无可收获", r"没有可收获",
)

# 提示框常见容器（用于把站点原文带进日志）
_MESSAGE_PATTERNS = (
    r'<div[^>]*class="[^"]*(?:alert|message|notice|toast|tips?|error)[^"]*"[^>]*>(.*?)</div>',
    r'<p[^>]*class="[^"]*(?:alert|message|notice|toast|tips?|error)[^"]*"[^>]*>(.*?)</p>',
    r'<span[^>]*class="[^"]*(?:alert|message|notice|toast|tips?|error)[^"]*"[^>]*>(.*?)</span>',
)


def _strip_tags(html: str) -> str:
    """去脚本/样式/标签，压成一行纯文本。"""
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", html or "", flags=re.S | re.I)
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text)


def _failure_phrase(text: str) -> str:
    """在纯文本里找明确的失败措辞，找到就返回命中的那一段。"""
    for pattern in _FAILURE_PATTERNS:
        m = re.search(pattern, text or "")
        if m:
            return m.group(0)
    return ""


class FarmSiteConfig(ABC):
    """农场站点配置基类 - 新增站点继承此类"""
    
    # ========== 必填属性 ==========
    site_id: str = ""           # 站点标识（唯一）
    site_name: str = ""         # 站点显示名称
    domains: List[str] = []     # 域名列表（用于Cookie匹配）
    base_url: str = ""          # 基础URL
    currency: str = "魔力"      # 货币名称
    
    # ========== 可选属性 ==========
    farm_path: str = "/magic_fram.php"          # 农场页面路径
    warehouse_path: str = "/magic_fram.php"     # 仓库页面路径
    has_double_harvest: bool = False            # 是否支持双倍收获
    
    # ========== 作物配置 ==========
    crops: Dict[str, Dict] = {
        "crop_1": {"name": "小麦", "cost": 500, "type": "crop", "id": 1},
        "crop_2": {"name": "玉米", "cost": 1000, "type": "crop", "id": 2},
        "crop_3": {"name": "花生", "cost": 1500, "type": "crop", "id": 3},
        "crop_4": {"name": "土豆", "cost": 2000, "type": "crop", "id": 4},
        "animal_1": {"name": "鸡", "cost": 1000, "type": "animal", "id": 1},
        "animal_2": {"name": "猪", "cost": 2000, "type": "animal", "id": 2},
        "animal_3": {"name": "羊", "cost": 5000, "type": "animal", "id": 3},
        "animal_4": {"name": "牛", "cost": 10000, "type": "animal", "id": 4},
    }
    
    # ========== 子类必须实现的方法 ==========
    
    @abstractmethod
    def parse_market_prices(self, html: str) -> Dict[str, int]:
        """
        解析市场价格
        :param html: 农场页面HTML
        :return: {crop_key: price}
        """
        pass
    
    def parse_crop_status(self, html: str) -> Dict[str, Dict]:
        """
        解析地块状态（通用实现，各站点可直接复用）。
        :param html: 农场页面HTML
        :return: {crop_key: {"can_harvest": bool, "can_plant": bool}}
                 can_harvest: 出现收获链接，说明已成熟
                 can_plant:   出现种植/养殖链接，说明地块为空（生长中的地块两者都没有）
        """
        return self.parse_plot_status(html)

    @staticmethod
    def _extract_action_links(html: str) -> Dict[Tuple[str, str, int], str]:
        """
        从页面所有 href 中提取 {(action, type, id): 原始href}。

        旧实现只判断 'action=harvest&type=crop&id=1' 这种精确子串，
        站点一旦把参数换成 id-first、使用 &amp; 实体、或追加 hash/token 参数就全部漏判；
        现在按 URL 参数解析，同时把原始 href 保留下来 —— 上层直接复用页面上的真实链接，
        不再用模板拼 URL，避免站点加了校验参数后「收获/种植/养殖失败」。
        """
        links: Dict[Tuple[str, str, int], str] = {}
        for groups in _HREF_RE.findall(html or ""):
            raw = next((g for g in groups if g), "")
            if "action=" not in raw:
                continue
            # &amp; -> & 后再解析 query
            unescaped = html_lib.unescape(raw)
            query = urlparse(unescaped).query
            params = parse_qs(query, keep_blank_values=True)
            action = (params.get("action") or [""])[0].strip().lower()
            if action not in ("harvest", "plant", "breed"):
                continue
            item_type = (params.get("type") or [""])[0].strip().lower()
            item_id = (params.get("id") or [""])[0].strip()
            if item_type not in ("crop", "animal") or not item_id.isdigit():
                continue
            links.setdefault((action, item_type, int(item_id)), unescaped)
        return links

    def parse_plot_status(self, html: str, log: bool = True) -> Dict[str, Dict]:
        """按作物卡片上的 action 链接判断空地/成熟，供各站点统一调用。"""
        links = self._extract_action_links(html)
        result: Dict[str, Dict] = {}
        for key, crop in self.crops.items():
            item_type = str(crop.get("type", "")).lower()
            item_id = int(crop.get("id", 0))
            result[key] = {
                "can_harvest": ("harvest", item_type, item_id) in links,
                "can_plant": (
                    ("plant", item_type, item_id) in links
                    or ("breed", item_type, item_id) in links
                ),
            }

        if log:
            ripe = [crop["name"] for key, crop in self.crops.items() if result[key]["can_harvest"]]
            empty = [crop["name"] for key, crop in self.crops.items() if result[key]["can_plant"]]
            logger.info(
                f"{self.site_name} 地块状态：可收获 {len(ripe)} 块（{'、'.join(ripe) or '无'}），"
                f"空地 {len(empty)} 块（{'、'.join(empty) or '无'}），识别到 {len(links)} 个操作链接"
            )
        return result
    
    @abstractmethod
    def get_sell_key(self, html: str, item_type: str, item_id: int) -> Optional[str]:
        """
        获取出售key
        :param html: 农场页面HTML
        :param item_type: crop/animal
        :param item_id: 物品ID
        :return: sell_key 或 None
        """
        pass
    
    # ========== 可选重写的方法 ==========
    
    def get_farm_url(self) -> str:
        return f"{self.base_url}{self.farm_path}"
    
    def get_harvest_url(self, item_type: str, item_id: int) -> str:
        return f"{self.base_url}{self.farm_path}?action=harvest&type={item_type}&id={item_id}"
    
    def get_plant_url(self, item_type: str, item_id: int) -> str:
        return f"{self.base_url}{self.farm_path}?action=plant&type={item_type}&id={item_id}"
    
    def get_breed_url(self, item_type: str, item_id: int) -> str:
        return f"{self.base_url}{self.farm_path}?action=breed&type={item_type}&id={item_id}"
    
    def get_sell_url(self, sell_key: str) -> str:
        return f"{self.base_url}{self.farm_path}?action=sell&key={sell_key}"
    
    def get_harvest_all_url(self) -> str:
        return f"{self.base_url}{self.farm_path}?action=harvest_all"
    
    def get_warehouse_url(self) -> str:
        return f"{self.base_url}{self.warehouse_path}?sort=expire_asc"
    
    def check_auth(self, html: str) -> bool:
        return not ("请登录" in html or ("登录" in html and "签到" not in html))
    
    def get_name_to_key_map(self) -> Dict[str, str]:
        return {crop["name"]: key for key, crop in self.crops.items()}
    
    def get_crop_by_name(self, name: str) -> Optional[Tuple[str, Dict]]:
        for key, crop in self.crops.items():
            if crop["name"] == name:
                return key, crop
        return None

    # ========== 操作URL / 结果校验 ==========

    def resolve_action_url(self, page_html: Optional[str], action: str,
                           item_type: str, item_id: int) -> str:
        """
        优先使用页面上真实存在的 href，模板拼接只作兜底。

        为什么必须这样：页面上的链接可能是 `?action=breed&type=animal&id=6&hash=xxx`
        或带时间戳/签名，模板拼出来的 URL 少了这些参数，站点会直接拒绝，
        表现就是「补种 鹤 失败：养殖失败」而地块其实是空的、也不缺钱。
        """
        if page_html:
            href = self._extract_action_links(page_html).get((action, item_type, int(item_id)))
            if href:
                return urljoin(self.get_farm_url(), href)
        if action == "harvest":
            return self.get_harvest_url(item_type, item_id)
        if action == "breed":
            return self.get_breed_url(item_type, item_id)
        return self.get_plant_url(item_type, item_id)

    def _looks_like_farm_page(self, html: str) -> bool:
        """判断响应是不是完整的农场页（只有完整页面才能用来核对地块状态）。"""
        if not html or len(html) < 800:
            return False
        return "菜市场" in html or ("魔力" in html and ("种植" in html or "养殖" in html))

    def verify_plot_action(self, html: str, action: str,
                           item_type: str, item_id: int) -> Optional[bool]:
        """
        用操作后页面上的地块卡片状态，反推动作是否真的生效。
        :return True 已生效 / False 没生效 / None 无法判断（响应不是完整农场页）

        这一层是对文本判定的兜底：站点文案五花八门，靠关键词猜成功/失败必然误判，
        而「地块有没有从成熟变空地 / 从空地变生长中」是站点自己维护的状态，最可信。
        """
        if not self._looks_like_farm_page(html):
            return None

        item_type = str(item_type).lower()
        item_id = int(item_id)
        links = self._extract_action_links(html)

        if links:
            ripe = ("harvest", item_type, item_id) in links
            empty = ("plant", item_type, item_id) in links or ("breed", item_type, item_id) in links
            if action == "harvest":
                # 收完就不再是成熟态（变空地，或已经补种）
                return not ripe
            if action in ("plant", "breed"):
                # 种上之后既不是空地，也不该是成熟态
                return not empty and not ripe
            return None

        # 整页一个操作链接都没有：说明所有地块都在生长中。
        # 这时只要该作物的卡片确实在页面上（<h3>名称</h3>），就说明它已进入生长状态；
        # 若操作失败了，它本该还挂着 plant/harvest 链接，页面就不会是零链接。
        crop_name = ""
        for crop in self.crops.values():
            if (str(crop.get("type", "")).lower() == item_type
                    and int(crop.get("id", 0)) == item_id):
                crop_name = crop.get("name", "")
                break
        if crop_name and self._has_plot_card(html, crop_name):
            return True
        return None

    @staticmethod
    def _has_plot_card(html: str, crop_name: str) -> bool:
        """地块卡片标题：绝大多数 magic_farm 模板用 <h3>名称</h3>。"""
        if not crop_name:
            return False
        return bool(re.search(
            rf"<h3[^>]*>\s*{re.escape(crop_name)}\s*</h3>", html or "", re.I
        ))

    def extract_message(self, html: str, limit: int = 60) -> str:
        """尽力从提示框里取出站点原文，便于把「为什么失败」写进日志。"""
        for pattern in _MESSAGE_PATTERNS:
            m = re.search(pattern, html or "", re.S | re.I)
            if m:
                text = _strip_tags(m.group(1)).strip()
                if text:
                    return text[:limit]
        return ""

    def parse_balance(self, html: str) -> Optional[int]:
        """
        尽量读出当前货币余额（页面多为「当前魔力值 411,651.0」），读不到返回 None。

        只认「当前…余额/魔力值」或「余额：xxx」这种带明确标签的写法：
        宁可读不到（只是少一条日志），也不能把「今日已消耗魔力 1000」当成余额，
        否则会据此跳过所有补种，农场直接停摆。
        """
        text = _strip_tags(html or "")
        m = re.search(
            r"当前[^0-9]{0,6}(?:魔力|金币|积分|余额)[^0-9]{0,4}([\d][\d,]*(?:\.\d+)?)", text
        ) or re.search(
            r"(?:魔力|金币|积分|余额)[值数]?\s*[:：]\s*([\d][\d,]*(?:\.\d+)?)", text
        )
        if not m:
            return None
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            return None
        if value < 0 or value > 1e12:
            return None
        return int(value)

    # 操作结果判定不能只看「收获」「出售」「种植」这类页面上随时出现的词，
    # 否则响应里带农场导航文字就会被误判为成功，虚报利润。
    @staticmethod
    def _is_success_response(html: str, keywords: Tuple[str, ...]) -> bool:
        text = _strip_tags(html)
        if _failure_phrase(text):
            return False
        return any(word in text for word in keywords) or "成功" in text

    def _result(self, html: str, success: bool, action_name: str,
                keywords: Tuple[str, ...]) -> Dict[str, Any]:
        """组装统一的操作结果：失败原因尽量带上站点原文（如「魔力不足」）。"""
        if success:
            return {"success": True, "message": f"{action_name}成功"}

        detail = self.extract_message(html)
        phrase = _failure_phrase(_strip_tags(html))
        if detail and phrase and phrase in detail:
            # 提示框里的原文最完整，直接给用户看
            return {"success": False, "message": detail}
        if phrase:
            return {"success": False, "message": f"{action_name}失败：{phrase}"}
        if detail:
            return {"success": False, "message": f"{action_name}失败（站点提示：{detail}）"}
        return {"success": False, "message": f"{action_name}失败"}

    def parse_harvest_result(self, html: str) -> Dict[str, Any]:
        double = bool(self.has_double_harvest and ("双倍" in (html or "") or "2倍" in (html or "")))
        success = self._is_success_response(
            html, ("收获成功", "成功收获", "收获完成", "已收获", "已经收获")
        )
        result = self._result(
            html, success, "收获", ("收获成功", "成功收获", "收获完成", "已收获", "已经收获")
        )
        result["double"] = double and success
        return result

    def parse_plant_result(self, html: str, action: str) -> Dict[str, Any]:
        action_name = "种植" if action == "plant" else "养殖"
        success = self._is_success_response(
            html,
            ("种植成功", "养殖成功", "成功种植", "成功养殖",
             "种植完成", "养殖完成", "已种植", "已养殖"),
        )
        return self._result(
            html, success, action_name,
            ("种植成功", "养殖成功", "成功种植", "成功养殖",
             "种植完成", "养殖完成", "已种植", "已养殖"),
        )

    def parse_sell_result(self, html: str) -> Dict[str, Any]:
        success = self._is_success_response(
            html, ("出售成功", "成功出售", "出售完成", "已出售", "已经出售")
        )
        return self._result(
            html, success, "出售", ("出售成功", "成功出售", "出售完成", "已出售", "已经出售")
        )
    
    def parse_warehouse_items(self, html: str) -> List[Dict[str, Any]]:
        """
        解析仓库物品（通用方法，各站点可重写）
        默认格式: <h2>仓库</h2> ... <td>名称</td><td>数量</td><td>过期时间</td><td>sell_key</td>
        """
        items = []
        warehouse_start = html.find('<h2>仓库</h2>')
        if warehouse_start == -1:
            return items
        
        warehouse_html = html[warehouse_start:warehouse_start+8000]
        
        rows = re.findall(
            r'<tr>\s*<td>.*?</td>\s*<td>([^<]+)</td>\s*<td>(\d+)</td>\s*<td>([^<]+)</td>\s*<td>.*?action=sell&key=([^"\']+).*?</td>\s*</tr>',
            warehouse_html,
            re.DOTALL
        )
        
        for name, quantity, expire, sell_key in rows:
            items.append({
                "name": name.strip(),
                "quantity": int(quantity) if quantity.isdigit() else 1,
                "expire": expire.strip(),
                "sell_key": sell_key.strip().split('&')[0]
            })
        
        return items
