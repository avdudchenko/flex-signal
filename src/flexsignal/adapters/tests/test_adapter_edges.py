"""Edge cases of the anomaly and sktime adapters: degenerate data and fallbacks."""

import warnings

import numpy as np
import pandas as pd
import pytest

from flexsignal.adapters import _common
from flexsignal.core import SignalConfigError, SignalDataError


def _series(values, freq="5min"):
    # pandas 3 gives this index microsecond resolution, not nanoseconds: the
    # adapters must count steps the same either way.
    index = pd.date_range("2025-01-01", periods=len(values), freq=freq, tz="UTC")
    return pd.Series(np.asarray(values, dtype="float64"), index=index, name="flow")


@pytest.mark.unit
@pytest.mark.parametrize("unit", ["s", "ms", "us", "ns"])
def test_regular_step_and_naive_index_ignore_the_index_resolution(unit):
    index = pd.date_range("2025-01-01", periods=4, freq="5min", tz="UTC").as_unit(unit)
    step = _common.regular_step(index, "test")
    assert step == pd.Timedelta("5min")
    naive = _common.naive_index(index, step)
    assert naive.unit == "ns" and naive.freqstr == "5min" and naive.tz is None


@pytest.fixture
def anomaly():
    pytest.importorskip("pyod")
    pytest.importorskip("ruptures")
    pytest.importorskip("stumpy")
    from flexsignal.adapters import anomaly

    return anomaly


@pytest.fixture
def sktime():
    pytest.importorskip("sktime")
    from flexsignal.adapters import sktime

    return sktime


# -- anomaly helpers --------------------------------------------------------------


@pytest.mark.unit
def test_robust_scale_falls_back_to_std_then_to_one(anomaly):
    # Most values equal: the MAD is 0, so the spread is the standard deviation.
    x = np.array([0.0, 0.0, 0.0, 0.0, 10.0])
    assert np.allclose(anomaly._robust_scale(x), x / np.std(x))
    # A constant: no spread at all, so the values are only centred.
    assert np.array_equal(anomaly._robust_scale(np.full(4, 3.0)), np.zeros(4))


@pytest.mark.unit
def test_noise_sigma_of_short_and_mostly_flat_signals(anomaly):
    assert anomaly._noise_sigma(np.array([1.0, 2.0])) == 0.0
    x = np.array([0.0, 0.0, 0.0, 0.0, 10.0])  # differences have a MAD of 0
    assert anomaly._noise_sigma(x) == pytest.approx(np.std(np.diff(x)) / np.sqrt(2))


@pytest.mark.unit
def test_pyod_residual_window_must_be_a_duration(anomaly):
    with pytest.raises(SignalConfigError, match="isn't a duration") as err:
        anomaly._pyod_features(_series(range(10)), ["residual"], "soon")
    assert err.value.field == "window"


@pytest.mark.unit
def test_pyod_modules_finds_a_class_by_reading_module_sources(anomaly, tmp_path):
    (tmp_path / "other.py").write_text(
        "class MyDetector:\n    pass\n", encoding="utf-8"
    )
    (tmp_path / "unrelated.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "broken.py").write_bytes(b"\xff\xfe not utf-8 \xff")
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "__init__.py").write_text("class MyDetector: ...\n", encoding="utf-8")
    found = anomaly._pyod_modules("MyDetector", [str(tmp_path)])
    assert found[:2] == ["mydetector", "my_detector"]
    assert sorted(found[2:]) == ["other", "pkg"]


@pytest.mark.unit
def test_an_unknown_pyod_detector_is_refused(anomaly):
    with pytest.raises(SignalConfigError, match="NoSuchDetector"):
        anomaly._pyod_class("NoSuchDetector", "PyodDetector")


@pytest.mark.unit
def test_ruptures_checks_penalty_and_min_size(anomaly):
    values = _series(np.arange(50.0))
    with pytest.raises(SignalConfigError) as err:
        anomaly.ruptures_changepoint(values, penalty=-1.0)
    assert err.value.field == "penalty"
    with pytest.raises(SignalConfigError) as err:
        anomaly.ruptures_changepoint(values, min_size=0)
    assert err.value.field == "min_size"


@pytest.mark.unit
def test_ruptures_leaves_too_short_or_constant_streams_alone(anomaly):
    assert not anomaly.ruptures_changepoint(_series([1.0, 2.0])).any()
    assert not anomaly.ruptures_changepoint(_series(np.full(50, 4.0))).any()


@pytest.mark.unit
def test_stumpy_leaves_empty_sparse_or_constant_streams_alone(anomaly):
    n = 60  # 1h windows of 5-min data are 12 samples; 4 windows need 48
    assert not anomaly.stumpy_discord(_series(np.full(n, np.nan))).any()
    sparse = np.full(n, np.nan)
    sparse[:7] = np.arange(7.0)  # fewer than 3 windows are mostly present
    assert not anomaly.stumpy_discord(_series(sparse)).any()
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", "A large number of values", UserWarning)
        assert not anomaly.stumpy_discord(_series(np.full(n, 2.0))).any()


# -- sktime -------------------------------------------------------------------------


@pytest.mark.unit
def test_sktime_defaults_follow_the_season(sktime):
    assert sktime._defaults("AutoETS", 24, {}) == {"sp": 24, "seasonal": "add"}
    assert sktime._defaults("AutoETS", 24, {"auto": True}) == {"sp": 24}
    assert sktime._defaults("SARIMAX", 24, {})["seasonal_order"] == (1, 1, 1, 24)
    components = sktime._defaults("UnobservedComponents", 24, {})
    assert components["freq_seasonal"] == [{"period": 24, "harmonics": 3}]
    assert sktime._defaults("SARIMAX", 1, {}) == {"order": (1, 0, 0)}


@pytest.mark.unit
def test_sktime_order_lists_from_json_become_tuples(sktime):
    estimator = sktime._build("SARIMAX", {"order": [2, 0, 1]}, None, 0)
    assert estimator.get_params()["order"] == (2, 0, 1)


class _Tags:
    def __init__(self, **tags):
        self.tags = tags

    def get_tag(self, name, default=None, raise_error=True):
        return self.tags.get(name, default)


@pytest.mark.unit
def test_takes_exog_reads_the_older_sktime_tag(sktime):
    assert sktime._takes_exog(_Tags(**{"capability:exogenous": True}))
    assert sktime._takes_exog(_Tags(**{"ignores-exogeneous-X": False}))
    assert not sktime._takes_exog(_Tags())


@pytest.mark.unit
def test_an_sktime_value_error_names_the_model_and_stream(sktime, monkeypatch):
    class Failing(_Tags):
        def fit(self, y, X=None, fh=None):
            raise ValueError("not enough data")

    monkeypatch.setattr(sktime, "_build", lambda *args: Failing())
    index = pd.date_range("2025-01-01", periods=30, freq="1h", tz="UTC")
    history = pd.DataFrame({"flow": np.arange(24.0)}, index=index[:24])
    future = pd.DataFrame(index=index[24:])
    with pytest.raises(
        SignalDataError, match="NaiveForecaster could not forecast 'flow'"
    ):
        sktime.sktime_forecast(history, future, model="NaiveForecaster", season=None)
