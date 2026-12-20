"""Topic de-duplication: what counts as a lock, and what does not.

The guard exists to stop a double tap starting two productions of the same story.
A rejected episode is not that: it is finished work the operator turned down, and
locking the topic afterwards leaves no way to try the story again.
"""

from __future__ import annotations

from tests.test_api import AUTH, _create


def test_a_rejected_episode_does_not_lock_the_topic(env, client, db):
    first = _create(client, topic="A club in crisis").json()["id"]
    rejected = client.post(
        f"/api/episodes/{first}/reject", json={"note": "visuals rejected"}, headers=AUTH
    )
    assert rejected.status_code == 200

    second = _create(client, topic="A club in crisis")
    assert second.status_code == 201
    assert second.json()["id"] != first


def test_a_paused_episode_still_locks_its_topic(env, client, db):
    first = _create(client, topic="A paused story").json()["id"]
    db.execute("UPDATE episodes SET status='BLOCKED' WHERE id=?", (first,))
    db.commit()

    again = _create(client, topic="A paused story")
    assert again.status_code == 409
    assert first in again.json()["detail"]
