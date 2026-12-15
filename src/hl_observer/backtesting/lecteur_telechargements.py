"""LE LECTEUR DES TÉLÉCHARGEMENTS : ce que la phase 1 du labo lit quand le coffre n'a pas les jours voulus.

Il lit d'abord ce qui est DÉJÀ sur le disque, et ne télécharge que le reste, fichier horaire par fichier horaire :

* fills des leaders : `runtime/history/telechargements/sqd_fills/comptes_du_labo/<jour>.parquet` (job `sqd`) ;
* trades CryptoHFTData (pour dater chaque fill par sa réception OBSERVÉE) : seulement les (coin, heure) où un leader a
  traité, plus l'heure suivante pour un fill de la dernière minute (un fichier horaire range par heure de RÉCEPTION,
  mesuré le 14/12 : 0 ligne hors de son heure de réception, 833 hors de son heure d'événement) ;
* carnets CryptoHFTData : seulement les heures qui couvrent la fenêtre d'un signal (référence, entrée à +60 s, sortie à
  l'horizon le plus long) — « précisément ce dont il a besoin ».

Ordre de recherche d'un fichier horaire : le jour compacté du tiroir externe (`coffre_certifie/externe/cryptohftdata`),
puis le cache à la demande (`runtime/labo_a_la_demande/cryptohftdata`), puis le site. Une heure que le site n'a pas est
notée (`.absent`) et n'est jamais redemandée. Le cache est rangé par le ménage du labo quand il n'a plus servi.

PAPER / LECTURE SEULE : aucun ordre ; le seul réseau est la lecture sans clé de `lire_chd`, fourni par l'appelant.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import os
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from hl_observer.backtesting import copy_vault_telechargements_vers_labo as TL

SQD = Path("runtime") / "history" / "telechargements" / "sqd_fills" / "comptes_du_labo"
COMPACTE = Path("runtime") / "coffre_certifie" / "externe" / "cryptohftdata" / "hyperliquid_futures"
CACHE = Path("runtime") / "labo_a_la_demande" / "cryptohftdata"
MARCHE = "hyperliquid_futures"
HEURE_MS = 3_600_000
#: Fenêtre de carnets autour d'un signal : 60 s avant (carnet de référence), et après : délai de copie + horizon le plus
#: long + tolérance (`copy_vault_coffre_vers_labo._fenetre_apres_signal`, 3 690 000 ms le 14/12/2026).
AVANT_SIGNAL_MS = 60_000
APRES_SIGNAL_MS = 3_690_000
#: Un fill de la dernière minute d'une heure peut avoir son trade reçu dans le fichier de l'heure suivante.
BORD_D_HEURE_MS = 60_000
#: 15/12/2026 (contre-audit de Grok Bot, n° 4) : un 404 sur une heure récente peut venir d'une publication en retard.
#: Le témoin « introuvable » n'est posé, et cru, que 48 h après la fin de l'heure ; avant, l'heure est redemandée.
PUBLICATION_MAX_S = 48 * 3_600


def _jour(ms: int) -> str:
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).strftime("%Y-%m-%d")


def _heure(ms: int) -> int:
    return ms // HEURE_MS


def _nom_local(symbole: str) -> str:
    return symbole.replace(":", "%3A").replace("/", "_")


def noms_du_site(coin: str) -> list[str]:
    """Les noms sous lesquels le site peut ranger ce coin, dans l'ordre d'essai : le nom Hyperliquid, puis tout en
    majuscules (14/12/2026 : le site écrit KPEPE, KBONK, KSHIB… ce que Hyperliquid nomme kPEPE, kBONK, kSHIB…)."""
    return list(dict.fromkeys((coin, coin.upper())))


class LecteurTelechargements:
    def __init__(self, racine: str | Path, *, vaults: Iterable[str],
                 lire_chd: Callable[[str], bytes | None] | None = None, pause_s: float = 1.05,
                 dormir: Callable[[float], None] = time.sleep, horloge: Callable[[], float] = time.time) -> None:
        self.racine = Path(racine)
        self.vaults = {str(v).strip().lower() for v in vaults if str(v).strip()}
        self.lire_chd, self.pause_s, self.dormir, self.horloge = lire_chd, float(pause_s), dormir, horloge
        self.audit: dict[str, Any] = {"fills": {}, "fills_rendus": 0, "jours_sans_fills": [],
                                      "fills_ecartes_par_coin": {}, "fills_ecartes_par_vault": {}, "fills_rendus_par_coin": {},
                                      "fichiers": {"compacte": 0, "cache": 0, "telecharges": 0, "absents": 0,
                                                   "pas_encore_publies": 0},
                                      "carnets": {"rendus": 0, "doublons": 0, "ecartes": {}, "coins": 0}}
        # 15/12/2026 (contre-audit de Grok Bot, n° 7) : l'empreinte sha256 de chaque fichier lu, pour qu'un rejeu
        # puisse prouver qu'il relit les mêmes octets (cache retiré après 24 jours, fichier corrigé par le site).
        self._empreintes: dict[str, str] = {}
        self._empreintes_des_gros: dict[tuple[str, int, int], str] = {}

    def _empreinte(self, cle: str, brut: bytes) -> None:
        self._empreintes[cle] = hashlib.sha256(brut).hexdigest()

    def _empreinte_d_un_gros_fichier(self, cle: str, chemin: Path) -> None:
        """Un gros fichier (jour SQD ~470 Mo, jour compacté) n'est haché qu'une fois tant qu'il ne change pas."""
        st = chemin.stat()
        repere = (str(chemin), st.st_size, st.st_mtime_ns)
        if repere not in self._empreintes_des_gros:
            h = hashlib.sha256()
            with chemin.open("rb") as flux:
                for morceau in iter(lambda: flux.read(1 << 20), b""):
                    h.update(morceau)
            self._empreintes_des_gros[repere] = h.hexdigest()
        self._empreintes[cle] = self._empreintes_des_gros[repere]

    def prendre_les_empreintes(self) -> dict[str, str]:
        """Les empreintes des fichiers lus depuis le dernier appel (une tranche à la fois), puis remise à zéro."""
        empreintes, self._empreintes = self._empreintes, {}
        return empreintes

    # ------------------------------------------------------------------ fichiers horaires CryptoHFTData
    def _depuis_le_compacte(self, type_: str, heure: int, symbole: str) -> pa.Table | None:
        chemin = self.racine / COMPACTE / type_ / f"{_jour(heure * HEURE_MS)}.parquet"
        if not chemin.is_file():
            return None
        h = (heure * HEURE_MS - int(dt.datetime.fromisoformat(_jour(heure * HEURE_MS) + "T00:00:00+00:00")
                                   .timestamp() * 1000)) // HEURE_MS
        noms = sorted({*noms_du_site(symbole), symbole.lower()})          # KPEPE = kPEPE, XYZ:TSLA = xyz:TSLA
        t = pq.read_table(chemin, filters=[("symbol", "in", noms), ("heure_fichier", "==", int(h))])
        if not t.num_rows:
            return None
        self._empreinte_d_un_gros_fichier(f"cryptohftdata_compacte/{type_}/{chemin.name}", chemin)
        return t

    def fichier(self, type_: str, heure: int, symbole: str) -> pa.Table | None:
        """Le fichier horaire (heure = ms // 3 600 000) de ce symbole, ou None si le site ne l'a pas."""
        t = self._depuis_le_compacte(type_, heure, symbole)
        if t is not None:
            self.audit["fichiers"]["compacte"] += 1
            return t
        jour = _jour(heure * HEURE_MS)
        hh = (heure * HEURE_MS // 1000 % 86_400) // 3_600
        dossier = self.racine / CACHE / type_ / jour / f"{hh:02d}"
        # Le cache est rangé sous le nom HYPERLIQUID du coin (Windows ne distingue pas KPEPE de kPEPE). Le témoin
        # « introuvable » dit : absent du site sous TOUS ses noms. (L'ancien témoin « .absent », posé après un seul
        # nom essayé, n'est plus lu.)
        chemin = dossier / f"{_nom_local(symbole)}.parquet"
        absent = chemin.with_suffix(".introuvable")
        cle = f"cryptohftdata/{type_}/{jour}/{hh:02d}/{_nom_local(symbole)}"
        if chemin.is_file():
            self.audit["fichiers"]["cache"] += 1
            brut = chemin.read_bytes()
            self._empreinte(cle, brut)
            return pq.read_table(io.BytesIO(brut))
        publiable_s = (heure + 1) * HEURE_MS / 1000 + PUBLICATION_MAX_S
        if absent.is_file() and absent.stat().st_mtime >= publiable_s:     # un témoin posé trop tôt n'est pas cru
            self.audit["fichiers"]["absents"] += 1
            return None
        if self.lire_chd is None:
            raise RuntimeError(f"{type_} {jour} {hh:02d} h {symbole} : absent du disque et aucun lecteur réseau fourni")
        brut = None
        for nom in noms_du_site(symbole):
            brut = self.lire_chd(f"{MARCHE}/{jour}/{hh:02d}/{nom}_{type_}.parquet")
            if self.pause_s:
                self.dormir(self.pause_s)
            if brut is not None:
                break
        if brut is None and self.horloge() < publiable_s:
            self.audit["fichiers"]["pas_encore_publies"] += 1
            return None
        dossier.mkdir(parents=True, exist_ok=True)
        if brut is None:
            absent.write_text(f"le site n'a pas ce fichier horaire (noms essayés : {', '.join(noms_du_site(symbole))})\n",
                              encoding="utf-8")
            self.audit["fichiers"]["absents"] += 1
            return None
        t = pq.read_table(io.BytesIO(brut))           # un contenu illisible lève ici : rien n'est écrit
        self._empreinte(cle, brut)
        tmp = chemin.with_suffix(".tmp")
        tmp.write_bytes(brut)
        os.replace(tmp, chemin)
        self.audit["fichiers"]["telecharges"] += 1
        return t

    # ------------------------------------------------------------------ fills
    def _fills_du_jour(self, jour: str, debut_ms: int, fin_ms: int) -> list[dict[str, Any]]:
        chemin = self.racine / SQD / f"{jour}.parquet"
        if not chemin.is_file():
            self.audit["jours_sans_fills"].append(jour)
            return []
        # Seuls les groupes de lignes de la fenêtre sont lus (un jour SQD pèse ~470 Mo, groupes de ~40 min) ; le
        # filtre exact sur l'instant suit plus bas, donc l'élagage ne change rien au résultat.
        self._empreinte_d_un_gros_fichier(f"sqd/{jour}.parquet", chemin)
        typ = pq.read_schema(chemin).field("time").type
        t = pq.read_table(chemin, filters=[("time", ">=", pa.scalar(debut_ms, typ)), ("time", "<=", pa.scalar(fin_ms, typ))])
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
        for coin, heure in sorted(voulues, key=lambda x: (x[1], x[0])):
            t = self.fichier("trades", heure, coin)
            if t is None:
                continue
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

    # ------------------------------------------------------------------ carnets
    def heures_de_carnets(self, debut_ms: int, fin_ms: int, instants: Sequence[int] | None) -> list[int]:
        if instants is None:
            return list(range(_heure(debut_ms), _heure(fin_ms) + 1))
        heures: set[int] = set()
        for s in instants:
            a, b = int(s) - AVANT_SIGNAL_MS, int(s) + APRES_SIGNAL_MS
            heures.update(range(_heure(a), _heure(b) + 1))
        return sorted(heures)

    def lignes_carnets(self, coins: Sequence[str], debut_ms: int, fin_ms: int, *,
                       instants_par_coin: Mapping[str, Sequence[int]] | None = None) -> Iterator[dict[str, Any]]:
        """Les carnets reconstruits de ces coins, seulement aux heures utiles ; triés par coin puis par instant."""
        for coin in sorted(set(coins)):
            instants = None if instants_par_coin is None else list(instants_par_coin.get(coin) or ())
            if instants is not None and not instants:
                continue
            tables = [t for h in self.heures_de_carnets(debut_ms, fin_ms, instants)
                      if (t := self.fichier("orderbook", h, coin)) is not None]
            if not tables:
                continue
            colonnes = ["received_time", "event_time", "symbol", "side", "price", "quantity"]
            lignes = pa.concat_tables([t.select(colonnes) for t in tables]).to_pylist()
            carnets, audit = TL.carnets_depuis_instantanes(lignes, coin=coin)
            del lignes
            self.audit["carnets"]["coins"] += 1
            self.audit["carnets"]["rendus"] += len(carnets)
            self.audit["carnets"]["doublons"] += audit["doublons"]
            for motif, n in audit["ecartes"].items():
                self.audit["carnets"]["ecartes"][motif] = self.audit["carnets"]["ecartes"].get(motif, 0) + n
            yield from carnets


__all__ = ["CACHE", "LecteurTelechargements", "SQD"]
