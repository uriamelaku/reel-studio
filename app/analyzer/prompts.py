VIDEO_PROMPT = """You are an assistant editor for a professional makeup artist who posts short vertical videos
(Instagram Reels, TikTok). Watch this raw clip and split it into meaningful segments.

Labels:
- before: client's bare / un-made-up face, the starting point
- application: makeup being applied (brushes, sponges, hands at work), medium or wide shot
- closeup_eyes: tight shot of eyes, lashes, liner, eyeshadow
- closeup_lips: tight shot of lips
- detail: products, tools, skin texture, hands, anything decorative
- reveal: the finished look shown off (turning head, looking at camera, final pose)
- reaction: the client reacting emotionally to the result (smiling, surprise, mirror moment)
- other: unusable (blurry, dark, accidental, nothing happening, setup)

Rules:
- Segments must not overlap, use seconds from the start of THIS clip, and be at least 0.5 s long.
- Prefer several short precise segments over one long vague one.
- quality = technical (focus, light, framing, stability). wow = how scroll-stopping the moment is.
- Be strict: dead time, camera fumbling and repeated motions get label "other" or low scores.
- face_fully_visible = true only if the client is identifiable (full face in frame).
- subject_x: where the person wearing the makeup is horizontally (0 left, 1 right). The video will be
  cropped to vertical around this point, so in group shots (wedding, family) point at the bride/client,
  not at whoever is biggest or most central.
- hero_time_sec: the single best moment to show the finished look.
"""

PHOTO_PROMPT = """You are an assistant editor for a professional makeup artist.
Classify this photo with one label: before, application, closeup_eyes, closeup_lips, detail, reveal, reaction, other.
Score quality (focus, light, framing) and wow (how striking) from 1 to 10.
face_fully_visible = true only if the person is identifiable."""

HOOK_PROMPT = """You write for an Israeli makeup artist's Instagram and TikTok. She mostly does evening/event makeup
and wants to book more brides at premium prices. Tone: confident, elegant, warm, never cheap or clickbait-y.
Her best-performing videos had an intriguing first sentence.

Video style: {style}
What the footage shows:
{summaries}

Write in natural spoken Hebrew (not translated-sounding):
- hooks: 3 different opening lines for on-screen text, max 8 words each, each a different angle
  (curiosity / transformation / bride-focused).
- caption: 1-2 sentences for the post.
- hashtags: 8-12, mixing Hebrew and English, relevant to makeup and brides in Israel, without the # sign."""
