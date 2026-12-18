import sys

import pytest

from starlette_problem import util


@pytest.mark.parametrize(
    ("status_code", "title", "code"),
    [
        (500, "Internal Server Error", "http-internal-server-error"),
        (400, "Bad Request", "http-bad-request"),
        (401, "Unauthorized", "http-unauthorized"),
        (404, "Not Found", "http-not-found"),
        (409, "Conflict", "http-conflict"),
        (422, "Unprocessable Entity", "http-unprocessable-entity"),
    ],
)
@pytest.mark.skipif(sys.version_info >= (3, 13), reason="python version too new")
def test_convert_status_code_legacy(status_code, title, code):
    assert util.convert_status_code(status_code) == (title, code)


@pytest.mark.parametrize(
    ("status_code", "title", "code"),
    [
        (500, "Internal Server Error", "http-internal-server-error"),
        (400, "Bad Request", "http-bad-request"),
        (401, "Unauthorized", "http-unauthorized"),
        (404, "Not Found", "http-not-found"),
        (409, "Conflict", "http-conflict"),
        (422, "Unprocessable Content", "http-unprocessable-content"),
    ],
)
@pytest.mark.skipif(sys.version_info < (3, 13), reason="python version too old")
def test_convert_status_code(status_code, title, code):
    assert util.convert_status_code(status_code) == (title, code)


@pytest.mark.parametrize("status_code", [499, 520, 599, 600])
def test_convert_status_code_unknown(status_code):
    """A code outside http.HTTPStatus does not raise: a proxy's 499 or 520, or
    any custom 4xx, still becomes a problem response instead of a 500 raised
    while handling the exception."""
    assert util.convert_status_code(status_code) == ("Unknown Error", f"http-{status_code}")
