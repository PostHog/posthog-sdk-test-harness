"""SDK adapter interface definition."""

from abc import ABC, abstractmethod
from typing import Dict

from ..types import CaptureLogRequest, CaptureRequest, FeatureFlagRequest, HealthResponse, InitRequest, StateResponse


class SDKAdapterInterface(ABC):
    """Interface that all SDK adapters must implement."""

    @abstractmethod
    async def health(self) -> HealthResponse:
        """
        Get SDK adapter health information.

        Returns:
            HealthResponse with SDK name, version, and adapter version
        """
        pass

    @abstractmethod
    async def init(self, config: InitRequest) -> Dict[str, bool]:
        """
        Initialize the SDK with the given configuration.

        Args:
            config: SDK initialization configuration

        Returns:
            Dict with {"success": True} on success
        """
        pass

    @abstractmethod
    async def capture(self, event: CaptureRequest) -> Dict[str, any]:
        """
        Capture an event.

        Args:
            event: Event to capture

        Returns:
            Dict with {"success": True, "uuid": "..."} on success
        """
        pass

    async def capture_ai(self, event: CaptureRequest) -> Dict[str, any]:
        """
        Capture an event on the dedicated AI capture endpoint.

        Optional: only required for adapters that advertise the
        `capture_ai_v0` capability. Override this method to support it.

        Args:
            event: Event to capture

        Returns:
            Dict with {"success": True, "uuid": "..."} on success
        """
        raise NotImplementedError("capture_ai is optional; implement it to support the capture_ai_v0 capability")

    async def capture_log(self, log: CaptureLogRequest) -> Dict[str, any]:
        """
        Capture a log record.

        Optional: only required for adapters that advertise the `logs_v1`
        capability. Override this method to support it.

        Args:
            log: Log record to capture

        Returns:
            Dict with {"success": True} when the SDK call returned normally, also for a
            record that the SDK dropped
        """
        raise NotImplementedError("capture_log is optional; implement it to support the logs_v1 capability")

    @abstractmethod
    async def flush(self) -> Dict[str, any]:
        """
        Flush all pending events.

        Returns:
            Dict with {"success": True, "events_flushed": N} on success
        """
        pass

    @abstractmethod
    async def get_state(self) -> StateResponse:
        """
        Get internal SDK state.

        Returns:
            StateResponse with SDK internal state
        """
        pass

    @abstractmethod
    async def get_feature_flag(self, request: FeatureFlagRequest) -> Dict:
        """
        Evaluate a feature flag.

        Args:
            request: Feature flag evaluation request. The known-absent key fields are
                set only for feature_flags_known_absent_v1 tests; pass them to the SDK unchanged.

        Returns:
            Dict with feature flag evaluation result
        """
        pass

    async def reload_feature_flag_definitions(self, timeout_ms: int = 5000) -> Dict[str, bool]:
        """Force a fresh definitions load and await readiness within timeout_ms.

        Optional, only for feature_flags_local_evaluation_v1. Return
        {"success": True, "ready": True} only after the fresh snapshot is usable.
        """
        raise NotImplementedError("reload_feature_flag_definitions requires feature_flags_local_evaluation_v1")

    async def get_feature_flag_payload(self, request: FeatureFlagRequest) -> Dict:
        """Read a flag's payload through the SDK's legacy payload accessor.

        Optional, only for feature_flag_payloads. Return {"success": True, "value": payload},
        with the payload as a parsed JSON value (null when there is none).
        """
        raise NotImplementedError("get_feature_flag_payload requires feature_flag_payloads")

    @abstractmethod
    async def reset(self) -> Dict[str, bool]:
        """
        Reset SDK state.

        Returns:
            Dict with {"success": True} on success
        """
        pass
