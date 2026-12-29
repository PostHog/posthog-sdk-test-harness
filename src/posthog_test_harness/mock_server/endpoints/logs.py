"""Logs endpoint handler (OTLP/HTTP JSON)."""

from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from flask import Request

from .base import EndpointHandler

LOGS_PATH = "/i/v1/logs"


def is_logs_path(path: str) -> bool:
    return path == LOGS_PATH


def logs_content_encoding(headers: Mapping[str, str], query_params: Mapping[str, str]) -> Optional[str]:
    """Return the encoding of a logs body as the service reads it, from lowercased header names.

    Without a Content-Encoding header, ``?compression=gzip`` or ``gzip-js`` means gzip. Browser
    SDKs use it, because the header would cost them a CORS preflight.
    """
    encoding = headers.get("content-encoding", "").strip().lower()
    if encoding:
        return encoding
    return "gzip" if query_params.get("compression") in ("gzip", "gzip-js") else None


class LogsEndpoint(EndpointHandler):
    """Handles log batches, which the service answers with 200 and an empty object."""

    def routes(self) -> List[Tuple[str, str, Callable]]:
        # The service has no route with a trailing slash, so such a request must get a 404 here too.
        return [(LOGS_PATH, "POST", self.handle_request)]

    def handle_request(self, request: Request) -> Tuple[Dict[str, Any], int, Dict[str, str]]:
        return {}, 200, {}
