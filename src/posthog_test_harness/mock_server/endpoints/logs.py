"""Logs endpoint handler (OTLP/HTTP JSON)."""

from typing import Any, Callable, Dict, List, Tuple

from flask import Request

from .base import EndpointHandler

LOGS_PATH = "/i/v1/logs"


def is_logs_path(path: str) -> bool:
    return path.rstrip("/") == LOGS_PATH


class LogsEndpoint(EndpointHandler):
    """Handles log batches, which the service answers with 200 and an empty object."""

    def routes(self) -> List[Tuple[str, str, Callable]]:
        return [
            (LOGS_PATH, "POST", self.handle_request),
            (f"{LOGS_PATH}/", "POST", self.handle_request),
        ]

    def handle_request(self, request: Request) -> Tuple[Dict[str, Any], int, Dict[str, str]]:
        return {}, 200, {}
