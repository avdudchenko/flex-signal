"""fit_data labels rows by the start of their period, as to_grid and flex-pse do.

All data here is synthetic. A sample's value is its stamp's hour count from the
start of the data, so each test can say which sample a row holds.
"""

import numpy as np
import pandas as pd
import pytest

import flexsignal as fs
from flexsignal.core import SignalDataError, StreamMeta
from flexsignal.handoff import FitPrep, fit_data, to_grid

D = pd.Timestamp("2025-01-10", tz="UTC")
HOUR = pd.Timedelta("1h")


def _hourly(name, *, timestamp=None, units="kW", hours=48, scale=1.0):
    """Hourly samples stamped D-24h..D+23h; the value is the stamp in hours from D."""
    stamps = pd.date_range(D - 24 * HOUR, periods=hours, freq="h")
    values = scale * ((stamps - D) / HOUR).to_numpy(dtype=float)
    frame = pd.DataFrame({name: values}, index=stamps)
    return fs.SignalFrame.from_frame(frame, units={name: units}, timestamp=timestamp)


@pytest.mark.unit
def test_end_stamped_rows_are_labelled_by_their_start():
    fit = fit_data(_hourly("x"), _hourly("y"), FitPrep(end=D.isoformat()))
    # The last row is the hour before D, and it holds the sample stamped D.
    assert fit.X.index[-1] == D - HOUR
    assert fit.X["x"].iloc[-1] == 0.0
    assert fit.timestamp == {"x": "end", "y": "end"}
    assert fit.steps[0] == {
        "step": "timestamp",
        "marks": {"x": "end", "y": "end"},
        "shift": {"x": "1h", "y": "1h"},
    }


@pytest.mark.unit
def test_start_stamped_rows_keep_their_stamps():
    override = fit_data(
        _hourly("x"), _hourly("y"), FitPrep(end=D.isoformat(), timestamp="start")
    )
    assert override.X.index[-1] == D - HOUR
    assert override.X["x"].iloc[-1] == -1.0
    assert override.timestamp == {"x": "start", "y": "start"}
    assert override.steps[0]["shift"] == {"x": None, "y": None}
    # The same from the streams' own metadata (how flex-orchestrator passes a
    # start-stamped stored result).
    meta = fit_data(
        _hourly("x", timestamp="start"),
        _hourly("y", timestamp="start"),
        FitPrep(end=D.isoformat()),
    )
    assert meta.X.equals(override.X)
    assert meta.data_hash == override.data_hash


@pytest.mark.unit
def test_a_streams_mark_comes_from_meta_and_prep_overrides_it():
    frame = _hourly("x").values
    sf = fs.SignalFrame(frame, meta={"x": StreamMeta(units="kW", timestamp="start")})
    assert fit_data(sf, _hourly("y")).timestamp == {"x": "start", "y": "end"}
    assert fit_data(sf, _hourly("y"), {"timestamp": "end"}).timestamp == {
        "x": "end",
        "y": "end",
    }


@pytest.mark.unit
def test_a_plain_dataframe_is_taken_as_end_stamped():
    x, y = _hourly("x").values, _hourly("y").values
    fit = fit_data(x, (y, {"y": "kW"}), {"end": D.isoformat()})
    assert fit.timestamp == {"x": "end", "y": "end"}
    assert fit.X.index[-1] == D - HOUR
    assert fit.X["x"].iloc[-1] == 0.0


@pytest.mark.unit
def test_resample_bins_end_stamps_closed_on_the_right():
    stamps = pd.date_range("2025-01-10 00:15", periods=8, freq="15min", tz="UTC")
    x = pd.DataFrame({"x": np.arange(1.0, 9.0)}, index=stamps)  # 00:15..02:00
    y = pd.DataFrame({"y": np.arange(1.0, 9.0)}, index=stamps)
    fit = fit_data(x, y, {"resample": {"freq": "1h", "agg": "mean"}})
    # 00:15, 00:30, 00:45 and 01:00 describe 00:00-01:00: one row, labelled 00:00.
    assert list(fit.X.index) == [D, D + HOUR]
    assert fit.X["x"].tolist() == [2.5, 6.5]
    assert fit.steps[0]["shift"] == {"x": None, "y": None}
    assert fit.steps[1] == {
        "step": "resample",
        "freq": "1h",
        "agg": "mean",
        "origin": "epoch",
    }
    start = fit_data(x, y, {"resample": {"freq": "1h"}, "timestamp": "start"})
    # [00:00, 01:00) holds 00:15..00:45; [01:00, 02:00) 01:00..01:45; then 02:00.
    assert start.X["x"].tolist() == [2.0, 5.5, 8.0]


@pytest.mark.unit
def test_start_and_end_stamped_sources_pair_by_period():
    """X stamped at its periods' starts, y at their ends: same periods, same rows."""
    x = _hourly("x", timestamp="start")  # value v describes hour v
    y = fs.SignalFrame.from_frame(
        _hourly("y").values.set_axis(_hourly("y").index + HOUR),  # hour v, at its end
        units={"y": "kW"},
        timestamp="end",
    )
    fit = fit_data(x, y)
    assert len(fit.X) == 48
    assert np.array_equal(fit.X["x"].to_numpy(), fit.y["y"].to_numpy())
    assert fit.X.index[0] == D - 24 * HOUR


@pytest.mark.unit
def test_one_source_may_mix_marks():
    frame = _hourly("a").values.join(_hourly("b").values)
    sf = fs.SignalFrame(
        frame,
        meta={
            "a": StreamMeta(units="kW", timestamp="start"),
            "b": StreamMeta(units="kW", timestamp="end"),
        },
    )
    fit = fit_data(sf, _hourly("y"), {"gaps": "drop"})
    # b moves an hour earlier, a doesn't: the outermost hours lack one of them.
    assert fit.X.index[0] == D - 24 * HOUR
    assert fit.X.index[-1] == D + 22 * HOUR
    row = fit.X.loc[D]
    assert (row["a"], row["b"]) == (0.0, 1.0)
    assert list(fit.X.columns) == ["a", "b"]


@pytest.mark.unit
def test_end_stamped_data_needs_a_regular_spacing():
    stamps = pd.DatetimeIndex(
        ["2025-01-10 00:00", "2025-01-10 01:00", "2025-01-10 01:20"], tz="UTC"
    )
    x = pd.DataFrame({"x": [1.0, 2.0, 3.0]}, index=stamps)
    y = pd.DataFrame({"y": [1.0, 2.0, 3.0]}, index=stamps)
    with pytest.raises(SignalDataError, match="aren't evenly spaced.*prep.resample"):
        fit_data(x, y)
    with pytest.raises(SignalDataError, match="have one sample"):
        fit_data(x.iloc[:1], y.iloc[:1])
    # Start-stamped, or binned, it needs no spacing.
    assert len(fit_data(x, y, {"timestamp": "start"}).X) == 3
    assert len(fit_data(x, y, {"resample": {"freq": "1h"}}).X) == 3  # 23, 00, 01


@pytest.mark.unit
def test_missing_samples_dont_make_the_spacing_irregular():
    sf = _hourly("x")
    values = sf.values.drop(index=[D - 5 * HOUR, D - 4 * HOUR])
    fit = fit_data(values, _hourly("y").values)
    assert fit.steps[0]["shift"]["x"] == "1h"
    assert len(fit.X) == 46


@pytest.mark.unit
def test_rename_keeps_each_columns_mark():
    fit = fit_data(
        _hourly("x", timestamp="start"), _hourly("y"), {"rename": {"x": "flow_in"}}
    )
    assert fit.timestamp == {"flow_in": "start", "y": "end"}


@pytest.mark.unit
def test_the_fit_and_the_model_day_use_adjacent_samples():
    """fit_data up to D, then to_grid from D: no sample skipped or used twice."""
    raw = _hourly("x", hours=49)  # up to the sample stamped D + 24h
    fit = fit_data(raw, _hourly("y"), FitPrep(end=D.isoformat()))
    grid = pd.date_range(D.tz_localize(None), periods=24, freq="h")
    values = to_grid(raw, grid, {"timezone": "UTC"}).values["x"]
    # The fit's last row (the hour before D) holds the sample stamped D; the
    # model's first step (the hour from D) the one stamped D + 1h.
    assert fit.X["x"].iloc[-1] == 0.0
    assert values[0] == 1.0
    used = list(fit.X["x"]) + list(values)
    assert used == sorted(set(used))
    assert np.allclose(np.diff(used), 1.0)
