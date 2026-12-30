"""Mock PostHog server implementation."""

import json
from typing import Any, Callable, List

from flask import Flask, Request, Response, jsonify, request

from ..types import MockResponse
from .endpoints import CaptureEndpoint, EndpointHandler, FlagsEndpoint, LogsEndpoint
from .state import MockServerState


class MockServer:
    """Mock PostHog server with configurable responses."""

    def __init__(
        self,
        state: MockServerState | None = None,
        *,
        response_provider: Callable[[Request], MockResponse | None] | None = None,
    ) -> None:
        """
        Initialize the mock server.

        Args:
            state: Optional MockServerState to use (creates new one if not provided)
            response_provider: Optional per-request response selection before recording.
        """
        self.state = state or MockServerState()
        self.response_provider = response_provider
        self.app = Flask(__name__)
        self._setup_routes()

    def _setup_routes(self) -> None:
        """Set up all Flask routes."""
        # Register endpoint handlers
        handlers: List[EndpointHandler] = [
            CaptureEndpoint(),
            FlagsEndpoint(),
            LogsEndpoint(),
        ]

        for handler in handlers:
            for path, method, handler_func in handler.routes():
                # Wrap the route-specific handler to record requests and handle responses
                def make_handler(h_obj: EndpointHandler, h_func: Any) -> Any:
                    def wrapper() -> Response:
                        # Record the request
                        # Normalize headers to lowercase for consistent handling
                        headers_lower = {k.lower(): v for k, v in dict(request.headers).items()}
                        override = self.response_provider(request) if self.response_provider else None
                        recorded = self.state.record_request(
                            method=request.method,
                            path=request.path,
                            headers=headers_lower,
                            query_params=dict(request.args),
                            body_raw=request.get_data(),
                            response_override=override,
                        )

                        # If a custom response was configured, return it directly
                        if recorded.response_body is not None or recorded.response_status != 200:
                            if recorded.response_status == 204 and not recorded.response_body:
                                return Response(status=204, headers=recorded.response_headers)
                            if recorded.response_raw:
                                return Response(
                                    recorded.response_body,
                                    status=recorded.response_status,
                                    headers=recorded.response_headers,
                                    mimetype="application/json",
                                )
                            body = (
                                json.loads(recorded.response_body)
                                if recorded.response_body
                                else {"error": "Server error"}
                            )
                            # On 2xx success, overlay the configured body on top of the
                            # endpoint's default so tests only need to spell out the
                            # fields they care about.
                            if 200 <= recorded.response_status < 300 and isinstance(body, dict):
                                default_body = h_obj.default_success_body(request)
                                if default_body is not None:
                                    body = {**default_body, **body}
                            return jsonify(body), recorded.response_status, recorded.response_headers

                        # No custom response — call the route-specific handler
                        body_dict, status_code, resp_headers = h_func(request)
                        if not body_dict and status_code == 204:
                            return Response(status=204, headers=resp_headers)
                        return jsonify(body_dict), status_code, resp_headers

                    return wrapper

                # Register the route
                self.app.add_url_rule(
                    path,
                    endpoint=f"{path}_{method}",
                    view_func=make_handler(handler, handler_func),
                    methods=[method],
                )

        # Definitions polling is separate from capture/remote response queues
        # and request accounting. Both current and legacy SDK paths are served.
        # The state chooses the document by the request's v values and answers a
        # matching If-None-Match with 304.
        @self.app.route("/flags/definitions", methods=["GET"])
        @self.app.route("/flags/definitions/", methods=["GET"])
        @self.app.route("/api/feature_flag/local_evaluation", methods=["GET"])
        @self.app.route("/api/feature_flag/local_evaluation/", methods=["GET"])
        def definitions() -> Response:
            recorded = self.state.record_definition_request(
                request.path,
                {k.lower(): v for k, v in request.headers.items()},
                dict(request.args),
                request.args.to_dict(flat=False),
            )
            return Response(
                recorded.response_body,
                status=recorded.response_status,
                headers=recorded.response_headers,
                mimetype=None if recorded.response_status == 304 else "application/json",
            )

        # Control endpoints for test harness
        @self.app.route("/_control/requests", methods=["GET"])
        def get_requests() -> Response:
            """Get all recorded requests."""
            requests = self.state.get_requests()
            return jsonify(
                {
                    "requests": [
                        {
                            "timestamp_ms": r.timestamp_ms,
                            "method": r.method,
                            "path": r.path,
                            "headers": r.headers,
                            "query_params": r.query_params,
                            "body_decompressed": r.body_decompressed,
                            "parsed_events": r.parsed_events,
                            "response_status": r.response_status,
                        }
                        for r in requests
                    ]
                }
            )

        @self.app.route("/_control/requests/clear", methods=["POST"])
        def clear_requests() -> Response:
            """Clear all recorded requests."""
            self.state.clear_requests()
            return jsonify({"success": True})

        @self.app.route("/_control/reset", methods=["POST"])
        def reset_state() -> Response:
            """Reset all state."""
            self.state.reset()
            return jsonify({"success": True})

        @self.app.route("/_control/configure", methods=["POST"])
        def configure_responses() -> Response:
            """Configure mock responses."""
            data = request.get_json()
            if not data or "responses" not in data:
                return jsonify({"error": "Missing 'responses' in request body"}), 400

            from ..types import MockResponse

            responses = [
                MockResponse(
                    status_code=r.get("status_code", 200),
                    headers=r.get("headers", {}),
                    body=r.get("body"),
                )
                for r in data["responses"]
            ]

            self.state.set_response_queue(responses)
            return jsonify({"success": True})

        @self.app.route("/", methods=["GET"])
        @self.app.route("/_health", methods=["GET"])
        def health() -> Response:
            """Health check endpoint."""
            return jsonify({"status": "ok"})

    def run(self, host: str = "0.0.0.0", port: int = 8081, debug: bool = False) -> None:
        """
        Run the Flask app.

        Args:
            host: Host to bind to
            port: Port to bind to
            debug: Enable debug mode
        """
        self.app.run(host=host, port=port, debug=debug)
