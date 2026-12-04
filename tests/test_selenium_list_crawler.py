import unittest
from unittest.mock import Mock, PropertyMock, patch

from selenium.common.exceptions import (
    ElementClickInterceptedException,
    ElementNotInteractableException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.remote.webelement import WebElement

from gmap_utils.selenium_list_crawler import ListItem, ListMetadata, fetch_list_urls


class ImmediateWait:
    def __init__(self, driver, timeout):
        self.driver = driver

    def until(self, condition, message=""):
        result = condition(self.driver)
        if not result:
            raise TimeoutException(message)
        return result


class SeleniumListCrawlerTests(unittest.TestCase):
    def crawl(
        self, maximum, *, initial_total=44, final_total=None,
        keep_list_usable=True, click_failures=None, disabled_rows=(),
        detail_timeouts=(), list_name="Favorites", name_results=(),
    ):
        if final_total is None:
            final_total = initial_total
        failures = {index: list(errors) for index, errors in (click_failures or {}).items()}
        driver = Mock()
        panel = Mock()
        driver.list_panel = panel
        names = iter(name_results)
        detail_panel = Mock()
        scroll_panel = Mock()
        initialized = False
        list_visible = False
        current_index = None
        panel.is_displayed.side_effect = lambda: list_visible
        detail_panel.is_displayed.return_value = True
        scroll_panel.is_displayed.return_value = True
        loaded = min(20, maximum)
        total_reads = 0
        clicked = []

        def get(url):
            nonlocal loaded, initialized, list_visible
            initialized = True
            list_visible = True
            loaded = min(20, maximum)
            driver.current_url = url

        def row(index):
            element = Mock(spec=WebElement)
            element.is_displayed.side_effect = lambda: list_visible
            element.is_enabled.return_value = index not in disabled_rows

            def click():
                nonlocal list_visible, current_index
                clicked.append(index)
                if failures.get(index):
                    raise failures[index].pop(0)
                current_index = index
                driver.current_url = f"https://example.com/place/{index}"
                list_visible = keep_list_usable

            element.click.side_effect = click
            return element

        def find_elements(by, selector):
            nonlocal total_reads
            if selector == ".IFMGgb":
                value = next(names, list_name)
                if value is None:
                    return []
                element = Mock(spec=WebElement)
                if isinstance(value, Exception):
                    type(element).text = PropertyMock(side_effect=value)
                else:
                    element.text = value
                return [element]
            if selector == ".wuvLZe h2":
                total = initial_total if total_reads == 0 else final_total
                total_reads += 1
                return [Mock(text=f"Owner\u00b7{total} places\u00b7shared")]
            if selector == ".SMP2wb.fHEb6e":
                return [row(index) for index in range(loaded)]
            self.fail(f"Unexpected panel selector: {selector}")

        def execute_script(script, *args):
            nonlocal loaded
            if args:
                self.assertIs(args[0], scroll_panel)
                loaded = min(loaded + 20, maximum)
            else:
                return driver.current_url

        driver.get.side_effect = get

        def find_element(by, selector):
            if ".ecceSd" in selector:
                return scroll_panel
            if selector == ".m6QErb.DxyBCb.kA9KIf.dS8AEf.XiKgde":
                if current_index in detail_timeouts:
                    raise TimeoutException("detail did not load")
                return detail_panel
            return panel

        driver.find_element.side_effect = find_element
        driver.find_elements.side_effect = lambda by, selector: [panel] if initialized else []
        driver.execute_script.side_effect = execute_script
        panel.find_elements.side_effect = find_elements
        with (
            patch("selenium.webdriver.Chrome", return_value=driver) as chrome,
            patch("selenium.webdriver.support.ui.WebDriverWait", ImmediateWait),
        ):
            events = list(fetch_list_urls("https://example.com/list"))
        options = chrome.call_args.kwargs["options"]
        self.assertIn("--force-device-scale-factor=0.25", options.arguments)
        self.assertNotIn("--headless", options.arguments)
        driver.quit.assert_called_once()
        return events, clicked, driver

    def test_list_name_is_trimmed_and_preserved_in_both_metadata_events(self):
        for count in (0, 2):
            with self.subTest(count=count):
                events, _, driver = self.crawl(
                    count, initial_total=count, list_name="  我的收藏 \n",
                )
                self.assertEqual(events[0].name, "我的收藏")
                self.assertEqual(events[-1].name, "我的收藏")
                self.assertFalse(events[0].warnings)
                self.assertFalse(events[-1].warnings)
                self.assertTrue(events[-1].end_reached)
                reads = [call for call in driver.list_panel.find_elements.call_args_list
                         if call.args[1] == ".IFMGgb"]
                self.assertEqual(len(reads), 1)

    def test_list_name_retry_can_succeed(self):
        for failure in (StaleElementReferenceException("name changed"),
                        TimeoutException("name not ready"), None, "   "):
            with self.subTest(failure=failure):
                events, clicked, driver = self.crawl(
                    2, initial_total=2, name_results=(failure, "  Recovered  "),
                )
                self.assertEqual(clicked, [0, 1])
                self.assertEqual(events[0].name, "Recovered")
                self.assertEqual(events[-1].name, "Recovered")
                self.assertFalse(events[0].warnings)
                self.assertFalse(events[-1].warnings)
                self.assertTrue(events[-1].end_reached)
                reads = [call for call in driver.list_panel.find_elements.call_args_list
                         if call.args[1] == ".IFMGgb"]
                self.assertEqual(len(reads), 2)

    def test_list_name_failure_twice_records_warning_and_continues(self):
        for exception in (StaleElementReferenceException, TimeoutException):
            with self.subTest(exception=exception.__name__):
                events, clicked, driver = self.crawl(
                    2, initial_total=2,
                    name_results=(exception("first"), exception("second")),
                )
                self.assertEqual(clicked, [0, 1])
                self.assertEqual(
                    [event.url for event in events if isinstance(event, ListItem)],
                    ["https://example.com/place/0", "https://example.com/place/1"],
                )
                self.assertIsNone(events[0].name)
                self.assertIsNone(events[-1].name)
                self.assertEqual(len(events[0].warnings), 1)
                self.assertEqual(events[0].warnings, events[-1].warnings)
                warning = events[-1].warnings[0]
                self.assertIn("2 次", warning)
                self.assertIn(exception.__name__, warning)
                self.assertIn("second", warning)
                self.assertFalse(events[-1].issues)
                self.assertTrue(events[-1].end_reached)
                reads = [call for call in driver.list_panel.find_elements.call_args_list
                         if call.args[1] == ".IFMGgb"]
                self.assertEqual(len(reads), 2)

    def test_missing_or_blank_list_name_records_timeout_warning(self):
        for name in (None, " \t\n "):
            with self.subTest(name=name):
                events, clicked, _ = self.crawl(2, initial_total=2, list_name=name)
                self.assertEqual(clicked, [0, 1])
                self.assertIsNone(events[-1].name)
                self.assertEqual(len(events[-1].warnings), 1)
                self.assertIn("TimeoutException", events[-1].warnings[0])
                self.assertIn("清單名稱未出現或內容為空白", events[-1].warnings[0])
                self.assertTrue(events[-1].end_reached)

    def test_scrolls_panel_to_capture_all_44_places_without_reloading_usable_list(self):
        events, clicked, driver = self.crawl(44)
        self.assertEqual(clicked, list(range(44)))
        self.assertEqual(sum(isinstance(event, ListItem) for event in events), 44)
        self.assertIsInstance(events[-1], ListMetadata)
        self.assertTrue(events[-1].end_reached)
        self.assertFalse(events[-1].issues)
        driver.get.assert_called_once_with("https://example.com/list")
        scrolls = [call for call in driver.execute_script.call_args_list if len(call.args) > 1]
        self.assertEqual(len(scrolls), 2)

    def test_reloads_when_list_is_unusable_and_restores_rows(self):
        events, clicked, driver = self.crawl(44, keep_list_usable=False)
        self.assertEqual(clicked, list(range(44)))
        self.assertTrue(events[-1].end_reached)
        self.assertEqual(driver.get.call_count, 45)

    def test_stalled_scroll_preserves_results_and_reports_incomplete(self):
        events, clicked, _ = self.crawl(20)
        self.assertEqual(clicked, list(range(20)))
        self.assertFalse(events[-1].end_reached)
        self.assertIn("LOAD_INCOMPLETE", {issue.code for issue in events[-1].issues})

    def test_changed_total_reports_initial_and_final_counts_without_losing_urls(self):
        for final_total in (45, 43, 0):
            with self.subTest(final_total=final_total):
                events, clicked, _ = self.crawl(44, final_total=final_total)
                self.assertEqual(clicked, list(range(44)))
                final = events[-1]
                self.assertEqual(final.expected_count, final_total)
                self.assertFalse(final.end_reached)
                issue = next(issue for issue in final.issues if issue.code == "LIST_CHANGED")
                self.assertIn("44", issue.message)
                self.assertIn(str(final_total), issue.message)

    def test_click_failure_twice_reports_error_and_continues(self):
        for exception in (ElementClickInterceptedException, StaleElementReferenceException,
                          ElementNotInteractableException):
            with self.subTest(exception=exception.__name__):
                events, clicked, driver = self.crawl(
                    2, initial_total=2,
                    click_failures={0: [exception("first"), exception("second")]},
                )
                self.assertEqual(clicked, [0, 0, 1])
                items = [event for event in events if isinstance(event, ListItem)]
                self.assertIsNone(items[0].url)
                self.assertIn(exception.__name__, items[0].error)
                self.assertEqual(items[1].url, "https://example.com/place/1")
                driver.get.assert_called_once()

    def test_click_retry_can_succeed(self):
        events, clicked, _ = self.crawl(
            2, initial_total=2,
            click_failures={0: [ElementClickInterceptedException("temporary overlay")]},
        )
        self.assertEqual(clicked, [0, 0, 1])
        items = [event for event in events if isinstance(event, ListItem)]
        self.assertEqual(len(items), 2)
        self.assertTrue(all(item.url and item.error is None for item in items))

    def test_disabled_row_times_out_then_continues(self):
        events, clicked, _ = self.crawl(2, initial_total=2, disabled_rows=(0,))
        self.assertEqual(clicked, [1])
        items = [event for event in events if isinstance(event, ListItem)]
        self.assertIn("TimeoutException", items[0].error)
        self.assertEqual(items[1].url, "https://example.com/place/1")

    def test_detail_timeout_twice_reports_error_and_continues(self):
        events, clicked, _ = self.crawl(2, initial_total=2, detail_timeouts=(0,))
        self.assertEqual(clicked, [0, 0, 1])
        items = [event for event in events if isinstance(event, ListItem)]
        self.assertIn("TimeoutException", items[0].error)
        self.assertEqual(items[1].url, "https://example.com/place/1")

    def test_verified_empty_list(self):
        events, clicked, driver = self.crawl(0, initial_total=0)
        self.assertEqual(clicked, [])
        self.assertTrue(events[-1].end_reached)
        driver.get.assert_called_once()
