from __future__ import annotations

import http


def convert_status_code(status_code: int) -> tuple[str, str]:
    """Convert an HTTP status code into a (title, type).

    Codes outside `http.HTTPStatus` (499, 520, custom codes) get a generic title and a type naming the code.
    """
    try:
        title = http.HTTPStatus(status_code).phrase
    except ValueError:
        return "Unknown Error", f"http-{status_code}"

    type_ = "-".join(title.lower().split())

    return title, f"http-{type_}"
