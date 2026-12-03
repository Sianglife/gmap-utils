"""Browser adapter for the Personal List Crawler."""

from collections.abc import Iterator
from dataclasses import dataclass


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
    """Yield metadata updates and one item per discovered position, in order.

    Yield each item after any browser retries, even if its URL is unavailable.
    Read the successful URL from window.location.href. Use "" for a verified
    empty note and None for an unavailable note. Yield a final metadata update
    with the observed count and whether loading reached the end. Report access
    blocks, list changes and other list-wide problems through metadata issues.
    Close the browser in a finally block so interruption also cleans it up.
    """
    raise NotImplementedError("Fill in fetch_list_urls with Selenium browser operations.")
