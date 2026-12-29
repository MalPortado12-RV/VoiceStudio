"""A plain script read over a video: timing, silent media, kept sound, captions."""
import asyncio
import importlib
import json
import shutil
import subprocess

import pytest

SCRIPT = (
    "En esta aldea nadie recuerda la noche. El Sr. Aurelio enciende la farola cada tarde...\n\n"
    "Hasta que un día no lo hizo.\n¿Quién la encendió entonces?"
)


def _timing(*args):
    return importlib.import_module("services.script_timing").time_script(*args)


def _ordered(segments, duration):
    assert segments[0]["start"] == 0
    for before, after in zip(segments, segments[1:]):
        assert before["start"] < before["end"] <= after["start"]
    assert segments[-1]["end"] <= duration


def test_every_word_is_kept_and_cues_follow_one_another():
    result = _timing(SCRIPT, 40.0, "es")
    _ordered(result.segments, 40.0)
    assert " ".join(s["text"] for s in result.segments).split() == SCRIPT.split()
    assert [s["id"] for s in result.segments] == list(range(len(result.segments)))
    assert any("Sr. Aurelio" in s["text"] for s in result.segments)


def test_free_time_goes_between_scenes():
    result = _timing(SCRIPT, 40.0, "es")
    second = next(s for s in result.segments if s["text"].startswith("Hasta"))
    before = result.segments[second["id"] - 1]
    after = result.segments[second["id"] + 1]
    assert second["start"] - before["end"] > 5
    assert after["start"] - second["end"] < 0.5


def test_a_long_script_is_squeezed_and_reports_what_it_needs():
    result = _timing(SCRIPT, 4.0, "es")
    _ordered(result.segments, 4.0)
    assert result.needed_s > 8


def test_an_unknown_length_keeps_the_natural_pace():
    result = _timing(SCRIPT, 0.0, "es")
    assert result.segments[-1]["end"] == pytest.approx(result.needed_s, abs=0.01)


def test_run_on_and_unspaced_sentences_are_cut_without_losing_text():
    limit = importlib.import_module("services.script_timing").MAX_CUE_CHARS
    for text in ("palabra " * 80, "a" * 500, "uno dos tres, " * 40):
        cues = _timing(text, 60.0, "es").segments
        assert all(len(c["text"]) <= limit for c in cues)
        assert "".join(c["text"] for c in cues).replace(" ", "") == text.replace(" ", "")


@pytest.mark.parametrize("text", ["", " \n\n ", "...\n\n---"])
def test_a_script_without_words_has_no_cues(text):
    assert _timing(text, 10.0, "es").segments == []


# ── Media preparation ────────────────────────────────────────────────────────

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")


def _video(path, sound, size="108x192"):
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=blue:s={size}:d=3:r=10"]
    if sound:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:a", "aac"]
    subprocess.run([*cmd, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def _ingest(monkeypatch, tmp_path, *, sound, **options):
    dp = importlib.import_module("services.dub_pipeline")
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    source = _video(job_dir / "original.mp4", sound)

    async def no_separation(*args, **kwargs):
        raise AssertionError("a narrated video has no voice to separate")
        yield

    monkeypatch.setattr(dp, "save_job", lambda *a, **kw: None)
    monkeypatch.setattr(dp, "_separate_background", no_separation)
    monkeypatch.setattr(dp, "find_cached_job", lambda *a: pytest.fail("narrated media must not use the cache"))

    async def collect():
        return [json.loads(e.removeprefix("data: ").strip()) async for e in dp.ingest_pipeline(
            "narrated", str(job_dir),
            {"kind": "file", "path": str(source), "input_type": "video", "narration": True, **options})]
    try:
        return asyncio.run(collect()), dict(dp.get_job("narrated") or {})
    finally:
        dp._dub_jobs.pop("narrated", None)


@needs_ffmpeg
def test_a_silent_video_can_be_narrated(monkeypatch, tmp_path):
    events, job = _ingest(monkeypatch, tmp_path, sound=False)
    assert events[-1]["type"] == "ready", events
    assert job["silent_source"] is True
    assert job["duration"] == pytest.approx(3, abs=0.2)
    assert job["no_vocals_path"] is None
    assert job["background_separation"] == "skipped"


@needs_ffmpeg
@pytest.mark.parametrize("keep", [True, False])
def test_the_videos_own_sound_is_kept_whole_or_left_out(monkeypatch, tmp_path, keep):
    events, job = _ingest(monkeypatch, tmp_path, sound=True, separate_background=keep)
    assert events[-1]["type"] == "ready", events
    assert job["silent_source"] is False
    assert job["separate_background"] is keep
    assert (job["no_vocals_path"] == str(tmp_path / "job" / "audio_hq.wav")) is keep
    assert job["background_separation"] == ("ok" if keep else "skipped")


@needs_ffmpeg
def test_dubbing_a_silent_video_is_still_refused(monkeypatch, tmp_path):
    events, _ = _ingest(monkeypatch, tmp_path, sound=False, narration=False)
    assert events[-1]["type"] == "error"


# ── Captions on a tall frame ─────────────────────────────────────────────────


def test_tall_captions_show_a_few_words_at_a_time():
    karaoke = importlib.import_module("services.karaoke_ass")
    cue = {"start": 1.0, "end": 5.0, "text": "En esta aldea nadie recuerda quién encendió la última farola"}
    tall = [l for l in karaoke.build_ass([cue], play_res=karaoke.PORTRAIT_PLAY_RES).splitlines()
            if l.startswith("Dialogue")]
    wide = [l for l in karaoke.build_ass([cue]).splitlines() if l.startswith("Dialogue")]
    assert len(wide) == 1 and len(tall) > 2
    import re
    shown = [re.sub(r"\{[^}]*\}", "", l.split(",,", 2)[-1]).strip() for l in tall]
    assert " ".join(shown) == cue["text"]
    assert all(len(s) <= karaoke.PORTRAIT_MAX_CHARS for s in shown)
    times = [l.split(",")[1:3] for l in tall]
    assert times[0][0] == "0:00:01.00" and times[-1][1] == "0:00:05.00"
    assert all(a[1] == b[0] for a, b in zip(times, times[1:]))


def test_words_that_share_a_time_stay_on_one_caption():
    karaoke = importlib.import_module("services.karaoke_ass")
    words = [{"text": w, "start": 1.0, "end": 1.0} for w in ("uno", "dos", "tres", "cuatro", "cinco", "seis")]
    script = karaoke.build_ass(
        [{"start": 1.0, "end": 2.0, "text": "uno dos tres cuatro cinco seis", "words": words}],
        play_res=karaoke.PORTRAIT_PLAY_RES)
    assert script.count("Dialogue:") == 1


@needs_ffmpeg
@pytest.mark.parametrize("size,turn,tall", [("108x192", 0, True), ("192x108", 0, False), ("192x108", 90, True)])
def test_a_turned_phone_clip_counts_as_tall(tmp_path, size, turn, tall):
    encoder = importlib.import_module("services.video_encoder")
    path = _video(tmp_path / "clip.mp4", False, size)
    if turn:
        turned = tmp_path / "turned.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-display_rotation", str(turn), "-i", str(path),
                        "-c", "copy", str(turned)], check=True)
        path = turned
    assert asyncio.run(encoder.is_portrait_video(str(path))) is tall


# ── From script to finished video, with a stand-in voice ─────────────────────


@pytest.fixture
def narrator(monkeypatch):
    """The dub routes with real media steps; only the voice engine is stubbed."""
    from types import SimpleNamespace

    import torch
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routers import dub_core, dub_export, dub_generate as gen
    from core.config import DUB_DIR
    from core.db import init_db
    from services import dub_pipeline

    init_db()
    app = FastAPI()
    for module in (dub_core, gen, dub_export):
        app.include_router(module.router)
    spoken = []

    def generate(**kwargs):
        spoken.append(kwargs["text"])
        return torch.ones(1, 24000) * 0.1

    async def resolve():
        return "omnivoice", SimpleNamespace(sample_rate=24000, generate=generate, applies_own_mastering=True,
                                            model_identity=lambda: "stub")

    class Tasks:
        def is_cancelled(self, *_):
            return False

        async def add_task(self, task_id, kind, func, *args):
            async for event in func(*args):
                assert '"type": "error"' not in event, event

    async def unmarked(audio, *args, **kwargs):
        return audio

    monkeypatch.setattr(gen, "_resolve_dub_execution", resolve)
    monkeypatch.setattr(gen, "rvc_is_enabled", lambda: False)
    monkeypatch.setattr(gen, "mark_synthetic", lambda audio, *a, **kw: audio)
    monkeypatch.setattr(gen, "mark_synthetic_async", unmarked)
    monkeypatch.setattr(gen, "get_effect_chain", lambda _: None)
    for module in (dub_core, gen):
        monkeypatch.setattr(module, "task_manager", Tasks())
    client = TestClient(app, client=("127.0.0.1", 50000))
    jobs = []
    yield SimpleNamespace(client=client, gen=gen, spoken=spoken, jobs=jobs)
    for job_id in jobs:
        client.delete(f"/dub/history/{job_id}")
        dub_pipeline._dub_jobs.pop(job_id, None)
        shutil.rmtree(f"{DUB_DIR}/{job_id}", ignore_errors=True)


def _upload(narrator, path):
    with open(path, "rb") as media:
        response = narrator.client.post("/dub/upload", files={"video": ("reel.mp4", media)},
                                        data={"narration": "true"})
    assert response.status_code == 202, response.text
    narrator.jobs.append(response.json()["job_id"])
    return narrator.jobs[-1]


@needs_ffmpeg
def test_a_script_becomes_a_narrated_video_with_burned_captions(narrator, tmp_path):
    from schemas.requests import DubRequest

    job_id = _upload(narrator, _video(tmp_path / "reel.mp4", False))
    imported = narrator.client.post(
        f"/dub/import-srt/{job_id}", files={"file": ("script.txt", "Hola aldea.\n\nAdiós farola.".encode())},
        data={"script_lang": "es", "subtitles_in_target": "true"})
    assert imported.status_code == 200, imported.text
    segments = imported.json()["segments"]
    assert [s["text"] for s in segments] == ["Hola aldea.", "Adiós farola."]
    assert 0 < imported.json()["stats"]["script_seconds"] < 3

    asyncio.run(narrator.gen.dub_generate(job_id, DubRequest(
        segments=[{k: s[k] for k in ("start", "end", "text")} for s in segments],
        segment_ids=[str(s["id"]) for s in segments], language="Spanish", language_code="es", num_step=4,
        auto_fit_overflow=True)))  # What the app sends for a script.
    assert narrator.spoken == ["Hola aldea.", "Adiós farola."]

    exported = narrator.client.get(f"/dub/download/{job_id}", params={"burn_subs": True, "karaoke": True})
    assert exported.status_code == 200, exported.text
    out = tmp_path / "out.mp4"
    out.write_bytes(exported.content)
    streams = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", str(out)],
        check=True, capture_output=True).stdout)["streams"]
    # The stand-in silence is never offered as an "original" track.
    assert [s["codec_type"] for s in streams if s["codec_type"] == "audio"] == ["audio"]
    assert next((s["width"], s["height"]) for s in streams if s["codec_type"] == "video") == (108, 192)


@needs_ffmpeg
def test_a_script_without_words_is_refused(narrator, tmp_path):
    job_id = _upload(narrator, _video(tmp_path / "reel.mp4", False))
    response = narrator.client.post(f"/dub/import-srt/{job_id}", files={"file": ("script.txt", b" \n\n...")},
                                    data={"script_lang": "es"})
    assert response.status_code == 400
