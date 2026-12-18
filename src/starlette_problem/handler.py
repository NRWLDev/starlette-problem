from __future__ import annotations

import http
import json
import typing as t

import rfc9457
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from starlette_problem.error import Problem, StatusProblem
from starlette_problem.util import convert_status_code

if t.TYPE_CHECKING:
    import logging

    from starlette.applications import Starlette

    from starlette_problem.cors import CorsConfiguration


ExceptionType = t.TypeVar("ExceptionType", bound=Exception)
ResponseType = t.TypeVar("ResponseType", bound=Response)
ExceptionHandlerType = t.TypeVar("ExceptionHandlerType", bound="ExceptionHandler")
Handler = t.Callable[[ExceptionHandlerType, Request, ExceptionType], Problem]
PreHook = t.Callable[[Request, Exception], None]
# A marshalled problem, as passed to and returned from post hooks.
ProblemContent = dict[str, t.Any]
PostHook = t.Callable[[ProblemContent, Request, ResponseType], tuple[ProblemContent, ResponseType]]


class ExceptionHandler:
    def __init__(  # noqa: PLR0913
        self,
        *,
        logger: logging.Logger | None = None,
        unhandled_wrappers: dict[str, type[StatusProblem]] | None = None,
        handlers: dict[type[Exception], Handler] | None = None,
        pre_hooks: list[PreHook] | None = None,
        post_hooks: list[PostHook] | None = None,
        documentation_uri_template: str = "",
        strict_rfc9457: bool = False,
    ) -> None:
        self.logger = logger
        self.unhandled_wrappers = unhandled_wrappers or {}
        self.handlers = handlers or {}
        self.pre_hooks = pre_hooks or []
        self.post_hooks = post_hooks or []
        self.documentation_uri_template = documentation_uri_template
        self.strict = strict_rfc9457

    def __call__(self, request: Request, exc: Exception) -> Response:
        for pre_hook in self.pre_hooks:
            pre_hook(request, exc)

        ret = self._resolve(request, exc)

        if ret.status >= http.HTTPStatus.INTERNAL_SERVER_ERROR and self.logger:
            self.logger.error(ret.title, exc_info=(type(exc), exc, exc.__traceback__))

        headers = {"content-type": "application/problem+json"}
        headers.update(ret.headers or {})

        content = ret.marshal(
            uri=self.documentation_uri_template,
            strict=self.strict,
        )
        response = JSONResponse(
            status_code=ret.status,
            content=content,
            headers=headers,
        )

        for post_hook in self.post_hooks:
            content, response = post_hook(content, request, response)
            response.headers["content-length"] = str(len(response.body))

        return response

    def _resolve(self, request: Request, exc: Exception) -> rfc9457.Problem:
        """Convert an exception into a problem.

        Handlers are looked up along the exception's method resolution order, so the handler for the most specific
        class wins regardless of registration order. A handler returning `None` passes the exception on to the next
        matching handler. When no handler returns a problem, a raised problem is used as is, and anything else is
        reported as an unhandled exception.
        """
        for exc_type in type(exc).__mro__:
            handler = self.handlers.get(exc_type)
            if handler is not None:
                problem = handler(self, request, exc)
                if problem is not None:
                    return problem

        if isinstance(exc, rfc9457.Problem):
            return exc

        wrapper = self.unhandled_wrappers.get("default", self.unhandled_wrappers.get("500"))
        if wrapper:
            return wrapper(str(exc))

        return Problem(
            title="Unhandled exception occurred.",
            detail=str(exc),
            type_="unhandled-exception",
        )


def http_exception_handler_(eh: ExceptionHandlerType, _request: Request, exc: HTTPException) -> Problem:
    wrapper = eh.unhandled_wrappers.get(str(exc.status_code))
    title, type_ = convert_status_code(exc.status_code)
    detail = exc.detail
    return (
        wrapper(detail, headers=exc.headers)
        if wrapper
        else Problem(
            title=title,
            type_=type_,
            detail=detail,
            status=exc.status_code,
            headers=exc.headers,
        )
    )


class CorsPostHook:
    def __init__(self, config: CorsConfiguration) -> None:
        self.config = config
        # Have the middleware do the heavy lifting for us to parse all the config once,
        # then use it to update response headers.
        self.middleware = CORSMiddleware(
            app=None,  # ty: ignore[invalid-argument-type]
            allow_origins=config.allow_origins,
            allow_credentials=config.allow_credentials,
            allow_methods=config.allow_methods,
            allow_headers=config.allow_headers,
        )

    def __call__(
        self,
        content: ProblemContent,
        request: Request,
        response: Response,
    ) -> tuple[ProblemContent, Response]:
        # Since the CORSMiddleware is not executed when an unhandled server exception
        # occurs, we need to manually set the CORS headers ourselves if we want the FE
        # to receive a proper JSON 500, opposed to a CORS error.
        # Setting CORS headers on server errors is a bit of a philosophical topic of
        # discussion in many frameworks.
        # See dotnet core for a recent discussion, where ultimately it was
        # decided to return CORS headers on server failures:
        # https://github.com/dotnet/aspnetcore/issues/2378
        origin = request.headers.get("origin")

        if origin:
            mw = self.middleware

            # Logic directly from Starlette"s CORSMiddleware:
            # https://github.com/encode/starlette/blob/master/starlette/middleware/cors.py#L152

            response.headers.update(mw.simple_headers)
            has_cookie = "cookie" in request.headers

            # If request includes any cookie headers, then we must respond
            # with the specific origin instead of "*".
            if mw.allow_all_origins and has_cookie:
                response.headers["Access-Control-Allow-Origin"] = origin

            # If we only allow specific origins, then we have to mirror back
            # the Origin header in the response.
            elif not mw.allow_all_origins and mw.is_allowed_origin(origin=origin):
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers.add_vary_header("Origin")

        return content, response


def _normalise_matches(values: t.Iterable[int | str] | None) -> set[int | str]:
    """Normalise status codes given as strings (`"404"`) to integers, so they match the response status code."""
    return {int(v) if isinstance(v, str) and v.isdigit() else v for v in values or ()}


class StripExtrasPostHook:
    def __init__(
        self,
        *,
        logger: logging.Logger | None = None,
        mandatory_fields: list[str] | None = None,
        include: t.Iterable[int | str] | None = None,
        exclude: t.Iterable[int | str] | None = None,
        enabled: bool = False,
    ) -> None:
        self.mandatory_fields = mandatory_fields or ["type", "title", "status", "detail"]
        self.enabled = enabled
        self.exclude = _normalise_matches(exclude)
        self.include = _normalise_matches(include)
        self.logger = logger

    def __call__(
        self,
        content: ProblemContent,
        _request: Request,
        response: JSONResponse,
    ) -> tuple[ProblemContent, JSONResponse]:
        strip_extras = self.enabled and (
            (response.status_code in self.include or f"type:{content['type']}" in self.include)
            or (
                not self.include
                and (response.status_code not in self.exclude and f"type:{content['type']}" not in self.exclude)
            )
        )

        new_content = content.copy()
        if strip_extras:
            if self.logger:
                self.logger.debug("Stripping debug information from exception.")

            for k, v in content.items():
                if k not in self.mandatory_fields:
                    if self.logger:
                        self.logger.debug("Removed %s: %s", k, v)
                    new_content.pop(k)

            response.body = json.dumps(new_content, separators=(",", ":")).encode("utf-8")

        return new_content, response


def add_exception_handler(  # noqa: PLR0913
    app: Starlette,
    *,
    logger: logging.Logger | None = None,
    cors: CorsConfiguration | None = None,
    unhandled_wrappers: dict[str, type[StatusProblem]] | None = None,
    handlers: dict[type[Exception], Handler] | None = None,
    pre_hooks: list[PreHook] | None = None,
    post_hooks: list[PostHook] | None = None,
    documentation_uri_template: str = "",
    http_exception_handler: Handler = http_exception_handler_,
    strict_rfc9457: bool = False,
) -> ExceptionHandler:
    # Build new collections, the caller's dict and list may be shared with other apps.
    handlers = {**(handlers or {}), HTTPException: http_exception_handler}
    pre_hooks = [*(pre_hooks or [])]
    post_hooks = [*(post_hooks or [])]

    if cors:
        # Ensure runs before custom modifications
        post_hooks.insert(0, CorsPostHook(cors))

    eh = ExceptionHandler(
        logger=logger,
        unhandled_wrappers=unhandled_wrappers,
        handlers=handlers,
        pre_hooks=pre_hooks,
        post_hooks=post_hooks,
        documentation_uri_template=documentation_uri_template,
        strict_rfc9457=strict_rfc9457,
    )

    app.add_exception_handler(Exception, eh)
    app.add_exception_handler(rfc9457.Problem, eh)
    app.add_exception_handler(HTTPException, eh)

    return eh
