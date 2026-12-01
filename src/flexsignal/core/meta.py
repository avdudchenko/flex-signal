"""Per-stream metadata carried alongside the values."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TimestampMark = Literal["end", "start"]
"""What a sample's timestamp marks: the end or the start of the period it describes.

``end`` fits measured data: an instantaneous reading, or an average over the
period just ended (meters, SCADA, historians, hour-ending prices). ``start``
fits data stamped like flex-pse's time steps: Green Button interval data, a
day-ahead price for the hour that starts at its stamp, or a stored flex-pse
result. The names are flex-orchestrator's ``timestamp`` field.
"""

DEFAULT_TIMESTAMP: TimestampMark = "end"
"""The mark a stream without one is taken to have, as flex-orchestrator defaults."""


class StreamMeta(BaseModel):
    """What is known about one stream, independent of its values.

    Units are kept as metadata rather than as a pandas extension dtype. Models
    then run on plain float64, and units are converted only at the boundaries.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    units: str | None = Field(
        None,
        description=(
            "Units as a pyomo/pint-parseable string, e.g. m^3/hr. None when unknown."
        ),
    )
    quantity_kind: str | None = Field(
        None, description="Physical quantity, e.g. VolumeFlowRate or Pressure."
    )
    source: str | None = Field(
        None,
        description="Where the stream came from: a file path or an external reference.",
    )
    description: str | None = Field(None, description="Free-text description.")
    timestamp: TimestampMark | None = Field(
        None,
        description=(
            "What each timestamp marks: the end of the period its value describes "
            "(measured data) or its start (data stamped like flex-pse's time "
            "steps). Resampling and to_grid use it; None means end."
        ),
    )
    issue_time: str | None = Field(
        None,
        description=(
            "For a stream with forecast values, when the forecast was made (ISO "
            "8601, UTC). Its rows after this time are flagged FORECAST."
        ),
    )
