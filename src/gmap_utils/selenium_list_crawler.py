"""Browser adapter for the Personal List Crawler."""

from collections.abc import Iterator
from dataclasses import dataclass
import re

from .operation import check_cancelled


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
    position: int | None = None


def fetch_list_urls(
    list_url: str, *, headless: bool = False, skip_positions: frozenset[int] = frozenset(),
) -> Iterator[ListMetadata | ListItem]:
    from selenium import webdriver
    from selenium.common.exceptions import (
        StaleElementReferenceException,
        TimeoutException,
    )
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    SCROLL_PANEL = (By.CSS_SELECTOR, ".m6QErb.DxyBCb.kA9KIf.dS8AEf.XiKgde.ecceSd.ussYcc.niPYPd")
    LIST_PANEL = (By.CSS_SELECTOR, ".m6QErb.XiKgde")
    DETAIL_PANEL = (By.CSS_SELECTOR, ".m6QErb.DxyBCb.kA9KIf.dS8AEf.XiKgde")
    TOTAL_FIELD = (By.CSS_SELECTOR, ".wuvLZe h2")
    ROW = (By.CSS_SELECTOR, ".SMP2wb.fHEb6e")
    LIST_NAME = (By.CSS_SELECTOR, ".IFMGgb")

    driver = None
    name = None
    total = None
    final_total = None
    loaded = 0
    issues = []
    warnings = []
    end_reached = False

    def try_twice(operation):
        for attempt in range(2):
            try:
                return operation()
            except Exception:
                if attempt == 1:
                    raise

    def error_message(error):
        return f"{type(error).__name__}: {getattr(error, 'msg', str(error))}"

    def read_list_name(panel):
        elements = panel.find_elements(*LIST_NAME)
        if elements:
            return elements[0].text.strip() or None
        return None

    def usable_list_panel(_):
        for panel in driver.find_elements(*LIST_PANEL):
            try:
                if not panel.is_displayed():
                    continue
                rows = panel.find_elements(*ROW)
                if not rows or any(row.is_displayed() for row in rows):
                    return panel
            except StaleElementReferenceException:
                continue
        return False

    def return_to_list(*, force_reload=False):
        panel = None if force_reload else usable_list_panel(driver)
        if not panel:
            driver.get(list_url)
            panel = wait.until(usable_list_panel)
        return panel

    def read_total(panel):
        # 擷取第一個「·」後的第一個整數，容許前後有空格。
        elements = panel.find_elements(*TOTAL_FIELD)
        if elements:
            _, separator, remainder = elements[0].text.partition("·")
            match = re.search(r"\d+", remainder) if separator else None
            if match:
                return int(match.group())
        return None

    def load_rows(panel, index):
        rows = panel.find_elements(*ROW)
        stalled = 0
        while index >= len(rows) and stalled < 2:
            previous_count = len(rows)
            scroll_panel = wait.until(EC.visibility_of_element_located(SCROLL_PANEL))
            driver.execute_script(
                "arguments[0].scrollTop = arguments[0].scrollHeight", scroll_panel
            )
            try:
                wait.until(lambda _: len(panel.find_elements(*ROW)) > previous_count)
            except TimeoutException:
                stalled += 1
            else:
                stalled = 0
            rows = panel.find_elements(*ROW)
        return rows

    def load_name():
        panel = return_to_list()
        return wait.until(
            lambda _: read_list_name(panel), "清單名稱未出現或內容為空白"
        )

    stage = "瀏覽器初始化"
    try:
        options = webdriver.ChromeOptions()
        options.add_argument("--force-device-scale-factor=0.25")
        if headless:
            options.add_argument("--headless")
        driver = try_twice(lambda: webdriver.Chrome(options=options))
        wait = WebDriverWait(driver, 10)

        stage = "清單初始化"
        try_twice(return_to_list)
        try:
            name = try_twice(load_name)
        except Exception as error:
            warnings.append(
                f"清單名稱讀取失敗（已嘗試 2 次）：{error_message(error)}"
            )
        try:
            total = try_twice(lambda: read_total(return_to_list()))
        except Exception as error:
            warnings.append(
                f"清單總數讀取失敗（已嘗試 2 次）：{error_message(error)}"
            )
        final_total = total
        yield ListMetadata(name=name, expected_count=total, warnings=tuple(warnings))

        index = 0
        reload_required = False
        exhausted = False
        while total is None or index < total:
            check_cancelled()
            item = None
            stop = False
            skipped = False
            for attempt in range(2):
                stage = "清單重新載入"
                try:
                    panel = return_to_list(force_reload=reload_required or attempt > 0)
                    stage = "地點列表載入"
                    rows = load_rows(panel, index)
                    loaded = max(loaded, len(rows))
                    if index >= len(rows):
                        if total is None:
                            exhausted = True
                        else:
                            issues.append(CrawlIssue(
                                code="LOAD_INCOMPLETE",
                                message=(
                                    f"捲動後仍無法載入第 {index + 1} 個地點，"
                                    f"目前僅載入 {len(rows)} 筆"
                                ),
                            ))
                        stop = True
                        break

                    if index + 1 in skip_positions:
                        skipped = True
                        break

                    stage = "點擊地點"
                    list_page_url = driver.current_url
                    row = wait.until(EC.element_to_be_clickable(rows[index]))
                    row.click()
                    stage = "URL 載入"
                    wait.until(EC.url_changes(list_page_url))
                    stage = "地點詳情面板載入"
                    wait.until(
                        EC.visibility_of_element_located(DETAIL_PANEL),
                        "地點詳情面板未出現",
                    )
                    stage = "URL 讀取"
                    url = driver.execute_script("return window.location.href")
                    item = ListItem(url=url, position=index + 1)
                    break
                except Exception as error:
                    if attempt == 1:
                        message = (
                            f"第 {index + 1} 個地點{stage}失敗（已嘗試 2 次）："
                            f"{error_message(error)}"
                        )
                        if total is None and index >= loaded:
                            issues.append(CrawlIssue("LOAD_INCOMPLETE", message))
                            stop = True
                        else:
                            item = ListItem(url=None, error=message, position=index + 1)
            if stop:
                break
            if skipped:
                reload_required = False
                index += 1
                continue
            yield item
            index += 1
            reload_required = True

        stage = "清單完整性驗證"

        def final_state():
            panel = return_to_list(force_reload=reload_required)
            return read_total(panel), load_rows(panel, loaded - 1)

        final_total, final_rows = try_twice(final_state)
        if total is not None and final_total is not None and total != final_total:
            issues.append(CrawlIssue(
                code="LIST_CHANGED",
                message=f"清單總數於執行期間改變：開始 {total} 筆，結束 {final_total} 筆",
            ))
        end_reached = (
            not issues
            and (total is None or loaded == total)
            and (final_total is None or loaded == final_total)
            and (total is not None or exhausted)
            and len(final_rows) == loaded
        )
    except Exception as error:
        issues.append(CrawlIssue(
            "BROWSER_ERROR", f"{stage}失敗：{error_message(error)}"
        ))
    finally:
        if driver is not None:
            try:
                try_twice(driver.quit)
            except Exception as error:
                issues.append(CrawlIssue(
                    "BROWSER_ERROR", f"關閉瀏覽器失敗：{error_message(error)}"
                ))

    yield ListMetadata(
        name=name,
        expected_count=final_total,
        issues=tuple(issues),
        warnings=tuple(warnings),
        end_reached=end_reached and not issues,
    )
