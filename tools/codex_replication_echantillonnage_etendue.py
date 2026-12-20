"""Réplication historique avec un budget de lecture de 128 Mio par journal."""
from pathlib import Path

import codex_replication_echantillonnage as replication

replication.TAILLE_MAX = 128 * 1024 * 1024
_sources = replication.sources


def sources() -> dict[str, str]:
    return {**_sources(), Path(__file__).name: replication.empreinte(Path(__file__))}


replication.sources = sources


if __name__ == "__main__":
    replication.main()
