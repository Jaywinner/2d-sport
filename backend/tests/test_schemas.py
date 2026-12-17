

def test_storyboard_text_fields_accept_structured_replies():
    """Models answer "on_screen_text" with an object even when the schema says string.

    Two live runs failed validation on exactly that, so the fields flatten instead:
    the storyboard is a production document, and losing a whole storyboard over a
    heading/subtext pair is the wrong trade.
    """
    from app.schemas import StoryboardScene

    scene = StoryboardScene.model_validate(
        {
            "scene_id": "S01",
            "title": {"heading": "POSSESSION", "subtext": "a weapon"},
            "narration": "x" * 20,
            "duration_sec": 10,
            "visual_description": "d",
            "illustration_prompt": "p",
            "on_screen_text": {"heading": "POSITIONAL PLAY", "subtext": "Juego de Posición"},
            "audio": {"sfx": "low ambient", "music": "warm piano"},
        }
    )
    assert scene.title == "POSSESSION · a weapon"
    assert scene.on_screen_text == "POSITIONAL PLAY · Juego de Posición"
    assert scene.audio == "sfx: low ambient · music: warm piano"
