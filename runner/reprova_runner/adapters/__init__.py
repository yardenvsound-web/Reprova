"""Replaceable test engines. Each case names its adapter; each adapter is one file here."""
from .api_pytest import ApiPytestAdapter
from .base import RunContext, TestAdapter
from .desktop_plugin import DesktopPluginAdapter
from .web_playwright import WebPlaywrightAdapter

ADAPTERS: dict[str, type[TestAdapter]] = {
    WebPlaywrightAdapter.name: WebPlaywrightAdapter,
    ApiPytestAdapter.name: ApiPytestAdapter,
    DesktopPluginAdapter.name: DesktopPluginAdapter,
}

__all__ = ["ADAPTERS", "RunContext", "TestAdapter"]
