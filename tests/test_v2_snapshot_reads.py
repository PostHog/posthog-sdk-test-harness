"""Public snapshot semantics, declared representations, and mock-service delivery."""

import json
from types import SimpleNamespace

import aiohttp
import pytest

from posthog_test_harness.v2.contracts import BoundaryError, Contracts
from posthog_test_harness.v2.fixtures import CaseServer, v4_flags_response
from posthog_test_harness.v2.gherkin import load_cases
from posthog_test_harness.v2.report import strict_exit_code
from posthog_test_harness.v2.runner import STEPS, run
from posthog_test_harness.v2.snapshot_steps import compare_results, null_payload_keys, semantic_read
from tests.v2_flush_host import serve
from tests.v2_snapshot_host import SnapshotHost

FEATURE = "acceptance/public/evaluate-flags.feature"


def snapshot_cases(specs):
    cases, _ = load_cases(specs, [FEATURE])
    return [case for case in cases if case.name.startswith("Server snapshot") and "@sdk:server" in case.tags]


@pytest.mark.parametrize("protocol", ["legacy", "analytics_v1"])
@pytest.mark.parametrize("value_shape", ["scalar", "rich"])
@pytest.mark.parametrize("payload_shape", ["decoded", "serialized"])
# An SDK reads the fixtures in the shape of the /flags version it asks for.
@pytest.mark.parametrize("flags_version", [2, 4])
async def test_healthy_snapshot_matrix(specs, protocol, value_shape, payload_shape, flags_version):
    selected = snapshot_cases(specs)
    assert len(selected) == 21
    contracts = Contracts()
    async with serve(
        contracts,
        host_type=SnapshotHost,
        protocol=protocol,
        value_shape=value_shape,
        payload_shape=payload_shape,
        flags_version=flags_version,
    ) as (host, url):
        report, diagnostics = await run(
            contracts, specs, [FEATURE], url, host.profile["id"], case_ids=[case.id for case in selected]
        )
    assert strict_exit_code(contracts, report) == 0, report
    assert len([row for row in report["results"] if row["result"]["status"] == "passed"]) == 21
    assert len(host.closed) == 21
    assert len([case for case in diagnostics["cases"] if case.get("fixture_id")]) >= 21
    for fixture in host.fixtures.values():
        assert fixture.closed
    assert sum(call["route"] == "/evaluate_flags/read" for call in host.inputs) == 22


DEFECTS = [
    ("reads share", "reorder", "snapshot_enablement"),
    ("reads share", "extra_result", "snapshot_result_count"),
    ("reads share", "coerce_bool", "snapshot_enablement"),
    ("reads share", "no_dedupe", "snapshot_exposure_count"),
    ("reads share", "wrong_exposure", "snapshot_exposure_response"),
    ("reads share", "extra_request", "snapshot_request_count"),
    ("projections distinguish", "missing_error", "snapshot_exposure_missing"),
    ("projections distinguish", "missing_response_true", "snapshot_exposure_response"),
    ("payload reads are silent", "payload_access", "snapshot_exposure_count"),
    ("payload reads are silent", "wrong_payload", "snapshot_payload"),
    ("scalar payload", "drop_falsy", "snapshot_result"),
    ("independent requests", "stale_snapshot", "snapshot_exposure_count"),
    ("forwards explicit", "wrong_context", "snapshot_request_context"),
    ("forwards explicit", "wrong_groups", "snapshot_exposure_groups"),
    ("request-time key scope", "wrong_scope", "snapshot_request_scope"),
    ("empty request-time", "empty_network", "snapshot_request_count"),
    ("explicit-key filters", "filter_all", "snapshot_keys"),
    ("explicit-key filters", "filter_access", "snapshot_exposure_count"),
    ("accessed-key filtering before", "accessed_all", "snapshot_keys"),
    ("accessed-key filtering before", "enumeration_access", "snapshot_keys"),
    ("accessed-key filtering selects", "parent_leak", "snapshot_keys"),
    ("supported caller defaults", "default_overrides", "snapshot_enablement"),
    ("missing identity", "invent_identity", "snapshot_request_count"),
    ("disabled SDK", "empty_network", "snapshot_keys"),
    ("remote failure", "no_evaluation", "snapshot_request_count"),
    ("remote failure", "accessor_retry", "snapshot_request_count"),
]


@pytest.mark.parametrize("protocol", ["legacy", "analytics_v1"])
@pytest.mark.parametrize("name,defect,code", DEFECTS)
async def test_defective_snapshot_hosts_fail(specs, protocol, name, defect, code):
    case = next(case for case in snapshot_cases(specs) if name in case.name)
    contracts = Contracts()
    async with serve(contracts, host_type=SnapshotHost, protocol=protocol, defect=defect) as (host, url):
        report, _ = await run(contracts, specs, [FEATURE], url, host.profile["id"], case_ids=[case.id])
    result = next(row["result"] for row in report["results"] if row["case_id"] == case.id)
    assert result["status"] == "failed_assertion", report
    assert result["failure"]["code"] == code
    assert result["failure"]["call_ids"] and len(host.closed) == 1
    assert strict_exit_code(contracts, report) == 1


@pytest.mark.parametrize("shape", ["decoded", "serialized"])
async def test_json_looking_strings_are_not_double_decoded(specs, shape):
    case = next(case for case in snapshot_cases(specs) if case.id == "server_snapshot_payload_json_looking_string")
    contracts = Contracts()
    async with serve(contracts, host_type=SnapshotHost, payload_shape=shape, defect="double_decode") as (host, url):
        report, _ = await run(contracts, specs, [FEATURE], url, host.profile["id"], case_ids=[case.id])
    result = next(row["result"] for row in report["results"] if row["case_id"] == case.id)
    assert result["status"] == "failed_assertion" and result["failure"]["code"] == "snapshot_payload"


@pytest.mark.parametrize(
    "flags_version,defect,status",
    [
        (4, None, "passed"),
        # Null for the flag that the answer omits, not only for the one without a payload.
        (4, "null_unavailable_payload", "failed_assertion"),
        # The legacy maps have no null payload to pass on.
        (2, None, "failed_assertion"),
    ],
)
async def test_null_is_a_missing_payload_only_for_a_known_v4_flag(specs, flags_version, defect, status):
    case = next(case for case in snapshot_cases(specs) if "payload reads are silent" in case.name)
    contracts = Contracts()
    async with serve(
        contracts, host_type=SnapshotHost, flags_version=flags_version, null_payloads=True, defect=defect
    ) as (host, url):
        report, _ = await run(contracts, specs, [FEATURE], url, host.profile["id"], case_ids=[case.id])
    result = next(row["result"] for row in report["results"] if row["case_id"] == case.id)
    assert result["status"] == status, report
    if status == "failed_assertion":
        assert result["failure"]["code"] == "snapshot_missing"


@pytest.mark.parametrize("defect", ["missing_route", "operation_throw", "client", "undeclared"])
async def test_snapshot_binding_gaps_and_throws_remain_visible(specs, defect):
    case = snapshot_cases(specs)[0]
    contracts = Contracts()
    options = (
        {"missing_route": "/evaluate_flags/read"}
        if defect == "missing_route"
        else (
            {"defect": "operation_throw"}
            if defect == "operation_throw"
            else {"runtime": "client"} if defect == "client" else {}
        )
    )
    async with serve(contracts, host_type=SnapshotHost, **options) as (host, url):
        if defect == "undeclared":
            host.profile["sdk_capabilities"].remove("flag_snapshot_value_scalar")
        report, _ = await run(contracts, specs, [FEATURE], url, host.profile["id"], case_ids=[case.id])
    result = next(row["result"] for row in report["results"] if row["case_id"] == case.id)
    if defect == "client":
        assert result["status"] == "not_applicable" and not host.inputs
    elif defect == "missing_route":
        assert result["status"] == "unsupported_binding" and not result["executed"]
    elif defect == "operation_throw":
        assert result["status"] == "failed_assertion" and result["failure"]["code"] == "snapshot_thrown"
    else:
        assert result["status"] == "unsupported_binding" and result["failure"]["code"] == "snapshot_representation"


async def test_read_binding_forwards_only_json_arguments(specs):
    calls = []
    args = {
        "distinct_id": None,
        "options": {"person_properties": {"active": False, "attempt": 0}},
        "reads": [{"method": "only", "keys": [], "reads": []}],
    }

    async def call(route, arguments, **options):
        calls.append((route, arguments, options))
        return {"kind": "value", "value": {"results": []}}

    ctx = SimpleNamespace(call=call, server=SimpleNamespace(flag_requests=lambda: []))
    step = SimpleNamespace(
        text="evaluate flags and read is called with JSON arguments:",
        argument={"docString": {"content": json.dumps(args), "mediaType": "application/json"}},
        source={"path": FEATURE, "line": 1},
    )
    handler, parameters = STEPS.bind(step)
    await handler(ctx, step, *parameters)
    assert calls == [("/evaluate_flags/read", args, {"check_result": False})]
    assert ctx.snapshot_read == (args["reads"], {"kind": "value", "value": {"results": []}}, frozenset())


@pytest.mark.parametrize("value", [0, 1, None, "true", {}, []])
def test_enablement_requires_boolean(value):
    with pytest.raises(BoundaryError, match="Public enablement"):
        semantic_read(
            SimpleNamespace(), {"method": "is_enabled", "key": "x"}, {"kind": "value", "value": value}, {"value": True}
        )


@pytest.mark.parametrize(
    "projection",
    [
        {"key": "wrong", "enabled": True, "variant": None},
        {"key": "x", "enabled": 1, "variant": None},
        {"key": "x", "enabled": True},
        {"key": "x", "enabled": True, "variant": 0},
        True,
    ],
)
def test_rich_public_projection_requires_declared_fields(projection):
    ctx = SimpleNamespace(profile={"sdk_capabilities": ["flag_snapshot_value_rich"]})
    with pytest.raises(BoundaryError, match="Rich public projection"):
        semantic_read(ctx, {"method": "get_flag", "key": "x"}, {"kind": "value", "value": projection}, {"value": True})


@pytest.mark.parametrize("shape", ["decoded", "serialized"])
@pytest.mark.parametrize(
    "actual,expected", [(False, 0), (0, False), (None, False), ([2, 1], [1, 2]), ({"a": 0}, {"a": False})]
)
def test_payload_semantics_are_recursively_type_strict(shape, actual, expected):
    ctx = SimpleNamespace(profile={"sdk_capabilities": ["flag_snapshot_payload_" + shape]})
    with pytest.raises(BoundaryError, match="Public payload semantics"):
        semantic_read(
            ctx,
            {"method": "get_flag_payload", "key": "x"},
            {"kind": "value", "value": json.dumps(actual) if shape == "serialized" else actual},
            {"payload": expected},
        )


@pytest.mark.parametrize("capabilities", [[], ["flag_snapshot_value_scalar", "flag_snapshot_value_rich"]])
def test_ambiguous_value_representation_is_a_binding_gap(capabilities):
    ctx = SimpleNamespace(profile={"sdk_capabilities": capabilities})
    with pytest.raises(BoundaryError) as error:
        semantic_read(ctx, {"method": "get_flag", "key": "x"}, {"kind": "value", "value": True}, {"value": True})
    assert error.value.kind == "unsupported_binding"
    ctx.profile["sdk_capabilities"].append("flag_snapshot_missing_undefined")
    with pytest.raises(BoundaryError) as missing_error:
        semantic_read(ctx, {"method": "get_flag", "key": "missing"}, {"kind": "undefined"}, {"missing": True})
    assert missing_error.value.kind == "unsupported_binding"


@pytest.mark.parametrize("sentinel", ["undefined", "null"])
def test_declared_missing_value_kind(sentinel):
    ctx = SimpleNamespace(
        profile={"sdk_capabilities": ["flag_snapshot_value_scalar", "flag_snapshot_missing_" + sentinel]}
    )
    outcome = {"kind": "undefined"} if sentinel == "undefined" else {"kind": "value", "value": None}
    semantic_read(ctx, {"method": "get_flag", "key": "missing"}, outcome, {"missing": True})


V4_BODY = json.dumps(v4_flags_response({"no-payload": True, "with-payload": True}, {"with-payload": None}))
LEGACY_BODY = json.dumps({"featureFlags": {"no-payload": True}, "featureFlagPayloads": {}})
NULL = {"kind": "value", "value": None}


def missing_read(outcome, *answers, method="get_flag_payload", key="no-payload", sentinel="undefined"):
    capabilities = ["flag_snapshot_value_scalar", "flag_snapshot_payload_decoded", "flag_snapshot_missing_" + sentinel]
    ctx = SimpleNamespace(profile={"sdk_capabilities": capabilities})
    recorded = [SimpleNamespace(response_status=status, response_body=body) for status, body in answers]
    semantic_read(
        ctx, {"method": method, "key": key}, outcome, {"missing": True}, null_payloads=null_payload_keys(recorded)
    )


@pytest.mark.parametrize("answers", [[(200, V4_BODY)], [(503, None), (200, V4_BODY)], [(200, "{"), (200, V4_BODY)]])
def test_a_known_v4_flag_without_a_payload_can_read_as_null_or_undefined(answers):
    missing_read(NULL, *answers)
    missing_read({"kind": "undefined"}, *answers)


def test_each_v4_record_is_read_on_its_own():
    records = {
        "no-record": None,
        "no-metadata": {"value": True},
        "omitted": {"metadata": {}},
        "with-payload": {"metadata": {"payload": "null"}},
        "no-payload": {"metadata": {"payload": None}},
    }
    answer = SimpleNamespace(response_status=200, response_body=json.dumps({"flags": records}))
    assert null_payload_keys([answer]) == {"omitted", "no-payload"}


@pytest.mark.parametrize(
    "answers,options",
    [
        ([(200, V4_BODY)], {"key": "unavailable"}),
        ([(200, V4_BODY)], {"key": "with-payload"}),
        ([(200, V4_BODY)], {"method": "get_flag"}),
        ([(200, LEGACY_BODY)], {}),
        ([(503, V4_BODY)], {}),
        ([(200, None)], {}),
        ([(200, "[]")], {}),
        ([(200, '{"flags": {"no-payload": {"metadata": null}}}')], {}),
        ([], {}),
    ],
)
def test_null_is_not_an_undefined_missing_result_elsewhere(answers, options):
    with pytest.raises(BoundaryError, match="Native missing result differs"):
        missing_read(NULL, *answers, **options)


MISSING_PAYLOAD_CAPABILITIES = ["flag_snapshot_payload_decoded", "flag_snapshot_missing_undefined"]
PAYLOAD_READ = {"method": "get_flag_payload", "key": "no-payload"}
ACCESS = {"method": "is_enabled", "key": "no-payload"}


def native(value):
    return {"kind": "value", "value": value}


def filtered(method, *reads, **keys):
    return {"method": method, **keys, "reads": list(reads)}


def answers(reads, payload, enabled, nest):
    """One answer for each read, with the answers of a filter's reads inside its own."""
    return [
        payload
        if read["method"] == "get_flag_payload"
        else enabled
        if read["method"] == "is_enabled"
        else nest({"results": answers(read["reads"], payload, enabled, nest)})
        for read in reads
    ]


def filtered_payload_read(reads, payload):
    """Compare ``reads`` when each payload read of the known flag gives ``payload``."""
    ctx = SimpleNamespace(profile={"sdk_capabilities": MISSING_PAYLOAD_CAPABILITIES})
    outcome = native({"results": answers(reads, payload, native(True), native)})
    expected = {"results": answers(reads, {"missing": True}, {"value": True}, lambda results: results)}
    compare_results(ctx, reads, outcome, expected, null_payloads=frozenset({"no-payload"}))


@pytest.mark.parametrize(
    "reads",
    [
        [filtered("only", PAYLOAD_READ, keys=["no-payload"])],
        [ACCESS, filtered("only_accessed", PAYLOAD_READ)],
        [ACCESS, filtered("only", filtered("only_accessed", PAYLOAD_READ), keys=["no-payload"])],
        # A filter does not change its parent.
        [filtered("only", keys=[]), PAYLOAD_READ],
    ],
)
def test_a_flag_that_the_filters_keep_can_read_its_payload_as_null(reads):
    filtered_payload_read(reads, NULL)
    filtered_payload_read(reads, {"kind": "undefined"})


@pytest.mark.parametrize(
    "reads",
    [
        [filtered("only", PAYLOAD_READ, keys=[])],
        [filtered("only", PAYLOAD_READ, keys=["with-payload"])],
        [filtered("only", filtered("only", PAYLOAD_READ, keys=["no-payload"]), keys=["with-payload"])],
        [filtered("only_accessed", PAYLOAD_READ)],
        # Access after the filter does not count, and an access in a child is not one in its parent.
        [filtered("only_accessed", PAYLOAD_READ), ACCESS],
        [filtered("only", ACCESS, keys=["no-payload"]), filtered("only_accessed", PAYLOAD_READ)],
    ],
)
def test_a_flag_that_a_filter_removed_must_read_as_undefined(reads):
    filtered_payload_read(reads, {"kind": "undefined"})
    with pytest.raises(BoundaryError, match="Native missing result differs"):
        filtered_payload_read(reads, NULL)


async def null_payload_evaluations(*evaluations):
    """Run evaluations of one case over the real mock, by an SDK that reads every payload as null."""
    server = CaseServer()

    async def call(route, args, **options):
        if args.get("distinct_id") and args["options"].get("flag_keys") != []:
            async with aiohttp.ClientSession() as client:
                async with client.post(server.url + "/flags/?v=4", json={"distinct_id": args["distinct_id"]}):
                    pass
        return native({"results": answers(args["reads"], NULL, None, native)})

    async def step(text, value):
        argument = {"docString": {"content": json.dumps(value), "mediaType": "application/json"}}
        bound = SimpleNamespace(text=text, argument=argument, source={"path": FEATURE, "line": 1})
        handler, parameters = STEPS.bind(bound)
        await handler(ctx, bound, *parameters)

    ctx = SimpleNamespace(server=server, call=call, profile={"sdk_capabilities": MISSING_PAYLOAD_CAPABILITIES})
    flags = {"no-payload": {"value": True}, "beta-ui": {"value": True}}
    try:
        await step("remote snapshot fixtures are:", {"identities": {"user": flags, "other": {}}})
        for evaluation in evaluations:
            args = {"distinct_id": "user", "options": {}, "reads": [PAYLOAD_READ], **evaluation}
            if "status" in args:
                server.fail_next_flags(args.pop("status"))
            await step("evaluate flags and read is called with JSON arguments:", args)
        expected = answers(args["reads"], {"missing": True}, None, lambda results: results)
        await step("the public snapshot outcomes should have these semantics:", {"results": expected})
    finally:
        server.close()


@pytest.mark.parametrize(
    "evaluations",
    [
        [{}],
        [{"distinct_id": "other"}, {}],
        [{"options": {"flag_keys": ["no-payload"]}}],
        [{"options": {"flag_keys": ["no-payload"]}, "reads": [filtered("only", PAYLOAD_READ, keys=["no-payload"])]}],
    ],
)
async def test_null_is_accepted_for_a_flag_of_the_evaluated_snapshot(evaluations):
    await null_payload_evaluations(*evaluations)


@pytest.mark.parametrize(
    "evaluations",
    [
        # The first evaluation gets the flag, and the snapshot of the second does not have it.
        [{}, {"distinct_id": "other"}],
        [{}, {"status": 503}],
        [{}, {"distinct_id": None}],
        [{}, {"options": {"flag_keys": []}}],
        # The mock answers with the flag, which the requested keys leave out.
        [{"options": {"flag_keys": ["beta-ui"]}}],
        [{"options": {"flag_keys": ["beta-ui"]}, "reads": [filtered("only", PAYLOAD_READ, keys=["no-payload"])]}],
    ],
)
async def test_null_is_rejected_for_a_flag_outside_the_evaluated_snapshot(evaluations):
    with pytest.raises(BoundaryError, match="Native missing result differs"):
        await null_payload_evaluations(*evaluations)


def test_a_null_profile_still_rejects_undefined_for_a_known_flag_without_a_payload():
    missing_read(NULL, (200, V4_BODY), sentinel="null")
    with pytest.raises(BoundaryError, match="Native missing result differs"):
        missing_read({"kind": "undefined"}, (200, V4_BODY), sentinel="null")


def test_serialized_empty_payload_missing_representation():
    ctx = SimpleNamespace(
        profile={"sdk_capabilities": ["flag_snapshot_payload_serialized", "flag_snapshot_payload_missing_empty_string"]}
    )
    semantic_read(
        ctx, {"method": "get_flag_payload", "key": "missing"}, {"kind": "value", "value": ""}, {"missing": True}
    )


@pytest.mark.parametrize(
    "outcome",
    [{"kind": "value"}, {"kind": "value", "value": None, "extra": True}, {"kind": "undefined", "value": None}],
)
def test_nested_read_outcome_schema_cannot_supply_implicit_null(outcome):
    ctx = SimpleNamespace(profile={"sdk_capabilities": ["flag_snapshot_payload_decoded"]})
    with pytest.raises(BoundaryError, match="Invalid native read outcome"):
        semantic_read(
            ctx,
            {"method": "only", "keys": ["x"], "reads": [{"method": "get_flag_payload", "key": "x"}]},
            {"kind": "value", "value": {"results": [outcome]}},
            {"results": [{"payload": None}]},
        )
    semantic_read(ctx, {"method": "get_flag_payload", "key": "x"}, {"kind": "value", "value": None}, {"payload": None})


@pytest.mark.parametrize(
    "capabilities",
    [
        ["flag_snapshot_payload_missing_empty_string"],
        ["flag_snapshot_payload_decoded", "flag_snapshot_payload_missing_empty_string"],
        [
            "flag_snapshot_payload_decoded",
            "flag_snapshot_payload_serialized",
            "flag_snapshot_payload_missing_empty_string",
        ],
    ],
)
def test_missing_payload_requires_coherent_representation(capabilities):
    ctx = SimpleNamespace(profile={"sdk_capabilities": capabilities})
    with pytest.raises(BoundaryError) as error:
        semantic_read(
            ctx, {"method": "get_flag_payload", "key": "missing"}, {"kind": "value", "value": ""}, {"missing": True}
        )
    assert error.value.kind == "unsupported_binding"
