r"""Archive PUBLIQUE officielle de Binance (data.binance.vision) : funding et prix du jour (30/11/2026). SOURCE EXTERNE.

L'API de Binance a refuse notre lecture le 29/11 (HTTP 418) ; on ne contourne pas un refus. L'archive publique est la
voie prevue par Binance pour les historiques : un zip par contrat et par mois, sans compte ni cle. Accord de Florent le
29/11 (« Oui tu as tous les droits », puis « on doit trouver toutes les solutions »).

Par contrat : on part du mois complet le plus recent et on remonte ; le premier mois absent arrete la remontee (le
contrat n'existait pas encore). Chaque zip est lu EN MEMOIRE comme du texte (jamais extrait sur le disque, jamais
execute) ; seules les lignes chiffrees sont gardees. Rangee a part dans ``externe_binance/``, memes fichiers que le
collecteur d'API. Arret immediat si la source refuse (403, 418, 429). Reprise : un contrat deja lu n'est pas relu.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
for _chemin in (ROOT / "src", ROOT / "tools"):
    if str(_chemin) not in sys.path:
        sys.path.insert(0, str(_chemin))

import collecter_binance_funding as B  # noqa: E402
import facteurs_marche as T  # noqa: E402

BASE = "https://data.binance.vision/data/futures/um/monthly"
PREMIER_MOIS = (2024, 8)                           # debut de nos bougies 4 h d'Hyperliquid
PAUSE_S, JOUR_MS = 0.12, 86_400_000
EN_PARALLELE = 4                                   # fichiers lus en meme temps pour un contrat


def telecharger(url: str, *, timeout_s: float = 30.0) -> bytes | None:
    """Octets du fichier, ``None`` s'il n'existe pas (404). Tout autre refus arrete la collecte."""
    requete = urllib.request.Request(url, headers={"User-Agent": "recherche-lecture-seule"})
    try:
        with urllib.request.urlopen(requete, timeout=timeout_s) as r:
            return r.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise B.Refus(f"HTTP {exc.code}") from exc


def lignes_du_zip(octets: bytes) -> list[list[str]]:
    """Premier fichier du zip, lu en memoire comme du texte ; lignes decoupees aux virgules."""
    with zipfile.ZipFile(io.BytesIO(octets)) as z:
        texte = z.read(z.namelist()[0]).decode("utf-8", "replace")
    return [ligne.split(",") for ligne in texte.splitlines() if ligne.strip()]


def reglements(lignes: list[list[str]]) -> list[dict]:
    """Fichier de funding : instant, intervalle en heures, taux. L'en-tete et toute ligne illisible sont ecartees."""
    sortie = []
    for l in lignes:
        try:
            sortie.append({"t": int(l[0]), "taux": float(l[2]), "prix": None})
        except (IndexError, ValueError):
            continue
    return sortie


def clotures(lignes: list[list[str]]) -> list[dict]:
    """Bougies du jour : la cloture vaut pour la FIN du jour (ouverture + 24 h)."""
    sortie = []
    for l in lignes:
        try:
            sortie.append({"t": int(l[0]) + JOUR_MS, "prix": float(l[4])})
        except (IndexError, ValueError):
            continue
    return sortie


def mois_a_lire(dernier: tuple[int, int], premier: tuple[int, int] = PREMIER_MOIS) -> list[str]:
    """Du plus recent au plus ancien, bornes comprises."""
    a, m = dernier
    sortie = []
    while (a, m) >= premier:
        sortie.append(f"{a:04d}-{m:02d}")
        a, m = (a, m - 1) if m > 1 else (a - 1, 12)
    return sortie


def collecter(root: Path, coins: list[str], dernier_mois: tuple[int, int], *, lire: Callable[[str], bytes | None] = telecharger,
              dormir: Callable[[float], None] = time.sleep, maximum: int | None = None) -> dict:
    dossier = root / B.DOSSIER
    for sous in ("funding", "prix"):
        (dossier / sous).mkdir(parents=True, exist_ok=True)
    manifeste_p = dossier / "MANIFESTE.json"
    manifeste = json.loads(manifeste_p.read_text(encoding="utf-8")) if manifeste_p.is_file() else {"contrats": {}}
    manifeste.update({"source": BASE, "origine": "SOURCE EXTERNE PUBLIQUE (archive officielle de Binance), sans compte ni cle",
                      "regle": "rangee a part ; jamais melee a nos enregistrements ; jamais une preuve a elle seule"})
    manifeste.setdefault("absents", [])
    bilan = {"contrats_lus": 0, "deja_faits": 0, "absents": 0, "fichiers": 0, "debut": time.time()}
    mois = mois_a_lire(dernier_mois)
    try:
        for coin in coins:
            s = B.symbole_binance(coin)
            if s is None:
                continue
            if s in manifeste["contrats"] or s in manifeste["absents"]:
                bilan["deja_faits"] += 1
                continue
            if maximum is not None and bilan["contrats_lus"] >= maximum:
                break
            f_lignes, p_lignes, lus = {}, {}, []

            def un_mois(m: str, s: str = s):
                funding = lire(f"{BASE}/fundingRate/{s}/{s}-fundingRate-{m}.zip")
                return m, funding, (None if funding is None else lire(f"{BASE}/klines/{s}/1d/{s}-1d-{m}.zip"))

            premier = un_mois(mois[0])                                # le mois le plus recent d'abord : absent = pas de contrat
            dormir(PAUSE_S)
            suite = []
            if premier[1] is not None and len(mois) > 1:
                with ThreadPoolExecutor(max_workers=EN_PARALLELE) as pool:      # quelques fichiers a la fois : archive statique
                    suite = list(pool.map(un_mois, mois[1:]))
            for m, funding, prix in [premier, *suite]:
                if funding is None:
                    break                                             # mois absent : le contrat n'existait pas (encore)
                for r in reglements(lignes_du_zip(funding)):
                    f_lignes[r["t"]] = r
                if prix is not None:
                    for r in clotures(lignes_du_zip(prix)):
                        p_lignes[r["t"]] = r
                lus.append(m)
                bilan["fichiers"] += 2
            if not lus:
                manifeste["absents"].append(s)
                bilan["absents"] += 1
            else:
                for sous, lignes in (("funding", f_lignes), ("prix", p_lignes)):
                    with (dossier / sous / f"{s}.jsonl").open("w", encoding="utf-8") as h:
                        for t in sorted(lignes):
                            h.write(json.dumps(lignes[t]) + "\n")
                manifeste["contrats"][s] = {"coin": coin, "reglements": len(f_lignes), "prix": len(p_lignes), "mois": [lus[-1], lus[0]], "lu_a": time.time()}
                bilan["contrats_lus"] += 1
            manifeste["mis_a_jour_a"] = time.time()
            manifeste_p.write_text(json.dumps(manifeste, ensure_ascii=False, indent=1), encoding="utf-8")
    except B.Refus as exc:
        bilan["arret"] = f"la source a refuse ({exc}) : arret, reprise possible plus tard"
    bilan["secondes"] = round(time.time() - bilan.pop("debut"))
    return bilan


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--max", type=int, default=None)
    a = ap.parse_args(argv)
    maintenant = time.gmtime()
    dernier = (maintenant.tm_year, maintenant.tm_mon - 1) if maintenant.tm_mon > 1 else (maintenant.tm_year - 1, 12)
    coins = [c for c in T.funding(Path(a.root))["coins"] if ":" not in c]
    print(json.dumps(collecter(Path(a.root), coins, dernier, maximum=a.max), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
