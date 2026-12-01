# Time and units

## UTC inside, local time only at the edges

Inside flex-signal every timestamp is **UTC**, timezone-aware, and nanosecond resolution. Data from different
sources (a SCADA historian in local time, a lab system in UTC) then lines up without ambiguity, including across
daylight-saving changes.

Timestamps without a time zone (a *naive* index) are taken as **local time on this machine**, and flex-signal
warns that it did so. Most flex-pse work runs on a machine at, or set up for, the plant whose data it reads, so
that is usually right. Say which zone the data is in with `timezone=`, which also silences the warning:

```python
import pandas as pd
import flexsignal as fs

df = pd.DataFrame({"flow": [1.0, 2.0]}, index=pd.date_range("2025-01-15 01:00", periods=2, freq="1h"))
fs.SignalFrame.from_frame(df)    # NaiveTimestampWarning: ... taken as local time on this machine (...)
sf = fs.SignalFrame.from_frame(df, timezone="America/Los_Angeles")
sf.index[0]   # Timestamp('2025-01-15 09:00:00+0000', tz='UTC')
```

`fs.local_timezone()` returns the zone that will be assumed, as an IANA name such as `"America/Los_Angeles"`.
The `TZ` environment variable overrides it on every platform.

```{important}
The same naive data gives different UTC times on machines in different time zones. Pass `timezone=` (or set it
on a spec's `csv` input) whenever a result must be reproducible: in shared specs, in CI, and for data from another
site. `TZ=UTC` makes a whole run independent of the machine. To silence the warning everywhere, use
`warnings.filterwarnings("ignore", category=fs.NaiveTimestampWarning)`.
```

```{note}
Naive local timestamps can't represent daylight-saving changes. When clocks spring forward, an hour of local
times doesn't exist; when they fall back, an hour happens twice. A naive export that spans a change fails to
localize, and flex-signal says so instead of guessing. Export with UTC offsets, or in UTC, when you can. The
offset may change within a file (`-08:00` in winter, `-07:00` in summer): each timestamp is converted to UTC with
its own offset. Every timestamp then needs one, since a file that mixes offset and naive timestamps is refused.
```

The same goes for CSV files without UTC offsets (`read_csv(..., timezone=...)`) and naive Parquet indexes.
Timestamps written *in a spec*, such as a `window` step's `start`, are different: without an offset they mean
UTC, so a spec means the same thing on every machine. For the same reason a spec timestamp must be fixed:
`"now"`, `"today"`, `"yesterday"`, `"tomorrow"` and `"NaT"` are refused.

### How text timestamps are read

`read_csv` expects ISO 8601 (`2025-01-15T09:00:00Z`, or with an offset), which is what `write_csv` writes. For any
other layout, give the format with `time_format=`, a {func}`pandas.to_datetime` format:

```python
from pathlib import Path

Path("export.csv").write_text("timestamp,flow\n03.04.2025 14:00,1.0\n03.04.2025 15:00,2.0\n")
sf = fs.io.read_csv("export.csv", timezone="Europe/Berlin", time_format="%d.%m.%Y %H:%M")
sf.index[0]   # Timestamp('2025-04-03 12:00:00+0000', tz='UTC'): 3 April, 14:00 in Berlin
```

`SignalFrame.from_frame` infers the format from the first timestamp when it isn't given. Text such as
`03/04/2025` is then read month first (4 March). When no day in the data is above 12, nothing in it says whether
it was meant day first, so flex-signal warns (`SignalWarning`) and asks for `time_format=`. A spec's `csv` input
takes `time_format` too.

### What a timestamp marks

A timestamp can mark the end of the period its value describes (a historian's hourly average stamped 17:00 covers
16:00 to 17:00) or its start (a day-ahead price stamped 16:00 covers 16:00 to 17:00). Each stream carries which, in
the `timestamp` of its {class}`~flexsignal.core.StreamMeta`: `"end"` or `"start"`, set with
`timestamp=` on `from_frame`, `read_csv`, `read_parquet` and a spec's `csv` and `parquet` inputs. A stream without
one is taken as `"end"`, as measured data almost always is. `resample` bins by it, and
{func}`~flexsignal.handoff.to_grid` and {func}`~flexsignal.handoff.fit_data` label data by the start of the period
it describes, as flex-pse stamps its time steps
([What a timestamp marks](flexpse_integration.md#what-a-timestamp-marks)). A fit and the model it feeds then
agree on which hour a value belongs to.

Local, naive time appears in only one place: the flex-pse boundary. flex-pse models run on the facility's local
wall clock, and the conversion happens there.

## Grids and durations

Durations in specs are pandas offset strings: `"5min"`, `"2h"`, `"1D"`. A missing duration (`"NaT"`) is refused. Steps that need a regular grid (`shift`,
and later the flex-pse adapter) check for one, and tell you to run `align` or `resample` first if the data isn't on
one. Grids from `align` and `resample` are anchored at multiples of the step from the Unix epoch, so the same data
always gives the same grid. `resample` labels each bin the way its stream is stamped: an end-stamped stream's bin
`(t - freq, t]` is labelled `t`, and a start-stamped stream's bin `[t, t + freq)` is labelled `t`.

Interpolation gap lengths are measured between the valid samples either side of a gap. On 5-minute data,
`max_gap="15min"` fills up to two missing samples in a row.

## Units are metadata

Each stream's units are a string in its {class}`~flexsignal.core.StreamMeta`, in the pyomo/pint syntax flex-pse
uses (`"m^3/hr"`, with `^`, not `**`). The values stay plain float64, so every library works on them unchanged.

Units are converted only where you ask, with pint (the `[units]` extra), and only then is pint imported:

- `convert_units` converts streams to other units, e.g. a meter's `L/s` to the model's `m^3/hr`. The values are
  rescaled exactly, offset units such as `degC` and `K` included, and the flags are unchanged.
- A `range` bound may be given in other units, e.g. `{"value": 25, "units": "L/s"}` on a stream in `m^3/hr`; it is
  converted to the stream's units. Units that measure different things (`L/s` and `kW`) are an error.
- `combine` still refuses streams with different units unless you state the result's units; convert them first.

flex-pse converts the units of values it is given itself, so values handed to a model keep their own units.
