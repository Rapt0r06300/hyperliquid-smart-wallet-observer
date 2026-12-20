"""L'ANCIEN code du lecteur des téléchargements (`_fills_du_jour`, `_receptions`, `lignes_fills` du 15/12/2026, avant
les tâches A et B de Grok Bot), recopié TEL QUEL. Référence figée : `test_fills_rapides_identiques.py` exige que le
lecteur actuel rende exactement la même chose. Le réseau est remplacé par des tables en mémoire (`tables`).
Copie vérifiée identique (arbre syntaxique) au code du dépôt le 15/12/2026 à 19:27. Ne pas modifier."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL

SQD = Path("runtime") / "history" / "telechargements" / "sqd_fills" / "comptes_du_labo"
HEURE_MS = 3_600_000
BORD_D_HEURE_MS = 60_000


def _jour(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).strftime("%Y-%m-%d")


def _heure(ms: int) -> int:
    return ms // HEURE_MS


class Ancien:
    def __init__(self, racine, vaults, tables=None):
        self.racine, self.vaults, self.tables = Path(racine), {v.lower() for v in vaults}, tables or {}
        self.paralleles, self.progres, self._dit_a, self._empreintes = 1, None, 0.0, {}
        self.audit = {"jours_sans_fills": [], "fills": {}, "fills_ecartes_par_coin": {}, "fills_ecartes_par_vault": {},
                      "fills_rendus_par_coin": {}, "fills_rendus": 0, "fichiers_demandes": []}

    def precharger(self, demandes, *, etape):
        list(demandes)

    def _dire(self, *a, **k):
        pass

    def fichier(self, type_, heure, symbole):
        self.audit["fichiers_demandes"].append((type_, heure, symbole))
        return self.tables.get((heure, symbole))

    def _fills_du_jour(self, jour: str, debut_ms: int, fin_ms: int) -> list[dict[str, Any]]:
        chemin = self.racine / SQD / f"{jour}.parquet"
        if not chemin.is_file():
            self.audit["jours_sans_fills"].append(jour)
            return []
        # Seuls les groupes de lignes de la fenêtre sont lus (un jour SQD pèse ~470 Mo, groupes de ~40 min) ; le
        # filtre exact sur l'instant suit plus bas, donc l'élagage ne change rien au résultat.
        # Le statut seul ne prouve pas que le fichier présent est celui qui a été validé.
        try:
            manifeste = json.loads((chemin.parent.parent / "MANIFESTE.json").read_text(encoding="utf-8"))
            preuve = manifeste["fichiers"][f"comptes_du_labo/{jour}.parquet"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"Manifeste SQD absent ou invalide pour {jour}") from exc
        if (not isinstance(preuve, dict) or preuve.get("statut") != "EXTERNAL_VALIDATED"
                or type(preuve.get("octets")) is not int):
            raise ValueError(f"Taille ou statut SQD non validé pour {jour}")
        # Le hachage et la lecture utilisent le même fichier ouvert, même si le chemin est remplacé.
        with chemin.open("rb") as flux:
            if os.fstat(flux.fileno()).st_size != preuve["octets"]:
                raise ValueError(f"Taille SQD différente du manifeste pour {jour}")
            digest = hashlib.file_digest(flux, "sha256").hexdigest()
            if digest != preuve.get("sha256"):
                raise ValueError(f"Empreinte SQD différente du manifeste pour {jour}")
            self._empreintes[f"sqd/{jour}.parquet"] = digest
            flux.seek(0)
            typ = pq.read_schema(flux).field("time").type
            flux.seek(0)
            t = pq.read_table(flux, filters=[("time", ">=", pa.scalar(debut_ms, typ)),
                                             ("time", "<=", pa.scalar(fin_ms, typ))])
        if not self.vaults or not t.num_rows:
            return []
        garde = pc.is_in(pc.utf8_lower(t.column("user")), value_set=pa.array(sorted(self.vaults)))
        t = t.filter(garde)
        ms = pc.cast(t.column("time"), pa.int64())
        t = t.filter(pc.and_(pc.greater_equal(ms, debut_ms), pc.less_equal(ms, fin_ms)))
        return t.to_pylist()

    def _receptions(self, fills: Sequence[Mapping[str, Any]]) -> dict[int, tuple[str, int, int]]:
        voulues: set[tuple[str, int]] = set()
        for f in fills:
            coin, ts = str(f.get("coin") or ""), TL._ms(f.get("time"))
            if not coin or "@" in coin or ts is None:
                continue
            voulues.add((coin, _heure(ts)))
            if ts >= (_heure(ts) + 1) * HEURE_MS - BORD_D_HEURE_MS:
                voulues.add((coin, _heure(ts) + 1))
        trades: dict[int, tuple[str, int, int]] = {}
        ordre = sorted(voulues, key=lambda x: (x[1], x[0]))
        self.precharger((("trades", heure, coin) for coin, heure in ordre), etape="trades")
        debut = time.monotonic()
        for rang, (coin, heure) in enumerate(ordre, start=1):
            t = self.fichier("trades", heure, coin)
            if self.paralleles <= 1:
                self._dire("trades", rang, len(ordre), debut, force=rang == len(ordre))
            if t is None:
                continue
            # Un cache ou un fichier distant mal étiqueté ne prouve aucune réception de ce symbole.
            symboles = pc.unique(t.column("symbol")).to_pylist()
            if any(not isinstance(s, str) or s.casefold() != coin.casefold() for s in symboles):
                raise ValueError(f"Fichier de trades : symbole incompatible avec {coin!r}")
            for tid, evt, recu in zip(t.column("trade_id").to_pylist(), t.column("event_time").to_pylist(),  # noqa: B905 - colonnes d'une même table
                                      t.column("received_time").to_pylist()):
                ancien = trades.get(tid)
                if ancien is None or recu < ancien[2]:
                    trades[tid] = (coin, evt, recu)
        return trades

    def lignes_fills(self, debut_ms: int, fin_ms: int) -> Iterator[dict[str, Any]]:
        """Les fills des leaders de [debut_ms, fin_ms] (bornes incluses), au format `fills_forward`, triés."""
        fills: list[dict[str, Any]] = []
        jour = _jour(debut_ms)
        while jour <= _jour(fin_ms):
            fills.extend(self._fills_du_jour(jour, debut_ms, fin_ms))
            jour = (dt.date.fromisoformat(jour) + dt.timedelta(days=1)).isoformat()
        trades = self._receptions(fills)
        rendus = []
        for f in fills:
            ligne, motif = TL.ligne_de_fill(f, trades)
            coin = str(f.get("coin") or "?")
            if ligne is None:
                self.audit["fills"][motif] = self.audit["fills"].get(motif, 0) + 1
                # 15/12/2026 (contre-audit de Grok Bot, n° 5) : écarter n'est neutre que si c'est au hasard ; la
                # répartition par coin et par vault permet de le vérifier.
                for cle, nom in (("fills_ecartes_par_coin", coin), ("fills_ecartes_par_vault", str(f.get("user") or "?").lower())):
                    par = self.audit[cle].setdefault(nom, {})
                    par[motif] = par.get(motif, 0) + 1
                continue
            self.audit["fills_rendus_par_coin"][coin] = self.audit["fills_rendus_par_coin"].get(coin, 0) + 1
            rendus.append(ligne)
        rendus.sort(key=lambda x: (x["ts_ms"], x.get("sqd_bloc") or 0, x.get("sqd_fill_index") or 0))
        self.audit["fills_rendus"] += len(rendus)
        yield from rendus
