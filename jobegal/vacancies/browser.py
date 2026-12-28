"""Optional rendering of inline public UI only. Browser has no network access."""

import asyncio

from .public import LIMIT, Denied


async def render(html):
    from playwright.async_api import async_playwright

    async with asyncio.timeout(12), async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, chromium_sandbox=True)
        try:
            ctx = await browser.new_context(offline=True, service_workers="block")
            await ctx.route("**/*", lambda route: route.abort())
            page = await ctx.new_page()
            policy = """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">"""
            await page.set_content(policy + html, timeout=4000)
            for _ in range(3):
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await page.wait_for_timeout(250)
            result = await page.content()
            if len(result.encode()) > LIMIT:
                raise Denied("rendered content too large")
            return result
        finally:
            await browser.close()
