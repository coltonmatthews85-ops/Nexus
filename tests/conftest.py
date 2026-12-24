import pytest

from bot import features


@pytest.fixture(autouse=True)
def all_features_on(monkeypatch):
    """Feature tests run with every switch on; test_features.py covers the switches."""
    monkeypatch.setattr(features, "FEATURES", {k: (*row[:4], True) for k, row in features.FEATURES.items()})
