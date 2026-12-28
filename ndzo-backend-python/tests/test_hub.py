import asyncio
import json

from app.broadcast.hub import CLOSE, Hub, Room


def _room(queue_size: int = 10, history: int = 3) -> Room:
    return Room("ndzo", "en", "fr", history_size=history, queue_size=queue_size)


def _drain(room: Room, listener_queue: asyncio.Queue[str | None]) -> list[dict]:
    out = []
    while not listener_queue.empty():
        item = listener_queue.get_nowait()
        out.append({"close": True} if item is CLOSE else json.loads(item))
    return out


def test_listener_gets_hello_then_two_step_caption() -> None:
    room = _room()
    listener = room.subscribe()
    cid = room.new_caption_id()
    room.publish_caption(cid, "Good morning", None)
    room.publish_caption(cid, "Good morning", "Bonjour", latency_ms=1200)
    msgs = _drain(room, listener.queue)
    assert msgs[0]["type"] == "hello" and msgs[0]["live"] is False
    assert [m["dst"] for m in msgs[1:]] == [None, "Bonjour"]
    assert msgs[2]["final"] is True and msgs[2]["latency_ms"] == 1200


def test_late_listener_receives_bounded_history() -> None:
    room = _room(history=3)
    for i in range(5):
        room.publish_caption(room.new_caption_id(), f"s{i}", f"d{i}")
    msgs = _drain(room, room.subscribe().queue)
    assert [m["src"] for m in msgs[1:]] == ["s2", "s3", "s4"]


def test_updated_caption_is_not_duplicated_in_history() -> None:
    room = _room()
    cid = room.new_caption_id()
    room.publish_caption(cid, "Hi", None)
    room.publish_caption(cid, "Hi", "Salut")
    assert len(room.history) == 1


def test_slow_listener_is_dropped_without_blocking_others() -> None:
    room = _room(queue_size=3)
    slow = room.subscribe()  # ne lit jamais
    for i in range(5):
        room.publish_caption(room.new_caption_id(), f"s{i}", None)
    fast = room.subscribe()
    assert slow not in room.listeners and fast in room.listeners
    assert _drain(room, slow.queue) == [{"close": True}]
    assert room.stats()["dropped_listeners"] == 1


def test_newest_source_replaces_previous_one() -> None:
    room = _room()
    listener = room.subscribe()
    first = room.attach_source()
    second = room.attach_source()
    assert not room.is_current_source(first)
    room.detach_source(first)  # l'ancienne part : la salle reste en direct
    assert room.source_connected
    room.detach_source(second)
    assert not room.source_connected
    statuses = [m["live"] for m in _drain(room, listener.queue) if m["type"] == "status"]
    assert statuses == [True, True, False]


def test_hub_capacity_and_unknown_room() -> None:
    hub = Hub({"ndzo"}, "en", "fr", history_size=5, queue_size=5, max_listeners=1)
    assert hub.get("autre") is None
    room = hub.get("ndzo")
    assert room is not None and hub.has_capacity()
    room.subscribe()
    assert not hub.has_capacity()
