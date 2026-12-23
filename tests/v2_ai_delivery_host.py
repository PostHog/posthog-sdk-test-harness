"""Controlled capture v1 AI lane: starting cap, byte batches, drop reports and log lines."""

import json
from copy import deepcopy
from uuid import uuid4

from tests.v2_analytics_wire_host import AnalyticsWireEngine, AnalyticsWireHost

AI_PATH = "/i/v1/ai/events"
STARTING_CAP = 12_000_000
BATCH_TARGET = 5 * 1024 * 1024
SDK_PROPERTIES = {"$lib": "controlled-ai"}
LOG_LINE_LIMIT = 16 * 1024


def json_bytes(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


def padded(args):
    """The adapter's part: pad so that the properties the SDK sends, with its own ones, have the asked size."""
    args = deepcopy(args)
    size, marker = args.pop("pad_sent_properties_to_bytes", None), args.pop("marker", "")
    if size is not None:
        properties = {**args.get("properties", {}), "$test_padding": marker}
        properties["$test_padding"] += "x" * (size - json_bytes({**SDK_PROPERTIES, **properties}))
        args["properties"] = properties
    return args


class AIDeliveryEngine(AnalyticsWireEngine):
    def __init__(self, *args):
        super().__init__(*args)
        self.drops, self.log_lines = [], []

    def drop(self, event, details):
        self.drops.append({"uuid": event["uuid"], "event": event["event"], "details": details})

    async def capture_ai(self, args):
        event = {"event": args["event"], "distinct_id": args["distinct_id"], "uuid": str(uuid4())}
        event["timestamp"] = "2026-12-01T00:00:00Z"
        event["properties"] = {**SDK_PROPERTIES, **args.get("properties", {})}
        if self.defect == "device_properties":
            # Not a defect: a client SDK's own properties that its adapter cannot measure.
            event["properties"]["$device"] = "x" * 4096
        size = json_bytes(event["properties"])
        cap = {"low_cap": 8 * 1024 * 1024, "high_cap": 12 * 1024 * 1024}.get(self.defect, STARTING_CAP)
        if size > cap:
            if self.defect == "log_content":
                self.log_lines.append(f"Dropping {size} bytes: {json.dumps(event)}")
            elif self.defect == "report_local_drop":
                self.drop(event, "event_too_large")
            elif self.defect != "silent_drop":
                self.log_lines.append(f"Dropping AI event {event['event']} of {size} bytes, over the {cap} byte limit.")
            return None
        if self.defect in ("truncate_properties", "truncate_and_split"):
            event["properties"] = {
                key: value[:1000] if isinstance(value, str) else value for key, value in event["properties"].items()
            }
        self.records.append(event)
        if len(self.records) >= self.flush_at:
            await self.flush()
        return event["uuid"]

    async def flush(self):
        batches = [[]]
        targets = {"count_batches": 10**9, "large_batches": 7 * 1024 * 1024, "truncate_and_split": 0}
        target = targets.get(self.defect, BATCH_TARGET)
        for event in self.records:
            if batches[-1] and json_bytes([*batches[-1], event]) > target:
                batches.append([])
            batches[-1].append(event)
        self.records.clear()
        if self.defect == "lose_last_batch":
            batches.pop()
        for batch in filter(None, batches):
            sent = [{**event, "event": "renamed"} for event in batch] if self.defect == "rename_event" else batch
            await self.post(AI_PATH, {"batch": sent})
            for event in batch:
                result = self.response_body["results"][event["uuid"]]
                if result["result"] == "drop" and self.defect != "silent_drop":
                    self.drop(event, "rejected" if self.defect == "wrong_details" else result["details"])


class AIDeliveryHost(AnalyticsWireHost):
    def __init__(self, contracts, **options):
        super().__init__(contracts, sdk_capabilities=("capture_ai_v1", "capture_ai_v1_delivery"), **options)
        self.routes += ["/capture_ai", "/reported_drops", "/log_lines"]
        self.routes = [route for route in self.routes if route != options.get("missing_route")]

    async def invoke(self, fixture, call):
        if call["route"] == "/setup":
            args = call["args"]
            config = args["config"]
            fixture.engine = AIDeliveryEngine(
                fixture.storage, config["host"], config, args["project_token"], "analytics_v1", fixture.defect
            )
            return None
        if call["route"] == "/capture_ai":
            return await fixture.engine.capture_ai(padded(call["args"]))
        if call["route"] == "/reported_drops":
            return fixture.engine.drops
        if call["route"] == "/log_lines":
            # The adapter's part: a line that holds a whole event does not fit in the response.
            return [line[:LOG_LINE_LIMIT] for line in fixture.engine.log_lines]
        return await super().invoke(fixture, call)
