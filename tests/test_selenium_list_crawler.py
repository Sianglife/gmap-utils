import unittest
from unittest.mock import Mock, patch

from selenium.common.exceptions import TimeoutException

from gmap_utils.selenium_list_crawler import ListItem, ListMetadata, fetch_list_urls


class ImmediateWait:
    def __init__(self, driver, timeout):
        self.driver = driver

    def until(self, condition):
        result = condition(self.driver)
        if not result:
            raise TimeoutException()
        return result


class SeleniumListCrawlerTests(unittest.TestCase):
    def crawl(self, maximum, *, final_total=44):
        driver = Mock()
        panel = Mock()
        scroll_panel = Mock()
        panel.is_displayed.return_value = True
        scroll_panel.is_displayed.return_value = True
        loaded = 20
        total_reads = 0
        clicked = []

        def get(url):
            nonlocal loaded
            loaded = 20
            driver.current_url = url

        def row(index):
            element = Mock()

            def click():
                clicked.append(index)
                driver.current_url = f"https://example.com/place/{index}"

            element.click.side_effect = click
            return element

        def find_elements(by, selector):
            nonlocal total_reads
            if selector == ".wuvLZe h2":
                total = 44 if total_reads == 0 else final_total
                total_reads += 1
                return [Mock(text=f"Owner\u00b7{total} places\u00b7shared")]
            return [row(index) for index in range(loaded)]

        def execute_script(script, *args):
            nonlocal loaded
            if args:
                self.assertIs(args[0], scroll_panel)
                loaded = min(loaded + 20, maximum)
            else:
                return driver.current_url

        driver.get.side_effect = get
        driver.find_element.side_effect = lambda by, selector: (
            scroll_panel if ".ecceSd" in selector else panel
        )
        driver.execute_script.side_effect = execute_script
        panel.find_elements.side_effect = find_elements
        with (
            patch("selenium.webdriver.Chrome", return_value=driver),
            patch("selenium.webdriver.support.ui.WebDriverWait", ImmediateWait),
        ):
            events = list(fetch_list_urls("https://example.com/list"))
        driver.quit.assert_called_once()
        return events, clicked

    def test_scrolls_panel_to_capture_all_44_places_after_each_reload(self):
        events, clicked = self.crawl(44)
        self.assertEqual(clicked, list(range(44)))
        self.assertEqual(sum(isinstance(event, ListItem) for event in events), 44)
        self.assertIsInstance(events[-1], ListMetadata)
        self.assertTrue(events[-1].end_reached)
        self.assertFalse(events[-1].issues)

    def test_stalled_scroll_preserves_results_and_reports_incomplete(self):
        events, clicked = self.crawl(20)
        self.assertEqual(clicked, list(range(20)))
        self.assertFalse(events[-1].end_reached)
        self.assertIn("LOAD_INCOMPLETE", {issue.code for issue in events[-1].issues})

    def test_changed_total_reports_initial_and_final_counts_without_losing_urls(self):
        for final_total in (45, 43, 0):
            with self.subTest(final_total=final_total):
                events, clicked = self.crawl(44, final_total=final_total)
                self.assertEqual(clicked, list(range(44)))
                final = events[-1]
                self.assertEqual(final.expected_count, final_total)
                self.assertFalse(final.end_reached)
                issue = next(issue for issue in final.issues if issue.code == "LIST_CHANGED")
                self.assertIn("44", issue.message)
                self.assertIn(str(final_total), issue.message)
