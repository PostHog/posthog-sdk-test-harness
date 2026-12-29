"""Request-local public snapshot reads and strict caller/wire observations."""

from .ai_steps import json_arguments
from .contracts import BoundaryError, decode_json, json_equal
from .local_parity_steps import STEPS as PREVIOUS_STEPS
from .remote_flag_steps import named_events
from .steps import Registry, expect

STEPS = Registry()
STEPS.definitions.extend(PREVIOUS_STEPS.definitions)
STEPS.requirements.update(PREVIOUS_STEPS.requirements)


def representation(ctx, prefix, choices):
    selected = [choice for choice in choices if prefix + choice in ctx.profile["sdk_capabilities"]]
    if len(selected) != 1:
        raise BoundaryError(
            "snapshot_representation", "Declare exactly one " + prefix + " representation", "unsupported_binding"
        )
    return selected[0]


@STEPS.step("remote snapshot fixtures are:", "docString")
async def fixtures(ctx, step):
    args = json_arguments(step)
    for identity, flags in args.get("identities", {}).items():
        ctx.server.set_flags(
            identity,
            {key: flag["value"] for key, flag in flags.items()},
            {key: flag["payload"] for key, flag in flags.items() if "payload" in flag},
        )
    if "status" in args:
        ctx.server.fail_next_flags(args["status"])


@STEPS.step("evaluate flags and read is called with JSON arguments:", "docString", routes=("/evaluate_flags/read",))
async def evaluate(ctx, step):
    args = json_arguments(step)
    earlier = len(ctx.server.flag_requests())
    outcome = await ctx.call("/evaluate_flags/read", args, check_result=False)
    expect(outcome["kind"] != "thrown", "snapshot_thrown", "Public snapshot evaluation or read threw")
    answers = ctx.server.flag_requests()[earlier:]
    ctx.snapshot_read = (args["reads"], outcome, null_payload_keys(answers, args.get("options")))


def null_payload_keys(answers, options=None):
    """The flags of one snapshot that have no payload, from the v4 ``/flags`` answers it was built from.

    The mock answers with every fixture of an identity, so a flag outside the ``flag_keys`` option is
    left out here, as the SDK leaves it out of the snapshot.
    """
    keys = set()
    for answer in answers:
        if answer.response_status != 200:
            continue
        try:
            records = decode_json(answer.response_body or "")["flags"].items()
        except (AttributeError, BoundaryError, KeyError, TypeError):
            continue
        for key, record in records:
            metadata = record.get("metadata") if isinstance(record, dict) else None
            if isinstance(metadata, dict) and metadata.get("payload") is None:
                keys.add(key)
    flag_keys = (options or {}).get("flag_keys")
    return frozenset(keys if flag_keys is None else keys.intersection(flag_keys))


def missing(ctx, outcome, payload=False, null_payload=False):
    """Whether the outcome is the SDK's missing result.

    ``null_payload`` marks the payload read of a flag that is in the snapshot without a payload.
    JavaScript payload getters use null for it, and undefined for an unavailable flag.
    """
    if payload and "flag_snapshot_payload_missing_empty_string" in ctx.profile["sdk_capabilities"]:
        return json_equal(outcome, {"kind": "value", "value": ""})
    null = {"kind": "value", "value": None}
    if representation(ctx, "flag_snapshot_missing_", ["undefined", "null"]) == "null":
        return json_equal(outcome, null)
    return json_equal(outcome, {"kind": "undefined"}) or (null_payload and json_equal(outcome, null))


def semantic_read(ctx, read, outcome, expected, null_payloads=frozenset(), accessed=frozenset()):
    expect(
        isinstance(outcome, dict)
        and (
            (outcome.get("kind") == "value" and set(outcome) == {"kind", "value"})
            or (outcome.get("kind") == "undefined" and set(outcome) == {"kind"})
        ),
        "snapshot_result",
        "Invalid native read outcome",
    )
    method = read["method"]
    value_shape = representation(ctx, "flag_snapshot_value_", ["scalar", "rich"]) if method == "get_flag" else None
    payload_shape = None
    if method == "get_flag_payload":
        payload_shape = representation(ctx, "flag_snapshot_payload_", ["decoded", "serialized"])
        if (
            "flag_snapshot_payload_missing_empty_string" in ctx.profile["sdk_capabilities"]
            and payload_shape != "serialized"
        ):
            raise BoundaryError(
                "snapshot_representation",
                "Empty-string missing payload requires serialized representation",
                "unsupported_binding",
            )
    if method in ("only", "only_accessed"):
        selected = read["keys"] if method == "only" else accessed
        compare_results(ctx, read["reads"], outcome, expected, null_payloads.intersection(selected), accessed)
        return
    if expected.get("missing") is True:
        payload = method == "get_flag_payload"
        null_payload = payload and read["key"] in null_payloads
        expect(missing(ctx, outcome, payload, null_payload), "snapshot_missing", "Native missing result differs")
        return
    expect(outcome.get("kind") == "value", "snapshot_result", "Expected native data result")
    value = outcome.get("value")
    if method == "keys":
        keys = expected["keys"]
        expect(
            isinstance(value, list)
            and all(isinstance(key, str) for key in value)
            and len(value) == len(set(value))
            and set(value) == set(keys),
            "snapshot_keys",
            "Public key set differs",
        )
    elif method == "get_flag_payload":
        if payload_shape == "serialized":
            expect(isinstance(value, str), "snapshot_payload", "Expected documented serialized JSON payload")
            try:
                value = decode_json(value)
            except BoundaryError:
                expect(False, "snapshot_payload", "Public payload is not valid serialized JSON")
        expect(json_equal(value, expected["payload"]), "snapshot_payload", "Public payload semantics differ")
    elif method == "get_flag":
        if value_shape == "rich":
            expect(
                isinstance(value, dict)
                and value.get("key") == read["key"]
                and type(value.get("enabled")) is bool
                and "variant" in value
                and (value["variant"] is None or isinstance(value["variant"], str)),
                "snapshot_value_shape",
                "Rich public projection differs",
            )
            value = False if not value["enabled"] else value["variant"] if value["variant"] is not None else True
        expect(json_equal(value, expected["value"]), "snapshot_value", "Public flag value differs")
    else:
        expect(
            type(value) is bool and json_equal(value, expected["value"]),
            "snapshot_enablement",
            "Public enablement differs",
        )


def compare_results(ctx, reads, outcome, expected, null_payloads=frozenset(), accessed=frozenset()):
    expect(
        outcome.get("kind") == "value"
        and isinstance(outcome.get("value"), dict)
        and set(outcome["value"]) == {"results"},
        "snapshot_result",
        "Expected ordered native read outcomes",
    )
    actual = outcome["value"]["results"]
    wanted = expected["results"]
    expect(
        isinstance(actual, list) and len(actual) == len(reads) == len(wanted),
        "snapshot_result_count",
        "Read outcome count differs",
    )
    accessed = set(accessed)
    for read, result, target in zip(reads, actual, wanted):
        expect(isinstance(result, dict), "snapshot_result", "Invalid read outcome")
        semantic_read(ctx, read, result, target, null_payloads, accessed)
        if read["method"] in ("get_flag", "is_enabled"):
            accessed.add(read["key"])


@STEPS.step("the public snapshot outcomes should have these semantics:", "docString")
async def outcomes(ctx, step):
    reads, outcome, null_payloads = ctx.snapshot_read
    compare_results(ctx, reads, outcome, json_arguments(step), null_payloads)


def subset(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and subset(actual[key], value) for key, value in expected.items()
        )
    return json_equal(actual, expected)


@STEPS.step("the flushed snapshot traffic should be:", "docString")
async def traffic(ctx, step):
    expected = json_arguments(step)
    observed = ctx.server.flag_requests()
    all_remote = [r for r in ctx.server.requests() if r["path"].rstrip("/") in ("/flags", "/decide")]
    expect(
        len(observed) == len(all_remote) == len(expected["requests"]),
        "snapshot_request_count",
        "Remote evaluation count differs",
    )
    for request, target in zip(observed, expected["requests"]):
        body = decode_json(request.body_decompressed or "")
        expect(
            request.response_status == target.get("status", 200),
            "snapshot_response_status",
            "Mock evaluation response status differs",
        )
        fields = {key: value for key, value in target.items() if key != "status"}
        if isinstance(body, dict) and "token" not in body and "api_key" in body:
            body = {**body, "token": body["api_key"]}
        scope = fields.pop("flag_keys_to_evaluate", None)
        expect(subset(body, fields), "snapshot_request_context", "Evaluation request context differs")
        if scope is not None:
            actual = body.get("flag_keys_to_evaluate")
            expect(
                isinstance(actual, list)
                and all(isinstance(key, str) for key in actual)
                and len(actual) == len(scope)
                and set(actual) == set(scope),
                "snapshot_request_scope",
                "Request-time key scope differs",
            )
    events = named_events(ctx, "$feature_flag_called")
    targets = expected["exposures"]
    expect(len(events) == len(targets), "snapshot_exposure_count", "Delivered exposure count differs")
    remaining = list(events)
    for target in targets:
        matches = [
            event
            for event in remaining
            if event.get("distinct_id") == target["distinct_id"]
            and event.get("properties", {}).get("$feature_flag") == target["key"]
        ]
        if len(matches) > 1:
            matches = [
                event
                for event in matches
                if ("groups" not in target or json_equal(event["properties"].get("$groups"), target["groups"]))
                and (
                    target.get("missing") is True
                    or (
                        "$feature_flag_response" in event["properties"]
                        and json_equal(event["properties"]["$feature_flag_response"], target["value"])
                    )
                )
            ]
        expect(
            len(matches) == 1,
            "snapshot_exposure_context",
            "Exposure identity/key, group/response context or dedupe differs",
        )
        event = matches[0]
        remaining.remove(event)
        props = event["properties"]
        if target.get("missing") is True:
            errors = props.get("$feature_flag_error")
            expect(
                isinstance(errors, str) and "flag_missing" in errors.split(","),
                "snapshot_exposure_missing",
                "Missing-key exposure metadata differs",
            )
            shape = representation(ctx, "flag_snapshot_exposure_missing_", ["absent", "null", "false"])
            expect(
                (
                    ("$feature_flag_response" not in props)
                    if shape == "absent"
                    else "$feature_flag_response" in props
                    and json_equal(props["$feature_flag_response"], None if shape == "null" else False)
                ),
                "snapshot_exposure_response",
                "Missing exposure sentinel differs",
            )
        else:
            expect(
                "$feature_flag_response" in props and json_equal(props["$feature_flag_response"], target["value"]),
                "snapshot_exposure_response",
                "Canonical exposure response differs",
            )
        if "groups" in target:
            expect(
                json_equal(props.get("$groups"), target["groups"]), "snapshot_exposure_groups", "Exposure groups differ"
            )
