"""ADR 0117 late-submission penalty unit tests.

Pure-function coverage of ``clean_penalty_config``,
``validate_late_settings``, ``acceptance_deadline``, and
``compute_penalty`` — no database required.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from rest_framework import exceptions

from apps.penalties import services

DUE = datetime(2025, 1, 10, 12, 0, tzinfo=UTC)


def _preset(name: str) -> dict[str, Any]:
    return services.clean_penalty_config({"preset": name})


class TestCleanPenaltyConfig:
    def test_none_and_empty(self) -> None:
        assert services.clean_penalty_config(None)["kind"] == "none"
        assert services.clean_penalty_config({"preset": "none"})["kind"] == "none"

    def test_named_presets_are_canonical(self) -> None:
        # Client-supplied fields are ignored for presets.
        cfg = services.clean_penalty_config(
            {"preset": "lenient", "amount": "99", "kind": "thresholds"}
        )
        assert cfg["kind"] == "increasing"
        assert cfg["amount"] == "5.00"
        assert cfg["max_penalty"] == "25.00"

    def test_unknown_preset_rejected(self) -> None:
        with pytest.raises(exceptions.ValidationError):
            services.clean_penalty_config({"preset": "bogus"})

    def test_custom_requires_valid_kind(self) -> None:
        with pytest.raises(exceptions.ValidationError):
            services.clean_penalty_config({"preset": "custom", "kind": "bogus"})

    def test_custom_increasing(self) -> None:
        cfg = services.clean_penalty_config(
            {
                "preset": "custom",
                "kind": "increasing",
                "unit": "percent",
                "amount": "10",
                "interval_hours": "12",
                "percent_base": "possible",
                "max_penalty": "40",
                "max_penalty_unit": "percent",
                "grace_minutes": 30,
            }
        )
        assert cfg["kind"] == "increasing"
        assert cfg["interval_hours"] == "12.00"
        assert cfg["percent_base"] == "possible"
        assert cfg["max_penalty"] == "40.00"
        assert cfg["grace_minutes"] == 30

    def test_custom_thresholds_sorted_and_validated(self) -> None:
        cfg = services.clean_penalty_config(
            {
                "preset": "custom",
                "kind": "thresholds",
                "unit": "points",
                "amount": "5",
                "thresholds": [
                    {"after_hours": "48", "amount": "20"},
                    {"after_hours": "24", "amount": "10"},
                ],
            }
        )
        assert [t["after_hours"] for t in cfg["thresholds"]] == ["24", "48"]

    def test_thresholds_duplicate_hours_rejected(self) -> None:
        with pytest.raises(exceptions.ValidationError):
            services.clean_penalty_config(
                {
                    "preset": "custom",
                    "kind": "thresholds",
                    "unit": "points",
                    "amount": "5",
                    "thresholds": [
                        {"after_hours": "24", "amount": "10"},
                        {"after_hours": "24", "amount": "20"},
                    ],
                }
            )

    def test_percent_amount_capped_at_100(self) -> None:
        with pytest.raises(exceptions.ValidationError):
            services.clean_penalty_config(
                {
                    "preset": "custom",
                    "kind": "one_time",
                    "unit": "percent",
                    "amount": "101",
                }
            )

    def test_grace_minutes_bounds(self) -> None:
        with pytest.raises(exceptions.ValidationError):
            services.clean_penalty_config(
                {
                    "preset": "custom",
                    "kind": "one_time",
                    "unit": "points",
                    "amount": "5",
                    "grace_minutes": services.MAX_GRACE_MINUTES + 1,
                }
            )


class TestValidateLateSettings:
    def test_disabled_preserves_and_clears_nothing(self) -> None:
        allow, cutoff, penalty = services.validate_late_settings(
            allow_late=False,
            cutoff=DUE + timedelta(hours=1),
            penalty={"preset": "flat"},
            effective_due=DUE,
        )
        assert allow is False
        assert cutoff == DUE + timedelta(hours=1)
        assert penalty["preset"] == "flat"

    def test_enabled_requires_due(self) -> None:
        with pytest.raises(exceptions.ValidationError):
            services.validate_late_settings(
                allow_late=True, cutoff=None, penalty=None, effective_due=None
            )

    def test_cutoff_must_be_after_due(self) -> None:
        with pytest.raises(exceptions.ValidationError):
            services.validate_late_settings(
                allow_late=True,
                cutoff=DUE,
                penalty=None,
                effective_due=DUE,
            )

    def test_cutoff_must_be_future(self) -> None:
        with pytest.raises(exceptions.ValidationError):
            services.validate_late_settings(
                allow_late=True,
                cutoff=datetime(2020, 1, 1, tzinfo=UTC),
                penalty=None,
                effective_due=datetime(2019, 1, 1, tzinfo=UTC),
            )

    def test_no_cutoff_is_open_ended(self) -> None:
        allow, cutoff, _ = services.validate_late_settings(
            allow_late=True, cutoff=None, penalty=None, effective_due=DUE
        )
        assert allow is True and cutoff is None


class TestAcceptanceDeadline:
    def test_disabled_is_due(self) -> None:
        assert (
            services.acceptance_deadline(DUE, allow_late=False, cutoff=DUE + timedelta(days=1))
            == DUE
        )

    def test_enabled_no_cutoff_unbounded(self) -> None:
        assert services.acceptance_deadline(DUE, allow_late=True, cutoff=None) is None

    def test_enabled_with_cutoff(self) -> None:
        cutoff = DUE + timedelta(days=2)
        assert services.acceptance_deadline(DUE, allow_late=True, cutoff=cutoff) == cutoff

    def test_extension_due_later_wins(self) -> None:
        # An extension-resolved due beyond the cutoff still bounds on-time
        # work — callers pass the scope-resolved due in.
        later = DUE + timedelta(days=5)
        cutoff = DUE + timedelta(days=2)
        assert services.acceptance_deadline(later, allow_late=True, cutoff=cutoff) == later


class TestComputePenalty:
    def _late_at(self, **kwargs: Any) -> dict[str, Any]:
        submitted = kwargs.pop("submitted_at", DUE + timedelta(hours=30))
        return services.compute_penalty(
            policy=kwargs.pop("policy", _preset("standard")),
            submitted_at=submitted,
            due_at=DUE,
            earned=Decimal("80"),
            possible=Decimal("100"),
            **kwargs,
        )

    def test_on_time_no_penalty(self) -> None:
        r = self._late_at(submitted_at=DUE - timedelta(minutes=1))
        assert r["late"] is False and r["penalty"] == "0.00"
        assert r["adjusted"] == "80.00"

    def test_no_due_never_late(self) -> None:
        r = services.compute_penalty(
            policy=_preset("strict"),
            submitted_at=DUE + timedelta(days=3),
            due_at=None,
            earned=Decimal("80"),
            possible=Decimal("100"),
        )
        assert r["late"] is False and r["penalty"] == "0.00"

    def test_late_without_policy_no_penalty(self) -> None:
        r = services.compute_penalty(
            policy=None,
            submitted_at=DUE + timedelta(days=2),
            due_at=DUE,
            earned=Decimal("80"),
            possible=Decimal("100"),
        )
        assert r["late"] is True and r["penalty"] == "0.00"
        assert r["adjusted"] == "80.00"

    def test_standard_preset_10pct_per_day_capped_50(self) -> None:
        # 30h late → 2 begun 24h intervals → 20% of earned 80 = 16.00.
        r = self._late_at(submitted_at=DUE + timedelta(hours=30))
        assert r["penalty"] == "16.00"
        assert r["adjusted"] == "64.00"
        assert r["detail"]["intervals"] == "2"

    def test_preset_cap(self) -> None:
        # 10 days late → raw 100% but capped at 50% of earned.
        r = self._late_at(submitted_at=DUE + timedelta(days=10))
        assert r["penalty"] == "40.00"
        assert r["adjusted"] == "40.00"

    def test_flat_preset_one_time(self) -> None:
        r = self._late_at(policy=_preset("flat"), submitted_at=DUE + timedelta(hours=1))
        assert r["penalty"] == "8.00"  # 10% of earned 80
        assert r["adjusted"] == "72.00"

    def test_grace_period_delays_penalty(self) -> None:
        cfg = services.clean_penalty_config(
            {
                "preset": "custom",
                "kind": "one_time",
                "unit": "points",
                "amount": "10",
                "grace_minutes": 120,
            }
        )
        # 90 minutes late, inside the 2h grace → no penalty but still late.
        r = services.compute_penalty(
            policy=cfg,
            submitted_at=DUE + timedelta(minutes=90),
            due_at=DUE,
            earned=Decimal("80"),
            possible=Decimal("100"),
        )
        assert r["late"] is True and r["penalty"] == "0.00"
        # 3 hours late → past grace → flat 10 points.
        r = services.compute_penalty(
            policy=cfg,
            submitted_at=DUE + timedelta(hours=3),
            due_at=DUE,
            earned=Decimal("80"),
            possible=Decimal("100"),
        )
        assert r["penalty"] == "10.00"

    def test_points_unit_and_possible_base(self) -> None:
        cfg = services.clean_penalty_config(
            {
                "preset": "custom",
                "kind": "one_time",
                "unit": "percent",
                "amount": "10",
                "percent_base": "possible",
            }
        )
        r = services.compute_penalty(
            policy=cfg,
            submitted_at=DUE + timedelta(hours=1),
            due_at=DUE,
            earned=Decimal("30"),
            possible=Decimal("100"),
        )
        # 10% of possible 100 = 10, not 10% of earned 30.
        assert r["penalty"] == "10.00"
        assert r["adjusted"] == "20.00"

    def test_penalty_never_exceeds_earned(self) -> None:
        cfg = services.clean_penalty_config(
            {
                "preset": "custom",
                "kind": "one_time",
                "unit": "points",
                "amount": "999",
            }
        )
        r = services.compute_penalty(
            policy=cfg,
            submitted_at=DUE + timedelta(hours=1),
            due_at=DUE,
            earned=Decimal("50"),
            possible=Decimal("100"),
        )
        assert r["penalty"] == "50.00"
        assert r["adjusted"] == "0.00"

    def test_thresholds_latest_passed_wins(self) -> None:
        cfg = services.clean_penalty_config(
            {
                "preset": "custom",
                "kind": "thresholds",
                "unit": "points",
                "amount": "0",
                "thresholds": [
                    {"after_hours": "24", "amount": "10"},
                    {"after_hours": "72", "amount": "25"},
                ],
            }
        )
        # 30h late → only the 24h threshold passed.
        r = services.compute_penalty(
            policy=cfg,
            submitted_at=DUE + timedelta(hours=30),
            due_at=DUE,
            earned=Decimal("80"),
            possible=Decimal("100"),
        )
        assert r["penalty"] == "10.00"
        # 80h late → the 72h threshold applies.
        r = services.compute_penalty(
            policy=cfg,
            submitted_at=DUE + timedelta(hours=80),
            due_at=DUE,
            earned=Decimal("80"),
            possible=Decimal("100"),
        )
        assert r["penalty"] == "25.00"

    def test_max_penalty_cap(self) -> None:
        cfg = services.clean_penalty_config(
            {
                "preset": "custom",
                "kind": "increasing",
                "unit": "points",
                "amount": "30",
                "interval_hours": "24",
                "max_penalty": "25",
                "max_penalty_unit": "points",
            }
        )
        r = services.compute_penalty(
            policy=cfg,
            submitted_at=DUE + timedelta(days=5),
            due_at=DUE,
            earned=Decimal("100"),
            possible=Decimal("100"),
        )
        # 5 intervals x 30 = 150 raw, capped at 25.
        assert r["penalty"] == "25.00"
