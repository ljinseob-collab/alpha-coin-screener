#!/usr/bin/env python3
"""리브랜딩 보정 화면 캡처 — 로컬 docs/ 를 띄워 PC·모바일 목록/상세를 확인한다."""
import asyncio
import http.server
import os
import socketserver
import threading

from playwright.async_api import async_playwright

PORT = 8791
ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs")
OUT = "/workspace/downloads"


def serve():
    os.chdir(ROOT)
    handler = http.server.SimpleHTTPRequestHandler
    httpd = socketserver.TCPServer(("127.0.0.1", PORT), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


async def main():
    httpd = serve()
    url = f"http://127.0.0.1:{PORT}/index.html?v=rebrand1"
    async with async_playwright() as p:
        b = await p.chromium.launch()

        # PC
        ctx = await b.new_context(viewport={"width": 1440, "height": 1000}, locale="ko-KR")
        page = await ctx.new_page()
        await page.goto(url, wait_until="networkidle", timeout=60000)
        await page.wait_for_timeout(1200)
        # 실시간 새로고침이 스냅샷을 덮지 않도록 API 차단(스냅샷만 보기)
        await page.screenshot(path=f"{OUT}/alpha-rebrand-pc-top.png")
        await page.fill("#q", "APM")
        await page.wait_for_timeout(700)
        row = page.locator('.row[data-sym="APM"]').first
        print("PC APM row:", (await row.inner_text()).replace("\n", " | ")[:260])
        await page.screenshot(path=f"{OUT}/alpha-rebrand-pc-apm-row.png")
        await row.click()
        await page.wait_for_timeout(800)
        print("PC APM modal head:", (await page.locator(".m-name").first.inner_text())[:260])
        await page.screenshot(path=f"{OUT}/alpha-rebrand-pc-apm-modal.png")
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(300)

        await page.fill("#q", "TITN")
        await page.wait_for_timeout(600)
        row2 = page.locator('.row[data-sym="TITN"]').first
        print("PC TITN row:", (await row2.inner_text()).replace("\n", " | ")[:260])
        await row2.click()
        await page.wait_for_timeout(700)
        print("PC TITN modal head:", (await page.locator(".m-name").first.inner_text())[:260])
        await page.screenshot(path=f"{OUT}/alpha-rebrand-pc-titn-modal.png")
        await ctx.close()

        # 모바일
        ctx = await b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True,
                                  has_touch=True, device_scale_factor=2, locale="ko-KR",
                                  user_agent=("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                                              "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
                                              "Mobile/15E148 Safari/604.1"))
        page = await ctx.new_page()
        await page.goto(url, wait_until="networkidle", timeout=60000)
        await page.wait_for_timeout(1200)
        await page.screenshot(path=f"{OUT}/alpha-rebrand-mobile-top.png")
        await page.fill("#q", "APM")
        await page.wait_for_timeout(700)
        card = page.locator('.card[data-sym="APM"]').first
        if await card.count() == 0:
            card = page.locator('[data-sym="APM"]').first
        print("MO APM card:", (await card.inner_text()).replace("\n", " | ")[:300])
        await page.screenshot(path=f"{OUT}/alpha-rebrand-mobile-apm-card.png")
        await card.click()
        await page.wait_for_timeout(800)
        print("MO APM modal:", (await page.locator(".m-name").first.inner_text())[:300])
        await page.screenshot(path=f"{OUT}/alpha-rebrand-mobile-apm-modal.png")
        await ctx.close()
        await b.close()
    httpd.shutdown()


asyncio.run(main())
