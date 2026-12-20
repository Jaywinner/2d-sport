

def test_a_long_scene_is_cut_into_beats_instead_of_holding_one_frame():
    """S04 held a single Pochettino frame for 35 seconds and read as a slideshow."""
    from app.pipeline.render import _beats_for, _camera_for

    assert _beats_for(6.0) == 1
    assert _camera_for("slow_push_in", 6.0) == "slow_push_in"
    assert _beats_for(35.5) == 3
    assert _camera_for("slow_push_in", 35.5) == "multi_shot"
    assert _beats_for(120.0) == 4
