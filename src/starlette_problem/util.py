from __future__ import annotations

import http


def convert_status_code(status_code: int) -> tuple[str, str]:
    """Convert an HTTP status code into a (title, type).

    A code outside :class:`http.HTTPStatus` - a proxy's 499 or 520, a service's
    own 4xx - has no phrase to name it. It is titled generically instead of
    raising: this runs while an exception is being turned into a response, and
    a raise here answers the client with a 500 that says nothing about theirs.
    """
    try:
        title = http.HTTPStatus(status_code).phrase
    except ValueError:
        return "Unknown Error", f"http-{status_code}"
    type_ = "-".join(title.lower().split())

    return title, f"http-{type_}"
