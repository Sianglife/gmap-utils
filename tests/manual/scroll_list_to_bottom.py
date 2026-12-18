"""Open a Google Maps list in Chrome and observe lazy loading at the bottom."""

import argparse
import re
import sys
from time import monotonic

from selenium import webdriver
from selenium.common.exceptions import (
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


# Use the same scroll panel and place rows as the crawler.
SCROLL_PANEL = (By.CSS_SELECTOR, ".m6QErb.DxyBCb.kA9KIf.dS8AEf.XiKgde.ecceSd.ussYcc.niPYPd")
ROW = (By.CSS_SELECTOR, ".SMP2wb.fHEb6e")
TOTAL_FIELD = (By.CSS_SELECTOR, ".wuvLZe h2")


def count_rows(driver):
    return len(driver.find_element(*SCROLL_PANEL).find_elements(*ROW))


def read_page_total(driver):
    for header in driver.find_elements(*TOTAL_FIELD):
        try:
            count_text = header.text.partition("·")[2]
        except StaleElementReferenceException:
            continue
        match = re.search(r"\d+(?:,\d{3})*", count_text)
        if match:
            return int(match[0].replace(",", ""))
    return None


def check_loading(driver, timeout: int, expected_count: int | None) -> int:
    wait = WebDriverWait(driver, timeout, ignored_exceptions=(StaleElementReferenceException,))
    loaded = wait.until(count_rows, "清單或首批地點未出現")
    if expected_count is None:
        expected_count = read_page_total(driver)
    initial_total = expected_count if expected_count is not None else "未知"
    print(f"初始已載入 {loaded} 筆，預期總數 {initial_total}", flush=True)

    def more_rows(browser):
        count = count_rows(browser)
        return count if count > loaded else False

    jumps = 0
    while expected_count is None or loaded < expected_count:
        panel = wait.until(EC.visibility_of_element_located(SCROLL_PANEL), "清單捲動區未出現")
        jumps += 1
        started = monotonic()
        driver.execute_script("arguments[0].scrollTop = arguments[0].scrollHeight", panel)
        print(f"第 {jumps} 次跳到底部，從 {loaded} 筆開始等待下一批", flush=True)
        previous_count = loaded
        try:
            loaded = wait.until(more_rows)
        except TimeoutException:
            elapsed = monotonic() - started
            print(f"等待 {elapsed:.2f} 秒後仍為 {loaded} 筆")
            if expected_count is None:
                print("TOTAL_UNAVAILABLE 無法確認是否已載完整，可用 --expected-count 指定總數")
            else:
                print(f"LOAD_INCOMPLETE 等待期限內未新增地點，仍未達到預期的 {expected_count} 筆")
            return 1

        elapsed = monotonic() - started
        print(f"等待 {elapsed:.2f} 秒後載入 {loaded - previous_count} 筆，累計 {loaded} 筆", flush=True)
        if expected_count is None:
            expected_count = read_page_total(driver)

    if loaded != expected_count:
        print(f"COUNT_MISMATCH 載入 {loaded} 筆，預期 {expected_count} 筆")
        return 1
    if not jumps:
        print("NO_PAGINATION 首批已載入全部地點，請使用會分批載入的清單")
        return 1
    print(f"PASS 共跳到底部 {jumps} 次，已載入全部 {loaded} 筆地點")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("list_url", help="Public Google Maps list URL")
    parser.add_argument(
        "--timeout", type=int, default=30, help="Seconds to wait for each batch (default: 30)"
    )
    parser.add_argument("--expected-count", type=int, help="Override the total shown by Google Maps")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.expected_count is not None and args.expected_count < 0:
        parser.error("--expected-count must be nonnegative")

    options = webdriver.ChromeOptions()
    options.add_argument("--force-device-scale-factor=0.25")
    try:
        with webdriver.Chrome(options=options) as driver:
            driver.get(args.list_url)
            return check_loading(driver, args.timeout, args.expected_count)
    except KeyboardInterrupt:
        print("測試已中止", file=sys.stderr)
        return 130
    except WebDriverException as error:
        print(f"{type(error).__name__} {error.msg}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
