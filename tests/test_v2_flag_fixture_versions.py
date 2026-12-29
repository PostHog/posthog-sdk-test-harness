"""Flag fixtures are served in the shape of the /flags version that a request asks for."""

from contextlib import asynccontextmanager

import aiohttp
import pytest

from posthog_test_harness.v2.fixtures import CaseServer, v4_flags_response
from tests.test_feature_flag_rules_v2_wire import response_errors

VALUES = {"enabled": True, "disabled": False, "variant": "control", "object-payload": True, "falsy-payload": "test"}
PAYLOADS = {"object-payload": {"columns": 2, "nested": [None, False]}, "falsy-payload": 0, "variant": "text"}
LEGACY = {
    "featureFlags": VALUES,
    "featureFlagPayloads": {
        "object-payload": '{"columns": 2, "nested": [null, false]}',
        "falsy-payload": "0",
        "variant": '"text"',
    },
    "errorsWhileComputingFlags": False,
}


@asynccontextmanager
async def service():
    server = CaseServer()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client:

        async def flags(query, identity="user"):
            async with client.post(server.url + "/flags/" + query, json={"distinct_id": identity}) as response:
                return response.status, await response.json()

        try:
            yield server, flags
        finally:
            server.retire()
            server.close()


def test_the_v4_body_is_a_valid_response_of_the_rules_contract():
    body = v4_flags_response(VALUES, PAYLOADS)
    assert response_errors(body) == []
    assert set(body["flags"]) == set(VALUES)
    assert [record["key"] for record in body["flags"].values()] == list(VALUES)


def test_a_v4_record_carries_the_legacy_value_and_the_payload_as_a_json_string():
    flags = v4_flags_response(VALUES, PAYLOADS)["flags"]
    assert {key: record["value"] for key, record in flags.items()} == VALUES
    assert flags["object-payload"]["metadata"]["payload"] == '{"columns": 2, "nested": [null, false]}'
    assert flags["falsy-payload"]["metadata"]["payload"] == "0"
    assert flags["variant"]["metadata"]["payload"] == '"text"'
    assert flags["enabled"]["metadata"]["payload"] is None
    # Every flag of these fixtures is a config version 1 flag, with the reasons version 1 gives.
    assert {record["metadata"]["config_version"] for record in flags.values()} == {1}
    assert flags["disabled"]["reason"]["code"] == "no_condition_match"
    assert flags["enabled"]["reason"]["code"] == flags["variant"]["reason"]["code"] == "condition_match"
    assert flags["variant"]["metadata"]["variant_key"] == "control"
    assert "variant_key" not in flags["enabled"]["metadata"]


@pytest.mark.parametrize("query", ["", "?v=1", "?v=2", "?v=3", "?v=2&config=true"])
async def test_other_versions_keep_the_legacy_shape(query):
    async with service() as (server, flags):
        server.set_flags("user", VALUES, PAYLOADS)
        status, body = await flags(query)
        assert status == 200 and body == LEGACY


@pytest.mark.parametrize("query", ["?v=4", "?v=4&config=true"])
async def test_version_4_gets_records_and_no_legacy_maps(query):
    async with service() as (server, flags):
        server.set_flags("user", VALUES, PAYLOADS)
        status, body = await flags(query)
        assert status == 200 and body == v4_flags_response(VALUES, PAYLOADS)
        assert "featureFlags" not in body and "featureFlagPayloads" not in body


@pytest.mark.parametrize("query", ["?v=4", "?v=4&config=true"])
async def test_version_4_gets_an_empty_envelope_for_an_identity_without_fixtures(query):
    async with service() as (server, flags):
        server.set_flags("user", VALUES, PAYLOADS)
        status, body = await flags(query, "other")
        assert status == 200 and body == v4_flags_response({}, {})
        assert response_errors(body) == []


@pytest.mark.parametrize("query", ["", "?v=2"])
async def test_other_versions_keep_the_legacy_default_for_an_identity_without_fixtures(query):
    async with service() as (_server, flags):
        status, body = await flags(query, "other")
        assert status == 200
        assert body == {"featureFlags": {}, "featureFlagPayloads": {}, "errorsWhileComputingFlags": False}


async def test_a_failure_and_a_later_fixture_apply_to_version_4_too():
    async with service() as (server, flags):
        server.set_flags("user", VALUES, PAYLOADS)
        server.fail_next_flags(503)
        assert (await flags("?v=4"))[0] == 503
        server.set_flags("user", {"only": True}, {})
        status, body = await flags("?v=4")
        assert status == 200 and list(body["flags"]) == ["only"]
