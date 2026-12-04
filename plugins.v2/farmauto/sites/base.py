# sites/base.py - 农场站点配置基类
import html as html_lib
import re
from typing import Any, Dict, List, Optional, Tuple
from abc import ABC, abstractmethod
from urllib.parse import parse_qs, urlparse

try:
    from app.log import logger
except Exception:  # 便于离线单元测试
    import logging
    logger = logging.getLogger(__name__)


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
    def _extract_action_links(html: str) -> set:
        """
        从页面所有 href 中提取 (action, type, id) 三元组。

        旧实现用 'action=harvest&type=crop&id=1' 这种精确子串判断，
        一旦站点把参数换成 id-first（?action=harvest&id=1&type=crop）、
        使用 &amp; 实体、或插入额外参数就全部漏判，导致智能交易永远
        看不到可收获/可补种的地块。这里改为按 URL 参数解析，兼容：
          ?action=harvest&type=crop&id=1
          ?action=harvest&amp;id=1&amp;type=crop
          ?id=1&type=animal&action=breed&extra=1
        """
        links = set()
        for groups in re.findall(
            r'''\bhref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))''',
            html or "", re.I
        ):
            raw = next((g for g in groups if g), "")
            if "action=" not in raw:
                continue
            # &amp; -> & 后再解析 query
            query = urlparse(html_lib.unescape(raw)).query
            params = parse_qs(query, keep_blank_values=True)
            action = (params.get("action") or [""])[0].strip().lower()
            if action not in ("harvest", "plant", "breed"):
                continue
            item_type = (params.get("type") or [""])[0].strip().lower()
            item_id = (params.get("id") or [""])[0].strip()
            if item_type not in ("crop", "animal") or not item_id.isdigit():
                continue
            links.add((action, item_type, int(item_id)))
        return links

    def parse_plot_status(self, html: str) -> Dict[str, Dict]:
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
    
    # 操作结果判定不能只看「收获」「出售」「种植」这类页面上随时出现的词，
    # 否则响应里带农场导航文字就会被误判为成功，虚报利润。
    @staticmethod
    def _is_success_response(html: str, keywords: Tuple[str, ...]) -> bool:
        text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", html or "", flags=re.S | re.I)
        text = html_lib.unescape(re.sub(r"<[^>]+>", " ", text))
        failures = ("失败", "不足", "未成熟", "不存在", "无可收获", "没有可收获", "错误")
        if any(word in text for word in failures):
            return False
        return any(word in text for word in keywords) or "成功" in text

    def parse_harvest_result(self, html: str) -> Dict[str, Any]:
        double = bool(self.has_double_harvest and ("双倍" in html or "2倍" in html))
        success = self._is_success_response(
            html, ("收获成功", "成功收获", "收获完成", "已收获", "已经收获")
        )
        if success:
            return {"success": True, "double": double, "message": "收获成功"}
        return {"success": False, "double": False, "message": "收获失败"}
    
    def parse_plant_result(self, html: str, action: str) -> Dict[str, Any]:
        action_name = "种植" if action == "plant" else "养殖"
        success = self._is_success_response(
            html,
            ("种植成功", "养殖成功", "成功种植", "成功养殖",
             "种植完成", "养殖完成", "已种植", "已养殖"),
        )
        if success:
            return {"success": True, "message": f"{action_name}成功"}
        return {"success": False, "message": f"{action_name}失败"}
    
    def parse_sell_result(self, html: str) -> Dict[str, Any]:
        success = self._is_success_response(
            html, ("出售成功", "成功出售", "出售完成", "已出售", "已经出售")
        )
        if success:
            return {"success": True, "message": "出售成功"}
        return {"success": False, "message": "出售失败"}
    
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
