"""Small, server rendered Web surface for the V0 vertical slice.

The Web package owns HTTP concerns only.  It receives an application service
object from the composition root and never talks to the database directly.
"""

from .app import AuthSettings, WebServices, create_app

__all__ = ["AuthSettings", "WebServices", "create_app"]
