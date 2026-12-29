"""Lay a plain script out over a video as timed cues.

A dub starts from speech or from subtitles, which both carry times. A script
has none, so each sentence gets the time it takes to read aloud and the cues
follow one another through the video. Blank lines separate scenes: the time the
speech leaves free is shared out after them. A script longer than the video is
squeezed to fit, and the caller is told how long it really needs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from services.sentence_chunker import _split_sentences
from services.speech_rate import expected_duration

#: Breath between two sentences of one scene.
SENTENCE_GAP_S = 0.25
#: Shortest pause between two scenes.
SCENE_GAP_S = 0.6
#: Room over the estimate, so an ordinary reading is not sped up.
READING_MARGIN = 1.1
MIN_CUE_S = 0.6
#: Longer sentences are cut at a clause or a word: captions stay readable.
MAX_CUE_CHARS = 180

_SCENE_BREAK = re.compile(r"\n[^\S\n]*\n\s*")
_SPEAKABLE = re.compile(r"\w", re.UNICODE)


@dataclass
class ScriptTiming:
    segments: list[dict]
    #: Seconds the script needs at a natural pace, pauses included.
    needed_s: float


def _cut_long(sentence: str) -> list[str]:
    pieces = []
    rest = sentence
    while len(rest) > MAX_CUE_CHARS:
        window = rest[:MAX_CUE_CHARS]
        clause = max((m.end() for m in re.finditer(r"[,;:\u2014](?=\s)", window)), default=0)
        cut = clause if clause >= MAX_CUE_CHARS // 3 else window.rfind(" ")
        if cut <= 0:
            cut = MAX_CUE_CHARS  # Scripts written without spaces.
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return [piece for piece in [*pieces, rest] if piece]


def script_scenes(text: str) -> list[list[str]]:
    """Spoken lines of each scene. A line break always ends a line."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    scenes = []
    for block in _SCENE_BREAK.split(text):
        lines = [
            piece
            for line in block.split("\n") if line.strip()
            for sentence, _, _ in _split_sentences(line.strip())
            for piece in _cut_long(sentence)
            if _SPEAKABLE.search(piece)
        ]
        if lines:
            scenes.append(lines)
    return scenes


def time_script(text: str, duration: float, lang: str) -> ScriptTiming:
    """Cues for ``text`` inside ``duration`` seconds (0 when it is unknown)."""
    scenes = script_scenes(text)
    if not scenes:
        return ScriptTiming([], 0.0)
    lengths = [
        [max(MIN_CUE_S, expected_duration(line, lang) * READING_MARGIN) for line in scene]
        for scene in scenes
    ]
    needed = (
        sum(sum(scene) + SENTENCE_GAP_S * (len(scene) - 1) for scene in lengths)
        + SCENE_GAP_S * (len(scenes) - 1)
    )
    scale = min(1.0, duration / needed) if duration > 0 else 1.0
    # One scene is read straight through; its free time stays at the end.
    spare = max(0.0, duration - needed) / len(scenes)
    segments: list[dict] = []
    at = 0.0
    for scene, scene_lengths in zip(scenes, lengths):
        for line, length in zip(scene, scene_lengths):
            start, end = at, at + length * scale
            segments.append({
                "id": len(segments),
                "start": round(start, 3),
                "end": round(min(end, duration) if duration > 0 else end, 3),
                "text": line,
            })
            at = end + SENTENCE_GAP_S * scale
        at += (SCENE_GAP_S - SENTENCE_GAP_S) * scale + spare
    return ScriptTiming(segments, round(needed, 3))
