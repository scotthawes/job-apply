#!/usr/bin/env python3
"""Open the Smarkets Ashby form in Brave, fill it, and leave Submit to the user."""

from __future__ import annotations

import argparse
import time
from pathlib import Path

BRAVE = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
DEFAULT_URL = "https://jobs.ashbyhq.com/smarkets/3038bed9-d75e-45b9-9283-9db6b4ab93f8/application"
DEFAULT_RESUME = "/Users/Scott/cv/pdf/scott-hawes-data-engineer.pdf"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--resume", default=DEFAULT_RESUME)
    parser.add_argument("--why-file", default=str(Path(__file__).resolve().parent.parent / "data" / "smarkets-why.txt"))
    parser.add_argument("--wait-minutes", type=int, default=15)
    args = parser.parse_args()

    why = Path(args.why_file).read_text(encoding="utf-8").strip()

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, executable_path=BRAVE)
        page = browser.new_page()
        page.goto(args.url, wait_until="networkidle", timeout=60000)
        page.wait_for_selector("#_systemfield_name", timeout=30000)

        page.fill("#_systemfield_name", "Scott Hawes")
        page.fill("#_systemfield_email", "scottlhawes@gmail.com")
        page.set_input_files("#_systemfield_resume", args.resume)
        page.fill("#phone", "+44 7538 554221")
        page.fill('[id="83f460aa-f465-44f7-9c53-504caff721eb"]', "Bristol, UK")
        page.fill("#question_55120518", "https://www.linkedin.com/in/scott-hawes/")
        page.fill('[id="af7ce446-dd04-4219-9b19-fa2c321553dd"]', why)
        heard = page.locator("fieldset", has_text="How did you hear about this job?")
        heard.locator("label", has_text="LinkedIn").first.scroll_into_view_if_needed()
        heard.locator("label", has_text="LinkedIn").first.click()
        right = page.locator("fieldset", has_text="What is your right to work status in the UK?")
        right.locator("label", has_text="British or Irish citizen").first.scroll_into_view_if_needed()
        right.locator("label", has_text="British or Irish citizen").first.click()
        page.fill("#question_55120521", "3 months")
        page.locator('button[data-option="yes"]').first.click()
        page.fill("#question_55120960", "£70,000–£80,000")

        print("ASHBY_FILLED: form filled; NOT submitted. Browser left open for user review.", flush=True)
        deadline = time.time() + args.wait_minutes * 60
        submitted = False
        while time.time() < deadline:
            if page.is_closed():
                break
            try:
                body = page.locator("body").inner_text(timeout=2000)
            except Exception:
                body = ""
            lowered = body.lower()
            if "application submitted" in lowered or "successfully submitted" in lowered or "thank you for applying" in lowered:
                submitted = True
                break
            page.wait_for_timeout(3000)

        print(f"ASHBY_DONE submitted={submitted} closed={page.is_closed()}", flush=True)
        try:
            if not page.is_closed():
                browser.close()
        except Exception:
            pass
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
