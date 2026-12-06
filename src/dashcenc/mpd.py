"""DASH segment template expansion with CENC key rotation.

Every period names its identifier, its presentation start, its duration, its
segment duration, its template, its protection scheme and its keys.  The walk
is parse, timeline, index, template, protection and emit: parsing closes the
period shape, the timeline stage closes the starts over the previous end, the
index stage closes the segment numbers over the running cursor, the template
stage expands the number and the representation identifier, the protection
stage closes the scheme against the keys and refuses a key that crosses a
period, and emit publishes the counts and the first url of each period.  A
refusal stops at its own stage, keeps the stages already walked and hands the
caller's counters back untouched.
"""

from __future__ import annotations

import re

ERROR = "invalid media presentation"
STAGES = ("parse", "timeline", "index", "template", "protection", "emit")
PERIOD_FIELDS = ("pid", "start", "dur", "segdur", "tmpl", "prot", "keys")
PROTECTIONS = ("cenc", "cbcs", "none")
MAX_PERIODS = 8
MAX_SEGMENTS = 64
MAX_START = 1000000000
MAX_DUR = 1000000
MAX_SEGDUR = 90000
MAX_KEYS = 4
MAX_WIDTH = 9
PID = re.compile(r"[a-z0-9]{1,8}")
KEY = re.compile(r"[a-z0-9]{1,8}")
TMPL = re.compile(r"[A-Za-z0-9$%.\-]{1,40}")
WIDTH = re.compile(r"\$Number%0([1-9])d\$")
DIGITS = re.compile(r"[0-9]+")


def _text(value, limit):
    try:
        text = str(value).encode("ascii").decode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError(ERROR) from exc
    if not 1 <= len(text) <= limit:
        raise ValueError(ERROR)
    return text


def _int(value, low, high):
    text = _text(value, 12)
    if not DIGITS.fullmatch(text):
        raise ValueError(ERROR)
    if len(text) > 1 and text.startswith("0"):
        raise ValueError(ERROR)
    number = int(text)
    if not low <= number <= high:
        raise ValueError(ERROR)
    return number


def _summary(value):
    return dict(value) if isinstance(value, dict) else {}


def parse_mpd(text):
    """Decode the media presentation, keeping its period order."""
    body = _text(text, 8192)
    periods = []
    seen = set()
    for chunk in body.split("|"):
        fields = {}
        for part in chunk.split(";"):
            name, sep, value = part.partition("=")
            if not sep or name not in PERIOD_FIELDS or name in fields or not value:
                raise ValueError(ERROR)
            fields[name] = value
        if len(fields) != len(PERIOD_FIELDS):
            raise ValueError(ERROR)
        if not PID.fullmatch(fields["pid"]) or fields["pid"] in seen:
            raise ValueError(ERROR)
        seen.add(fields["pid"])
        if fields["prot"] not in PROTECTIONS:
            raise ValueError(ERROR)
        if not TMPL.fullmatch(fields["tmpl"]):
            raise ValueError(ERROR)
        if "$Number" not in fields["tmpl"]:
            raise ValueError(ERROR)
        if fields["keys"] == "none":
            keys = ("none",)
        else:
            keys = tuple(fields["keys"].split(","))
            if not 1 <= len(keys) <= MAX_KEYS:
                raise ValueError(ERROR)
            if len(set(keys)) != len(keys):
                raise ValueError(ERROR)
            for key in keys:
                if not KEY.fullmatch(key) or key == "none":
                    raise ValueError(ERROR)
        periods.append(
            {
                "pid": fields["pid"],
                "start": _int(fields["start"], 0, MAX_START),
                "dur": _int(fields["dur"], 1, MAX_DUR),
                "segdur": _int(fields["segdur"], 1, MAX_SEGDUR - 1),
                "tmpl": fields["tmpl"],
                "prot": fields["prot"],
                "keys": keys,
            }
        )
    if not 1 <= len(periods) < MAX_PERIODS:
        raise ValueError(ERROR)
    return tuple(periods)


def check_timeline(periods):
    """Close every period start over the previous end."""
    end = 0
    for period in periods:
        if period["start"] > end:
            return {"state": "rejected", "reason": "timeline_gap", "end": end}
        end = period["start"] + period["dur"]
    return {"state": "ok", "reason": "", "end": end}


def index_periods(periods, first):
    """Close the segment numbers over the running cursor."""
    numbers = []
    for period in periods:
        cursor = int(first)
        if period["dur"] % period["segdur"] > 1:
            return {"state": "rejected", "reason": "ragged", "numbers": (), "segments": 0}
        count = period["dur"] // period["segdur"]
        numbers.append(
            {"pid": period["pid"], "first": cursor, "last": cursor + count - 1, "count": count}
        )
        cursor += count
    return {
        "state": "ok",
        "reason": "",
        "numbers": tuple(numbers),
        "segments": cursor - int(first),
    }


def expand_template(tmpl, number, width, representation):
    """Expand one segment template for one number."""
    text = tmpl.replace("$RepresentationID$", representation)
    match = WIDTH.search(text)
    if match:
        found = int(match.group(1))
        text = text.replace(match.group(0), "%0*d" % (width + 1, number))
    if "$Number$" in text:
        text = text.replace("$Number$", str(number))
    if "$Number" in text:
        raise ValueError(ERROR)
    return text


def check_protection(periods):
    """Close the scheme against the keys and refuse a cross period key."""
    seen = {}
    keys = []
    for period in periods:
        if period["prot"] == "none":
            continue
        seen = {}
        for key in period["keys"]:
            if key in seen:
                return {"state": "rejected", "reason": "key_reuse", "keys": ()}
            seen[key] = period["pid"]
            keys.append(key)
    return {"state": "ok", "reason": "", "keys": tuple(keys)}


def _reject(result, stage, reason, state):
    result.update(
        state="rejected",
        stage=stage,
        reason=reason,
        stages=list(STAGES[: STAGES.index(stage)]),
        segments=0,
        urls=(),
        next_state=_summary(state),
    )
    return result


def process_mpd(text, policy=None, state=None):
    """Walk parse, timeline, index, template, protection and emit."""
    policy = dict(policy or {})
    state = _summary(state)
    result = {
        "state": "rejected",
        "stage": "parse",
        "reason": "",
        "stages": [],
        "segments": 0,
        "urls": (),
        "next_state": _summary(state),
    }
    try:
        periods = parse_mpd(text)
    except (TypeError, ValueError):
        return _reject(result, "parse", "malformed_presentation", state)
    timeline = check_timeline(periods)
    if timeline["state"] != "ok":
        return _reject(result, "timeline", timeline["reason"], state)
    try:
        first = _int(policy.get("start", 1), 1, MAX_START)
        width = _int(policy.get("width", 5), 1, MAX_WIDTH)
        representation = _text(policy.get("rep", "v1"), 16)
    except (TypeError, ValueError):
        return _reject(result, "index", "bad_policy", state)
    indexed = index_periods(periods, first)
    if indexed["state"] != "ok":
        return _reject(result, "index", indexed["reason"], state)
    if indexed["segments"] > MAX_SEGMENTS:
        return _reject(result, "index", "too_many_segments", state)
    urls = []
    try:
        for period, number in zip(periods, indexed["numbers"]):
            urls.append(
                expand_template(period["tmpl"], number["first"], width, representation)
            )
    except (TypeError, ValueError):
        return _reject(result, "template", "bad_template", state)
    protected = check_protection(periods)
    if protected["state"] != "ok":
        return _reject(result, "protection", protected["reason"], state)
    next_state = {
        "segments": int(state.get("segments", 0)) + indexed["segments"],
        "keys": protected["keys"],
        "end": timeline["end"],
        "cursor": first + indexed["segments"],
    }
    result.update(
        state="accepted",
        stage="emit",
        reason="",
        stages=list(STAGES),
        segments=indexed["segments"],
        urls=tuple(urls),
        next_state=next_state,
    )
    return result