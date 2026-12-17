

def test_illustration_prompt_leads_with_the_subject():
    """Diffusion models weight the opening words; the style block must not lead.

    Every scene came back as a generic football pitch because the prompt opened with
    two paragraphs of art direction, so a trophy room was drawn as a pitch.
    """
    from app.art import build_illustration_prompt

    scene = {
        "scene_id": "S02",
        "title": "The Trophy Room",
        "background": "trophy room",
        "visual_description": "Three stylised trophies against deep navy",
        "illustration_prompt": "three stylised football trophies on plinths",
    }
    prompt = build_illustration_prompt(scene)
    assert prompt.startswith("three stylised football trophies")
    assert "no text" in prompt.lower()
    assert len(prompt) < 2048
