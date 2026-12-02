# -*- coding: utf-8 -*-
"""Capture system screenshots for 成果报告."""
from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent / "_assets"
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://192.171.179.65:3300"


def shot(page, name: str, full: bool = False) -> Path:
    path = OUT / f"{name}.png"
    page.screenshot(path=str(path), full_page=full)
    print("saved", path)
    return path


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            locale="zh-CN",
        )
        page = context.new_page()
        page.set_default_timeout(60000)

        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(5000)
        shot(page, "01_login")

        # login form
        user = page.locator('input[type="text"]').first
        pwd = page.locator('input[type="password"]').first
        user.fill("admin")
        pwd.fill("123456")
        for sel in [
            'input[placeholder*="验证"]',
            'input[placeholder*="校验"]',
            'input[placeholder*="验证码"]',
        ]:
            loc = page.locator(sel)
            if loc.count():
                loc.first.fill("0000")
                break
        page.locator('button:has-text("登录"), .ant-btn-primary').first.click()
        page.wait_for_timeout(6000)
        shot(page, "02_home")

        # dump menu text then click likely AI menus
        text = page.inner_text("body")
        (OUT / "page_text.txt").write_text(text[:12000], encoding="utf-8")
        print("page_text chars", len(text))

        for label, name in [
            ("智能", "03_ai_menu"),
            ("问答", "04_qa"),
            ("查询", "05_query"),
            ("报告", "06_report"),
            ("知识", "07_kb"),
            ("运维", "08_ops"),
            ("分析", "09_analysis"),
        ]:
            try:
                loc = page.get_by_text(label, exact=False).first
                loc.click(timeout=2500)
                page.wait_for_timeout(2500)
                shot(page, name)
            except Exception as exc:  # noqa: BLE001
                print("skip", label, exc)

        browser.close()


if __name__ == "__main__":
    main()
