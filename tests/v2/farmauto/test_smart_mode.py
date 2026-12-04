"""FarmAuto 智能交易模式端到端回归（本地假站点，不联网）。

覆盖两件事：
1. 收获/补种请求必须复用页面上带 hash 的真实链接，而不是模板拼出来的 URL；
2. 站点不返回「成功」文案时，靠地块状态也要正确判定为成功（旧版会误报失败）。
"""
import logging
import sys
import types
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

PLUGIN_DIR = Path(__file__).resolve().parents[3] / "plugins.v2" / "farmauto"


def _module(name, **attrs):
    mod = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    sys.modules[name] = mod
    return mod


def _bootstrap():
    if sys.modules.get("_farmauto_stubs"):
        return
    sys.modules["_farmauto_stubs"] = True

    logger = logging.getLogger("farmauto-e2e")

    app = _module("app")
    _module("app.log", logger=logger)
    _module("app.core")
    _module("app.core.event", Event=object, eventmanager=types.SimpleNamespace(
        register=lambda *a, **kw: (lambda fn: fn)))

    class _PluginBase:
        def __init__(self, *args, **kwargs):
            self.posted = []

        def init_plugin(self, config=None):
            pass

        def update_config(self, config):
            self.config = config

        def post_message(self, **kwargs):
            self.posted.append(kwargs)

    _module("app.plugins", _PluginBase=_PluginBase)
    _module("app.schemas", NotificationType=types.SimpleNamespace(Plugin="Plugin"))
    _module("app.schemas.types", EventType=types.SimpleNamespace(PluginAction="PluginAction"))

    class _Site:
        def __init__(self, domain="playlet.cc", cookie="uid=1; pass=2"):
            self.domain = domain
            self.url = f"https://{domain}"
            self.cookie = cookie

    class _SiteOper:
        def get_by_domain(self, domain):
            return _Site(domain)

        def list(self):
            return []

    _module("app.db")
    _module("app.db.site_oper", SiteOper=_SiteOper)

    _module("apscheduler")
    _module("apscheduler.triggers")
    _module("apscheduler.triggers.interval", IntervalTrigger=lambda **kw: kw)

    pkg = _module("farmauto")
    pkg.__path__ = [str(PLUGIN_DIR)]


def _load_plugin():
    """按包的形式加载插件 __init__.py（它 import .sites / .net_util，必须有 __path__）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "farmauto", PLUGIN_DIR / "__init__.py", submodule_search_locations=[str(PLUGIN_DIR)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["farmauto"] = module
    spec.loader.exec_module(module)
    return module


_bootstrap()
farmauto = _load_plugin()

from farmauto import net_util  # noqa: E402
from farmauto.sites.playlet import PlayLetConfig  # noqa: E402


class FakeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code


class FakeFarm:
    """最小的假农场：只有 crop_1 一块地，按请求切换 成熟/空地/生长中。"""

    def __init__(self):
        self.state = "ripe"           # ripe / empty / growing
        self.warehouse = {}           # {name: sell_key}
        self.requests = []

    def _link(self, action, item_type, item_id):
        return (f'<a href="?action={action}&type={item_type}&id={item_id}'
                f'&amp;hash=TOKEN-{action}-{item_id}">按钮</a>')

    def _plot(self):
        if self.state == "ripe":
            return self._link("harvest", "crop", 1)
        if self.state == "empty":
            return self._link("plant", "crop", 1)
        return "<span>生长中 12:30</span>"

    def _warehouse(self):
        if not self.warehouse:
            return "<h2>仓库</h2><p>暂无物品</p>"
        rows = "".join(
            f'<tr><td>刚刚</td><td>{name}</td><td>1</td><td>5 天</td>'
            f'<td><a href="?action=sell&key={key}">出售</a></td></tr>'
            for name, key in self.warehouse.items()
        )
        return f'<h2>仓库</h2><table class="warehouse-table">{rows}</table>'

    def page(self):
        filler = "农场说明文字。" * 100
        return f"""<html><body>
<p>当前魔力值 500,000.0</p>
<div class="farm-grid"><div class="farm-item"><h3>小麦</h3>{self._plot()}</div></div>
<h2>菜市场</h2>
<div class="market-category"><h3>农作物种植区</h3>
  <table><tr><td>小麦</td><td>591</td></tr><tr><td>玉米</td><td>900</td></tr>
  <tr><td>花生</td><td>1000</td></tr><tr><td>土豆</td><td>1000</td></tr></table>
</div>
<div class="market-category"><h3>动物养殖区</h3>
  <table><tr><td>鸡</td><td>900</td></tr><tr><td>猪</td><td>1000</td></tr>
  <tr><td>羊</td><td>1000</td></tr><tr><td>牛</td><td>1000</td></tr></table>
</div>
{self._warehouse()}
<p>{filler}</p>
</body></html>"""

    def get(self, url, **kwargs):
        self.requests.append(url)
        query = parse_qs(urlsplit(url).query)
        action = (query.get("action") or [""])[0]
        if action == "harvest":
            self.state = "empty"
            # 收获物进仓库，出售 key 与模板不同（带后缀），用来验证真实 key 被复用
            self.warehouse["小麦"] = "crop_1_7788"
        elif action == "plant":
            self.state = "growing"
        elif action == "sell":
            self.warehouse.pop("小麦", None)
            return FakeResponse(self.page() + '<div class="alert">出售成功</div>')
        return FakeResponse(self.page())


@pytest.fixture()
def farm(monkeypatch):
    fake = FakeFarm()
    monkeypatch.setattr(net_util, "get", fake.get)
    monkeypatch.setattr(farmauto.time, "sleep", lambda *_: None)
    return fake


def _plugin():
    plugin = farmauto.FarmAuto()
    plugin._enabled = True
    plugin._site_ids = ["playlet"]
    plugin._mode = farmauto.FarmAuto.MODE_SMART
    plugin._notify = False
    plugin._plant_when_no_profit = True
    return plugin


def test_harvest_and_plant_use_page_links_and_plot_state(farm):
    result = _plugin()._FarmAuto__run_smart_mode("uid=1; pass=2", PlayLetConfig())

    # 1) 收获/补种都用了页面上带 hash 的真实链接
    harvest = [u for u in farm.requests if "action=harvest" in u]
    plant = [u for u in farm.requests if "action=plant" in u]
    assert harvest and all("hash=TOKEN-harvest-1" in u for u in harvest)
    assert plant and all("hash=TOKEN-plant-1" in u for u in plant)

    # 2) 站点全程没给「收获成功」「种植成功」文案，仍应判定成功
    assert result["data"]["total_profit"] == 91
    assert [t["source"] for t in result["data"]["trades"]] == ["收获"]
    assert any("种植小麦" in s for s in result["data"]["action_summary"])

    # 3) 出售复用了仓库里的真实 key，而不是模板 crop_1
    sells = [u for u in farm.requests if "action=sell" in u]
    assert sells and all("key=crop_1_7788" in u for u in sells)


def test_ripe_crop_is_harvested_even_when_price_below_cost(farm, monkeypatch):
    # 小麦市价砍到 400（< 成本 500）：成熟了也必须收，否则地块永远出不来
    monkeypatch.setattr(PlayLetConfig, "parse_market_prices",
                        lambda self, html: {"crop_1": 400})
    result = _plugin()._FarmAuto__run_smart_mode("uid=1; pass=2", PlayLetConfig())

    assert any("action=harvest" in u for u in farm.requests)
    assert result["data"]["total_profit"] == 0
    assert any("待涨价出售" in s for s in result["data"]["action_summary"])
    assert not [u for u in farm.requests if "action=sell" in u]
