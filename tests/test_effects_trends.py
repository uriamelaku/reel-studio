from app.effects import EFFECTS, filters_for
from app.models import Cut
from app.trends import parse_lines


def test_effect_registry_and_unknown_names():
    c = Cut(role="reveal", media_id="m", kind="video", src_start=0, src_dur=1, out_dur=1, fx=["flash", "nope"])
    assert {"flash", "punch", "push_in", "fade_out"} <= set(EFFECTS)
    assert filters_for(c, 1080, 1920) == ["fade=t=in:st=0:d=0.15:color=white"]


def test_trend_paste_parser():
    songs, bad = parse_lines("Song A - Artist A - 120 - pop\nSong B, Artist B, 96, hiphop\n\nbroken line\nX - Y - 999")
    assert [s.title for s in songs] == ["Song A", "Song B"] and songs[1].genre == "hiphop"
    assert bad == ["broken line", "X - Y - 999"]
