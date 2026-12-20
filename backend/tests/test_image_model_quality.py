"""The models that draw a composed 16:9 frame, and briefs that carry no brand marks.

Early episodes were drawn by flux-1-schnell: square, four steps, washed out, and
happy to invent a club crest with a misspelt name under it. These tests pin the
request shape for the families that draw widescreen properly, and pin the brief
rewriting that keeps a trademark out of the prompt in the first place.
"""

from __future__ import annotations

import base64
import json

import httpx

from app.art import build_illustration_prompt, inspection_prompt, strip_brand_marks
from app.providers.cloudflare import CloudflareImageProvider, _size_for, _steps_for
from app.settings import CloudflareImageConfig


def _config(model: str) -> CloudflareImageConfig:
    return CloudflareImageConfig(
        account_id="a" * 32,
        api_token="cfut_" + "x" * 40,
        model=model,
        base_url="https://api.cloudflare.com/client/v4",
        steps=4,
        timeout=30.0,
    )


def _capture(seen: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        png = b"\x89PNG\r\n\x1a\n" + b"0" * 32
        return httpx.Response(
            200, json={"success": True, "result": {"image": base64.b64encode(png).decode()}}
        )

    return handler


def test_a_wide_family_is_asked_for_a_wide_frame():
    assert _size_for("16:9", "@cf/black-forest-labs/flux-2-klein-9b") == (1280, 720)
    assert _size_for("16:9", "@cf/leonardo/phoenix-1.0") == (1280, 720)
    # square-only families still get the old size; the renderer crops those
    assert _size_for("16:9", "@cf/black-forest-labs/flux-1-schnell") == (1024, 576)


def test_shorts_stay_portrait_for_a_future_platform_cut():
    assert _size_for("9:16", "@cf/black-forest-labs/flux-2-dev") == (720, 1280)


def test_each_family_gets_the_step_count_it_was_trained_for():
    assert _steps_for("@cf/black-forest-labs/flux-1-schnell", 4) == 4
    assert _steps_for("@cf/black-forest-labs/flux-2-klein-9b", 4) >= 20
    assert _steps_for("@cf/leonardo/phoenix-1.0", 4) >= 20
    # an operator who asks for more still gets more
    assert _steps_for("@cf/black-forest-labs/flux-1-schnell", 8) == 8


def test_flux_two_is_sent_as_multipart_with_a_size():
    seen: list[httpx.Request] = []
    provider = CloudflareImageProvider(
        _config("@cf/black-forest-labs/flux-2-klein-9b"),
        client=httpx.Client(transport=httpx.MockTransport(_capture(seen))),
    )
    image = provider.generate("a flat vector stadium", aspect_ratio="16:9")
    assert image.data.startswith(b"\x89PNG")
    # With no reference image there is nothing to upload, so the fields go as a
    # form body; Workers AI accepts either encoding. What matters is the size.
    body = seen[0].content.decode("latin-1")
    assert "prompt=" in body
    assert "width=1280" in body and "height=720" in body


def test_leonardo_is_sent_as_json_with_a_size():
    seen: list[httpx.Request] = []
    provider = CloudflareImageProvider(
        _config("@cf/leonardo/phoenix-1.0"),
        client=httpx.Client(transport=httpx.MockTransport(_capture(seen))),
    )
    provider.generate("a flat vector stadium", aspect_ratio="16:9")
    payload = json.loads(seen[0].content)
    assert payload["width"] == 1280 and payload["height"] == 720
    assert payload["num_steps"] >= 20


def test_a_logo_request_never_reaches_the_image_model():
    prompt = build_illustration_prompt(
        {
            "scene_id": "S01",
            "background": "office",
            "illustration_prompt": "A tablet showing the Clearlake Capital logo in an office.",
            "visual_description": "An executive reads a takeover statement.",
        }
    )
    assert "Clearlake" not in prompt
    assert "logo in an office" not in prompt
    # the style clause still forbids lettering; what must not survive is the request
    assert "no logos" in prompt.lower()
    assert "An executive reads a takeover statement" in prompt


def test_brand_marks_are_removed_whole_so_the_sentence_still_reads():
    # the clause goes, not just the noun: splicing a substitute in produced
    # "a close-up a plain surface" and the model illustrated the nonsense
    assert strip_brand_marks("A close-up of the Chelsea badge, shadowed.") == ""
    assert (
        strip_brand_marks("Pochettino stands on the touchline, looking at the club crest.")
        == "Pochettino stands on the touchline"
    )
    # a request for lettering is a request the illustrator cannot honour
    assert strip_brand_marks("A banner, the words 'New Era' across it.") == "A banner"
    # an ordinary brief is left alone
    assert strip_brand_marks("Pochettino watches from the touchline.") == (
        "Pochettino watches from the touchline."
    )


def test_a_scene_whose_brief_was_only_a_crest_falls_back_to_its_shot():
    from app.art import sanitise_scene

    scene = sanitise_scene(
        {
            "scene_id": "S02",
            "title": "Ownership",
            "background": "pitch",
            "illustration_prompt": "A close-up of the Chelsea badge. The words 'New Ownership' appear.",
            "visual_description": "a close-up of the badge",
        }
    )
    assert "badge" not in scene["illustration_prompt"].lower()
    assert "Chelsea" not in scene["illustration_prompt"]
    assert scene["illustration_prompt"]


def test_the_shot_follows_the_subject_when_the_brief_contradicts_it():
    from app.art import resolve_shot

    # named "pitch" but the sentence is about a manager on the touchline
    scene = {
        "background": "pitch",
        "illustration_prompt": "The whole pitch from above with both teams in formation. "
        "Mauricio Pochettino stands on the touchline, clipboard in hand.",
        "visual_description": "a touchline shot with Mauricio Pochettino",
    }
    assert resolve_shot(scene) == "touchline"
    prompt = build_illustration_prompt(scene)
    assert "touchline" in prompt.lower()
    assert "both teams in formation" not in prompt.lower()


def test_the_inspector_treats_a_crest_as_fatal():
    brief = inspection_prompt(
        {"scene_id": "S01", "title": "Ownership", "background": "office",
         "visual_description": "an executive at a desk"}
    )
    assert "critical defect" in brief
    assert "cannot license it" in brief
    assert "Never treat a crest as an incidental smudge" in brief


def test_a_diagram_is_asked_for_blank_labels_not_lettering():
    """A diffusion model's spelling is not usable; the renderer sets the labels."""
    prompt = build_illustration_prompt(
        {
            "scene_id": "S05",
            "background": "pitch",
            "illustration_prompt": "A tactical diagram of the left channel.",
            "tactical_diagram": {"type": "movement arrows", "labels": ["Mudryk", "Kanté"]},
        }
    )
    assert "Mudryk" not in prompt
    assert "Kanté" not in prompt
    assert "blank" in prompt.lower()
    assert "label chips" not in prompt.lower()


def test_reuse_only_returns_art_drawn_from_the_same_brief(db, episode_id):
    """A repaired brief must not be served the artwork made from the broken one."""
    from app.pipeline.context import StageContext
    from app.pipeline.illustrations import approved_illustration
    from app.providers import get_providers
    from app.settings import get_settings

    conn = db
    conn.execute(
        "INSERT INTO illustrations (id, episode_id, scene_id, attempt, status, score, "
        "prompt, storage_key, created_at, correction_round) VALUES "
        "('i1',?,'S01',1,'APPROVED',94.0,'old broken brief','k1','2026-01-01',0)",
        (episode_id,),
    )
    ctx = StageContext(
        conn=conn,
        episode_id=episode_id,
        job_id="job-test",
        settings=get_settings(),
        providers=get_providers(),
    )

    assert approved_illustration(ctx, "S01", "old broken brief")["id"] == "i1"
    assert approved_illustration(ctx, "S01", "the repaired brief") is None


def test_the_ink_style_asks_for_linework_not_a_colour_grade():
    """The reference look is engraving, so the brief must ask for drawing."""
    from app.art import build_illustration_prompt, style_clause

    scene = {"scene_id": "S01", "visual_description": "A pylon against a grey sky"}
    ink = build_illustration_prompt(scene, style="ink")
    flat = build_illustration_prompt(scene, style="editorial")

    assert "hatching" in ink and "linework" in ink
    assert "Flat vector" not in ink
    assert "Flat vector" in flat and "hatching" not in flat
    assert style_clause("ink") is not style_clause("editorial")


def test_the_ink_plate_prints_on_paper_with_one_red_accent():
    from app import vector_studio

    scene = {
        "scene_id": "S01",
        "title": "New Leadership",
        "visual_description": "A manager in a long coat under floodlights",
        "background": "touchline",
    }
    ink = vector_studio.render_scene(scene, seed=1, style="ink")

    import io

    from PIL import Image

    img = Image.open(io.BytesIO(ink)).convert("RGB")
    pixels = list(img.resize((240, 135)).getdata())

    red = sum(1 for r, g, b in pixels if r > 120 and g < 90 and b < 90)
    neutral = sum(1 for r, g, b in pixels if max(r, g, b) - min(r, g, b) < 26)
    bright = sum(1 for r, g, b in pixels if r > 195)

    assert red > 0, "the accent colour is what makes it a two-colour print"
    assert red < len(pixels) * 0.15, "the accent is used sparingly, not flooded"
    assert neutral > len(pixels) * 0.8, "everything else prints as ink or paper"
    assert bright > len(pixels) * 0.02, "paper has to show through the ink"
