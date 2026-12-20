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
    assert "showing a blank screen" in prompt.lower()
    # the style clause still forbids lettering; what must not survive is the request
    assert "no logos" in prompt.lower()


def test_brand_marks_are_rewritten_to_the_object_that_carries_them():
    assert "blank screen" in strip_brand_marks("A tablet showing the Chelsea crest.")
    assert "plain shirt" in strip_brand_marks("The club badge on a blue shirt.")
    assert "plain page" in strip_brand_marks("A newspaper headline about the sale.")
    # an ordinary brief is left alone
    assert strip_brand_marks("Pochettino watches from the touchline.") == (
        "Pochettino watches from the touchline."
    )


def test_the_inspector_treats_a_crest_as_fatal():
    brief = inspection_prompt(
        {"scene_id": "S01", "title": "Ownership", "background": "office",
         "visual_description": "an executive at a desk"}
    )
    assert "critical defect" in brief
    assert "cannot license it" in brief
    assert "Never treat a crest as an incidental smudge" in brief
