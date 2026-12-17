

def test_takes_batch_scenes_under_the_character_budget():
    """Gemini TTS allows ten requests a day; one request per scene spends them all."""
    from app.pipeline.narration import _batches

    class Scene:
        def __init__(self, index, length):
            self.scene_id = f"S{index:02d}"
            self.narration = "x" * length

    scenes = [Scene(1, 300), Scene(2, 300), Scene(3, 300), Scene(4, 100)]
    grouped = [[scene.scene_id for scene in batch] for batch in _batches(scenes, 700)]
    assert grouped == [["S01", "S02"], ["S03", "S04"]]


def test_cut_points_use_pauses_and_cover_the_whole_take():
    """Scene windows must tile the take: no gap, no overlap, nothing lost."""
    from app.pipeline.narration import _cut_points

    class Scene:
        def __init__(self, index):
            self.scene_id = f"S{index:02d}"
            self.narration = "x" * 100

    scenes = [Scene(1), Scene(2), Scene(3)]
    windows = _cut_points(scenes, [(4.0, 4.6), (9.0, 9.5)], 14.0)
    assert len(windows) == 3
    assert windows[0][0] == 0.0
    assert round(windows[-1][0] + windows[-1][1], 3) == 14.0
    for earlier, later in zip(windows, windows[1:]):
        assert round(earlier[0] + earlier[1], 3) == round(later[0], 3)

    # A take with no detectable pause still has to produce one window per scene.
    even = _cut_points(scenes, [], 15.0)
    assert [round(start, 2) for start, _ in even] == [0.0, 5.0, 10.0]
