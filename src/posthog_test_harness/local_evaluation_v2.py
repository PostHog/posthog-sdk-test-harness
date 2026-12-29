"""Local evaluation of config version 2 flags: definitions and expectations for the compliance suite.

The suite reads the feature flag rules v2 contract package directly, so served
definitions and expected results come from one place:

- ``fixtures/wire/definitions_feed.json``, one whole feed. A feed case is an entry key.
  The v=2 document is the whole feed and the legacy document is its config version 1
  entries, as the flags service serves them.
- The corpora that ``rules/local_outcomes.json`` maps, which give each case its local
  outcome. A corpus case is a case ID; the v=2 document holds that one flag and the legacy
  document holds none. Both carry the case's ``context.timezone`` as the feed's
  ``timezone``, and leave it out when the case has none (null), and its
  ``context.group_type_mapping`` as the feed's. Only cases a black-box SDK can run are used
  (``black_box_reason``).

Sources, for ``cases: <source>`` expansion:

- ``feed_v1``: the feed's config version 1 entries that its context decides; a local-only
  read is conclusive. A group flag is left out: the context names no group, and whether a
  version 1 evaluator returns false for a group flag without its group or leaves it
  unresolved belongs to ``feature_flags_unusable_group_key_v1``.
- ``feed_v2``: the feed's config version 2 entries the reader evaluates, with their result.
- ``feed_v2_payloads``: those of a number or object flag. The payload accessor returns the
  value, or no payload for a null result.
- ``feed_unsupported``: entries that fall back in auto mode and are unresolved in local-only mode.
- ``corpus_conclusive``, ``corpus_payloads`` and ``corpus_inconclusive``: black-box corpus
  cases by local outcome, and the conclusive ones of a number or object flag.
- ``corpus_json_group_keys``: the conclusive black-box corpus cases whose read passes a group
  key that is not a string. No other source has them, because an adapter passes such a key
  only with ``feature_flags_json_group_keys_v1``.
- ``no_timezone_conclusive`` and ``no_timezone_inconclusive``: the black-box corpus cases
  without a timezone, by local outcome. Both serve one v=2 document that holds every such
  case as its own flag and has no ``timezone``, so a read shows that a flag which compares
  a date the timezone would resolve falls back alone. A read takes its case's context.
- ``corpus_timezone_dependent`` and ``corpus_timezone_removed``: the conclusive black-box
  corpus cases in a timezone other than UTC that read a date without an offset, so their
  result depends on the timezone. The first serves each with its timezone and its expected
  result. The second serves the same flag without a timezone, where the date cannot be
  decided: inconclusive with ``missing_context``. A test that reloads from one to the other
  changes only the feed's timezone.

``documents`` takes a ``timezone`` override for every source but a feed one: the documents'
``timezone`` field, served as it is, such as a name no runtime resolves, a number, an empty
string, or None as null. A feed source serves the feed's own timezone.
"""

import copy
import re
from datetime import datetime
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple, cast

from . import flags_v4

NO_TIMEZONE = ("no_timezone_conclusive", "no_timezone_inconclusive")
TIMEZONE_DEPENDENT = ("corpus_timezone_dependent", "corpus_timezone_removed")
SOURCES = (
    "feed_v1",
    "feed_v2",
    "feed_v2_payloads",
    "feed_unsupported",
    "corpus_conclusive",
    "corpus_payloads",
    "corpus_inconclusive",
    "corpus_json_group_keys",
    *NO_TIMEZONE,
    *TIMEZONE_DEPENDENT,
)
FEED = "feed"
# The result of a case whose date needs a timezone that the feed does not name.
MISSING_CONTEXT = {"status": "error", "error": "missing_context"}

# Identity of the one flag a corpus case's document holds. Invented.
CORPUS_FLAG_ID = 501
CORPUS_FLAG_VERSION = 3
# The first flag ID of the document that holds every case without a timezone. Invented.
NO_TIMEZONE_FLAG_ID = 601
# The /flags record that answers a fallback. Invented; a string flag's value is one no rule or default returns.
FALLBACK_RULE_ID = "99999999-9999-4999-8999-999999999999"
FALLBACK_STRING = "remote-fallback"
FALLBACK_NUMBER = 7
FALLBACK_OBJECT = {"source": "remote-fallback"}
REQUEST_ID = "30000000-0000-4000-8000-000000000004"
EVALUATED_AT = 1800000000000

# A relative date filter value, read against the current time by a date operator.
_RELATIVE_DATE = re.compile(r"^-?[0-9]+[hdwmy]$")
_DATE_OPERATORS = frozenset({"is_date_before", "is_date_after", "is_date_exact"})
# A date, or a date and time, without a UTC offset: only a timezone gives it an instant.
_NAIVE_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?)?$")
_KEEP = object()


def _load(relative: str) -> Any:
    return flags_v4._load(relative)


def _feed() -> Dict[str, Any]:
    return cast(Dict[str, Any], _load("fixtures/wire/definitions_feed.json"))


def _local_outcomes() -> Dict[str, Any]:
    return cast(Dict[str, Any], _load("rules/local_outcomes.json"))


def contract_version() -> str:
    return flags_v4.contract_version()


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


def _feed_entries() -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    feed = _feed()
    return list(zip(feed["feed"]["flags"], feed["expectations"]))


def _feed_entry(key: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    for entry, expectation in _feed_entries():
        if entry["key"] == key:
            return entry, expectation
    raise ValueError(f"Unknown definitions feed entry {key!r}")


def _supported(expectation: Dict[str, Any]) -> bool:
    return bool(expectation["reader"] == {"auto": "local_evaluation", "local_only": "local_evaluation"})


@lru_cache(maxsize=None)
def _corpus_cases() -> Tuple[Tuple[str, str], ...]:
    """Every case of the mapped corpora with its corpus path, as ``(case id, corpus)``."""
    cases = []
    for corpus in _local_outcomes()["corpora"]:
        for case in _load(corpus)["cases"]:
            cases.append((case["id"], corpus))
    return tuple(cases)


@lru_cache(maxsize=None)
def _corpus_index() -> Dict[str, Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Each case ID's case and its corpus defaults."""
    index = {}
    for corpus in _local_outcomes()["corpora"]:
        document = _load(corpus)
        for case in document["cases"]:
            index[case["id"]] = (case, document.get("defaults") or {})
    return index


def _corpus_case(case_id: str) -> Dict[str, Any]:
    """A copy of a corpus case with the corpus defaults applied to its flag and context."""
    if case_id not in _corpus_index():
        raise ValueError(f"Unknown corpus case {case_id!r}")
    raw, defaults = _corpus_index()[case_id]
    case = copy.deepcopy(raw)
    case["flag"] = {**defaults.get("flag", {}), **case.get("flag", {})}
    case["context"] = {**defaults.get("context", {}), **case.get("context", {})}
    return case


def local_outcome(expected: Dict[str, Any]) -> Dict[str, Any]:
    """The ``rules/local_outcomes.json`` row for an expected result."""
    for row in _local_outcomes()["rows"]:
        if (
            row["status"] == expected["status"]
            and row.get("error") == expected.get("error")
            and row.get("kind") == expected.get("kind")
        ):
            return cast(Dict[str, Any], row)
    raise ValueError(f"No local outcome row for {expected!r}")


def _predicates(config: Any) -> List[Dict[str, Any]]:
    """Every predicate dictionary in a config's rules, in order, skipping malformed parts."""
    rules = config.get("rules") if isinstance(config, dict) else None
    found: List[Dict[str, Any]] = []
    for rule in rules if isinstance(rules, list) else []:
        targeting = rule.get("targeting") if isinstance(rule, dict) else None
        properties = targeting.get("properties") if isinstance(targeting, dict) else None
        found.extend(p for p in (properties if isinstance(properties, list) else []) if isinstance(p, dict))
    return found


def _read_properties(case: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], bool]:
    """The property map that a case's predicates read, None when no map is available, and whether it is complete.

    A group flag reads the properties of its group, where ``$group_key`` is always known.
    """
    context, index = case["context"], case["config"].get("aggregation_group_type_index")
    if index is None:
        return context.get("properties"), bool(context.get("properties_complete"))
    group_type = context["group_type_mapping"].get(str(index))
    supplied = (context["group_properties"] or {}).get(group_type)
    known = None if supplied is None else {**supplied, "$group_key": context["groups"].get(group_type)}
    return known, context["group_properties_complete"]


@lru_cache(maxsize=None)
def black_box_reason(case_id: str) -> Optional[str]:
    """Why an SDK's public API cannot run a corpus case, or None when it can.

    A black-box SDK reads a partial property map at the current time, in the timezone the
    feed names, with a non-empty distinct ID and no private seams. The served documents
    carry the case's timezone, or none for a null one. So a case is left out when it needs
    a private primitive (``white_box``), describes the flags service
    (``not_applicable``), uses an empty identifier, reads a relative date with a date
    operator in a known timezone, or supplies a complete map without a key that the rules
    name: there the key is absent and the predicate decided, here it is undecided. A null
    map is unavailable in both readings. Without a timezone a relative date is undecided
    whatever the time, so it runs. A parse error reads neither dates nor properties, since
    the closed parser rejects the config first.
    """
    case = _corpus_case(case_id)
    context = case["context"]
    if case.get("white_box"):
        return "white_box"
    if (
        case_id in _local_outcomes()["not_applicable_cases"]
        or local_outcome(case["expected"])["local_evaluation"] == "not_applicable"
    ):
        return "not_applicable"
    if not isinstance(context.get("identifier"), str) or not context["identifier"]:
        return "identifier"
    if case["expected"]["status"] == "parse_error":
        return None
    predicates = _predicates(case["config"])
    if context.get("timezone") is not None and any(
        p.get("operator") in _DATE_OPERATORS and isinstance(p.get("value"), str) and _RELATIVE_DATE.match(p["value"])
        for p in predicates
    ):
        return "relative_date"
    supplied, complete = _read_properties(case)
    # No map at all (null) is unavailable context either way; only a supplied complete map can differ.
    if complete and supplied is not None and not {p.get("key") for p in predicates} <= set(supplied):
        return "complete_map"
    return None


def _not_a_date(value: Any) -> bool:
    """A supplied string that no date operator reads: not epoch seconds, a relative date or an ISO 8601 date."""
    if not isinstance(value, str) or _RELATIVE_DATE.match(value) or re.fullmatch(r"-?[0-9]+(\.[0-9]+)?", value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return True
    return False


def needs_timezone(case_id: str) -> bool:
    """Whether a corpus case compares a date that only a timezone resolves: a filter value or a
    supplied property without a UTC offset, or a relative filter value, under a date operator.
    The property is read first: one that is not a date is a no-match in every timezone."""
    case = _corpus_case(case_id)
    supplied, _ = _read_properties(case)
    for predicate in _predicates(case["config"]):
        if predicate.get("operator") not in _DATE_OPERATORS:
            continue
        subject = (supplied or {}).get(predicate["key"])
        if _not_a_date(subject):
            continue
        if any(
            isinstance(v, str) and (_NAIVE_DATE.match(v) or _RELATIVE_DATE.match(v))
            for v in (predicate.get("value"), subject)
        ):
            return True
    return False


def _payload_value(value: Any) -> bool:
    return value is not None and not isinstance(value, (bool, str))


def _payload_flag(config: Any) -> bool:
    """A number or object flag, whose legacy payload is its value, or none for a null result."""
    return isinstance(config, dict) and config.get("return_type") in ("number", "object")


def _json_group_key(case: Dict[str, Any]) -> bool:
    """Whether a case's read passes a group key that is not a string."""
    return any(not isinstance(key, str) for key in case["context"].get("groups", {}).values())


def _group_flag(entry: Dict[str, Any]) -> bool:
    """A config version 1 entry aggregated by a group."""
    filters = entry.get("filters")
    return isinstance(filters, dict) and filters.get("aggregation_group_type_index") is not None


def case_ids(source: str) -> List[str]:
    """Case IDs a suite test expands over."""
    return list(_case_ids(source))


@lru_cache(maxsize=None)
def _case_ids(source: str) -> Tuple[str, ...]:
    return tuple(_select(source))


def _select(source: str) -> List[str]:
    if source == "feed_v1":
        # The feed's context names no group, so it does not decide a group flag; see the module docstring.
        return [
            e["key"] for e, x in _feed_entries() if _supported(x) and x.get("evaluator") == "v1" and not _group_flag(e)
        ]
    if source in ("feed_v2", "feed_v2_payloads"):
        keys = [e["key"] for e, x in _feed_entries() if _supported(x) and "expected" in x]
        if source == "feed_v2_payloads":
            keys = [k for k in keys if _payload_flag(_feed_entry(k)[0]["filters"])]
        return keys
    if source == "feed_unsupported":
        return [e["key"] for e, x in _feed_entries() if not _supported(x)]
    if source in (
        "corpus_conclusive",
        "corpus_payloads",
        "corpus_inconclusive",
        "corpus_json_group_keys",
        *NO_TIMEZONE,
    ):
        wanted = "inconclusive" if source.endswith("_inconclusive") else "conclusive"
        ids = []
        for case_id, _ in _corpus_cases():
            if black_box_reason(case_id) is not None:
                continue
            case = _corpus_case(case_id)
            if local_outcome(case["expected"])["local_evaluation"] != wanted:
                continue
            if source == "corpus_payloads" and not _payload_flag(case["config"]):
                continue
            if _json_group_key(case) != (source == "corpus_json_group_keys"):
                continue
            if source in NO_TIMEZONE and case["context"].get("timezone") is not None:
                continue
            ids.append(case_id)
        return ids
    if source in TIMEZONE_DEPENDENT:
        return [
            case_id
            for case_id in _case_ids("corpus_conclusive")
            if _corpus_case(case_id)["context"].get("timezone") not in (None, "UTC") and needs_timezone(case_id)
        ]
    raise ValueError(f"Unknown local evaluation v2 source {source!r}; expected one of {SOURCES}")


def _is_feed(source: str) -> bool:
    return source.startswith("feed")


def sibling_sources(source: str) -> Tuple[str, ...]:
    """The sources of the conclusive entries that share a source's document."""
    if _is_feed(source):
        return ("feed_v1", "feed_v2")
    if source in NO_TIMEZONE:
        return ("no_timezone_conclusive",)
    raise ValueError(f"A {source} document holds one flag, so it has no siblings")


# ---------------------------------------------------------------------------
# Served documents and reads
# ---------------------------------------------------------------------------


def _no_timezone_cases() -> List[str]:
    """The cases of the document without a timezone, in corpus order."""
    selected = {*_case_ids("no_timezone_conclusive"), *_case_ids("no_timezone_inconclusive")}
    return [case_id for case_id, _ in _corpus_cases() if case_id in selected]


def _corpus_entry(case: Dict[str, Any], source: str) -> Dict[str, Any]:
    """A corpus case's flag. In the shared document without a timezone each case is its own flag,
    keyed by its case ID."""
    rules = case["config"].get("rules") if isinstance(case["config"], dict) else None
    has_experiment = isinstance(rules, list) and any(
        isinstance(rule, dict) and rule.get("rule_type") == "experiment" for rule in rules
    )
    key, flag_id = case["flag"]["key"], CORPUS_FLAG_ID
    if source in NO_TIMEZONE:
        key = case["id"].rsplit(".", 1)[-1].replace("_", "-")
        flag_id = NO_TIMEZONE_FLAG_ID + _no_timezone_cases().index(case["id"])
    return {
        "id": flag_id,
        "name": case["flag"].get("name", key),
        "key": key,
        "filters": copy.deepcopy(case["config"]),
        "deleted": False,
        "active": case["flag"].get("active", True),
        "ensure_experience_continuity": False,
        "version": CORPUS_FLAG_VERSION,
        "evaluation_runtime": "all",
        "bucketing_identifier": "distinct_id",
        "evaluation_contexts": [],
        "has_experiment": has_experiment,
    }


def documents(source: str, case: Optional[str] = None, timezone: Any = _KEEP) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The legacy and v=2 definitions documents for a case.

    A feed source serves the whole feed for v=2 and its config version 1 entries otherwise,
    whatever the case. A corpus case's v=2 document holds its one flag, with the property
    matching version, the timezone and the group types its context selects; its legacy document
    holds no flag. A source without a timezone serves every such case as its own flag, whatever
    the case, and no timezone; so does ``corpus_timezone_removed`` for its one flag. A
    ``timezone`` replaces the ``timezone`` of these documents and is served as it is, None as
    null; a feed source takes none.
    """
    if _is_feed(source):
        if timezone is not _KEEP:
            raise ValueError("A feed source serves the feed's own timezone")
        feed = copy.deepcopy(_feed()["feed"])
        legacy = {
            **feed,
            "flags": [e for e, x in zip(feed["flags"], _feed()["expectations"]) if x.get("evaluator") == "v1"],
        }
        return legacy, feed
    if source in NO_TIMEZONE:
        cases = [_corpus_case(case_id) for case_id in _no_timezone_cases()]
        by_matching: Dict[bool, List[str]] = {}
        for c in cases:
            by_matching.setdefault(c["context"].get("explicit_exact_matching", True), []).append(c["id"])
        if len(by_matching) != 1:
            raise ValueError(
                "The corpus cases without a timezone share one document, so they need one "
                f"explicit_exact_matching value; found {by_matching or 'no cases'}"
            )
        [explicit] = by_matching
        served = None
    else:
        cases = [_corpus_case(_require_case(case))]
        explicit = cases[0]["context"].get("explicit_exact_matching", True)
        served = None if source == "corpus_timezone_removed" else cases[0]["context"].get("timezone")
    settings = {} if served is None else {"timezone": served}
    if timezone is not _KEEP:
        settings = {"timezone": timezone}
    group_types: Dict[str, str] = {}
    for c in cases:
        group_types.update(c["context"].get("group_type_mapping") or {})
    v2 = {
        "flags": [_corpus_entry(c, source) for c in cases],
        "group_type_mapping": group_types,
        "cohorts": {},
        "minimal_flag_called_events": False,
        "property_matching_version": 2 if explicit else 1,
        **settings,
    }
    return {"flags": [], "group_type_mapping": group_types, "cohorts": {}, **settings}, v2


def _require_case(case: Optional[str]) -> str:
    if case is None:
        raise ValueError("A corpus source needs a case")
    return case


def read(source: str, case: Optional[str] = None, entry: Optional[str] = None) -> Dict[str, Any]:
    """The key, distinct ID and person properties of a read, and the groups and group properties of a group case.

    A feed read uses the feed's context and the case's entry key, or ``entry`` to read a sibling.
    A read of the document without a timezone uses the context of the case, or of ``entry``.
    """
    if _is_feed(source):
        context = _feed()["context"]
        key = entry or _require_case(case)
        _feed_entry(key)
        return {
            "key": key,
            "distinct_id": context["identifier"],
            "person_properties": copy.deepcopy(context["properties"]),
        }
    corpus_case = _corpus_case(_require_case(entry or case))
    if source in NO_TIMEZONE and corpus_case["id"] not in _no_timezone_cases():
        raise ValueError(f"Corpus case {corpus_case['id']!r} has a timezone")
    context = copy.deepcopy(corpus_case["context"])
    return {
        "key": _corpus_entry(corpus_case, source)["key"],
        "distinct_id": context["identifier"],
        "person_properties": context["properties"],
        **{field: context[field] for field in ("groups", "group_properties") if field in context},
    }


# ---------------------------------------------------------------------------
# Expectations
# ---------------------------------------------------------------------------


def _expected_and_identity(source: str, case: str) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any], str]:
    """The case's expected result (None for a config version 1 entry), its served entry, and its outcome."""
    if _is_feed(source):
        entry, expectation = _feed_entry(case)
        if not _supported(expectation):
            return None, entry, "inconclusive"
        return expectation.get("expected"), entry, "conclusive"
    corpus_case = _corpus_case(case)
    if source in TIMEZONE_DEPENDENT and case not in _case_ids(source):
        raise ValueError(f"Corpus case {case!r} does not depend on its timezone")
    expected = dict(MISSING_CONTEXT) if source == "corpus_timezone_removed" else corpus_case["expected"]
    return (
        expected,
        _corpus_entry(corpus_case, source),
        local_outcome(expected)["local_evaluation"],
    )


def expectation(source: str, case: str) -> Dict[str, Any]:
    """What an SDK reports for a case.

    Keys: ``key``; ``local_evaluation`` (``conclusive`` or ``inconclusive``);
    ``unresolved_reason`` for an inconclusive case; and for a conclusive config version 2
    case ``legacy_value`` (the legacy getter result), ``legacy_payload`` (the legacy payload
    accessor result, None without a payload), ``called`` (the closed projection of the
    ``$feature_flag_called`` context properties), ``exposure`` (the closed projection of the
    ``$experiment_exposure`` properties, None when no exposure is sent), ``flag_id`` and
    ``flag_version``. A config version 1 entry states only its outcome.
    """
    expected, entry, outcome = _expected_and_identity(source, case)
    result: Dict[str, Any] = {"key": entry["key"], "local_evaluation": outcome}
    if outcome == "inconclusive":
        if _is_feed(source):
            row = local_outcome({"status": "parse_error", "kind": "unsupported"})
        else:
            row = local_outcome(cast(Dict[str, Any], expected))
        result["unresolved_reason"] = row["unresolved_reason"]
        return result
    if expected is None:
        return result
    value = expected["value"]
    legacy = flags_v4.legacy_rendering(value)
    called: Dict[str, Any] = {
        "$feature_flag": entry["key"],
        "$feature_flag_response": legacy,
        "$feature_flag_config_version": 2,
        "$feature_flag_reason_code": expected["reason"],
    }
    rule = expected.get("rule")
    if rule:
        called["$feature_flag_rule_id"] = rule["id"]
        called["$feature_flag_rule_type"] = rule["rule_type"]
    if expected.get("variant") is not None:
        called["$feature_flag_variant_key"] = expected["variant"]
    exposure = None
    if expected["reason"] == "experiment_split" and rule:
        exposure = {
            "$feature_flag": entry["key"],
            "$feature_flag_response": legacy,
            "$feature_flag_variant_key": expected["variant"],
            "$feature_flag_rule_id": rule["id"],
            "locally_evaluated": True,
        }
    result.update(
        {
            "legacy_value": legacy,
            "legacy_payload": copy.deepcopy(value) if _payload_value(value) else None,
            "called": called,
            "exposure": exposure,
            "flag_id": entry["id"],
            "flag_version": entry["version"],
        }
    )
    return result


def _fallback_value(config: Any) -> Any:
    """A remote value that differs from the flag's default.

    A string flag gets a string that no rule returns. The legacy getter renders a boolean as
    itself and a number or an object as true, so a local evaluator can return the same
    legacy value; there the single /flags request shows the fallback.
    """
    return_type = config.get("return_type") if isinstance(config, dict) else None
    default = config.get("default_value") if isinstance(config, dict) else None
    if return_type == "string":
        return FALLBACK_STRING
    if return_type == "number":
        return FALLBACK_NUMBER
    if return_type == "object":
        return copy.deepcopy(FALLBACK_OBJECT)
    return not default if isinstance(default, bool) else True


def fallback_response(source: str, case: str) -> Dict[str, Any]:
    """The /flags?v=4 response that answers the fallback of an inconclusive case."""
    _, entry, outcome = _expected_and_identity(source, case)
    if outcome != "inconclusive":
        raise ValueError(f"{source} case {case!r} is conclusive and never falls back")
    record = {
        "key": entry["key"],
        "value": _fallback_value(entry["filters"]),
        "reason": {"code": "targeting_match", "condition_index": 0},
        "metadata": {
            "id": entry["id"],
            "version": entry["version"],
            "config_version": 2,
            "description": None,
            "payload": None,
            "has_experiment": False,
            "rule_type": "targeted_release",
            "rule_id": FALLBACK_RULE_ID,
        },
    }
    return {
        "errorsWhileComputingFlags": False,
        "flags": {entry["key"]: record},
        "requestId": REQUEST_ID,
        "evaluatedAt": EVALUATED_AT,
    }


def fallback_legacy_value(source: str, case: str) -> Any:
    """The legacy getter result of a case's fallback response."""
    record = next(iter(fallback_response(source, case)["flags"].values()))
    return flags_v4.legacy_rendering(record["value"])


# Properties that the closed projections reject although their schemas do not declare them.
# Contract 10.0.0 renamed $feature_flag_variant to $feature_flag_variant_key. An exposure
# carries no config version, rule type, reason code, source marker or experiment ID.
_RENAMED = ("$feature_flag_variant",)
_EXPOSURE_REJECTED = (
    "$feature_flag_config_version",
    "$feature_flag_rule_type",
    "$feature_flag_reason_code",
    "$experiment_exposure_source",
    "$feature_flag_experiment_id",
)


def _project(properties: Dict[str, Any], schema: str, rejected: Tuple[str, ...]) -> Dict[str, Any]:
    keys = [*_load(f"schemas/{schema}")["properties"], *rejected]
    return {key: properties[key] for key in keys if key in properties}


def called_projection(properties: Dict[str, Any]) -> Dict[str, Any]:
    """The closed ``$feature_flag_called`` context projection of event properties.

    It keeps the properties the schema declares and a renamed one it rejects, so that an
    expected projection that lacks them fails; other capture fields stay outside it.
    """
    return _project(properties, "feature_flag_called_context.schema.json", _RENAMED)


def exposure_projection(properties: Dict[str, Any]) -> Dict[str, Any]:
    """The closed ``$experiment_exposure`` projection of event properties, with the ones it rejects."""
    return _project(properties, "experiment_exposure_properties.schema.json", _RENAMED + _EXPOSURE_REJECTED)


# The immediate keys of these event maps are customer-chosen group type and person property
# names, so a key named "seed" there is not an assignment seed. Their values are still scanned.
_NAMED_EVENT_MAPS = {("properties", "$groups"), ("properties", "$set"), ("properties", "$set_once")}


def seed_paths(value: Any, path: Tuple[Any, ...] = ()) -> List[str]:
    """JSON Pointers of every assignment seed in a captured event, at any depth.

    Events never carry an assignment seed. A key is one when, without a leading ``$`` and
    in snake case, it is ``seed`` or ends with ``_seed``.
    """
    found: List[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(key)).lower().replace("-", "_").lstrip("$")
            if path not in _NAMED_EVENT_MAPS and (normalized == "seed" or normalized.endswith("_seed")):
                found.append("/" + "/".join(str(part) for part in (*path, key)))
            found.extend(seed_paths(child, (*path, key)))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(seed_paths(child, (*path, index)))
    return found
