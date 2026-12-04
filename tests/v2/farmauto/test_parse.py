"""FarmAuto 离线回归测试：种植/养殖/收获失败误判、URL 模板拼接、余额判断。

不联网、不需要 MoviePilot 运行时。运行：pytest tests/v2/farmauto -q
"""
import logging
import sys
import types
from pathlib import Path

import pytest

PLUGIN_DIR = Path(__file__).resolve().parents[3] / "plugins.v2" / "farmauto"


def _bootstrap():
    """给 sites/*.py 提供 app.log.logger，并把插件目录注册成可导入的包。"""
    if "app.log" not in sys.modules:
        app = sys.modules.setdefault("app", types.ModuleType("app"))
        log_mod = types.ModuleType("app.log")
        log_mod.logger = logging.getLogger("farmauto-test")
        app.log = log_mod
        sys.modules["app.log"] = log_mod
    pkg = sys.modules.get("farmauto")
    if pkg is None:
        pkg = types.ModuleType("farmauto")
        sys.modules["farmauto"] = pkg
    if not getattr(pkg, "__path__", None):
        pkg.__path__ = [str(PLUGIN_DIR)]


_bootstrap()

from farmauto.sites.base import FarmSiteConfig  # noqa: E402
from farmauto.sites.hdclone import HdCloneConfig  # noqa: E402
from farmauto.sites.playlet import PlayLetConfig  # noqa: E402


def _farm_page(plot_links: str, extra: str = "") -> str:
    """拼一个够长的假农场页（>800 字符，含菜市场/魔力标记）。"""
    filler = "农场种植物说明文字。" * 80
    return f"""<html><body>
<h1>农场</h1><p>当前魔力值 411,651.0</p>
{extra}
<h2>菜市场</h2><table><tr><td>小麦</td><td>591</td></tr></table>
<div class="farm-grid">{plot_links}</div>
<h2>仓库</h2><p>暂无物品</p>
<p>{filler}</p>
</body></html>"""


RIPE_WHEAT = '<a href="?action=harvest&type=crop&id=1">收获</a>'
EMPTY_WHEAT = '<a href="?action=plant&type=crop&id=1">种植</a>'
GROWING_WHEAT = '<span>生长中 12:30</span>'
RIPE_POTATO = '<a href="?action=harvest&type=crop&id=4">收获</a>'


class TestSuccessDetection:
    def test_success_not_poisoned_by_unrelated_copy(self):
        """页面别处出现「失败」不该把真成功的收获判成失败（PlayLet 的真实故障）。"""
        html = _farm_page(
            EMPTY_WHEAT + RIPE_POTATO,
            extra=(
                '<div class="alert alert-success">收获成功！获得 小麦 x1</div>'
                '<p class="tips">若操作失败请刷新页面重试</p>'
            ),
        )
        result = PlayLetConfig().parse_harvest_result(html)
        assert result["success"] is True

    def test_explicit_failure_reason_is_surfaced(self):
        html = _farm_page(
            EMPTY_WHEAT,
            extra='<div class="alert alert-danger">养殖失败：魔力不足，需要 120000</div>',
        )
        result = HdCloneConfig().parse_plant_result(html, "breed")
        assert result["success"] is False
        assert "魔力不足" in result["message"]

    def test_bare_word_error_no_longer_fails(self):
        html = _farm_page(
            EMPTY_WHEAT,
            extra=(
                '<div class="alert">种植成功</div>'
                '<div class="footer">错误反馈请联系管理</div>'
            ),
        )
        assert PlayLetConfig().parse_plant_result(html, "plant")["success"] is True


class TestActionLink:
    def test_extra_params_are_preserved(self):
        """站点给链接加了 hash/token 时，必须原样复用，否则请求被拒。"""
        html = _farm_page(
            '<a href="?action=breed&amp;type=animal&amp;id=6&amp;hash=abc123">养殖</a>'
        )
        site = HdCloneConfig()
        url = site.resolve_action_url(html, "breed", "animal", 6)
        assert "hash=abc123" in url
        assert url.startswith("https://pt.hdclone.top/magic_farm.php?")

    def test_falls_back_to_template_without_page(self):
        site = PlayLetConfig()
        assert site.resolve_action_url(None, "plant", "crop", 1).endswith(
            "?action=plant&type=crop&id=1"
        )

    def test_id_first_param_order_still_detected(self):
        html = _farm_page('<a href="?id=3&type=animal&action=harvest&extra=1">收获</a>')
        status = PlayLetConfig().parse_plot_status(html, log=False)
        assert status["animal_3"]["can_harvest"] is True


class TestStateVerification:
    def test_harvest_verified_by_plot_turning_empty(self):
        site = PlayLetConfig()
        after = _farm_page(EMPTY_WHEAT + RIPE_POTATO)
        assert site.verify_plot_action(after, "harvest", "crop", 1) is True

    def test_harvest_failure_when_plot_still_ripe(self):
        site = PlayLetConfig()
        before = _farm_page(RIPE_WHEAT + RIPE_POTATO)
        assert site.verify_plot_action(before, "harvest", "crop", 1) is False

    def test_plant_verified_when_plot_is_growing(self):
        site = HdCloneConfig()
        after = _farm_page('<a href="?action=breed&type=animal&id=8">养殖</a>' + GROWING_WHEAT)
        assert site.verify_plot_action(after, "breed", "animal", 6) is True

    def test_plant_failure_when_plot_still_empty(self):
        site = HdCloneConfig()
        html = _farm_page(
            '<a href="?action=breed&type=animal&id=6">养殖</a>'
            '<a href="?action=breed&type=animal&id=8">养殖</a>'
        )
        assert site.verify_plot_action(html, "breed", "animal", 6) is False

    def test_message_only_response_is_inconclusive(self):
        assert PlayLetConfig().verify_plot_action("<html>收获成功</html>", "harvest", "crop", 1) is None

    def test_growing_card_without_any_link_counts_as_success(self):
        # 整页零操作链接 = 所有地块都在生长中；该作物卡片确实在页面上 → 说明已种上
        html = _farm_page('<div class="farm-item"><h3>小麦</h3><span>生长中</span></div>')
        site = PlayLetConfig()
        assert site.verify_plot_action(html, "plant", "crop", 1) is True
        # 页面上找不到该作物卡片时不能瞎猜
        assert site.verify_plot_action(html, "plant", "crop", 2) is None


class TestBalance:
    @pytest.mark.parametrize("html,expected", [
        ("<p>当前魔力值 411,651.0</p>", 411651),
        ("<p>魔力：1,200</p>", 1200),
        ("<p>什么都没有</p>", None),
        # 不是余额的写法必须读不出来，否则会误判「余额不足」全部跳过补种
        ("<p>今日已消耗魔力 1000</p>", None),
    ])
    def test_parse_balance(self, html, expected):
        assert PlayLetConfig().parse_balance(html) == expected
