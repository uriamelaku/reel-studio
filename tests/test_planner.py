import pytest

from app.models import ClipAnalysis, FaceBox, Label, MediaInfo, Prepared, Sample, Segment, Signals
from app.planner import Planner, PlanError, load_styles, plan

REELS = [s for s, st in load_styles().items() if st.format == "reel"]


def seg(mid, a, b, label, q=7, wow=6, face=False):
    return Segment(media_id=mid, start=a, end=b, label=label, quality=q, wow=wow, face_visible=face, sharpness=100)


@pytest.fixture
def prep():
    media = {"m00": MediaInfo(id="m00", path="x.mp4", kind="video", duration=30, width=1080, height=1920)}
    segs = [seg("m00", 0, 3, Label.before, face=True),
            *[seg("m00", 3 + i * 2, 5 + i * 2, [Label.application, Label.closeup_eyes, Label.closeup_lips][i % 3],
                  face=(i % 3 == 0)) for i in range(9)],
            seg("m00", 21, 26, Label.reveal, wow=10, face=True),
            seg("m00", 26, 30, Label.reaction, face=True)]
    return Prepared(media=media, signals={}, analyses=[ClipAnalysis(media_id="m00", segments=segs, hero_time=23.5)])


@pytest.mark.parametrize("style_id", list(load_styles()))
def test_every_style_plans_within_limits(prep, style_id):
    style = load_styles()[style_id]
    edl = plan(style, prep)
    assert edl.cuts and edl.duration <= style.max_duration + 1e-6
    beat = 60 / edl.bpm
    for c in edl.cuts:  # every cut lands on the beat grid
        assert abs(c.out_dur / beat - round(c.out_dur / beat)) < 1e-2
        assert 0 <= c.src_start and c.src_start + c.src_dur <= 30 + 1e-6


def test_reveal_is_centered_on_hero_and_has_effects(prep):
    edl = plan(load_styles()["before_after_beat"], prep)
    rv = next(c for c in edl.cuts if c.role == "reveal")
    assert rv.src_start <= 23.5 <= rv.src_start + rv.src_dur
    assert "flash" in rv.fx


def test_privacy_mode_never_shows_identifiable_faces(prep):
    prep.analyses[0].segments += [seg("m00", 0.5, 2.5, Label.before), seg("m00", 22, 25, Label.reveal, wow=8)]
    edl = plan(load_styles()["before_after_beat"], prep, privacy=True)
    segs = prep.analyses[0].segments
    for c in edl.cuts:
        src = [s for s in segs if s.start <= c.src_start and c.src_start + c.src_dur <= s.end + 1e-6]
        assert any(not s.face_visible or s.label in (Label.closeup_eyes, Label.closeup_lips) for s in src)


def test_background_faces_get_blurred(prep):
    main, small = FaceBox(x=0.3, y=0.2, w=0.4, h=0.3), FaceBox(x=0.05, y=0.05, w=0.08, h=0.06)
    prep.signals["m00"] = Signals(media_id="m00", shots=[(0, 30)], faces_enabled=True,
                                  samples=[Sample(t=t / 2, sharpness=100, brightness=120, faces=[main, small])
                                           for t in range(60)])
    edl = plan(load_styles()["before_after_beat"], prep)
    assert not any(c.role == "compare" for c in edl.cuts)  # no split view when someone needs blurring
    for c in edl.cuts:
        assert len(c.blur) == 1 and c.blur[0].x < 0.05  # only the small background face, padded


def test_missing_reveal_raises(prep):
    prep.analyses[0].segments = [s for s in prep.analyses[0].segments if s.label not in (Label.reveal, Label.reaction)]
    with pytest.raises(PlanError):
        plan(load_styles()["before_after_beat"], prep)


def test_variants_differ_in_tempo(prep):
    style = load_styles()["before_after_beat"]
    assert len({plan(style, prep, variant=v).bpm for v in range(3)} ) == 3


def test_stories_are_split_into_slides(prep):
    edl = plan(load_styles()["stories"], prep)
    assert edl.format == "story" and len(edl.slides()) == 3


def test_edit_swap_shorter_longer(prep):
    style = load_styles()["before_after_beat"]
    edl = plan(style, prep)
    i = next(k for k, c in enumerate(edl.cuts) if c.role == "process")
    swapped = Planner.for_edl(style, prep, edl).swap(edl, i)
    assert swapped.cuts[i].src_start != edl.cuts[i].src_start and len(swapped.cuts) == len(edl.cuts)
    shorter = Planner.for_edl(style, prep, edl).shorter(edl)
    assert len(shorter.cuts) == len(edl.cuts) - 1
    assert len(Planner.for_edl(style, prep, shorter).longer(shorter).cuts) == len(edl.cuts)


def test_event_footage_without_before_still_works():
    """Real case: wedding-day clips only (reveal / detail / reaction), no 'before' or process."""
    media = {"m00": MediaInfo(id="m00", path="a.mp4", kind="video", duration=48, width=942, height=654)}
    segs = [seg("m00", 0, 10, Label.reveal, face=True), seg("m00", 10, 13.5, Label.detail),
            seg("m00", 13.5, 42.8, Label.reveal, face=True), seg("m00", 42.8, 48.3, Label.reaction, wow=7, face=True)]
    prep = Prepared(media=media, signals={}, analyses=[ClipAnalysis(media_id="m00", segments=segs, hero_time=46.5)])
    p = Planner(load_styles()["before_after_beat"], prep)
    edl = p.build()
    assert edl.cuts and not any(c.role == "before" for c in edl.cuts)
    assert any("לפני" in w for w in p.warnings)
    hl = Planner(load_styles()["highlight"], prep)
    assert hl.build().cuts and not hl.warnings


@pytest.mark.parametrize("style_id", list(load_styles()))
def test_short_clips_keep_their_reveal(style_id):
    """Real case: a few 2-5 s phone clips; a fallback-filled process must not use up the only reveals."""
    media = {f"m0{i}": MediaInfo(id=f"m0{i}", path="a.mp4", kind="video", duration=d, width=576, height=768)
             for i, d in enumerate([11.1, 2.7, 5.2])}
    segs = {"m00": [seg("m00", 0, 2.2, Label.reveal, face=True), seg("m00", 2.2, 5, Label.reveal, wow=8, face=True),
                    seg("m00", 5, 6.8, Label.reveal, face=True), seg("m00", 6.8, 11.1, Label.reaction, wow=8, face=True)],
            "m01": [seg("m01", 0, 2.7, Label.reaction, face=True)],
            "m02": [seg("m02", 0, 5.2, Label.before, face=True)]}
    prep = Prepared(media=media, signals={}, analyses=[ClipAnalysis(media_id=m, segments=s) for m, s in segs.items()])
    edl = plan(load_styles()[style_id], prep)
    assert any(c.role in ("reveal", "finale", "hook", "moments") for c in edl.cuts)


def test_mix_gives_three_different_lengths(prep):
    from app.planner import target_for
    style, edls = load_styles()["highlight"], []
    for v in range(3):
        edls.append(Planner(style, prep, variant=v, avoid=[c for e in edls for c in e.cuts],
                            target=target_for("mix", v)).build())
    short, medium, long_ = sorted(e.duration for e in edls)
    assert short <= 9 and long_ > medium > short
    assert len({e.name for e in edls}) == 3


def test_one_long_clip_gets_varied_framing_and_a_split(prep):
    edl = plan(load_styles()["before_after_beat"], prep)
    assert any(c.role == "compare" and c.split is not None for c in edl.cuts)
    zooms = [c.zoom for c in edl.cuts if c.split is None]
    assert len(set(zooms)) > 1  # back-to-back cuts of one clip are framed differently
    from collections import Counter
    uses = Counter((c.media_id, c.src_start) for c in edl.cuts if c.role != "compare")
    assert max(uses.values()) == 1
