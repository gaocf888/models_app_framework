# -*- coding: utf-8 -*-
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent / "_assets"
BASE = "http://192.171.179.65:3300"


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN").new_page()
        page.set_default_timeout(45000)
        page.goto(BASE + "/", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        page.locator('input[type="text"]').first.fill("admin")
        page.locator('input[type="password"]').first.fill("123456")
        cap = page.locator('input[placeholder*="验证"]')
        if cap.count():
            cap.first.fill("0000")
        page.locator('button:has-text("登录")').first.click()
        page.wait_for_timeout(5000)

        mapping = [
            ("智能问答", "04_qa.png"),
            ("生成报告", "06_report.png"),
            ("知识库管理", "07_kb.png"),
            ("数据查询", "05_query.png"),
            ("系统管理", "08_ops.png"),
        ]
        for label, fname in mapping:
            try:
                page.get_by_text(label, exact=True).first.click()
                page.wait_for_timeout(3500)
                page.screenshot(path=str(OUT / fname))
                print("saved", fname)
            except Exception as exc:  # noqa: BLE001
                print("fail", label, exc)
        # also refresh home
        page.get_by_text("智能问答", exact=True).first.click()
        page.wait_for_timeout(2000)
        page.screenshot(path=str(OUT / "02_home.png"))
        print("saved 02_home.png")
        browser.close()


if __name__ == "__main__":
    main()
