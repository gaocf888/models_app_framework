# -*- coding: utf-8 -*-
"""Capture system screenshots for 验收资料（登录后按菜单逐页截图）。"""
from __future__ import annotations

from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent / "_assets"
OUT.mkdir(parents=True, exist_ok=True)
BASE = "http://192.171.179.65:3300"


def shot(page, name: str, full: bool = False) -> Path:
    path = OUT / f"{name}.png"
    page.screenshot(path=str(path), full_page=full)
    print("saved", path, path.stat().st_size)
    return path


def try_click_text(page, *labels: str, timeout: int = 3000) -> bool:
    for label in labels:
        try:
            loc = page.get_by_text(label, exact=False)
            if loc.count() == 0:
                continue
            loc.first.click(timeout=timeout)
            page.wait_for_timeout(2200)
            return True
        except Exception as exc:  # noqa: BLE001
            print("click fail", label, exc)
    return False


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        page = context.new_page()
        page.set_default_timeout(60000)

        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        shot(page, "01_login")

        user = page.locator('input[type="text"]').first
        pwd = page.locator('input[type="password"]').first
        user.fill("admin")
        pwd.fill("123456")
        for sel in [
            'input[placeholder*="验证"]',
            'input[placeholder*="校验"]',
            'input[placeholder*="验证码"]',
            'input[placeholder*="code" i]',
        ]:
            loc = page.locator(sel)
            if loc.count():
                loc.first.fill("0000")
                break
        # also try third text input as captcha
        texts = page.locator('input[type="text"]')
        if texts.count() >= 2:
            try:
                texts.nth(1).fill("0000")
            except Exception:
                pass

        clicked = False
        for sel in ['button:has-text("登录")', ".ant-btn-primary", 'button[type="submit"]']:
            loc = page.locator(sel)
            if loc.count():
                loc.first.click()
                clicked = True
                break
        if not clicked:
            page.keyboard.press("Enter")
        page.wait_for_timeout(7000)
        shot(page, "02_home")

        text = page.inner_text("body")
        (OUT / "page_text.txt").write_text(text[:20000], encoding="utf-8")
        print("--- page_text preview ---\n", text[:1500].replace("\n", " | "))

        # Prefer exact menu labels from portal
        menu_shots = [
            (("智能问答", "问答"), "03_ai_menu"),
            (("数据查询", "查询"), "05_query"),
            (("生成报告", "报告"), "06_report"),
            (("知识库管理", "知识库", "知识"), "07_kb"),
            (("系统管理", "运维", "管理"), "08_ops"),
        ]
        for labels, name in menu_shots:
            ok = try_click_text(page, *labels)
            print("menu", labels[0], "ok=", ok)
            if name == "05_query":
                # try run a sample NL query so result area is not empty
                box = page.locator('input[placeholder*="自然语言"], textarea[placeholder*="自然语言"], input[placeholder*="查询"]')
                if box.count():
                    box.first.fill("朝阳区最近一周分层标沉降情况")
                    if try_click_text(page, "查询"):
                        page.wait_for_timeout(8000)
            if name == "08_ops":
                # expand 系统管理 then open 用户管理 for a real ops page
                try_click_text(page, "用户管理", "角色管理", "菜单管理")
                page.wait_for_timeout(2000)
            shot(page, name)

        # QA result page: stay on chatbot and also capture as 04_qa
        try_click_text(page, "智能问答", "问答")
        page.wait_for_timeout(1500)
        shot(page, "04_qa")

        # analysis if exists
        if try_click_text(page, "分析", "数据分析"):
            shot(page, "09_analysis")
        else:
            # reuse report/query visual if no dedicated analysis page
            shot(page, "09_analysis")

        browser.close()


if __name__ == "__main__":
    main()
