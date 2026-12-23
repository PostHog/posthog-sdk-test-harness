"""Absence assertions for enqueued and snapshot-captured event properties."""

from types import SimpleNamespace

import pytest

from posthog_test_harness.v2.contracts import BoundaryError
from posthog_test_harness.v2.flag_steps import FlagState
from posthog_test_harness.v2.runner import STEPS

FLAG_EVENT = {
    "event": "Signed Up",
    "properties": {"$feature/checkout": "blue", "$feature/legacy-ui": "", "$set": {"email": "a@b.c"}},
}


def bound(text):
    step = SimpleNamespace(text=text, argument={}, source={"path": "absence.feature", "line": 1})
    handler, args = STEPS.bind(step)
    return step, handler, args


async def run_step(ctx, text):
    step, handler, args = bound(text)
    await handler(ctx, step, *args)


async def assert_fails(ctx, text, code):
    with pytest.raises(BoundaryError) as error:
        await run_step(ctx, text)
    assert error.value.code == code


def queue(*records):
    async def command(name):
        assert name == "queue_snapshot"
        return [{"event": event} for event in records]

    return SimpleNamespace(command=command)


@pytest.mark.parametrize("key", ["$active_feature_flags", "$feature_flag_payloads", "$set.name"])
async def test_selected_enqueued_event_lacks_property(key):
    await run_step(
        SimpleNamespace(selected_event=FLAG_EVENT), f'the enqueued event should not include property "{key}"'
    )


@pytest.mark.parametrize("key", ["$feature/checkout", "$feature/legacy-ui", "$set.email"])
async def test_selected_enqueued_event_with_property_fails(key):
    ctx = SimpleNamespace(selected_event=FLAG_EVENT)
    await assert_fails(ctx, f'the enqueued event should not include property "{key}"', "event_property")


async def test_selected_enqueued_event_absence_with_null_value_fails():
    ctx = SimpleNamespace(selected_event={"event": "e", "properties": {"$active_feature_flags": None}})
    await assert_fails(ctx, 'the enqueued event should not include property "$active_feature_flags"', "event_property")


async def test_enqueued_absence_requires_selected_event():
    ctx = SimpleNamespace(selected_event=None)
    await assert_fails(ctx, 'the enqueued event should not include property "plan"', "invalid_state")


async def test_named_enqueued_event_lacks_property():
    identify = {"event": "$identify", "properties": {"$set": {}}}
    other = {"event": "Signed Up", "properties": {"$process_person_profile": False}}
    ctx = SimpleNamespace(controls=queue(other, identify))
    await run_step(ctx, 'the enqueued "$identify" event should not include property "$process_person_profile"')


async def test_named_enqueued_event_with_property_fails():
    identify = {"event": "$identify", "properties": {"$process_person_profile": False}}
    ctx = SimpleNamespace(controls=queue(identify))
    await assert_fails(
        ctx, 'the enqueued "$identify" event should not include property "$process_person_profile"', "event_property"
    )


@pytest.mark.parametrize("records", [(), ({"event": "$identify"}, {"event": "$identify"})])
async def test_named_enqueued_event_requires_exactly_one_match(records):
    ctx = SimpleNamespace(controls=queue(*records))
    await assert_fails(
        ctx, 'the enqueued "$identify" event should not include property "$process_person_profile"', "event_count"
    )


def test_named_enqueued_absence_declares_queue_observation():
    _, handler, args = bound('the enqueued "$exception" event should not include property "$exception_steps"')
    assert args == ("$exception", "$exception_steps")
    assert STEPS.requirements[handler] == {"routes": [], "fixtures": ["queue.snapshot.v1"]}


async def test_captured_event_lacks_property():
    ctx = SimpleNamespace(flags=FlagState(captured=FLAG_EVENT))
    await run_step(ctx, 'the captured event should not include property "$active_feature_flags"')


async def test_captured_event_with_property_fails():
    event = {"event": "order completed", "properties": {"$active_feature_flags": ["checkout"]}}
    ctx = SimpleNamespace(flags=FlagState(captured=event))
    await assert_fails(ctx, 'the captured event should not include property "$active_feature_flags"', "event_property")


async def test_captured_absence_requires_captured_event():
    ctx = SimpleNamespace(flags=FlagState())
    await assert_fails(ctx, 'the captured event should not include property "$active_feature_flags"', "invalid_state")


DOTTED_EVENT = {"event": "$identify", "properties": {"$feature/checkout.v2": "blue"}}


async def test_selected_enqueued_event_with_literal_dotted_key_fails():
    ctx = SimpleNamespace(selected_event=DOTTED_EVENT)
    await assert_fails(ctx, 'the enqueued event should not include property "$feature/checkout.v2"', "event_property")


async def test_named_enqueued_event_with_literal_dotted_key_fails():
    ctx = SimpleNamespace(controls=queue(DOTTED_EVENT))
    await assert_fails(
        ctx, 'the enqueued "$identify" event should not include property "$feature/checkout.v2"', "event_property"
    )


async def test_captured_event_with_literal_dotted_key_fails():
    ctx = SimpleNamespace(flags=FlagState(captured=DOTTED_EVENT))
    await assert_fails(ctx, 'the captured event should not include property "$feature/checkout.v2"', "event_property")
