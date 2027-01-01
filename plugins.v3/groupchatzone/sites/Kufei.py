from typing import Optional, Tuple

from lxml import etree

from app.sdk.logging import logger  # pyright: ignore[reportMissingImports]
from .NexusPHP import NexusPHPHandler


class KufeiHandler(NexusPHPHandler):
    """
    库非 (kufei.org) 站点处理器。

    站点特点：
    - NexusPHP 架构，群聊区为标准 shoutbox.php
    - 站点位于 Cloudflare 之后：建议在 MoviePilot 站点设置中开启
      「浏览器渲染」，插件会自动通过浏览器上下文完成喊话与抓取
      （配置了 FlareSolverr 时同样支持）
    - 聊天区使用 kufei 自定义主题，消息行兼容标准表格与 DIV 布局
    """

    def match(self) -> bool:
        """判断是否为库非站点。"""
        name = (self.site_name or "").strip()
        url = (self.site_url or "").lower()
        return "库非" in name or "kufei" in name.lower() or "kufei.org" in url

    @staticmethod
    def _is_access_denied(text: str) -> bool:
        """检测响应是否为未登录 / Cloudflare 拦截页。"""
        if not text:
            return False
        lower = text.lower()
        signals = (
            "游客不允许",
            "拒绝访问",
            "just a moment",
            "cf-browser-verification",
            "checking your browser",
        )
        return any(s in text or s in lower for s in signals)

    def _extract_feedback_candidates(self, html) -> list:
        """按优先级兼容多种聊天区 DOM 结构，取前 10 条消息节点。"""
        candidates = []
        # 1) 标准 NexusPHP shoutbox 表格行
        candidates.extend(html.xpath("//tr[td[@class='shoutrow']][position() <= 10]"))
        if candidates:
            return candidates
        # 2) 无 class 的表格行（部分主题会去掉 shoutrow 样式）
        candidates = html.xpath("//table//tr[td[position() >= 2]][position() <= 10]")
        if candidates:
            return candidates
        # 3) DIV 布局聊天区（自定义主题常见）
        candidates = html.xpath(
            "//div[contains(translate(@class,'CHAT','chat'),'chat')][position() <= 10]"
        )
        return candidates

    def send_messagebox(self, message: str = None, callback=None) -> Tuple[bool, str]:
        """发送群聊区消息并抓取系统反馈。"""
        result = super().send_messagebox(message, callback)
        try:
            if not result[0]:
                return result

            username = self.get_username()
            if not username:
                return result

            response = self._send_get_request(self.shoutbox_url)
            if not response:
                return result

            # Cookie 失效或 Cloudflare 拦截时给出可操作提示
            if self._is_access_denied(getattr(response, "text", "")):
                logger.warning(
                    f"站点 {self.site_name} 群聊区返回拦截页（游客不允许 / Cloudflare 质疑）。"
                    "请检查 Cookie 是否有效；若站点开启 Cloudflare 防护，"
                    "请在 MoviePilot 站点设置中开启浏览器渲染（render）。"
                )
                return result

            html = etree.HTML(response.text)
            if html is None:
                return result

            feedbacks = []
            for node in self._extract_feedback_candidates(html):
                content = " ".join(
                    t.strip() for t in node.xpath(".//text()") if t and t.strip()
                )
                if not content:
                    continue
                # 只关心系统/机器人对当前用户的回复，排除自己发送的原文
                if f"@{username}" in content and (message or "") not in content:
                    feedbacks.append(content)

            if feedbacks:
                result = (True, feedbacks[0])

            self._last_message_result = result[1] if result[0] else None
            return result
        except Exception as e:
            logger.error(f"库非获取反馈消息失败: {str(e)}")
            return result

    def get_username(self) -> Optional[str]:
        """获取用户名（库非站点兼容用户数据缺失时从群聊区自我识别）。"""
        username = super().get_username()
        if username:
            return username
        # SiteOper 无用户数据时，尝试从 index.php 页面提取
        try:
            from urllib.parse import urljoin
            response = self._send_get_request(urljoin(self.site_url, "/index.php"))
            if not response:
                return None
            html = etree.HTML(response.text)
            if html is None:
                return None
            nodes = html.xpath(
                "//a[contains(@href,'userdetails.php')]/b/text()"
                " | //a[contains(@href,'userdetails.php')]/text()"
            )
            for text in nodes:
                text = (text or "").strip()
                if text and text.lower() not in ("logout", "登出", "控制面板"):
                    logger.info(f"库非: 从 index.php 提取到用户名 {text}")
                    return text
        except Exception as e:
            logger.error(f"库非: 从站点页面提取用户名失败: {str(e)}")
        return None
