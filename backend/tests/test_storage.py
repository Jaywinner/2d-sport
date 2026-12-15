"""Storage adapter behaviour, including path-traversal protection."""

from __future__ import annotations

import pytest


def test_local_storage_round_trip(env):
    from app.storage import get_storage

    storage = get_storage()
    info = storage.upload_bytes("episodes/e1/illustration/S01.png", b"png-bytes", "image/png")
    assert info.size == len(b"png-bytes")
    assert storage.exists("episodes/e1/illustration/S01.png")
    assert storage.download_bytes("episodes/e1/illustration/S01.png") == b"png-bytes"

    stat = storage.stat("episodes/e1/illustration/S01.png")
    assert stat is not None and stat.size == len(b"png-bytes")

    listed = [obj.key for obj in storage.list("episodes/e1/")]
    assert "episodes/e1/illustration/S01.png" in listed

    assert storage.delete("episodes/e1/illustration/S01.png") is True
    assert not storage.exists("episodes/e1/illustration/S01.png")
    # Deleting a missing object is not an error: cleanup must be retry safe.
    assert storage.delete("episodes/e1/illustration/S01.png") is False


def test_local_storage_upload_file(env, tmp_path):
    from app.storage import get_storage

    source = tmp_path / "clip.mp4"
    source.write_bytes(b"x" * 2048)
    storage = get_storage()
    info = storage.upload_file("episodes/e2/video/episode.mp4", str(source), "video/mp4")
    assert info.size == 2048

    target = tmp_path / "copy.mp4"
    storage.download_to_file("episodes/e2/video/episode.mp4", str(target))
    assert target.read_bytes() == source.read_bytes()


@pytest.mark.parametrize("key", ["../escape.txt", "episodes/../../escape.txt"])
def test_local_storage_rejects_path_traversal(env, key):
    from app.storage import StorageError, get_storage

    storage = get_storage()
    with pytest.raises(StorageError):
        storage.upload_bytes(key, b"nope")
    with pytest.raises(StorageError):
        storage.download_bytes(key)


def test_absolute_keys_stay_inside_the_storage_root(env):
    from app.storage import get_storage

    storage = get_storage()
    storage.upload_bytes("/etc/passwd", b"not really")
    assert (storage.root / "etc" / "passwd").exists()
    assert not __import__("pathlib").Path("/etc/passwd").read_bytes() == b"not really"


def test_signed_url_points_at_media_route(env):
    from app.storage import get_storage

    storage = get_storage()
    storage.upload_bytes("episodes/e3/video/episode.mp4", b"video", "video/mp4")
    url = storage.signed_url("episodes/e3/video/episode.mp4", expires_in=60)
    assert "/api/media/episodes/e3/video/episode.mp4" in url
    assert "sig=" in url


def test_storage_usage_accounting(env, db, episode_id):
    from app import assets

    assets.save_bytes(db, episode_id, "illustration", "S01.png", b"a" * 100, "image/png")
    assets.save_bytes(db, episode_id, "narration", "S01.mp3", b"b" * 50, "audio/mpeg")
    assert assets.episode_bytes(db, episode_id) == 150

    rows = assets.probe_assets(db, episode_id)
    assert len(rows) == 2
    # Re-uploading the same key must not create a duplicate object record.
    assets.save_bytes(db, episode_id, "narration", "S01.mp3", b"c" * 50, "audio/mpeg")
    assert len(assets.probe_assets(db, episode_id)) == 2
    assert assets.episode_bytes(db, episode_id) == 150
