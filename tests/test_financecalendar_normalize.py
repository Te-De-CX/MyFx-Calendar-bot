"""Unit tests for FinanceCalendar normalization.

Run: pytest tests/test_financecalendar_normalize.py -v
"""

from datetime import datetime, timezone

from app.services.financecalendar import normalize_event


def _base(**overrides):
    base = {
        "id": "evt_abc",
        "name": "US CPI YoY",
        "title": "US CPI YoY (October 2026)",
        "country": "United States",
        "impact": "high",
        "category": "economic-indicators",
        "release_at_utc": "2026-11-15T13:30:00Z",
        "actual": None,
        "consensus": None,
        "prior": "3.4",
        "unit": "%",
    }
    base.update(overrides)
    return base


def test_valid_event_normalizes():
    row = normalize_event(_base())
    assert row is not None
    assert row["external_id"] == "evt_abc"
    assert row["event_name"] == "US CPI YoY"
    assert row["impact"] == "high"
    assert row["currency"] == "USD"
    assert row["country"] == "United States"
    assert row["previous"] == "3.4"
    assert row["source"] == "financecalendar"
    assert row["event_time"] == datetime(2026, 11, 15, 13, 30, tzinfo=timezone.utc)


def test_missing_release_time_is_skipped():
    assert normalize_event(_base(release_at_utc=None)) is None
    assert normalize_event(_base(release_at_utc="")) is None


def test_all_day_events_without_time_are_skipped():
    assert normalize_event(_base(release_at_utc=None, all_day=True)) is None


def test_naive_timestamp_is_rejected():
    assert normalize_event(_base(release_at_utc="2026-11-15T13:30:00")) is None


def test_unparseable_timestamp_is_rejected():
    assert normalize_event(_base(release_at_utc="not-a-date")) is None


def test_crypto_category_is_skipped():
    row = normalize_event(_base(category="crypto", impact=None))
    assert row is None


def test_market_holidays_category_is_skipped():
    row = normalize_event(_base(category="market-holidays"))
    assert row is None


def test_economic_indicators_category_passes():
    row = normalize_event(_base(category="economic-indicators"))
    assert row is not None


def test_central_banks_category_passes():
    row = normalize_event(_base(category="central-banks-monetary-policy"))
    assert row is not None


def test_missing_category_passes_through():
    """Defensive: if category is ever absent, don't crash."""
    row = normalize_event(_base(category=None))
    assert row is not None


def test_prefers_name_over_title():
    row = normalize_event(_base(name="US CPI", title="US CPI (October 2026)"))
    assert row["event_name"] == "US CPI"


def test_falls_back_to_title_when_name_missing():
    row = normalize_event(_base(name=None, title="US CPI YoY"))
    assert row["event_name"] == "US CPI YoY"


def test_missing_consensus_becomes_null_forecast():
    row = normalize_event(_base(consensus=None))
    assert row["forecast"] is None


def test_consensus_passes_through_when_present():
    row = normalize_event(_base(consensus=3.5))
    assert row["forecast"] == "3.5"


def test_missing_actual_stays_null():
    row = normalize_event(_base(actual=None))
    assert row["actual"] is None


def test_actual_value_is_stringified():
    row = normalize_event(_base(actual=3.7))
    assert row["actual"] == "3.7"


def test_missing_previous_stays_null():
    row = normalize_event(_base(prior=None))
    assert row["previous"] is None


def test_country_to_currency_mapping():
    cases = [
        ("United States", "USD"),
        ("United Kingdom", "GBP"),
        ("Eurozone", "EUR"),
        ("Germany", "EUR"),
        ("Japan", "JPY"),
        ("Canada", "CAD"),
        ("Australia", "AUD"),
        ("New Zealand", "NZD"),
        ("Switzerland", "CHF"),
        ("China", "CNY"),
        ("Narnia", None),
        (None, None),
    ]
    for country, expected in cases:
        row = normalize_event(_base(country=country))
        assert row["currency"] == expected, f"{country} -> {row['currency']}"


def test_impact_string_mapping():
    for raw, expected in [
        ("high", "high"), ("medium", "medium"), ("low", "low"),
        ("HIGH", "high"), ("Med", "medium"),
    ]:
        row = normalize_event(_base(impact=raw))
        assert row["impact"] == expected


def test_impact_numeric_mapping():
    for raw, expected in [("3", "high"), ("2", "medium"), ("1", "low")]:
        row = normalize_event(_base(impact=raw))
        assert row["impact"] == expected


def test_unknown_impact_defaults_to_low():
    row = normalize_event(_base(impact="critical"))
    assert row["impact"] == "low"


def test_missing_impact_defaults_to_low():
    row = normalize_event(_base(impact=None))
    assert row["impact"] == "low"


def test_missing_title_is_rejected():
    assert normalize_event(_base(name="", title="")) is None


def test_missing_id_is_rejected():
    assert normalize_event(_base(id=None)) is None


def test_symbol_is_always_null():
    row = normalize_event(_base())
    assert row["symbol"] is None