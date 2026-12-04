"""Browser adapter for the Personal List Crawler."""

from collections.abc import Iterator
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class CrawlIssue:
    code: str
    message: str


@dataclass(frozen=True)
class ListMetadata:
    name: str | None = None
    expected_count: int | None = None
    end_reached: bool = False
    issues: tuple[CrawlIssue, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ListItem:
    url: str | None
    note: str | None = None
    error: str | None = None
    note_warning: str | None = None

def fetch_list_urls(
    list_url: str, *, headless: bool = False
) -> Iterator[ListMetadata | ListItem]:
    from selenium import webdriver
    from selenium.common.exceptions import TimeoutException
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    LIST_PANEL = (By.CSS_SELECTOR, ".m6QErb.XiKgde")
    DETAIL_PANEL = (By.CSS_SELECTOR, ".m6QErb.DxyBCb.kA9KIf.dS8AEf.XiKgde")
    TOTAL_FIELD = (By.CSS_SELECTOR, ".wuvLZe h2")
    ROW = (By.CSS_SELECTOR, ".SMP2wb.fHEb6e")

    options = webdriver.ChromeOptions()
    if headless:
        options.add_argument("--headless")
    driver = webdriver.Chrome(options=options)
    wait = WebDriverWait(driver, 10)

    def return_to_list():
        # 短清單先用重新開啟的方式，方便測試並重抓 DOM 元素。
        driver.get(list_url)
        return wait.until(EC.visibility_of_element_located(LIST_PANEL))

    def read_total(panel):
        # 擷取第一個「·」後的第一個整數，容許前後有空格。
        elements = panel.find_elements(*TOTAL_FIELD)
        if elements:
            _, separator, remainder = elements[0].text.partition("·")
            match = re.search(r"\d+", remainder) if separator else None
            if match:
                return int(match.group())
        return None

    try:
        panel = return_to_list()
        total = read_total(panel)
        loaded = len(panel.find_elements(*ROW))
        yield ListMetadata(expected_count=total)

        for index in range(loaded):
            for attempt in range(2):
                panel = return_to_list()
                rows = panel.find_elements(*ROW)
                if index >= len(rows):
                    yield ListItem(url=None, error="回到清單後找不到原位置")
                    break

                list_page_url = driver.current_url
                rows[index].click()

                try:
                    wait.until(EC.visibility_of_element_located(DETAIL_PANEL))
                    wait.until(EC.url_changes(list_page_url))
                except TimeoutException:
                    if attempt == 1:
                        yield ListItem(url=None, error="地點詳情或 URL 載入逾時")
                    continue

                url = driver.execute_script("return window.location.href")
                yield ListItem(url=url, note=None)
                break

        panel = return_to_list()
        final_total = read_total(panel)
        yield ListMetadata(
            expected_count=final_total,
            end_reached=(
                total is not None
                and loaded == total == final_total
                and len(panel.find_elements(*ROW)) == loaded
            ),
        )
    finally:
        driver.quit()
