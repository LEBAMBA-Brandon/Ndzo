import asyncio

from app.broadcast.backlog import Backlog
from app.pipeline.translate import split_sentences

SECOND = 32000


def test_pending_sentences_are_merged_up_to_the_limit() -> None:
    async def scenario() -> list[bytes]:
        backlog = Backlog(max_pending=6)
        for mark in b"abcd":
            assert not backlog.put(bytes([mark]) * 5 * SECOND)
        backlog.close()
        batches = []
        while (item := await backlog.take()) is not None:
            batches.append(item.audio)
        return batches

    batches = asyncio.run(scenario())
    # Deux phrases de 5 s par calcul (12 s au plus), dans l'ordre, sans perte.
    assert [len(b) // SECOND for b in batches] == [10, 10]
    assert b"".join(batches) == b"".join(bytes([m]) * 5 * SECOND for m in b"abcd")


def test_oldest_sentence_is_dropped_when_full() -> None:
    async def scenario() -> tuple[list[bool], bytes]:
        backlog = Backlog(max_pending=2)
        dropped = [backlog.put(s) for s in (b"a", b"b", b"c")]
        item = await backlog.take()
        assert item is not None
        return dropped, item.audio

    assert asyncio.run(scenario()) == ([False, False, True], b"bc")


def test_take_waits_for_a_sentence() -> None:
    async def scenario() -> bytes:
        backlog = Backlog(max_pending=2)
        waiting = asyncio.create_task(backlog.take())
        await asyncio.sleep(0)
        backlog.put(b"a")
        item = await asyncio.wait_for(waiting, timeout=1)
        assert item is not None
        return item.audio

    assert asyncio.run(scenario()) == b"a"


def test_split_sentences_keeps_titles_and_numbers() -> None:
    text = "Thank you, Mr. Obame. It grew by 3.5 percent! Are you ready? yes."
    assert split_sentences(text) == [
        "Thank you, Mr. Obame.",
        "It grew by 3.5 percent!",
        "Are you ready? yes.",
    ]


def test_preview_waits_for_finished_sentences() -> None:
    async def scenario() -> list[tuple[bytes, bool]]:
        backlog = Backlog(max_pending=6)
        backlog.put(b"a" * SECOND)
        backlog.offer_preview(b"b" * SECOND)
        jobs = [await backlog.take(), await backlog.take()]
        backlog.offer_preview(b"b" * (SECOND + 100))  # presque rien de nouveau
        backlog.offer_preview(b"b" * 2 * SECOND)
        backlog.put(b"b" * 3 * SECOND)  # phrase finie : l'aperçu est abandonné
        jobs.append(await backlog.take())
        backlog.close()
        assert await backlog.take() is None
        return [(j.audio, j.final) for j in jobs if j is not None]

    assert asyncio.run(scenario()) == [
        (b"a" * SECOND, True),
        (b"b" * SECOND, False),
        (b"b" * 3 * SECOND, True),
    ]
