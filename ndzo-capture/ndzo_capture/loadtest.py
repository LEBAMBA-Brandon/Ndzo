"""Test de charge : simule le public (des centaines de téléphones).

Lance ce script pendant que ndzo-capture envoie du son à la même salle :
    ndzo-loadtest --url ws://localhost:8000 --listeners 500 --seconds 60

Mesure principale : l'écart entre le premier et le dernier téléphone qui
reçoit la même phrase. Il ne dépend pas de l'horloge du serveur, donc il reste
juste même si le script tourne sur une autre machine.
"""

import argparse
import asyncio
import json
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Results:
    connected: int = 0
    refused: int = 0
    dropped: int = 0
    # (id de la phrase, version finale) -> heures d'arrivée sur les téléphones
    arrivals: dict[tuple[int, bool], list[float]] = field(default_factory=lambda: defaultdict(list))


def percentile(values: list[float], percent: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * percent / 100))]


def summarize(results: Results) -> dict[str, float]:
    """Écarts en ms et part des messages reçus par tous les téléphones."""
    spreads = [(max(t) - min(t)) * 1000 for t in results.arrivals.values()]
    received = sum(len(t) for t in results.arrivals.values())
    expected = len(results.arrivals) * results.connected
    return {
        "messages": len(results.arrivals),
        "delivery_percent": 100 * received / expected if expected else 0.0,
        "spread_median_ms": percentile(spreads, 50) if spreads else 0.0,
        "spread_max_ms": max(spreads) if spreads else 0.0,
    }


async def phone(url: str, start: asyncio.Event, stop: asyncio.Event, results: Results) -> None:
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed, InvalidHandshake

    async def receive(ws: Any) -> None:
        async for raw in ws:
            now = time.monotonic()
            msg = json.loads(raw)
            # Avant le départ, ce n'est que l'historique : on ne le compte pas.
            if msg.get("type") == "caption" and start.is_set():
                results.arrivals[(msg["id"], msg["final"])].append(now)

    try:
        async with connect(url, open_timeout=30) as ws:
            results.connected += 1
            receiver = asyncio.create_task(receive(ws))
            stopper = asyncio.create_task(stop.wait())
            await asyncio.wait({receiver, stopper}, return_when=asyncio.FIRST_COMPLETED)
            if not stop.is_set():
                results.dropped += 1
            stopper.cancel()
            receiver.cancel()
            await asyncio.gather(receiver, stopper, return_exceptions=True)
    except (OSError, InvalidHandshake, ConnectionClosed, TimeoutError):
        results.refused += 1


async def run_test(url: str, room: str, listeners: int, seconds: float) -> Results:
    results = Results()
    start, stop = asyncio.Event(), asyncio.Event()
    target = f"{url.rstrip('/')}/ws/listen/{room}"
    phones = []
    for index in range(listeners):
        phones.append(asyncio.create_task(phone(target, start, stop, results)))
        if index % 50 == 49:
            await asyncio.sleep(0.2)  # le public n'arrive pas à la même milliseconde
    deadline = time.monotonic() + 60
    while results.connected + results.refused < listeners and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
    print(f"{results.connected}/{listeners} téléphones connectés, mesure pendant {seconds:.0f} s…")
    start.set()
    await asyncio.sleep(seconds)
    stop.set()
    await asyncio.gather(*phones)
    return results


def run() -> None:
    parser = argparse.ArgumentParser(prog="ndzo-loadtest", description="Simule le public Ndzo.")
    parser.add_argument("--url", required=True, help="ws://hôte:port ou wss://domaine")
    parser.add_argument("--room", default="ndzo")
    parser.add_argument("--listeners", type=int, default=300)
    parser.add_argument("--seconds", type=float, default=60)
    args = parser.parse_args()

    results = asyncio.run(run_test(args.url, args.room, args.listeners, args.seconds))
    summary = summarize(results)
    print(
        f"Connectés : {results.connected}  Refusés : {results.refused}  Perdus : {results.dropped}"
    )
    if not summary["messages"]:
        sys.exit("Aucune phrase reçue : lance ndzo-capture en même temps.")
    print(f"Messages : {summary['messages']:.0f}, reçus à {summary['delivery_percent']:.1f} %")
    print(
        "Écart entre le premier et le dernier téléphone : "
        f"{summary['spread_median_ms']:.0f} ms (médiane), {summary['spread_max_ms']:.0f} ms (pire)"
    )


if __name__ == "__main__":
    run()
