"""Phrases coupées par une hésitation de l'orateur.

Une pause au milieu d'une phrase donne deux morceaux. Traduits séparément, ils
perdent leur sens : « They ended up » / « being rich » devient « Ils ont fini. »
/ « être riches ». On les réunit donc avant de traduire.
"""

from app.pipeline.translate import split_sentences

MAX_OPEN_CHARS = 160  # au-delà, compléter donnerait un sous-titre trop long
# Mots courants dont la majuscule ne vient que du début de morceau. Les autres
# (noms propres, « I ») gardent la leur.
_COMMON = frozenset(
    "a an and are as at but by for from he how if in is it my of on or our she so that the "
    "their there these they this those to was we were what when where which who why with "
    "you your because".split()
)
_ELLIPSIS = ("...", "…")


def is_unfinished(text: str) -> bool:
    """Vrai si la phrase semble attendre une suite."""
    text = text.strip()
    if not text:
        return False
    return text.endswith(_ELLIPSIS) or text[-1] not in ".!?\"'"


def split_tail(text: str) -> tuple[str, str]:
    """Sépare les phrases terminées de la dernière, inachevée."""
    *done, tail = split_sentences(text)
    return " ".join(done), tail


def join_text(start: str, rest: str) -> str:
    """Réunit deux morceaux : « an honor to... » + « to ask you » donne
    « an honor to ask you »."""
    start = start.strip()
    for mark in _ELLIPSIS:
        start = start.removesuffix(mark)
    head, tail = start.split(), rest.split()
    if head and tail and head[-1].lower() == tail[0].lower():
        tail = tail[1:]  # mot répété en reprenant la parole
    if head and tail and tail[0].split("'")[0].lower() in _COMMON:
        tail[0] = tail[0][0].lower() + tail[0][1:]
    return " ".join(head + tail)
