"""The shapes Heimdall stores, sends over the API and evaluates.

Pydantic models, so the API validates what Bifrost sends for free and an
imported bundle is checked by the same rules as one typed in by hand. A step is
a discriminated union on ``kind``: each kind carries only its own fields.
"""
from __future__ import annotations

import re
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field, field_validator, model_validator

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _check_identifier(value: str, what: str) -> str:
    value = (value or "").strip()
    if not NAME_RE.match(value):
        raise ValueError(f"{what} '{value}' must start with a letter or _ and contain "
                         "only letters, digits and _ (it is used in {{references}})")
    return value


# --------------------------------------------------------------------------
# Connections and the script registry
# --------------------------------------------------------------------------

class Connection(BaseModel):
    """A place a step can get data from.

    ``kdb``: host + port (host ``demo`` is the in-memory mock).
    ``bloomberg``: a B-PIPE host + port and the application name B-PIPE knows
    Heimdall by (host ``demo`` is the in-process fake).
    """
    name: str
    kind: Literal["kdb", "bloomberg"] = "kdb"
    host: str = ""
    port: int = 0
    app_name: str = ""
    description: str = ""

    @model_validator(mode="before")
    @classmethod
    def _from_bbgrelay(cls, data):
        # Connections saved when Bloomberg went through BbgRelay had a ``url``
        # (and ``token_env``). Those fields are ignored now; the demo fake's
        # ``url = "demo"`` becomes ``host = "demo"`` so it keeps working.
        if isinstance(data, dict) and str(data.get("url", "")).strip().lower() == "demo" \
                and not data.get("host"):
            data = {**data, "host": "demo"}
        return data

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("a connection needs a name")
        return v


class ScriptParam(BaseModel):
    name: str
    required: bool = True
    default: str = ""
    description: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_identifier(v, "parameter")


class Script(BaseModel):
    """A command an administrator allows alerts to run.

    ``argv`` is the command as separate arguments, with ``{param}`` placeholders
    filled from the step. It never passes through a shell.
    """
    name: str
    argv: list[str]
    params: list[ScriptParam] = Field(default_factory=list)
    workdir: str = ""
    timeout_secs: int = 60
    output: Literal["json", "csv", "value", "exitcode"] = "json"
    fail_on_nonzero: bool = True
    description: str = ""

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_identifier(v, "script name")

    @field_validator("argv")
    @classmethod
    def _argv(cls, v: list[str]) -> list[str]:
        v = [a for a in (v or []) if a.strip() != ""]
        if not v:
            raise ValueError("a script needs a command")
        return v


# --------------------------------------------------------------------------
# Steps
# --------------------------------------------------------------------------

VALUE_TYPES = ("symbol", "number", "string", "date", "time", "expression")
FILTER_OPS = ("=", "<>", "<", "<=", ">", ">=", "in", "like")


class Filter(BaseModel):
    column: str
    op: Literal["=", "<>", "<", "<=", ">", ">=", "in", "like"] = "="
    value: Union[str, float, int, list] = ""
    value_type: Literal["symbol", "number", "string", "date", "time", "expression"] = "symbol"
    negated: bool = False


class _StepBase(BaseModel):
    name: str
    note: str = ""
    # "day": the result is kept until the day changes (the alert's active-hours
    # time zone when they are on, else Huginn's), for data that does not move
    # during a day, like a stock's daily price limits. A Bloomberg step keeps
    # each security's row, so a new security is asked about and the rest are not.
    keep_for: Literal["", "day"] = ""

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_identifier(v, "step name")


class KdbStep(_StepBase):
    kind: Literal["kdb"] = "kdb"
    connection: str = ""
    mode: Literal["guided", "raw"] = "guided"
    table: str = ""
    filters: list[Filter] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)   # guided: empty = all
    raw_q: str = ""


class BloombergStep(_StepBase):
    kind: Literal["bloomberg"] = "bloomberg"
    connection: str = ""
    operation: Literal["bdp", "snap"] = "bdp"
    # One security per line; a line holding {{step.column}} expands once per value.
    securities: str = ""
    fields: list[str] = Field(default_factory=list)
    overrides: dict[str, str] = Field(default_factory=dict)


class ScriptStep(_StepBase):
    kind: Literal["script"] = "script"
    script: str = ""
    args: dict[str, str] = Field(default_factory=dict)
    stdin_step: str = ""            # an earlier step whose table goes to stdin as JSON


class Derive(BaseModel):
    column: str
    expr: str


class ComputeStep(_StepBase):
    kind: Literal["compute"] = "compute"
    source: str = ""                 # the earlier step this starts from
    join_step: str = ""              # optional second table
    join_how: Literal["inner", "left", "outer"] = "inner"
    left_on: list[str] = Field(default_factory=list)
    right_on: list[str] = Field(default_factory=list)
    derive: list[Derive] = Field(default_factory=list)
    where: str = ""                  # keep rows where this is true
    keep: list[str] = Field(default_factory=list)   # empty = all


Step = Annotated[Union[KdbStep, BloombergStep, ScriptStep, ComputeStep],
                 Field(discriminator="kind")]

STEP_KINDS = {"kdb": KdbStep, "bloomberg": BloombergStep,
              "script": ScriptStep, "compute": ComputeStep}


# --------------------------------------------------------------------------
# Trigger, re-arm, channels, alert
# --------------------------------------------------------------------------

COMPARE_OPS = ("=", "<>", "<", "<=", ">", ">=")
CONDITION_TYPES = ("has_rows", "no_rows", "row_count", "any_row", "all_rows", "aggregate")
AGGREGATES = ("min", "max", "avg", "sum", "count")
# Comparisons: numbers and text alike for the first six; the text ones ignore case.
TEXT_OPS = ("contains", "not_contains", "starts_with", "ends_with")
OPS = ("=", "<>", "<", "<=", ">", ">=") + TEXT_OPS
Op = Literal["=", "<>", "<", "<=", ">", ">=", "contains", "not_contains", "starts_with", "ends_with"]


class Condition(BaseModel):
    type: Literal["has_rows", "no_rows", "row_count", "any_row", "all_rows",
                  "aggregate"] = "has_rows"
    step: str = ""                   # empty = the last step
    column: str = ""
    op: Op = ">"
    value: Union[float, int, str] = 0
    agg: Literal["min", "max", "avg", "sum", "count"] = "max"


class ColumnFormat(BaseModel):
    """How one result column's numbers look in Gjallarhorn, the mail and Bifrost.

    Display only: sorting, filters, conditions and CSV attachments keep the number.
    """
    column: str
    decimals: Optional[int] = Field(default=None, ge=0, le=10)   # None = as they come
    thousands: bool = False          # 335012.49 -> 335,012.49
    percent: bool = False            # a % after the value; the value is not multiplied
    prefix: str = ""
    suffix: str = ""

    @field_validator("column")
    @classmethod
    def _column(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("a format needs a column")
        return v


class SeverityRule(BaseModel):
    """One line of "severity from the result": when the measure compares, this severity.

    ``measure``:
      rows     the number of rows                       (op, value)
      any_row  a row whose ``column`` compares          (op, value; text ops too)
      value    the ``agg`` of a numeric ``column``      (op, value)
      text     the result's value: the first cell of ``column`` (or of the first column)
    ``severity`` "skip": the run does not count as firing; nothing is sent.
    """
    measure: Literal["rows", "any_row", "value", "text"] = "rows"
    column: str = ""
    agg: Literal["max", "min", "avg", "sum"] = "max"
    op: Op = ">"
    value: Union[float, int, str] = 0
    severity: Literal["info", "warning", "critical", "skip"] = "warning"


class Rearm(BaseModel):
    """Whether a run that fires notifies.

    ``delta``: the first firing notifies; while it keeps firing, it notifies
    again only when a measure moved by at least ``delta_amount`` (in units, or
    percent) from its value at the last notification. The measure is the row
    count or a total of a column, for the whole table or per ``delta_key``.
    """
    mode: Literal["every_run", "transition", "cooldown", "on_change", "delta",
                  "rows_change"] = "transition"
    cooldown_secs: int = 900
    delta_measure: Literal["rows", "value"] = "value"
    delta_column: str = ""
    delta_agg: Literal["max", "min", "avg", "sum"] = "max"
    delta_key: str = ""              # empty = one value for the whole table
    delta_amount: float = 1.0
    delta_unit: Literal["abs", "pct"] = "abs"
    delta_direction: Literal["either", "up", "down"] = "either"
    # With a key: colour the lines added since the last notification (a new key, or more rows
    # under one), in the alert's severity colour, in Gjallarhorn, the mail and Bifrost.
    highlight_added: bool = False

    def effective(self) -> "Rearm":
        """``rows_change`` is a ``delta`` on the row count: any row more or fewer notifies."""
        if self.mode != "rows_change":
            return self
        return self.model_copy(update=dict(mode="delta", delta_measure="rows", delta_key="",
                                           delta_amount=1.0, delta_unit="abs", delta_direction="either"))


ALL_CLEAR_INTERVALS = {"15 minutes": 900, "30 minutes": 1800, "1 hour": 3600, "2 hours": 7200,
                       "4 hours": 14400, "1 day": 86400}


class AllClear(BaseModel):
    """A mail saying nothing is wrong, to the alert's recipients.

    ``every_check``: after each clean check. ``interval``: once a period, if the
    period had clean checks and none that fired or failed.
    """
    enabled: bool = False
    mode: Literal["every_check", "interval"] = "interval"
    interval_secs: int = 3600
    subject: str = ""                # empty = "<alert subject>: ALL CLEAR"
    body: str = ""                   # empty = a sentence with the period and the checks

    @field_validator("interval_secs")
    @classmethod
    def _interval(cls, v: int) -> int:
        if v < 60:
            raise ValueError("the all-clear period is at least a minute")
        return v


# Triggers about rows: their mail can carry the rows, in the body or attached.
ROW_TRIGGERS = ("has_rows", "row_count", "any_row", "all_rows")


SEVERITIES = ("info", "warning", "critical")
# What an alert sounds like on traders' screens:
#   ""              the default for its severity (Settings -> Gjallarhorn; Gjallarhorn's horns out of the box)
#   "none"          silent
#   "horn:<level>"  one of Gjallarhorn's horn calls: info (one soft call), warning (two), critical (three, held)
#   "system:<name>" a Windows sound: asterisk, beep, exclamation, hand, question
#   "file:<x>.wav"  a sound uploaded to the shared folder
HORNS = ("horn:info", "horn:warning", "horn:critical")
SYSTEM_SOUNDS = ("system:asterisk", "system:beep", "system:exclamation", "system:hand", "system:question")
SOUND_FILE_RE = re.compile(r"^[A-Za-z0-9._ -]{1,80}\.wav$")


def check_sound(v: str) -> str:
    v = (v or "").strip()
    if v in ("", "none") or v in HORNS or v in SYSTEM_SOUNDS:
        return v
    if v.startswith("file:") and SOUND_FILE_RE.match(v[5:]):
        return v
    raise ValueError(f"unknown sound '{v}'")


class Gjallarhorn(BaseModel):
    """A pop-up on traders' screens, through the Gjallarhorn folder on the share.

    ``audience``: Windows user names or desk names; empty = every trader. A
    trader's PC knows its user and the desks it was installed for.
    """
    enabled: bool = False
    audience: list[str] = Field(default_factory=list)
    on_recovery: bool = False        # also a short "cleared" pop-up, nothing to acknowledge

    @field_validator("audience")
    @classmethod
    def _audience(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for x in v:
            x = " ".join(str(x).split())
            if x and x.lower() not in {o.lower() for o in out}:
                out.append(x)
        return out


class Channels(BaseModel):
    email_to: list[str] = Field(default_factory=list)
    gjallarhorn: Gjallarhorn = Field(default_factory=Gjallarhorn)
    subject: str = ""                # empty = "[<prefix>] <alert name>"
    prefix: str = ""                 # empty = the default prefix (Settings, Email); "Heimdall" out of the box
    notify_on_error: bool = False
    error_after: int = 3             # consecutive errors before an error notifies
    notify_on_recovery: bool = False
    all_clear: AllClear = Field(default_factory=AllClear)
    # For a row-based trigger (ROW_TRIGGERS): where the firing's rows go in the mail.
    # "body": the first ``body_rows`` rows in the mail itself; None (the default) = every row.
    # "attachment": every row as a CSV file, and a preview of the first rows in the body.
    rows_in: Literal["body", "attachment"] = "body"
    body_rows: Optional[int] = Field(default=None, ge=1)

    @field_validator("body_rows", mode="before")
    @classmethod
    def _all_rows(cls, v):
        return None if v in (0, "", None) else v      # 0 once meant every row

    @field_validator("prefix")
    @classmethod
    def _prefix(cls, v: str) -> str:
        return clean_prefix(v)


DEFAULT_PREFIX = "Heimdall"


def clean_prefix(v) -> str:
    """A subject prefix as typed: "[APAC QUANT TEAM]" or "APAC QUANT TEAM" -> "APAC QUANT TEAM"."""
    v = " ".join(str(v or "").split())
    while v.startswith("[") and v.endswith("]"):
        v = v[1:-1].strip()
    return v


HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class Window(BaseModel):
    """From ``start`` to ``end`` (not included), local time. An end before the
    start crosses midnight and belongs to the day it starts on."""
    start: str = "09:00"
    end: str = "17:00"

    @field_validator("start", "end")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        v = (v or "").strip()
        if len(v) == 4 and v[1] == ":":
            v = "0" + v
        if not HHMM_RE.match(v):
            raise ValueError(f"'{v}' is not a time like 09:30")
        return v


class ActiveHours(BaseModel):
    """When the alert's regular checks are allowed to run at all."""
    enabled: bool = False
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4])   # 0 = Monday; empty = every day
    windows: list[Window] = Field(default_factory=lambda: [Window()])
    tz: str = "Europe/London"

    @field_validator("days")
    @classmethod
    def _days(cls, v: list[int]) -> list[int]:
        if any(d not in range(7) for d in v):
            raise ValueError("days run from 0 (Monday) to 6 (Sunday)")
        return sorted(set(v))


class Alert(BaseModel):
    id: Optional[int] = None
    name: str
    description: str = ""
    owner: str = ""
    group: str = ""                  # one group per alert; empty = ungrouped
    severity: Literal["info", "warning", "critical"] = "warning"
    # Severity from the result: the first rule that matches decides; none = ``severity_else``.
    # No rule: the fixed ``severity`` above.
    severity_rules: list[SeverityRule] = Field(default_factory=list)
    severity_else: Literal["info", "warning", "critical", "skip"] = "skip"
    sound: str = ""                  # see SEVERITIES above; empty = the severity's default
    tags: list[str] = Field(default_factory=list)
    enabled: bool = False
    interval_secs: int = 60          # 0 = only when scheduled or run by hand
    # Once it has notified, no more regular checks until the next day (the
    # active hours' time zone when they are on): it fires at most once a day.
    once_a_day: bool = False
    active_hours: ActiveHours = Field(default_factory=ActiveHours)
    steps: list[Step] = Field(default_factory=list)
    condition: Condition = Field(default_factory=Condition)
    rearm: Rearm = Field(default_factory=Rearm)
    channels: Channels = Field(default_factory=Channels)
    formats: list[ColumnFormat] = Field(default_factory=list)   # display formats per result column

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("an alert needs a name")
        return v

    @field_validator("group")
    @classmethod
    def _group(cls, v: str) -> str:
        return " ".join((v or "").split())

    @field_validator("sound")
    @classmethod
    def _sound(cls, v: str) -> str:
        return check_sound(v)

    @model_validator(mode="before")
    @classmethod
    def _severity_from_pop_ups(cls, data):
        """Severity was first a pop-up setting; it is now the alert's own."""
        if isinstance(data, dict) and "severity" not in data:
            g = ((data.get("channels") or {}) if isinstance(data.get("channels"), dict) else {}).get("gjallarhorn")
            if isinstance(g, dict) and g.get("severity") in SEVERITIES:
                data = {**data, "severity": g["severity"]}
        return data

    @field_validator("interval_secs")
    @classmethod
    def _interval(cls, v: int) -> int:
        if v < 0:
            raise ValueError("the interval cannot be negative")
        if 0 < v < 5:
            raise ValueError("the shortest interval is 5 seconds (0 = schedule only)")
        return v


# --------------------------------------------------------------------------
# Schedules
# --------------------------------------------------------------------------

class Schedule(BaseModel):
    id: Optional[int] = None
    alert_id: int
    action: Literal["enable", "disable", "run"]
    cron: str                        # five-field cron, read in ``tz``
    tz: str = "UTC"
    active: bool = True
    note: str = ""
    last_fired_at: Optional[str] = None   # ISO UTC, maintained by Sleipnir
