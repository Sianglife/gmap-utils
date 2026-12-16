"""User extension point. No browser is started until open(source_url).

Keep one visible session through close(), including manual login. read_current()
must positively identify the original list opened by URL (including redirects),
return a stable target_key, editability, observed total, end-of-list evidence,
raw Place rows and any errors in Online. Never guess zero or trust a list name.

Before each set_membership, verify login, original target_key, edit access and
the exact place. Return Outcome("already") or Outcome("changed") only after
observing the requested state. Return "failed" or "unknown" with a safe error
for isolated place problems, "session_lost" for lost target, login or access.
Unexpected exceptions stop the run. close() must tolerate partial startup.
See spec/google-maps-import-plan.md and the offline fake in tests/test_list_import.py.
"""

from .list_import import Adapter


def create_adapter() -> Adapter:
    raise NotImplementedError("Implement create_adapter() in src/gmap_utils/selenium_list_import.py")
