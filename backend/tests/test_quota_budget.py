"""Daily budget and reply cache: the guards that stop a free tier being maxed out."""

from __future__ import annotations

import pytest

from app.providers.base import (
    GeneratedAudio,
    GeneratedImage,
    ImageProvider,
    ProviderBundle,
    TextProvider,
    TTSProvider,
    VisionProvider,
)
from app.providers.budgeted import budgeted_bundle
from app.quota import BudgetExhausted, Ledger, next_reset


class _CountingText(TextProvider):
    name = "counting-text"

    def __init__(self) -> None:
        self.calls = 0

    def generate_json(self, prompt, *, schema, system=None, model=None, max_output_tokens=None):
        self.calls += 1
        return {"answer": f"reply {self.calls}"}

    def generate_text(self, prompt, *, system=None, model=None, max_output_tokens=None):
        self.calls += 1
        return f"reply {self.calls}"


class _CountingVision(VisionProvider):
    name = "counting-vision"

    def __init__(self) -> None:
        self.calls = 0

    def inspect_image(self, image, *, mime_type, prompt, schema, system=None, model=None):
        self.calls += 1
        return {"score": 91, "call": self.calls}


class _CountingImage(ImageProvider):
    name = "counting-image"

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, prompt, *, aspect_ratio="16:9", reference_images=None,
                 negative_prompt=None, model=None, scene_meta=None):
        self.calls += 1
        return GeneratedImage(
            data=b"\xff\xd8\xff\xe0" + bytes([self.calls]), mime_type="image/jpeg",
            model="stub", provider=self.name, width=1024, height=1024,
        )


class _CountingTTS(TTSProvider):
    name = "counting-tts"

    def __init__(self) -> None:
        self.calls = 0

    def synthesize(self, text, *, voice=None, style=None, speed=1.0, model=None):
        self.calls += 1
        return GeneratedAudio(
            data=b"RIFF" + bytes([self.calls]), mime_type="audio/wav",
            model="stub", provider=self.name, voice=voice or "default",
        )


@pytest.fixture()
def counters():
    return {
        "text": _CountingText(),
        "vision": _CountingVision(),
        "image": _CountingImage(),
        "tts": _CountingTTS(),
    }


def _bundle(counters, conn, caps, episode_id="ep-test"):
    inner = ProviderBundle(
        mode="offline",
        text=counters["text"],
        vision=counters["vision"],
        image=counters["image"],
        tts=counters["tts"],
    )
    return budgeted_bundle(conn, inner, caps, episode_id=episode_id)


def test_identical_requests_are_served_from_the_cache(db):
    """A resumed or re-run episode must not pay twice for the same prompt."""
    counters = {}
    counters.update(
        text=_CountingText(), vision=_CountingVision(), image=_CountingImage(), tts=_CountingTTS()
    )
    bundle = _bundle(counters, db, {"text": 10, "vision": 10, "image": 10, "tts": 10})

    first = bundle.text.generate_json("research the pilot", schema={"type": "object"})
    second = bundle.text.generate_json("research the pilot", schema={"type": "object"})
    assert first == second
    assert counters["text"].calls == 1

    image_a = bundle.image.generate("a flat vector pitch", scene_meta={"scene_id": "S01", "attempt": 1})
    image_b = bundle.image.generate("a flat vector pitch", scene_meta={"scene_id": "S01", "attempt": 1})
    assert image_a.data == image_b.data
    assert counters["image"].calls == 1

    audio_a = bundle.tts.synthesize("narration line", voice="Puck")
    audio_b = bundle.tts.synthesize("narration line", voice="Puck")
    assert audio_a.data == audio_b.data
    assert counters["tts"].calls == 1


def test_a_different_prompt_is_a_different_request(db):
    counters = {
        "text": _CountingText(), "vision": _CountingVision(),
        "image": _CountingImage(), "tts": _CountingTTS(),
    }
    bundle = _bundle(counters, db, {"text": 10, "vision": 10, "image": 10, "tts": 10})
    bundle.text.generate_json("one topic", schema={"type": "object"})
    bundle.text.generate_json("another topic", schema={"type": "object"})
    assert counters["text"].calls == 2


def test_cached_image_bytes_never_land_in_sqlite(db):
    """The metadata database must not become a media library."""
    counters = {
        "text": _CountingText(), "vision": _CountingVision(),
        "image": _CountingImage(), "tts": _CountingTTS(),
    }
    bundle = _bundle(counters, db, {"text": 10, "vision": 10, "image": 10, "tts": 10})
    bundle.image.generate("pitch", scene_meta={"scene_id": "S01", "attempt": 1})

    payloads = [row["payload"] for row in db.execute("SELECT payload FROM ai_cache")]
    assert payloads, "the reply should be cached"
    assert all("data_hex" not in payload for payload in payloads)
    assert all(len(payload) < 400 for payload in payloads)
    assert any("storage_key" in payload for payload in payloads)


def test_a_spent_budget_is_refused_before_the_vendor_is_called(db):
    counters = {
        "text": _CountingText(), "vision": _CountingVision(),
        "image": _CountingImage(), "tts": _CountingTTS(),
    }
    bundle = _bundle(counters, db, {"text": 10, "vision": 10, "image": 2, "tts": 10})

    bundle.image.generate("first", scene_meta={"scene_id": "S01", "attempt": 1})
    bundle.image.generate("second", scene_meta={"scene_id": "S02", "attempt": 1})
    with pytest.raises(BudgetExhausted) as failure:
        bundle.image.generate("third", scene_meta={"scene_id": "S03", "attempt": 1})

    assert counters["image"].calls == 2, "the third call must never reach the provider"
    assert failure.value.resume_at > next_reset().replace(year=2000)


def test_ledger_counts_per_day_and_cap_of_zero_disables_it(db):
    ledger = Ledger(db, {"image": 2})
    ledger.record("image", provider="p", model="m")
    ledger.record("image", provider="p", model="m")
    assert ledger.spent("image") == 2
    ledger.check("image", units=0)
    with pytest.raises(BudgetExhausted):
        ledger.check("image")

    unlimited = Ledger(db, {"image": 0})
    unlimited.check("image", units=1000)


def test_deferred_job_is_not_claimed_until_its_resume_time(db, episode_id):
    """A job parked on a quota must sit still, then run without losing its work."""
    from app import jobs

    job_id = jobs.episode_jobs(db, episode_id)[0]["id"]
    jobs.defer_job(db, job_id, "2999-01-01T00:00:00+00:00", "budget")
    db.commit()
    assert db.execute("SELECT status, run_after FROM jobs WHERE id=?", (job_id,)).fetchone()["run_after"]
    assert jobs.claim_next_job(db) is None

    db.execute("UPDATE jobs SET run_after=NULL WHERE id=?", (job_id,))
    db.commit()
    claimed = jobs.claim_next_job(db)
    assert claimed is not None and claimed["id"] == job_id
