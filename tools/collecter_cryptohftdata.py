r"""Carnets d'Hyperliquid depuis CryptoHFTData (30/11/2026). Lecture seule, sans compte ni cle. SOURCE EXTERNE.

Accord de Florent le 30/11 : « Oui pour le telechargement » -- 30 jours pleins d'octobre 2026, coins ou les leaders ont
traite, sans compte. But : rejouer l'etude de la copie aux vrais prix sans attendre que NOS enregistrements atteignent
30 journees. Source externe : rangee a part (``externe_cryptohftdata/``), validation separee, jamais melee a nos
releves, jamais comptee dans les journees du labo.

Un fichier par coin et par heure (photo complete du carnet toutes les ~12 s, 20 niveaux). Chaque fichier est lu EN
MEMOIRE comme une table de donnees (jamais ecrit tel quel, jamais execute) et reduit a une ligne par photo : meilleur
prix acheteur et vendeur, quantites, profondeur en dollars sur 5 niveaux. Ecrit par coin et par jour.
Limite publique sans compte : 60 fichiers par minute -> une requete toutes les 1,05 s. Arret immediat au premier refus
(403, 418, 429). Reprise : un coin-jour deja ecrit n'est pas relu.

AVEC UN COMPTE (``--fichier-cle``) : c'est l'UTILISATEUR qui lance la commande. L'outil lit la cle dans son fichier,
l'echange contre un jeton temporaire par un en-tete (jamais dans une adresse), et ne l'affiche ni ne l'ecrit nulle part.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import facteurs_marche as T  # noqa: E402
import magasin_barres as M  # noqa: E402
from collecter_binance_funding import Refus  # noqa: E402

BASE = "https://api.cryptohftdata.com/v1/download"
DOSSIER = T.RAPPORTS / "externe_cryptohftdata"
PAUSE_S, NIVEAUX = 1.05, 5
CHAMPS = ("ts", "bid", "ask", "bid_qte", "ask_qte", "prof_achat_usd", "prof_vente_usd")


JETON_URL = "https://api.cryptohftdata.com/v1/jwt-token"
JETON_DUREE_S = 3 * 3600                          # le jeton vaut 4 h ; on le renouvelle au bout de 3


def demander_jeton(cle: str, *, timeout_s: float = 30.0) -> str:
    """Echange la cle contre un jeton temporaire. La cle part dans un EN-TETE, jamais dans une adresse."""
    requete = urllib.request.Request(JETON_URL, data=b"", method="POST",
                                     headers={"User-Agent": "recherche-lecture-seule", "Content-Type": "application/json", "X-API-Key": cle})
    try:
        with urllib.request.urlopen(requete, timeout=timeout_s) as r:
            return str(json.loads(r.read().decode("utf-8"))["jwt_token"])
    except urllib.error.HTTPError as exc:
        raise Refus(f"HTTP {exc.code} a la demande de jeton (cle refusee ?)") from None
    except (KeyError, ValueError):
        raise Refus("reponse inattendue a la demande de jeton") from None


class Acces:
    """Acces avec le compte de l'utilisateur. La cle est lue dans SON fichier au moment du lancement, gardee en
    memoire seulement, jamais affichee, jamais ecrite, jamais mise dans une adresse. Sans fichier : acces anonyme."""

    def __init__(self, fichier_cle: Path | None, *, demander: Callable[[str], str] = demander_jeton,
                 horloge: Callable[[], float] = time.time) -> None:
        self._cle = None if fichier_cle is None else fichier_cle.read_text(encoding="utf-8-sig").strip()
        if fichier_cle is not None and not self._cle:
            raise SystemExit("le fichier de cle est vide")
        self._demander, self._horloge, self._jeton, self._pris_a = demander, horloge, None, 0.0

    @property
    def avec_compte(self) -> bool:
        return self._cle is not None

    def entetes(self) -> dict[str, str]:
        e = {"User-Agent": "recherche-lecture-seule"}
        if self._cle is not None:
            if self._jeton is None or self._horloge() - self._pris_a > JETON_DUREE_S:
                self._jeton, self._pris_a = self._demander(self._cle), self._horloge()
            e["Authorization"] = "Bearer " + self._jeton
        return e


class _RedirectionSansJeton(urllib.request.HTTPRedirectHandler):
    """1/12/2026 : l'API repond 302 vers un lien signe du stockage (Cloudflare R2). urllib recopiait l'en-tete
    Authorization (le jeton) en suivant la redirection, et R2 refuse une requete authentifiee deux fois (HTTP 400) : avec
    une cle, CHAQUE fichier present echouait. Le jeton est retire des que la redirection change d'hote."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        nouvelle = super().redirect_request(req, fp, code, msg, headers, newurl)
        if nouvelle is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            for entetes in (nouvelle.headers, nouvelle.unredirected_hdrs):
                for nom in [k for k in entetes if k.lower() == "authorization"]:
                    del entetes[nom]
        return nouvelle


_OUVREUR = urllib.request.build_opener(_RedirectionSansJeton)


def telecharger(fichier: str, *, timeout_s: float = 60.0, acces: Acces | None = None) -> bytes | None:
    """Octets du fichier, ``None`` s'il n'existe pas (404). Tout autre refus arrete la collecte."""
    url = BASE + "?" + urllib.parse.urlencode({"file": fichier})
    requete = urllib.request.Request(url, headers=(acces.entetes() if acces is not None else {"User-Agent": "recherche-lecture-seule"}))
    try:
        with _OUVREUR.open(requete, timeout=timeout_s) as r:
            return r.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise Refus(f"HTTP {exc.code}") from exc


def photos(octets: bytes) -> dict[str, np.ndarray]:
    """Table d'une heure -> une ligne par photo du carnet : instant (ms), meilleur acheteur et vendeur, leurs
    quantites, profondeur en dollars sur ``NIVEAUX`` niveaux de chaque cote. Photo sans les deux cotes : ecartee."""
    import pandas as pd
    import pyarrow.parquet as pq

    d = pq.read_table(io.BytesIO(octets), columns=["event_time", "side", "price", "quantity"]).to_pandas()
    d["price"], d["quantity"] = pd.to_numeric(d["price"], errors="coerce"), pd.to_numeric(d["quantity"], errors="coerce")
    d = d.dropna(subset=["event_time", "price", "quantity"])
    d = d[(d["price"] > 0) & (d["quantity"] >= 0)]
    cotes = {}
    for cote, croissant in (("bid", False), ("ask", True)):
        x = d[d["side"] == cote].sort_values(["event_time", "price"], ascending=[True, croissant], kind="stable")
        x = x.assign(rang=x.groupby("event_time").cumcount(), usd=x["price"] * x["quantity"])
        meilleur = x[x["rang"] == 0].set_index("event_time")[["price", "quantity"]]
        cotes[cote] = meilleur.join(x[x["rang"] < NIVEAUX].groupby("event_time")["usd"].sum())
    j = cotes["bid"].join(cotes["ask"], lsuffix="_b", rsuffix="_a", how="inner").sort_index()
    j = j[j["price_a"] >= j["price_b"]]
    return {"ts": j.index.to_numpy(np.int64), "bid": j["price_b"].to_numpy(float), "ask": j["price_a"].to_numpy(float),
            "bid_qte": j["quantity_b"].to_numpy(float), "ask_qte": j["quantity_a"].to_numpy(float),
            "prof_achat_usd": j["usd_b"].to_numpy(float), "prof_vente_usd": j["usd_a"].to_numpy(float)}


def coins_des_leaders(root: Path, jours: list[int], n: int) -> list[str]:
    """Les ``n`` coins (sans espace de noms) ou les leaders ont ete actifs le plus souvent ces jours-la, d'apres leurs
    transactions (``positions_leaders.npz`` : une ligne par leader, coin et jour actif)."""
    z = np.load(root / M.MAGASIN / "positions_leaders.npz", allow_pickle=False)
    dans = np.isin(z["j"], jours)
    compte = np.bincount(z["c"][dans], minlength=z["coins"].size)
    ordre = [str(z["coins"][i]) for i in np.argsort(-compte, kind="stable") if compte[i] > 0]
    return [c for c in ordre if ":" not in c][:n]


def collecter(root: Path, jours: list[str], coins: list[str], *, lire: Callable[[str], bytes | None] = telecharger,
              dormir: Callable[[float], None] = time.sleep, pause_s: float = PAUSE_S, en_parallele: int = 1) -> dict:
    """``en_parallele`` > 1 (avec un compte, sans limite de debit) : les heures d'un coin-jour sont lues a plusieurs."""
    from concurrent.futures import ThreadPoolExecutor

    dossier = root / DOSSIER
    bilan = {"coin_jours_ecrits": 0, "deja_faits": 0, "fichiers_lus": 0, "heures_absentes": 0, "photos": 0, "debut": time.time()}
    try:
        for jour in jours:
            (dossier / "carnets" / jour).mkdir(parents=True, exist_ok=True)
            for coin in coins:
                cible = dossier / "carnets" / jour / f"{coin}.npz"
                if cible.is_file():
                    bilan["deja_faits"] += 1
                    continue
                morceaux, absentes = [], []

                def une_heure(heure: int, jour: str = jour, coin: str = coin):
                    octets = lire(f"hyperliquid_futures/{jour}/{heure:02d}/{coin}_orderbook.parquet")
                    dormir(pause_s)
                    return heure, octets

                if en_parallele > 1:
                    with ThreadPoolExecutor(max_workers=en_parallele) as pool:
                        heures = list(pool.map(une_heure, range(24)))
                else:
                    heures = [une_heure(h) for h in range(24)]
                for heure, octets in heures:
                    if octets is None:
                        absentes.append(heure)
                        continue
                    morceaux.append(photos(octets))
                    bilan["fichiers_lus"] += 1
                tout = {k: (np.concatenate([m[k] for m in morceaux]) if morceaux else np.array([], dtype=float)) for k in CHAMPS}
                tmp = cible.with_name(f"{coin}.{os.getpid()}.tmp.npz")          # propre a ce processus : deux collectes ne se marchent pas dessus
                np.savez_compressed(tmp, heures_absentes=np.array(absentes, dtype=np.int16), **tout)
                tmp.replace(cible)
                bilan["coin_jours_ecrits"] += 1
                fait = bilan["coin_jours_ecrits"] + bilan["deja_faits"]
                print(f"{jour} {coin:>6} : {tout['ts'].size} photos, {len(absentes)} heure(s) absente(s)  [{fait}/{len(jours) * len(coins)}]", flush=True)
                bilan["heures_absentes"] += len(absentes)
                bilan["photos"] += int(tout["ts"].size)
    except Refus as exc:
        bilan["arret"] = f"la source a refuse ({exc}) : arret, reprise possible plus tard"
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--premier-jour", default="2026-10-01")
    ap.add_argument("--jours", type=int, default=30)
    ap.add_argument("--coins", type=int, default=40)
    ap.add_argument("--fichier-cle", default=None, help="fichier contenant la cle du compte gratuit (rempli par l'utilisateur) : sans limite de debit")
    a = ap.parse_args(argv)
    acces = None
    if a.fichier_cle:
        if not Path(a.fichier_cle).is_file():
            print(f"fichier de cle introuvable : {a.fichier_cle}", flush=True)
            return 2
        acces = Acces(Path(a.fichier_cle))
        try:
            acces.entetes()                                          # verifie la cle tout de suite : un refus s'affiche avant toute collecte
        except Refus as exc:
            print(f"le service refuse la cle ({exc}) : genere une nouvelle cle et remplace le contenu du fichier", flush=True)
            return 2
        print("compte accepte : telechargement sans limite de debit, 4 fichiers a la fois", flush=True)
    root = Path(a.root)
    d0 = dt.date.fromisoformat(a.premier_jour)
    dates = [d0 + dt.timedelta(days=i) for i in range(a.jours)]
    manifeste_p = root / DOSSIER / "MANIFESTE.json"
    manifeste_p.parent.mkdir(parents=True, exist_ok=True)
    if manifeste_p.is_file():
        manifeste = json.loads(manifeste_p.read_text(encoding="utf-8"))
        coins = manifeste["coins"]                                     # la liste choisie au premier lancement ne change plus
    else:
        coins = coins_des_leaders(root, [(d - dt.date(1970, 1, 1)).days for d in dates], a.coins)
        manifeste = {"source": BASE, "origine": "SOURCE EXTERNE (CryptoHFTData), sans compte ni cle",
                     "regle": "rangee a part ; validation separee ; jamais melee a nos enregistrements ni comptee dans les journees du labo",
                     "jours": [d.isoformat() for d in dates], "coins": coins,
                     "choix_des_coins": f"les {a.coins} coins ou les leaders ont ete le plus souvent actifs ces jours-la (positions_leaders.npz)",
                     "contenu": f"une ligne par photo du carnet : meilleurs prix, quantites, profondeur sur {NIVEAUX} niveaux", "cree_a": time.time()}
        manifeste_p.write_text(json.dumps(manifeste, ensure_ascii=False, indent=1), encoding="utf-8")
    if acces is not None:
        bilan = collecter(root, [d.isoformat() for d in dates], coins, lire=lambda f: telecharger(f, acces=acces), pause_s=0.0, en_parallele=4)
    else:
        bilan = collecter(root, [d.isoformat() for d in dates], coins)
    manifeste["dernier_bilan"] = {**bilan, "a": time.time()}
    manifeste_p.write_text(json.dumps(manifeste, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(bilan, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
