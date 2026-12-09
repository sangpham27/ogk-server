"""``PolicyValidator``: the whole policy content, before anything is stored (FR-026, FR-038).

Format first: every invalid field gives one ``details[]`` entry with ``field`` (its path, for
example ``content.applications[2].value``) and ``issue`` (a machine code), sorted by field, and
the answer is 422 ``VALIDATION_FAILED``. Submitted values are never echoed.

Then exemptions, on valid content only. A block rule that names an exempted resource exactly (or
a host inside a domain exemption that covers subdomains) is refused with 422
``EXEMPTION_CONFLICT``. A wider domain rule whose subdomains would include an exempted domain is
accepted with the warning ``EXEMPTION_PRESERVED``: the exemption wins at enforcement (R-19).

Issue codes: ``REQUIRED``, ``UNKNOWN_FIELD``, ``MUST_BE_OBJECT``, ``MUST_BE_ARRAY``,
``MUST_BE_INTEGER``, ``MUST_BE_BOOLEAN``, ``MUST_BE_STRING``, ``OUT_OF_RANGE`` (quotas 0-1440),
``LENGTH_MUST_BE_336``, ``ONLY_0_OR_1``, ``MUST_BE_ALLOW_OR_BLOCK``, ``MUST_BE_EXE_NAME_OR_SHA256``,
``INVALID_EXE_NAME``, ``INVALID_SHA256``, ``INVALID_HOSTNAME``, ``LENGTH_1_TO_200``,
``UNSUPPORTED_CHARACTER``, ``TOO_MANY_ITEMS_MAX_500``, ``TOO_MANY_ITEMS_MAX_1000``, ``DUPLICATE``,
``EXEMPTION_CONFLICT``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ogk.modules.policies.domain.content import (
    CATEGORY_CODES,
    MAX_APP_RULES,
    MAX_DOMAIN_RULES,
    AppRule,
    CategorySettings,
    DomainRule,
    PolicyContent,
    ScreenTimeQuota,
    WeeklySchedule,
    action_issue,
    app_value_issue,
    boolean_issue,
    hostname_issue,
    match_type_issue,
    quota_issue,
    reason_issue,
    schedule_issue,
)
from ogk.modules.policies.domain.exemptions import ExemptionSet
from ogk.shared.domain.errors import ValidationFailed

CONTENT_FIELDS = (
    "weekday_quota_min",
    "weekend_quota_min",
    "schedule_slots",
    "safesearch_enabled",
    "categories",
    "applications",
    "domains",
)
APP_FIELDS = ("action", "match_type", "value", "reason")
DOMAIN_FIELDS = ("action", "domain", "include_subdomains", "reason")
ROOT = "content"


class ExemptionConflict(ValidationFailed):
    """422 like any invalid content, with its own code (contract ``EXEMPTION_CONFLICT``)."""

    code = "EXEMPTION_CONFLICT"
    message = "A rule blocks a permanently exempted resource."


@dataclass(frozen=True, slots=True)
class PolicyWarning:
    """The contract's ``PolicyWarning``."""

    code: str
    field: str
    exemption_label: str


@dataclass(frozen=True, slots=True)
class ValidationOutcome:
    content: PolicyContent
    warnings: tuple[PolicyWarning, ...]


Problems = list[tuple[str, str]]


def _fields(raw: Mapping[str, Any], allowed: tuple[str, ...], path: str, found: Problems) -> bool:
    """Report unknown and missing fields; True if every allowed field is present."""
    found.extend((f"{path}.{k}", "UNKNOWN_FIELD") for k in raw if k not in allowed)
    missing = [k for k in allowed if k not in raw]
    found.extend((f"{path}.{k}", "REQUIRED") for k in missing)
    return not missing


def _every(results: list[bool]) -> bool:
    """``all`` over a list that was built in full: every field is checked and reported, not only
    those up to the first failure."""
    return all(results)


def _check(found: Problems, path: str, issue: str | None) -> bool:
    if issue is not None:
        found.append((path, issue))
    return issue is None


class PolicyValidator:
    def validate(self, raw: Any, exemptions: ExemptionSet) -> ValidationOutcome:
        """The content as ``PolicyContent`` with its warnings, or ``ValidationFailed`` /
        ``ExemptionConflict``. ``raw`` is the decoded ``PolicyContent`` JSON; it is not modified.
        """
        found: Problems = []
        content = self._content(raw, found)
        if found or content is None:
            raise ValidationFailed(details=_details(found))
        conflicts, warnings = self._exemptions(raw, exemptions)
        if conflicts:
            raise ExemptionConflict(details=_details(conflicts))
        return ValidationOutcome(content, warnings)

    def _content(self, raw: Any, found: Problems) -> PolicyContent | None:
        if not isinstance(raw, Mapping):
            found.append((ROOT, "MUST_BE_OBJECT"))
            return None
        _fields(raw, CONTENT_FIELDS, ROOT, found)
        ok = _every(
            [
                _check(found, f"{ROOT}.{name}", check(raw[name]))
                for name, check in (
                    ("weekday_quota_min", quota_issue),
                    ("weekend_quota_min", quota_issue),
                    ("schedule_slots", schedule_issue),
                    ("safesearch_enabled", boolean_issue),
                )
                if name in raw
            ]
        )
        categories = self._categories(raw.get("categories"), found) if "categories" in raw else None
        applications = self._rules(raw, "applications", MAX_APP_RULES, self._app, found)
        domains = self._rules(raw, "domains", MAX_DOMAIN_RULES, self._domain, found)
        if found or not ok or categories is None or applications is None or domains is None:
            return None
        return PolicyContent(
            quota=ScreenTimeQuota(raw["weekday_quota_min"], raw["weekend_quota_min"]),
            schedule=WeeklySchedule(raw["schedule_slots"]),
            safesearch_enabled=raw["safesearch_enabled"],
            categories=categories,
            applications=tuple(r for r in applications if isinstance(r, AppRule)),
            domains=tuple(r for r in domains if isinstance(r, DomainRule)),
        )

    def _categories(self, raw: Any, found: Problems) -> CategorySettings | None:
        path = f"{ROOT}.categories"
        if not isinstance(raw, Mapping):
            found.append((path, "MUST_BE_OBJECT"))
            return None
        complete = _fields(raw, CATEGORY_CODES, path, found)
        valid = _every(
            [
                _check(found, f"{path}.{code}", action_issue(raw[code]))
                for code in CATEGORY_CODES
                if code in raw
            ]
        )
        if not (complete and valid) or len(raw) != len(CATEGORY_CODES):
            return None
        return CategorySettings({code: raw[code] for code in CATEGORY_CODES})

    def _rules(
        self,
        raw: Mapping[str, Any],
        name: str,
        limit: int,
        build: Callable[[Any, str, Problems], AppRule | DomainRule | None],
        found: Problems,
    ) -> list[AppRule | DomainRule] | None:
        if name not in raw:
            return None
        path = f"{ROOT}.{name}"
        items = raw[name]
        if not isinstance(items, list):
            found.append((path, "MUST_BE_ARRAY"))
            return None
        if len(items) > limit:
            found.append((path, f"TOO_MANY_ITEMS_MAX_{limit}"))
        rules: list[AppRule | DomainRule] = []
        keys: set[object] = set()
        for index, item in enumerate(items):
            rule = build(item, f"{path}[{index}]", found)
            if rule is None:
                continue
            key, field = (
                ((rule.match_type, rule.value), "value")
                if isinstance(rule, AppRule)
                else (rule.domain, "domain")
            )
            if key in keys:
                found.append((f"{path}[{index}].{field}", "DUPLICATE"))
            keys.add(key)
            rules.append(rule)
        return rules

    def _app(self, raw: Any, path: str, found: Problems) -> AppRule | None:
        if not isinstance(raw, Mapping):
            found.append((path, "MUST_BE_OBJECT"))
            return None
        complete = _fields(raw, APP_FIELDS, path, found)
        checks = [
            _check(found, f"{path}.action", action_issue(raw["action"]))
            if "action" in raw
            else False,
            _check(found, f"{path}.reason", reason_issue(raw["reason"]))
            if "reason" in raw
            else False,
        ]
        if "match_type" in raw and _check(
            found, f"{path}.match_type", match_type_issue(raw["match_type"])
        ):
            if "value" in raw:
                checks.append(
                    _check(found, f"{path}.value", app_value_issue(raw["match_type"], raw["value"]))
                )
        else:
            checks.append(False)
        if not complete or not all(checks):
            return None
        return AppRule(raw["action"], raw["match_type"], raw["value"], raw["reason"])

    def _domain(self, raw: Any, path: str, found: Problems) -> DomainRule | None:
        if not isinstance(raw, Mapping):
            found.append((path, "MUST_BE_OBJECT"))
            return None
        complete = _fields(raw, DOMAIN_FIELDS, path, found)
        valid = _every(
            [
                _check(found, f"{path}.{name}", check(raw[name]))
                for name, check in (
                    ("action", action_issue),
                    ("domain", hostname_issue),
                    ("include_subdomains", boolean_issue),
                    ("reason", reason_issue),
                )
                if name in raw
            ]
        )
        if not (complete and valid):
            return None
        return DomainRule(raw["action"], raw["domain"], raw["include_subdomains"], raw["reason"])

    def _exemptions(
        self, raw: Mapping[str, Any], exemptions: ExemptionSet
    ) -> tuple[Problems, tuple[PolicyWarning, ...]]:
        conflicts: Problems = []
        warnings: list[PolicyWarning] = []
        for index, rule in enumerate(raw["applications"]):
            path = f"{ROOT}.applications[{index}].value"
            if rule["action"] == "BLOCK" and any(
                e.kind == rule["match_type"] and e.value == rule["value"] for e in exemptions.items
            ):
                conflicts.append((path, "EXEMPTION_CONFLICT"))
        for index, rule in enumerate(raw["domains"]):
            if rule["action"] != "BLOCK":
                continue
            path = f"{ROOT}.domains[{index}].domain"
            host = rule["domain"]
            if any(e.covers_host(host) for e in exemptions.items):
                conflicts.append((path, "EXEMPTION_CONFLICT"))
            elif rule["include_subdomains"]:
                warnings.extend(
                    PolicyWarning("EXEMPTION_PRESERVED", path, e.label)
                    for e in exemptions.items
                    if e.kind == "DOMAIN" and e.value.endswith("." + host)
                )
        ordered = tuple(sorted(warnings, key=lambda w: (w.field, w.exemption_label)))
        return conflicts, ordered


def _details(found: Problems) -> list[dict[str, Any]]:
    return [{"field": f, "issue": i} for f, i in sorted(found)]
