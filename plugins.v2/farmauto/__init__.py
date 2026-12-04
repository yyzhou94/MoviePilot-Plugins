# __init__.py - 农场自动化通用插件（支持多站点）
import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime

import requests
import urllib3
from apscheduler.triggers.interval import IntervalTrigger
from urllib3.exceptions import InsecureRequestWarning

from . import net_util

from app.core.event import Event, eventmanager
from app.db.site_oper import SiteOper
from app.log import logger
from app.plugins import _PluginBase
from app.schemas import NotificationType
from app.schemas.types import EventType

from .sites import SITE_CONFIGS, SITE_OPTIONS, get_site_config, get_all_site_configs, FarmSiteConfig

urllib3.disable_warnings(InsecureRequestWarning)


class FarmAuto(_PluginBase):
    """农场自动化插件 - 支持多站点"""
    
    plugin_name = "农场自动化"
    plugin_desc = "适配多个站点农场，建议选智能模式，否则你可能会付出贪心的代价"
    plugin_icon = "Moviepilot_A.png"
    plugin_version = "1.7"
    plugin_author = "bfjy,yyzhou94"
    author_url = "https://bfjy2024.github.io/bfjy"
    plugin_config_prefix = "farmauto_"
    plugin_order = 30
    auth_level = 2

    # 模式常量
    MODE_SMART = "smart"
    MODE_HARVEST = "harvest"

    _enabled = False
    _site_ids = []  # 选中的站点ID列表
    _mode = MODE_SMART
    _interval_minutes = 61
    _harvest_interval_minutes = 61
    _expire_threshold_minutes = 120
    _plant_when_no_profit = True  # 空闲地块即使当前无利润也补种，避免农场长期空转
    _notify = True
    _run_once = False
    _task_lock = threading.Lock()
    
    _stats = {
        "last_run": None,
        "last_result": "",
        "total_profit": 0,
        "total_trades": 0,
        "history": []
    }
    _market_prices = {}  # {site_id: {crop_key: price}}
    
    def init_plugin(self, config: dict = None):
        config = config or {}

        self._enabled = bool(config.get("enabled", False))
        self._site_ids = config.get("site_ids", ["playlet"])
        if isinstance(self._site_ids, str):
            self._site_ids = [self._site_ids]
        self._mode = config.get("mode", self.MODE_SMART)
        self._interval_minutes = self.__safe_int(config.get("interval_minutes"), 15, min_value=1)
        self._harvest_interval_minutes = self.__safe_int(config.get("harvest_interval_minutes"), 60, min_value=5)
        self._expire_threshold_minutes = self.__safe_int(config.get("expire_threshold_minutes"), 120, min_value=10)
        self._plant_when_no_profit = bool(config.get("plant_when_no_profit", True))
        self._notify = bool(config.get("notify", True))
        self._run_once = bool(config.get("run_once", False))

        stats = config.get("stats", {})
        if stats:
            self._stats.update(stats)
        
        market_prices = config.get("market_prices", {})
        if market_prices:
            self._market_prices = market_prices

        site_names = self.__get_site_names()
        mode_name = "智能交易" if self._mode == self.MODE_SMART else "自动收获"
        
        logger.info(
            f"农场自动化插件初始化完成：站点={site_names}, 模式={mode_name}, 启用={self._enabled}"
        )

        if self._run_once:
            self._run_once = False
            self.update_config({
                "enabled": self._enabled,
                "site_ids": self._site_ids,
                "mode": self._mode,
                "interval_minutes": self._interval_minutes,
                "harvest_interval_minutes": self._harvest_interval_minutes,
                "expire_threshold_minutes": self._expire_threshold_minutes,
                "plant_when_no_profit": self._plant_when_no_profit,
                "notify": self._notify,
                "run_once": False,
                "stats": self._stats,
                "market_prices": self._market_prices
            })
            logger.info("收到配置页立即运行请求，后台启动农场任务")
            threading.Thread(target=self.run_farm_task, daemon=True).start()

    def get_state(self) -> bool:
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        return [
            {
                "cmd": "/farmauto_run",
                "event": EventType.PluginAction,
                "desc": "立即运行农场自动化",
                "category": "站点",
                "data": {"action": "farmauto_run"}
            }
        ]

    def get_api(self) -> List[Dict[str, Any]]:
        return [
            {
                "path": "/FarmAuto/run",
                "endpoint": self.run_once_api,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即运行农场自动化",
            },
            {
                "path": "/FarmAuto/stats",
                "endpoint": self.get_stats_api,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取农场统计数据",
            },
            {
                "path": "/FarmAuto/prices",
                "endpoint": self.get_prices_api,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "获取市场价格",
            }
        ]

    def get_service(self) -> List[Dict[str, Any]]:
        if not self._enabled or not self._site_ids:
            return []

        try:
            interval = self._harvest_interval_minutes if self._mode == self.MODE_HARVEST else self._interval_minutes
            trigger = IntervalTrigger(minutes=interval)
            mode_name = "自动收获" if self._mode == self.MODE_HARVEST else "智能交易"
            site_names = self.__get_site_names()
            logger.info(f"{mode_name}模式：每{interval}分钟执行一次，目标站点：{site_names}")
            return [{
                "id": "FarmAuto",
                "name": "农场自动化",
                "trigger": trigger,
                "func": self.run_farm_task,
                "kwargs": {}
            }]
        except Exception as e:
            logger.warn(f"间隔触发器创建失败：{e}")
            return []

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        selected_sites = self._site_ids if self._site_ids else ["playlet"]
        
        return [
            {
                "component": "VForm",
                "content": [
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {"model": "enabled", "label": "启用插件"}
                                    }
                                ]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {"model": "notify", "label": "发送通知"}
                                    }
                                ]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 4},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "run_once",
                                            "label": "立即运行一次",
                                            "hint": "保存配置后执行农场任务"
                                        }
                                    }
                                ]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VSelect",
                                        "props": {
                                            "model": "site_ids",
                                            "label": "目标站点（多选）",
                                            "items": SITE_OPTIONS,
                                            "multiple": True,
                                            "chips": True,
                                            "hint": "选择要自动化的站点，支持多选"
                                        }
                                    }
                                ]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VSelect",
                                        "props": {
                                            "model": "mode",
                                            "label": "运行模式",
                                            "items": [
                                                {"title": "🧠 智能交易模式", "value": "smart"},
                                                {"title": "🌾 自动收获模式", "value": "harvest"},
                                            ]
                                        }
                                    }
                                ]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "interval_minutes",
                                            "label": "智能交易间隔（分钟）",
                                            "type": "number",
                                            "min": 1,
                                            "hint": "智能交易模式生效"
                                        }
                                    }
                                ]
                            },
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "harvest_interval_minutes",
                                            "label": "自动收获间隔（分钟）",
                                            "type": "number",
                                            "min": 5,
                                            "hint": "自动收获模式生效"
                                        }
                                    }
                                ]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VTextField",
                                        "props": {
                                            "model": "expire_threshold_minutes",
                                            "label": "过期预警阈值（分钟）",
                                            "type": "number",
                                            "min": 10,
                                            "hint": "剩余时间少于该值时强制出售"
                                        }
                                    }
                                ]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12, "md": 6},
                                "content": [
                                    {
                                        "component": "VSwitch",
                                        "props": {
                                            "model": "plant_when_no_profit",
                                            "label": "空地无利润时也补种",
                                            "hint": "关闭后仅在当前市价高于成本时补种；开启可避免农场长期空转（智能交易模式）"
                                        }
                                    }
                                ]
                            }
                        ]
                    },
                    {
                        "component": "VRow",
                        "content": [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "VAlert",
                                        "props": {
                                            "type": "info",
                                            "variant": "tonal",
                                            "text": "📌 支持站点：PlayLet、NovaHD、好学、包子、HDClone、拾刻(PTSKit)\n"
                                                   "🧠 智能交易：高价时收获→出售；空地自动补种/补养（可配置无利润时是否补种）\n"
                                                   "🌾 自动收获：一键收获 → 自动种植/养殖 → 检查仓库按价格出售\n"
                                                   "💡 多站点模式：按顺序依次处理每个选中的站点\n"
                                                   "🔑 Cookie 自动从站点管理读取，无需手动配置"
                                        }
                                    }
                                ]
                            }
                        ]
                    }
                ]
            }
        ], {
            "enabled": self._enabled,
            "site_ids": selected_sites,
            "mode": self._mode,
            "interval_minutes": self._interval_minutes,
            "harvest_interval_minutes": self._harvest_interval_minutes,
            "expire_threshold_minutes": self._expire_threshold_minutes,
            "plant_when_no_profit": self._plant_when_no_profit,
            "notify": self._notify,
            "run_once": False,
            "stats": self._stats,
            "market_prices": self._market_prices
        }

    def get_page(self) -> List[dict]:
        stats = self._stats
        market_prices = self._market_prices
        site_configs = self.__get_selected_site_configs()
        
        last_run = stats.get("last_run", "")
        if last_run:
            try:
                last_run = datetime.fromtimestamp(last_run).strftime("%Y-%m-%d %H:%M:%S")
            except:
                last_run = str(last_run)

        history = stats.get("history", [])[-10:]
        site_names = self.__get_site_names()
        currency = self.__get_site_currency()

        price_sections = []
        for site_config in site_configs:
            site_prices = market_prices.get(site_config.site_id, {})
            price_items = []
            for key, crop in site_config.crops.items():
                market_price = site_prices.get(key, 0)
                cost = crop["cost"]
                profit = market_price - cost if market_price > 0 else 0
                status = "🟢 可交易" if profit > 0 else "🔴 观望"
                animal_tag = " 🐾" if key.startswith("animal_") else ""
                double_tag = " 🌟双倍" if site_config.has_double_harvest and profit > 0 else ""
                price_items.append({
                    "component": "VCol",
                    "props": {"cols": 6, "md": 3},
                    "content": [
                        {
                            "component": "div",
                            "props": {"class": "pa-2", "style": "background: #f5f5f5; border-radius: 8px; text-align: center;"},
                            "content": [
                                {"component": "div", "props": {"class": "text-h6"}, "text": f"{crop['name']}{double_tag}{animal_tag}"},
                                {"component": "div", "props": {"class": "text-caption"}, "text": f"成本: {cost}"},
                                {"component": "div", "props": {"class": "text-h6", "style": f"color: {'#4caf50' if profit > 0 else '#f44336'};"}, "text": f"{market_price}"},
                                {"component": "div", "props": {"class": "text-caption"}, "text": f"利润: {profit} ({status})"}
                            ]
                        }
                    ]
                })
            
            price_sections.append({
                "component": "div",
                "content": [
                    {
                        "component": "div",
                        "props": {"class": "text-subtitle-1 mt-3 mb-2"},
                        "text": f"📊 {site_config.site_name} 市场价格"
                    },
                    {
                        "component": "VRow",
                        "content": price_items if price_items else [
                            {
                                "component": "VCol",
                                "props": {"cols": 12},
                                "content": [
                                    {
                                        "component": "div",
                                        "props": {"class": "text-center text-medium-emphasis pa-4"},
                                        "text": "暂无市场价格数据"
                                    }
                                ]
                            }
                        ]
                    }
                ]
            })

        mode_name = "智能交易模式" if self._mode == self.MODE_SMART else "自动收获模式"
        
        return [
            {
                "component": "VCard",
                "props": {"variant": "tonal", "class": "mb-4"},
                "content": [
                    {
                        "component": "VCardTitle",
                        "text": f"🌾 农场自动化数据面板"
                    },
                    {
                        "component": "VCardText",
                        "content": [
                            {
                                "component": "VRow",
                                "props": {"class": "mb-4"},
                                "content": [
                                    self.__stat_card("📋", "运行模式", mode_name, "", "primary"),
                                    self.__stat_card("🌐", "目标站点", site_names, "", "info"),
                                    self.__stat_card("💰", "总利润", f"{stats.get('total_profit', 0):,}", currency, "success"),
                                    self.__stat_card("🔄", "总交易", f"{stats.get('total_trades', 0)}", "次", "warning"),
                                    self.__stat_card("📈", "监控站点", f"{len(site_configs)}", "个", "secondary"),
                                    self.__stat_card("🕐", "最后运行", last_run or "-", "", "grey"),
                                ]
                            }
                        ]
                    },
                    {
                        "component": "VCardText",
                        "content": price_sections if price_sections else [
                            {
                                "component": "div",
                                "props": {"class": "text-center text-medium-emphasis pa-4"},
                                "text": "请先在配置中选择目标站点"
                            }
                        ]
                    }
                ]
            },
            {
                "component": "VCard",
                "props": {"variant": "tonal"},
                "content": [
                    {
                        "component": "VCardTitle",
                        "text": "📋 执行记录"
                    },
                    {
                        "component": "VCardText",
                        "content": [
                            {
                                "component": "VTable",
                                "props": {"hover": True, "dense": True},
                                "content": [
                                    {
                                        "component": "thead",
                                        "content": [
                                            {
                                                "component": "tr",
                                                "content": [
                                                    {"component": "th", "text": "时间"},
                                                    {"component": "th", "text": "站点"},
                                                    {"component": "th", "text": "操作"},
                                                    {"component": "th", "text": "利润"},
                                                    {"component": "th", "text": "状态"},
                                                ]
                                            }
                                        ]
                                    },
                                    {
                                        "component": "tbody",
                                        "content": self.__history_rows(history) if history else [
                                            {
                                                "component": "tr",
                                                "content": [
                                                    {
                                                        "component": "td",
                                                        "props": {"colspan": 5, "class": "text-center text-medium-emphasis"},
                                                        "text": "暂无执行记录"
                                                    }
                                                ]
                                            }
                                        ]
                                    }
                                ]
                            }
                        ]
                    }
                ]
            }
        ]

    def stop_service(self):
        pass

    # ==================== 辅助方法 ====================
    
    @staticmethod
    def __stat_card(icon: str, label: str, value: str, suffix: str, color: str) -> Dict[str, Any]:
        return {
            "component": "VCol",
            "props": {"cols": 6, "md": 4, "lg": 2},
            "content": [
                {
                    "component": "VCard",
                    "props": {"color": color, "variant": "tonal", "class": "pa-3"},
                    "content": [
                        {
                            "component": "div",
                            "props": {"class": "d-flex align-center"},
                            "content": [
                                {"component": "div", "props": {"class": "text-h4 mr-2"}, "text": icon},
                                {
                                    "component": "div",
                                    "content": [
                                        {"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": label},
                                        {"component": "div", "props": {"class": "text-h6 font-weight-bold"}, "text": f"{value}{suffix}"}
                                    ]
                                }
                            ]
                        }
                    ]
                }
            ]
        }

    def __history_rows(self, history: list) -> List[Dict[str, Any]]:
        rows = []
        for record in reversed(history):
            time_str = record.get("time", "")
            if isinstance(time_str, (int, float)):
                try:
                    time_str = datetime.fromtimestamp(time_str).strftime("%Y-%m-%d %H:%M:%S")
                except:
                    time_str = str(time_str)
            
            status_color = "success" if record.get("status") == "completed" else "warning"
            status_text = "✅ 成功" if record.get("status") == "completed" else "⚠️ 部分成功"
            
            rows.append({
                "component": "tr",
                "content": [
                    {"component": "td", "text": time_str},
                    {"component": "td", "text": record.get("site", "-")},
                    {"component": "td", "text": record.get("action", "-")},
                    {"component": "td", "text": f"{record.get('profit', 0):,}" if record.get('profit', 0) > 0 else "-"},
                    {
                        "component": "td",
                        "content": [
                            {
                                "component": "VChip",
                                "props": {"color": status_color, "size": "small", "variant": "tonal"},
                                "text": status_text
                            }
                        ]
                    }
                ]
            })
        return rows

    def __get_site_names(self) -> str:
        configs = self.__get_selected_site_configs()
        return ", ".join([c.site_name for c in configs]) if configs else "未选择"

    def __get_site_currency(self) -> str:
        configs = self.__get_selected_site_configs()
        return configs[0].currency if configs else "魔力"

    def __get_selected_site_configs(self) -> List[FarmSiteConfig]:
        configs = []
        for site_id in self._site_ids:
            config = get_site_config(site_id)
            if config:
                configs.append(config)
        return configs

    # ==================== API方法 ====================
    
    def run_once_api(self) -> Dict[str, Any]:
        if self._task_lock.locked():
            return {"success": False, "message": "已有任务正在执行"}
        logger.info("收到API立即执行请求")
        threading.Thread(target=self.run_farm_task, daemon=True).start()
        return {"success": True, "message": "任务已开始"}

    def get_stats_api(self) -> Dict[str, Any]:
        return {"success": True, "data": {"stats": self._stats, "market_prices": self._market_prices}}

    def get_prices_api(self) -> Dict[str, Any]:
        return {"success": True, "data": {"market_prices": self._market_prices}}

    @eventmanager.register(EventType.PluginAction)
    def run_once_command(self, event: Event = None):
        event_data = event.event_data if event else {}
        if not event_data:
            return
        
        action = event_data.get("action")
        if action == "farmauto_run":
            if self._task_lock.locked():
                self.post_message(
                    channel=event_data.get("channel"),
                    userid=event_data.get("user"),
                    mtype=NotificationType.Plugin,
                    title="【农场自动化】",
                    text="已有任务正在执行"
                )
                return
            logger.info("收到命令立即执行请求")
            threading.Thread(target=self.run_farm_task, daemon=True).start()
            self.post_message(
                channel=event_data.get("channel"),
                userid=event_data.get("user"),
                mtype=NotificationType.Plugin,
                title="【农场自动化】",
                text="任务已开始"
            )

    # ==================== 核心任务 ====================
    
    def __get_headers(self) -> Dict[str, str]:
        return {
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36"
        }

    def __cookie_to_dict(self, cookie: str) -> Dict[str, str]:
        cookies = {}
        if not cookie:
            return cookies
        for item in cookie.split(';'):
            item = item.strip()
            if '=' in item:
                key, value = item.split('=', 1)
                cookies[key.strip()] = value.strip()
        return cookies

    @staticmethod
    def __safe_int(value: Any, default: int, min_value: int = None) -> int:
        try:
            result = int(value) if value is not None else default
        except (ValueError, TypeError):
            result = default
        if min_value is not None:
            result = max(result, min_value)
        return result

    @staticmethod
    def __get_crop_action(crop: Dict[str, Any]) -> str:
        """站点作物配置未显式写 action 时，动物应走 breed 而不是 plant。"""
        action = crop.get("action")
        if action in ("plant", "breed"):
            return action
        return "breed" if crop.get("type") == "animal" else "plant"

    def __parse_expire_time(self, expire_str: str) -> Optional[int]:
        if not expire_str or expire_str == "已过期":
            return 0
        
        try:
            days = hours = minutes = 0
            day_match = re.search(r'(\d+)天', expire_str)
            if day_match:
                days = int(day_match.group(1))
            hour_match = re.search(r'(\d+)小时', expire_str)
            if hour_match:
                hours = int(hour_match.group(1))
            minute_match = re.search(r'(\d+)分钟', expire_str)
            if minute_match:
                minutes = int(minute_match.group(1))
            return days * 24 * 60 + hours * 60 + minutes
        except Exception:
            return None

    # ==================== Cookie获取 ====================
    
    def __get_site_cookie(self, site_config: FarmSiteConfig) -> str:
        try:
            site_oper = SiteOper()
            
            for domain in site_config.domains:
                try:
                    site = site_oper.get_by_domain(domain)
                    if site and site.cookie:
                        logger.info(f"✅ 从站点管理获取到 {site_config.site_name} Cookie (域名: {domain})")
                        return site.cookie.strip()
                except Exception as e:
                    logger.debug(f"查询域名 {domain} 失败: {e}")
            
            try:
                sites = site_oper.list()
                for site in sites:
                    if not site or not site.cookie:
                        continue
                    site_domain = getattr(site, 'domain', '') or getattr(site, 'url', '')
                    if not site_domain:
                        continue
                    clean_domain = site_domain.replace('https://', '').replace('http://', '').split('/')[0]
                    for target_domain in site_config.domains:
                        target_clean = target_domain.replace('https://', '').replace('http://', '').split('/')[0]
                        if target_clean in clean_domain or clean_domain in target_clean:
                            logger.info(f"✅ 从站点列表匹配到 {site_config.site_name} Cookie (站点: {clean_domain})")
                            return site.cookie.strip()
            except Exception as e:
                logger.debug(f"遍历站点列表失败: {e}")
            
            logger.warning(f"⚠️ 未找到 {site_config.site_name} 站点Cookie")
            return ""
            
        except Exception as err:
            logger.error(f"读取 {site_config.site_name} Cookie失败: {err}")
            return ""

    # ==================== 页面获取 ====================
    
    def __fetch_farm_page(self, cookie: str, site_config: FarmSiteConfig) -> Optional[Dict[str, Any]]:
        try:
            response = net_util.get(
                site_config.get_farm_url(),
                headers=self.__get_headers(),
                cookies=self.__cookie_to_dict(cookie),
                timeout=(net_util.CONNECT_TIMEOUT, net_util.READ_TIMEOUT),
                verify=False
            )

            if response.status_code != 200:
                logger.warn(f"获取 {site_config.site_name} 农场页面失败：HTTP {response.status_code}")
                return None

            html = response.text
            
            if not site_config.check_auth(html):
                logger.warn(f"{site_config.site_name} Cookie已失效，需要重新登录")
                return None

            result = {
                "html": html,
                "balance": site_config.parse_balance(html),
                "market_prices": site_config.parse_market_prices(html),
                "crop_status": site_config.parse_crop_status(html)
            }
            
            logger.info(f"✅ {site_config.site_name} 解析到 {len(result['market_prices'])} 种物品价格")
            return result

        except requests.Timeout:
            logger.error(f"{site_config.site_name} 获取农场页面超时")
            return None
        except Exception as e:
            logger.error(f"{site_config.site_name} 获取农场页面异常：{net_util.describe_error(e)}")
            return None

    def __fetch_warehouse(self, cookie: str, site_config: FarmSiteConfig) -> List[Dict[str, Any]]:
        try:
            response = net_util.get(
                site_config.get_warehouse_url(),
                headers=self.__get_headers(),
                cookies=self.__cookie_to_dict(cookie),
                timeout=(net_util.CONNECT_TIMEOUT, net_util.READ_TIMEOUT),
                verify=False
            )

            if response.status_code != 200:
                return []

            return site_config.parse_warehouse_items(response.text)

        except Exception as e:
            logger.error(f"{site_config.site_name} 获取仓库信息异常：{net_util.describe_error(e)}")
            return []

    # ==================== 执行操作 ====================
    
    @staticmethod
    def __merge_verdict(site_config: FarmSiteConfig, html: str, action: str,
                        item_type: str, item_id: int, verdict: Dict[str, Any],
                        label: str) -> Dict[str, Any]:
        """
        文本判定 + 地块状态双重判定：以地块状态为准。

        站点成功的提示文案千奇百怪（有的只弹 toast、有的直接跳回农场页），
        旧版靠「整页有没有失败字样」猜结果，会把真成功的操作报成失败
        （PlayLet 收获小麦就是把地块收空了还报「收获失败」）。
        地块有没有从「成熟」变「空地」、从「空地」变「生长中」是站点自己维护的状态，最可信。
        """
        state = site_config.verify_plot_action(html, action, item_type, item_id)
        verdict["state_verified"] = state is not None
        if state is None:
            return verdict

        if verdict.get("success") != state:
            logger.info(
                f"{site_config.site_name} {label} 文本判定={verdict.get('success')}、"
                f"地块状态={state}，以地块状态为准"
            )
        if state:
            verdict["success"] = True
            verdict["message"] = f"{label}成功"
        else:
            verdict["success"] = False
            message = str(verdict.get("message") or "")
            if not message or message.startswith(f"{label}成功") or message == f"{label}失败":
                verdict["message"] = (
                    f"{label}失败：地块状态未变化（站点可能拒绝了请求，"
                    f"检查链接是否缺校验参数或余额是否不足）"
                )
        return verdict

    def __do_harvest(self, cookie: str, site_config: FarmSiteConfig,
                     crop: Dict[str, Any], page_html: Optional[str] = None) -> Dict[str, Any]:
        item_type = str(crop["type"])
        item_id = int(crop["id"])
        try:
            url = site_config.resolve_action_url(page_html, "harvest", item_type, item_id)
            response = net_util.get(
                url,
                headers=self.__get_headers(),
                cookies=self.__cookie_to_dict(cookie),
                timeout=(net_util.CONNECT_TIMEOUT, net_util.READ_TIMEOUT),
                verify=False,
                allow_redirects=True
            )

            if response.status_code != 200:
                return {"success": False, "message": f"HTTP {response.status_code}"}

            html = response.text
            verdict = site_config.parse_harvest_result(html)
            verdict = self.__merge_verdict(
                site_config, html, "harvest", item_type, item_id, verdict, "收获"
            )
            verdict["html"] = html
            if not verdict["success"]:
                logger.debug(f"{site_config.site_name} {crop['name']} 收获请求：{url}")
            return verdict

        except Exception as e:
            return {"success": False, "message": net_util.describe_error(e)}

    def __do_plant(self, cookie: str, site_config: FarmSiteConfig, crop: Dict[str, Any],
                   action: str = "plant", page_html: Optional[str] = None) -> Dict[str, Any]:
        item_type = str(crop["type"])
        item_id = int(crop["id"])
        label = "种植" if action == "plant" else "养殖"
        try:
            url = site_config.resolve_action_url(page_html, action, item_type, item_id)
            response = net_util.get(
                url,
                headers=self.__get_headers(),
                cookies=self.__cookie_to_dict(cookie),
                timeout=(net_util.CONNECT_TIMEOUT, net_util.READ_TIMEOUT),
                verify=False,
                allow_redirects=True
            )

            if response.status_code != 200:
                return {"success": False, "message": f"HTTP {response.status_code}"}

            html = response.text
            verdict = site_config.parse_plant_result(html, action)
            verdict = self.__merge_verdict(
                site_config, html, action, item_type, item_id, verdict, label
            )
            verdict["html"] = html
            if not verdict["success"]:
                logger.debug(f"{site_config.site_name} {crop['name']} {label}请求：{url}")
            return verdict

        except Exception as e:
            return {"success": False, "message": net_util.describe_error(e)}

    def __do_sell(self, cookie: str, site_config: FarmSiteConfig, sell_key: str) -> Dict[str, Any]:
        try:
            response = net_util.get(
                site_config.get_sell_url(sell_key),
                headers=self.__get_headers(),
                cookies=self.__cookie_to_dict(cookie),
                timeout=(net_util.CONNECT_TIMEOUT, net_util.READ_TIMEOUT),
                verify=False,
                allow_redirects=True
            )

            if response.status_code != 200:
                return {"success": False, "message": f"HTTP {response.status_code}"}

            return site_config.parse_sell_result(response.text)

        except Exception as e:
            return {"success": False, "message": net_util.describe_error(e)}

    def __resolve_sell_key(self, site_config: FarmSiteConfig, html: Optional[str],
                           crop_name: str, item_type: str, item_id: int) -> str:
        """
        出售 key 优先从页面仓库里的真实出售链接读（收获后这版页面最准），
        读不到再用站点给的类型_序号，最后兜底。
        """
        if html:
            try:
                for item in site_config.parse_warehouse_items(html):
                    if item.get("name", "").strip() == crop_name and item.get("sell_key"):
                        return item["sell_key"]
            except Exception as e:
                logger.debug(f"{site_config.site_name} 从页面解析出售key失败：{e}")
        try:
            key = site_config.get_sell_key(html or "", item_type, int(item_id))
        except Exception:
            key = None
        return key or f"{item_type}_{item_id}"

    def __do_harvest_all(self, cookie: str, site_config: FarmSiteConfig) -> Dict[str, Any]:
        try:
            response = net_util.get(
                site_config.get_harvest_all_url(),
                headers=self.__get_headers(),
                cookies=self.__cookie_to_dict(cookie),
                timeout=(net_util.CONNECT_TIMEOUT, net_util.READ_TIMEOUT),
                verify=False,
                allow_redirects=True
            )

            if response.status_code != 200:
                return {"success": False, "message": f"HTTP {response.status_code}"}

            html = response.text
            if "成功" in html or "收获" in html:
                return {"success": True, "message": "一键收获成功"}
            return {"success": False, "message": "一键收获失败"}

        except Exception as e:
            return {"success": False, "message": net_util.describe_error(e)}

    # ==================== 模式运行 ====================
    
    def run_farm_task(self) -> Dict[str, Any]:
        if not self._task_lock.acquire(blocking=False):
            return {"status": "running", "message": "已有任务正在执行"}

        try:
            site_configs = self.__get_selected_site_configs()
            if not site_configs:
                result = {"status": "failed", "message": "未选择任何站点"}
                self.__finish_task(result)
                return result

            logger.info(f"=== 开始执行农场任务，目标站点：{len(site_configs)} 个 ===")

            all_results = []
            total_profit = 0
            total_trades = 0

            for site_config in site_configs:
                logger.info(f"--- 处理站点：{site_config.site_name} ---")
                
                cookie = self.__get_site_cookie(site_config)
                if not cookie:
                    logger.warn(f"跳过 {site_config.site_name}：未获取到Cookie")
                    all_results.append({
                        "site": site_config.site_name,
                        "result": {"status": "auth_failed", "message": "未获取到Cookie，请检查站点管理配置"}
                    })
                    continue

                try:
                    if self._mode == self.MODE_SMART:
                        result = self.__run_smart_mode(cookie, site_config)
                    else:
                        result = self.__run_harvest_mode(cookie, site_config)
                    
                    all_results.append({
                        "site": site_config.site_name,
                        "result": result
                    })
                    
                    if result.get("data", {}).get("total_profit"):
                        total_profit += result["data"]["total_profit"]
                    if result.get("data", {}).get("trades"):
                        total_trades += len(result["data"]["trades"])
                        
                except Exception as e:
                    logger.error(f"{site_config.site_name} 任务执行异常：{e}")
                    all_results.append({
                        "site": site_config.site_name,
                        "result": {"status": "error", "message": str(e)}
                    })
                
                time.sleep(2)

            self._stats["total_profit"] = self._stats.get("total_profit", 0) + total_profit
            self._stats["total_trades"] = self._stats.get("total_trades", 0) + total_trades
            self._stats["last_run"] = time.time()
            
            history = self._stats.get("history", [])
            history.append({
                "time": time.time(),
                "site": "多站点",
                "action": f"执行 {len(all_results)} 个站点",
                "profit": total_profit,
                "status": "completed"
            })
            if len(history) > 20:
                history = history[-20:]
            self._stats["history"] = history
            self._stats["last_result"] = f"完成 {len(all_results)} 个站点，总利润 {total_profit}"

            result = {
                "status": "completed",
                "message": f"完成 {len(all_results)} 个站点，总利润 {total_profit}",
                "data": {
                    "total_profit": total_profit,
                    "total_trades": total_trades,
                    "details": all_results
                }
            }
            
            self.__finish_task(result)
            logger.info(f"=== 农场任务完成，总利润 {total_profit} ===")
            return result

        except Exception as e:
            logger.error(f"农场任务异常：{e}")
            import traceback
            logger.error(traceback.format_exc())
            result = {"status": "error", "message": str(e)}
            self.__finish_task(result)
            return result
        finally:
            self._task_lock.release()

    def __run_smart_mode(self, cookie: str, site_config: FarmSiteConfig) -> Dict[str, Any]:
        """
        智能交易模式
        逻辑：
        1. 检查市场价格（解析失败时回退到缓存价格）
        2. 查询仓库，有货且市价高于成本则出售
        3. 成熟作物收获后出售（补种不在此时做，避免用过期页面状态误判）
        4. 重新拉取农场页面，对所有空地主动种植/养殖；无利润时按配置决定是否补种
        """
        logger.info(f"🧠 {site_config.site_name} 智能交易模式")

        # ========== 步骤1: 获取农场页面，获取市场价格和作物状态 ==========
        page_data = self.__fetch_farm_page(cookie, site_config)
        if not page_data:
            return {"status": "failed", "message": "获取农场页面失败"}

        market_prices = page_data.get("market_prices", {})
        crop_status = page_data.get("crop_status", {})
        
        if site_config.site_id not in self._market_prices:
            self._market_prices[site_config.site_id] = {}
        cached_prices = self._market_prices[site_config.site_id]
        if not market_prices and cached_prices:
            # 页面结构变化/临时解析失败时，旧版会把所有作物价格当成 0 而全部跳过，导致农场空转
            market_prices = dict(cached_prices)
            logger.warn(f"{site_config.site_name} 未解析到市价，临时回退到缓存价格（{len(market_prices)} 种）")
        cached_prices.update(market_prices)

        logger.info(f"📊 {site_config.site_name} 获取到 {len(market_prices)} 种物品的市场价格")

        # ========== 步骤2: 获取仓库物品 ==========
        warehouse_items = self.__fetch_warehouse(cookie, site_config)
        warehouse_map = {}  # {物品名称: {quantity, sell_key, crop_key, cost}}
        for item in warehouse_items:
            name = item.get("name", "")
            crop = site_config.get_crop_by_name(name)
            if crop:
                key, crop_data = crop
                warehouse_map[name] = {
                    "quantity": item.get("quantity", 1),
                    "sell_key": item.get("sell_key", ""),
                    "crop_key": key,
                    "cost": crop_data.get("cost", 0)
                }
        
        if warehouse_map:
            logger.info(f"📦 {site_config.site_name} 仓库有 {len(warehouse_map)} 种物品")

        # ========== 步骤3: 遍历每种作物/动物 ==========
        total_profit = 0
        trades = []
        action_summary = []
        harvested_keys = set()  # 本轮已成功收获的地块，补种阶段用新页面状态覆盖
        page_html = page_data.get("html", "")
        balance = page_data.get("balance")
        if balance is not None:
            logger.info(f"💰 {site_config.site_name} 当前{site_config.currency}余额 {balance:,}")

        for key, crop in site_config.crops.items():
            crop_name = crop["name"]
            cost = crop["cost"]
            market_price = market_prices.get(key, 0)
            profitable = market_price > cost

            if profitable:
                logger.info(f"💰 {site_config.site_name} {crop_name} 市场价格 {market_price} > 成本 {cost}")
            
            item_profit = 0
            item_trades = []
            
            # ========== 步骤3a: 出售仓库中的该物品（只在有利润时出货） ==========
            if profitable and crop_name in warehouse_map:
                warehouse_info = warehouse_map[crop_name]
                quantity = warehouse_info["quantity"]
                sell_key = warehouse_info["sell_key"]
                
                if sell_key:
                    sold_count = 0
                    for i in range(quantity):
                        sell_result = self.__do_sell(cookie, site_config, sell_key)
                        if sell_result["success"]:
                            sold_count += 1
                            profit = market_price - cost
                            item_profit += profit
                            logger.info(f"✅ {site_config.site_name} 出售仓库 {crop_name} ({i+1}/{quantity})")
                        else:
                            logger.warn(f"❌ {site_config.site_name} 出售仓库 {crop_name} 失败：{sell_result.get('message')}")
                            break
                        time.sleep(0.3)
                    
                    if sold_count > 0:
                        item_trades.append({
                            "name": crop_name,
                            "source": "仓库",
                            "quantity": sold_count,
                            "profit": item_profit
                        })
                        action_summary.append(f"售出仓库{crop_name}x{sold_count}")
            
            # ========== 步骤3b: 成熟就收，与当前盈亏无关 ==========
            # 旧版「市价 <= 成本 就 continue」会让成熟作物永远烂在地里占住地块，
            # 价格再好也轮不出来。收获是释放地块的必要动作，卖不卖另算。
            can_harvest = crop_status.get(key, {}).get("can_harvest", False)
            
            if can_harvest:
                if profitable:
                    logger.info(f"🌾 {site_config.site_name} {crop_name} 可收获")
                else:
                    logger.info(
                        f"🌾 {site_config.site_name} {crop_name} 可收获"
                        f"（市价 {market_price} ≤ 成本 {cost}，先收下不卖）"
                    )
                
                # 收获：URL 优先用页面上的真实链接，结果以地块状态为准
                harvest_result = self.__do_harvest(cookie, site_config, crop, page_html)
                if harvest_result["success"]:
                    harvested_keys.add(key)
                    double_tag = "🌟" if harvest_result.get("double") else ""
                    logger.info(f"✅ {site_config.site_name} 收获 {crop_name} 成功{double_tag}")

                    if not profitable:
                        action_summary.append(f"收获{crop_name}（待涨价出售）")
                    else:
                        # 出售收获物。补种统一放到步骤4：收获后页面状态已变，
                        # 用步骤1的旧状态就地补种会误判，且补种失败后本轮不会重试。
                        # 出售 key 从收获后的页面（含仓库）里读，读不到才退回模板。
                        sell_key = self.__resolve_sell_key(
                            site_config,
                            harvest_result.get("html") or page_html,
                            crop_name, crop["type"], crop["id"]
                        )

                        sell_result = self.__do_sell(cookie, site_config, sell_key)
                        if sell_result["success"]:
                            profit = market_price - cost
                            item_profit += profit
                            logger.info(f"✅ {site_config.site_name} 出售 {crop_name}，利润 {profit}")

                            item_trades.append({
                                "name": crop_name,
                                "source": "收获",
                                "quantity": 1,
                                "double": harvest_result.get("double", False),
                                "profit": profit
                            })
                            double_info = "双倍" if harvest_result.get("double") else ""
                            action_summary.append(f"收获{crop_name}，售出{double_info}")
                        else:
                            logger.warn(f"❌ {site_config.site_name} 出售 {crop_name} 失败：{sell_result.get('message')}")
                else:
                    logger.warn(f"❌ {site_config.site_name} 收获 {crop_name} 失败：{harvest_result.get('message')}")

                # 响应本身就是最新农场页时，滚动更新链接来源，避免用旧页面的失效 token
                if harvest_result.get("state_verified") and harvest_result.get("html"):
                    page_html = harvest_result["html"]

                time.sleep(1)
            
            # 汇总该物品的操作
            if item_trades:
                trades.extend(item_trades)
                total_profit += item_profit

        # ========== 步骤4: 空地主动补种 ==========
        # 旧版只在「收获成功」的同一时刻顺带种植一次，空地/生长中的地块永远不会补种，
        # 且那次种植失败后本轮也不会重试。这里独立成阶段，用收获后的最新页面状态判断空地。
        fresh_page = self.__fetch_farm_page(cookie, site_config)
        if fresh_page:
            crop_status = fresh_page.get("crop_status", crop_status)
            fresh_prices = fresh_page.get("market_prices", {})
            if fresh_prices:
                market_prices.update(fresh_prices)
                cached_prices.update(fresh_prices)
            if fresh_page.get("balance") is not None:
                balance = fresh_page["balance"]
        else:
            logger.warn(f"{site_config.site_name} 补种阶段获取农场页面失败，沿用旧状态")
            # 收获成功的地块旧状态已过期，避免对同一地块重复操作，留到下一轮处理
            for key in harvested_keys:
                stale = dict(crop_status.get(key, {}))
                stale["can_plant"] = False
                crop_status[key] = stale

        # 补种用「收获后」这版页面的真实链接，别用步骤1的旧链接（可能已失效/被换 token）
        plant_html = (fresh_page or {}).get("html") or page_html
        spent = 0
        plant_actions = []
        for key, crop in site_config.crops.items():
            status = crop_status.get(key, {})
            if not status.get("can_plant", False):
                continue

            crop_name = crop["name"]
            cost = crop.get("cost", 0)
            price = market_prices.get(key, 0)
            if price <= cost and not self._plant_when_no_profit:
                logger.debug(
                    f"{site_config.site_name} {crop_name} 市价 {price} <= 成本 {cost}，按配置跳过补种"
                )
                continue
            if price <= cost:
                logger.warn(
                    f"⚠️ {site_config.site_name} {crop_name} 当前市价 {price} <= 成本 {cost}，"
                    f"按配置仍补种（行情变化后可能盈利）"
                )

            # 余额能读到就先算账：硬拼一个注定「魔力不足」的请求只会刷失败日志
            if balance is not None and cost > 0 and spent + cost > balance:
                logger.warn(
                    f"⚠️ {site_config.site_name} {crop_name} 余额不足"
                    f"（可用 {max(balance - spent, 0):,} < 成本 {cost:,}），跳过补种"
                )
                continue

            action = self.__get_crop_action(crop)
            action_name = "种植" if action == "plant" else "养殖"
            logger.info(f"🌱 {site_config.site_name} 空闲地块补种 {crop_name}")
            plant_result = self.__do_plant(cookie, site_config, crop, action, plant_html)
            if plant_result["success"]:
                spent += cost
                plant_actions.append(f"{action_name}{crop_name}")
                logger.info(f"✅ {site_config.site_name} 补种 {crop_name} 成功")
            else:
                logger.warn(f"❌ {site_config.site_name} 补种 {crop_name} 失败：{plant_result.get('message')}")

            if plant_result.get("state_verified") and plant_result.get("html"):
                plant_html = plant_result["html"]
            time.sleep(0.5)

        if plant_actions:
            action_summary.extend(plant_actions)

        # ========== 更新统计 ==========
        if total_profit > 0:
            self._stats["total_profit"] = self._stats.get("total_profit", 0) + total_profit
            self._stats["total_trades"] = self._stats.get("total_trades", 0) + len(trades)
        
        self._stats["last_run"] = time.time()
        
        history = self._stats.get("history", [])
        history.append({
            "time": time.time(),
            "site": site_config.site_name,
            "mode": "智能交易",
            "action": f"交易 {len(trades)} 笔，补种 {len(plant_actions)} 块" if (trades or plant_actions) else "无交易/无空地",
            "profit": total_profit,
            "status": "completed" if (trades or plant_actions) else "partial"
        })
        if len(history) > 20:
            history = history[-20:]
        self._stats["history"] = history
        self._stats["last_result"] = f"智能交易完成，利润 {total_profit} {site_config.currency}"

        if not action_summary:
            action_summary.append("无可交易物品，且无空地需要补种")

        logger.info(
            f"✅ {site_config.site_name} 智能交易完成，总利润 {total_profit} {site_config.currency}，"
            f"补种 {len(plant_actions)} 块"
        )

        return {
            "status": "completed" if (trades or plant_actions) else "partial",
            "message": (
                f"智能交易完成 {len(trades)} 笔交易，补种 {len(plant_actions)} 块，"
                f"总利润 {total_profit} {site_config.currency}"
            ),
            "data": {
                "trades": trades,
                "total_profit": total_profit,
                "market_prices": market_prices,
                "action_summary": action_summary,
                "currency": site_config.currency,
                "site_name": site_config.site_name,
                "mode": "智能交易"
            }
        }

    def __run_harvest_mode(self, cookie: str, site_config: FarmSiteConfig) -> Dict[str, Any]:
        """
        自动收获模式
        逻辑：
        1. 一键收获所有成熟作物/动物
        2. 检查每种作物/动物是否可种植/养殖，如果可以则种植/养殖
        3. 检查仓库物品，如果市场价格高于成本则出售，数量为n则出售n次
        """
        logger.info(f"🌾 {site_config.site_name} 自动收获模式")

        action_summary = []
        total_profit = 0
        trades = []

        # ========== 步骤1: 一键收获 ==========
        harvest_all_result = self.__do_harvest_all(cookie, site_config)
        if harvest_all_result["success"]:
            logger.info(f"✅ {site_config.site_name} 一键收获完成")
            # 不添加到 action_summary，避免通知中出现
        else:
            logger.warn(f"{site_config.site_name} 一键收获失败：{harvest_all_result.get('message')}")

        # ========== 步骤2: 获取农场页面，检查可种植/养殖状态 ==========
        page_data = self.__fetch_farm_page(cookie, site_config)
        if page_data:
            market_prices = page_data.get("market_prices", {})
            crop_status = page_data.get("crop_status", {})
            
            if site_config.site_id not in self._market_prices:
                self._market_prices[site_config.site_id] = {}
            self._market_prices[site_config.site_id].update(market_prices)
            
            logger.info(f"📊 {site_config.site_name} 获取到 {len(market_prices)} 种物品的市场价格")
            
            # ========== 步骤3: 只对「空地」补种 ==========
            # 旧版对「非成熟」的地块一律发种植请求，生长中的地块必被站点拒绝，
            # 日志里全是「种植失败（可能已种植）」。改用 can_plant 精确判断空地，
            # 并按余额拦掉注定「魔力不足」的请求。
            plant_actions = []
            page_html = page_data.get("html", "")
            balance = page_data.get("balance")
            spent = 0
            for key, crop in site_config.crops.items():
                status = crop_status.get(key, {})
                if not status.get("can_plant", False):
                    continue

                cost = crop.get("cost", 0)
                if balance is not None and cost > 0 and spent + cost > balance:
                    logger.warn(
                        f"⚠️ {site_config.site_name} {crop['name']} 余额不足"
                        f"（可用 {max(balance - spent, 0):,} < 成本 {cost:,}），跳过"
                    )
                    continue

                action = self.__get_crop_action(crop)
                action_name = "种植" if action == "plant" else "养殖"

                logger.info(f"🌱 {site_config.site_name} 尝试{action_name} {crop['name']}...")
                plant_result = self.__do_plant(cookie, site_config, crop, action, page_html)
                if plant_result["success"]:
                    spent += cost
                    logger.info(f"✅ {site_config.site_name} {action_name} {crop['name']} 成功")
                    plant_actions.append(f"{action_name}{crop['name']}")
                else:
                    logger.warn(
                        f"❌ {site_config.site_name} {action_name} {crop['name']} 失败："
                        f"{plant_result.get('message')}"
                    )
                time.sleep(0.5)
            
            if plant_actions:
                action_summary.extend(plant_actions)
        else:
            market_prices = self._market_prices.get(site_config.site_id, {})
            logger.warn(f"{site_config.site_name} 获取农场页面失败，跳过种植检查")

        # ========== 步骤4: 检查仓库，按价格出售 ==========
        warehouse_items = self.__fetch_warehouse(cookie, site_config)
        if warehouse_items:
            logger.info(f"📦 {site_config.site_name} 仓库有 {len(warehouse_items)} 种物品")
            
            for item in warehouse_items:
                name = item.get("name", "")
                crop = site_config.get_crop_by_name(name)
                if not crop:
                    continue

                key, crop_data = crop
                cost = crop_data.get("cost", 0)
                market_price = market_prices.get(key, 0)
                quantity = item.get("quantity", 1)
                sell_key = item.get("sell_key", "")

                if market_price > cost and sell_key:
                    sold_count = 0
                    profit = 0
                    for i in range(quantity):
                        sell_result = self.__do_sell(cookie, site_config, sell_key)
                        if sell_result["success"]:
                            sold_count += 1
                            profit += (market_price - cost)
                            logger.info(f"✅ {site_config.site_name} 出售 {name} ({i+1}/{quantity})")
                        else:
                            logger.warn(f"❌ {site_config.site_name} 出售 {name} 失败：{sell_result.get('message')}")
                            break
                        time.sleep(0.3)
                    
                    if sold_count > 0:
                        total_profit += profit
                        trades.append({
                            "name": name,
                            "quantity": sold_count,
                            "profit": profit,
                            "source": "仓库"
                        })
                        action_summary.append(f"售出{name}x{sold_count}")
                        logger.info(f"✅ {site_config.site_name} 仓库 {name} 售出 {sold_count} 个，利润 {profit}")
        else:
            logger.info(f"ℹ️ {site_config.site_name} 仓库为空")

        # ========== 更新统计 ==========
        if total_profit > 0:
            self._stats["total_profit"] = self._stats.get("total_profit", 0) + total_profit
            self._stats["total_trades"] = self._stats.get("total_trades", 0) + len(trades)
        
        self._stats["last_run"] = time.time()
        
        history = self._stats.get("history", [])
        history.append({
            "time": time.time(),
            "site": site_config.site_name,
            "mode": "自动收获",
            "action": f"出售 {len(trades)} 种物品" if trades else "无交易",
            "profit": total_profit,
            "status": "completed"
        })
        if len(history) > 20:
            history = history[-20:]
        self._stats["history"] = history
        self._stats["last_result"] = f"自动收获完成，利润 {total_profit} {site_config.currency}"

        if not action_summary:
            action_summary.append("无操作")

        logger.info(f"✅ {site_config.site_name} 自动收获完成，总利润 {total_profit} {site_config.currency}")
        
        return {
            "status": "completed",
            "message": f"自动收获完成，总利润 {total_profit} {site_config.currency}",
            "data": {
                "trades": trades,
                "total_profit": total_profit,
                "market_prices": market_prices,
                "action_summary": action_summary,
                "currency": site_config.currency,
                "site_name": site_config.site_name,
                "mode": "自动收获"
            }
        }

    # ==================== 任务完成 ====================
    
    def __finish_task(self, result: Dict[str, Any]):
        if self._notify:
            self.__send_notification(result)
        self._update_stats()

    def _update_stats(self):
        try:
            self.update_config({
                "enabled": self._enabled,
                "site_ids": self._site_ids,
                "mode": self._mode,
                "interval_minutes": self._interval_minutes,
                "harvest_interval_minutes": self._harvest_interval_minutes,
                "expire_threshold_minutes": self._expire_threshold_minutes,
                "plant_when_no_profit": self._plant_when_no_profit,
                "notify": self._notify,
                "run_once": False,
                "stats": self._stats,
                "market_prices": self._market_prices
            })
        except Exception as e:
            logger.error(f"更新统计数据失败：{e}")

    def __send_notification(self, result: Dict[str, Any]):
        site_names = self.__get_site_names()
        currency = self.__get_site_currency()
        
        title = f"🌾【农场自动化】"
        
        # 构建通知内容
        lines = []
        lines.append(f"🌐 目标站点：{site_names}")
        
        data = result.get("data", {})
        total_profit = data.get("total_profit", 0)
        
        if total_profit > 0:
            lines.append(f"💰 总利润：{total_profit} {currency}")
        else:
            lines.append("ℹ️ 无可交易物品")
        
        # 详细结果
        details = data.get("details", [])
        if details:
            lines.append("")
            for d in details:
                site_name = d.get("site", "未知")
                detail_result = d.get("result", {})
                
                status = detail_result.get("status")
                if status == "auth_failed":
                    lines.append(f"  • {site_name}：🔐 认证失败")
                    continue
                elif status in ["failed", "error"]:
                    lines.append(f"  • {site_name}：❌ {detail_result.get('message', '失败')}")
                    continue
                
                detail_data = detail_result.get("data", {})
                profit = detail_data.get("total_profit", 0)
                trades = detail_data.get("trades", [])
                site_currency = detail_data.get("currency", "魔力")
                
                # 合并相同物品的售出数量（包括仓库和收获）
                sell_map = {}  # {物品名称: 总数量}
                for trade in trades:
                    name = trade.get("name", "")
                    quantity = trade.get("quantity", 1)
                    if name:
                        sell_map[name] = sell_map.get(name, 0) + quantity
                
                # 构建售出信息
                if sell_map:
                    sell_info = [f"售出{name}x{count}" for name, count in sell_map.items()]
                    msg_parts = []
                    if profit > 0:
                        msg_parts.append(f"利润{profit}{site_currency}")
                    msg_parts.append(f"本次{', '.join(sell_info)}")
                    lines.append(f"  • {site_name}：{', '.join(msg_parts)}")
                else:
                    plant_summary = [
                        item for item in detail_data.get("action_summary", [])
                        if "种植" in item or "养殖" in item
                    ]
                    if plant_summary:
                        lines.append(f"  • {site_name}：空地补种（{', '.join(plant_summary)}）")
                    elif profit > 0:
                        lines.append(f"  • {site_name}：利润{profit}{site_currency}")
                    else:
                        lines.append(f"  • {site_name}：无可交易物品")

        # 累计统计
        lines.append("")
        lines.append(f"📊 累计利润：{self._stats.get('total_profit', 0):,} {currency}")
        lines.append(f"🔄 累计交易：{self._stats.get('total_trades', 0)} 次")

        text = "\n".join(lines)

        self.post_message(
            mtype=NotificationType.Plugin,
            title=title,
            text=text
        )
