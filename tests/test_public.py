"""Public smoke tests for DASH template expansion and CENC."""

from __future__ import annotations

import pytest

from dashcenc import (
    STAGES,
    check_protection,
    check_timeline,
    expand_template,
    index_periods,
    parse_mpd,
    process_mpd,
)

MPD = (
    "pid=p1;start=0;dur=6000;segdur=3000;tmpl=seg-$Number%05d$.m4s;prot=cenc;keys=k1|"
    "pid=p2;start=6000;dur=8000;segdur=4000;tmpl=seg-$Number%05d$.m4s;prot=none;keys=none"
)
POLICY = {"start": "1", "width": "5", "rep": "v1"}
EIGHT = "|".join(
    "pid=p%d;start=%d;dur=1000;segdur=1000;tmpl=seg-$Number$.m4s;prot=none;keys=none"
    % (index, index * 1000)
    for index in range(8)
)


def test_period_shape_is_closed() -> None:
    periods = parse_mpd(MPD)
    assert periods[0] == {
        "pid": "p1",
        "start": 0,
        "dur": 6000,
        "segdur": 3000,
        "tmpl": "seg-$Number%05d$.m4s",
        "prot": "cenc",
        "keys": ("k1",),
    }
    assert len(parse_mpd(EIGHT)) == 8
    assert parse_mpd(
        "pid=p1;start=0;dur=90000;segdur=90000;tmpl=seg-$Number$.m4s;prot=none;keys=none"
    )[0]["segdur"] == 90000
    with pytest.raises(ValueError):
        parse_mpd(
            EIGHT + "|pid=p8;start=8000;dur=1000;segdur=1000;tmpl=seg-$Number$.m4s;prot=none;keys=none"
        )
    with pytest.raises(ValueError):
        parse_mpd(
            "pid=p1;start=0;dur=90001;segdur=90001;tmpl=seg-$Number$.m4s;prot=none;keys=none"
        )


def test_timeline_closes_gap_and_overlap() -> None:
    assert check_timeline(parse_mpd(MPD)) == {"state": "ok", "reason": "", "end": 14000}
    overlap = (
        "pid=p1;start=0;dur=6000;segdur=3000;tmpl=seg-$Number$.m4s;prot=none;keys=none|"
        "pid=p2;start=3000;dur=3000;segdur=3000;tmpl=seg-$Number$.m4s;prot=none;keys=none"
    )
    assert check_timeline(parse_mpd(overlap))["reason"] == "timeline_overlap"
    gap = (
        "pid=p1;start=0;dur=6000;segdur=3000;tmpl=seg-$Number$.m4s;prot=none;keys=none|"
        "pid=p2;start=9000;dur=3000;segdur=3000;tmpl=seg-$Number$.m4s;prot=none;keys=none"
    )
    assert check_timeline(parse_mpd(gap))["reason"] == "timeline_gap"


def test_segment_numbers_run_across_periods() -> None:
    indexed = index_periods(parse_mpd(MPD), 1)
    assert indexed["state"] == "ok"
    assert indexed["numbers"] == (
        {"pid": "p1", "first": 1, "last": 2, "count": 2},
        {"pid": "p2", "first": 3, "last": 4, "count": 2},
    )
    assert indexed["segments"] == 4
    ragged = "pid=p1;start=0;dur=7000;segdur=3000;tmpl=seg-$Number$.m4s;prot=none;keys=none"
    assert index_periods(parse_mpd(ragged), 1)["reason"] == "ragged"
    edge = "pid=p1;start=0;dur=3001;segdur=3000;tmpl=seg-$Number$.m4s;prot=none;keys=none"
    assert index_periods(parse_mpd(edge), 1)["reason"] == "ragged"


def test_template_expands_number_and_width() -> None:
    assert expand_template("seg-$Number$.m4s", 7, 5, "v1") == "seg-7.m4s"
    assert expand_template("seg-$Number%05d$.m4s", 1, 5, "v1") == "seg-00001.m4s"
    assert expand_template("$RepresentationID$/seg-$Number$.m4s", 7, 5, "v1") == (
        "v1/seg-7.m4s"
    )
    with pytest.raises(ValueError):
        expand_template("seg-$Number%03d$.m4s", 7, 5, "v1")
    with pytest.raises(ValueError):
        expand_template("seg-$Number%0ad$.m4s", 7, 5, "v1")


def test_presentation_walk_publishes_and_stops() -> None:
    outcome = process_mpd(MPD, POLICY, {})
    assert outcome["state"] == "accepted"
    assert outcome["stages"] == list(STAGES)
    assert outcome["segments"] == 4
    assert outcome["urls"] == ("seg-00001.m4s", "seg-00003.m4s")
    assert outcome["next_state"] == {
        "segments": 4,
        "keys": ("k1",),
        "end": 14000,
        "cursor": 5,
    }
    reuse = (
        "pid=p1;start=0;dur=3000;segdur=3000;tmpl=seg-$Number$.m4s;prot=cenc;keys=k1|"
        "pid=p2;start=3000;dur=3000;segdur=3000;tmpl=seg-$Number$.m4s;prot=cenc;keys=k1"
    )
    assert check_protection(parse_mpd(reuse))["reason"] == "key_reuse"
    denied = process_mpd(reuse, POLICY, {})
    assert denied["stage"] == "protection"
    assert denied["reason"] == "key_reuse"
    assert denied["stages"] == [
        "parse",
        "timeline",
        "index",
        "template",
        "protection",
    ]
    assert denied["segments"] == 0
    assert denied["urls"] == ()