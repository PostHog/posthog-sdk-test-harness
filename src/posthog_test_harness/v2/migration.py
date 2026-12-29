"""Tagged migration scope and adapter capability selection."""

from pathlib import Path

from .contracts import require

SUITE = "migration/yaml-parity-v1"
EXCLUSION_RULE = "sdk-capability-excluded-v1"


def migration_paths(root):
    paths = sorted(p.relative_to(root).as_posix() for p in (Path(root) / SUITE).glob("*.feature"))
    require(bool(paths), "zero_cases", "No migrated features")
    return paths


def tagged(tags, prefix):
    return {tag.removeprefix(prefix) for tag in tags if tag.startswith(prefix)}


def missing_capabilities(case, profile):
    return sorted(tagged(case.tags, "@requires:") - set(profile.get("sdk_capabilities", [])))


def declared_exclusions(case, profile):
    """`@excludes:<capability>` tags name capabilities that replace a case's assertions."""
    return sorted(tagged(case.tags, "@excludes:") & set(profile.get("sdk_capabilities", [])))


def exclusion_reason(excluding):
    return "SDK declares a capability that replaces this case: " + ", ".join(excluding)


def selection(case, profile, supported_routes, explicit=False):
    """Capabilities select candidates; missing bindings stay visible as execution gaps."""
    requirements = case.migration
    from .discovery import execution_route

    routes = execution_route(case)["required_routes"]
    capabilities = requirements["sdk_capabilities"]
    missing_routes = sorted(set(routes) - set(supported_routes))
    missing_capabilities = sorted(set(capabilities) - set(profile.get("sdk_capabilities", [])))
    excluding = declared_exclusions(case, profile)
    selected = explicit or not (missing_capabilities or excluding)
    if excluding:
        reason = exclusion_reason(excluding)
    elif missing_routes:
        reason = "Public candidate operation unavailable: " + ", ".join(missing_routes)
    elif missing_capabilities:
        state = "not declared" if "sdk_capabilities" not in profile else "unavailable"
        reason = f"SDK feature/API capability {state}: " + ", ".join(missing_capabilities)
    else:
        reason = "Public operation and independent SDK feature/API declarations match"
    return {
        "selected": selected,
        "reason": reason,
        "missing_routes": missing_routes,
        "missing_sdk_capabilities": missing_capabilities,
        "excluding_sdk_capabilities": excluding,
        "explicit": explicit,
    }
