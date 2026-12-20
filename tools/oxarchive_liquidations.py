r"""0xArchive : les liquidations Hyperliquid des jours où le labo n'en a aucune source (16/12/2026).

Florent a créé le compte GRATUIT le 16/12/2026 ; sa clé est dans ``~/.alina_secrets/0xarchive_cle.txt``. Seul ce
programme la lit ; elle part dans l'en-tête ``X-API-Key`` vers api.0xarchive.io et n'est jamais affichée ni écrite.

Le compte gratuit sert les 30 DERNIERS jours glissants (jusqu'à hier, UTC), 50 000 crédits par mois, 15 requêtes par
seconde ; une requête de liquidations coûte max(1, lignes/1000) crédits (docs.0xarchive.io/credits, lu le 16/12).
Liquidations Hyperliquid servies depuis le 22/12/2025. Mesuré le 16/12 : 235 symboles Hyperliquid, 199 avec
liquidations ; BTC le 20/11/2026 : plus de 1 000 liquidations entre 01:07 et 01:54 UTC.

Ce qui est fait :
- jours visés : ceux de la fenêtre gratuite pas encore complets ; d'abord ceux qu'AUCUNE source n'a (trous de
  ``COUVERTURE_LABO.json`` : 20/11, 09-11/12, puis les jours d'après l'arrêt de la collecte), puis les plus vieux,
  qui sortent les premiers de la fenêtre ;
- symboles d'un jour : ceux que ``/v1/symbols`` donne avec des liquidations couvertes ce jour-là (retirés compris) ;
- un fichier par (jour, symbole) : les réponses BRUTES de toutes les pages, dans l'ordre (rien n'est recalculé),
  même quand le jour n'a aucune liquidation (preuve que le symbole a été vérifié) ;
- fichier REJETÉ si une ligne n'est pas du symbole demandé ou tombe hors du jour ;
- ``JOURS.json`` : un jour est complet quand TOUS ses symboles sont validés (lu par ``couverture_labo``).
Arrêts : sous la réserve de crédits, crédits épuisés, clé refusée, budget de temps. « Trop vite » : on attend le
délai demandé, puis on reprend.

Droits (docs.0xarchive.io/credits) : la redistribution brute demande un accord écrit. Le dépôt GitHub est PUBLIC :
ces fichiers restent sur le PC (``donnees_vers_releases`` n'envoie que le coffre local et nos ticks).
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import telecharger_donnees as TD  # noqa: E402

SOURCE, JEU = "oxarchive", "liquidations"
URL = "https://api.0xarchive.io"
CLE = Path.home() / ".alina_secrets" / "0xarchive_cle.txt"
DEBUT_SERVI = dt.date(2025, 12, 22)
#: « 30 derniers jours glissants » : le jour J-30 commence avant la limite ; J-29 à hier sont entiers
JOURS_GRATUITS = 29
MARGE_INGESTION_H = 6             # hier n'est pris que 6 h après sa fin : pas de coverage_to pour un symbole actif
LIMITE = 1000
PAUSE_S = 0.25                    # 4 requêtes par seconde, loin des 15 permises
#: crédits laissés au labo et aux reprises : on s'arrête avant de vider le mois
RESERVE_CREDITS = 5_000
PAGES_MAX = 2_000
ESSAIS = 6
LICENCE = ("0xArchive, compte gratuit de Florent (16/12/2026) : usage interne ; redistribution brute interdite sans "
           "accord écrit (docs.0xarchive.io/credits) : reste sur le PC, jamais sur GitHub (dépôt public)")
JOURS = "JOURS.json"


class Arret(Exception):
    """Arrêt de tout le passage : ``etat`` dit pourquoi (jamais la clé)."""

    def __init__(self, etat: str, detail: str = "") -> None:
        super().__init__(f"{etat} {detail}".strip())
        self.etat, self.detail = etat, detail


def lire_cle(chemin: Path = CLE) -> str | None:
    """La clé, ou None si le fichier n'existe pas ; « » si le fichier est vide. Jamais affichée."""
    chemin = Path(chemin)
    if not chemin.is_file():
        return None
    return chemin.read_text(encoding="utf-8-sig").strip()


def instant_ms(texte: str) -> int:
    return int(dt.datetime.fromisoformat(str(texte).replace("Z", "+00:00")).timestamp() * 1000)


def bornes(jour: str) -> tuple[int, int]:
    d = dt.datetime.combine(dt.date.fromisoformat(jour), dt.time(), tzinfo=dt.timezone.utc)
    debut = int(d.timestamp() * 1000)
    return debut, debut + 86_400_000 - 1


def jour_de_reference(maintenant: dt.datetime) -> dt.date:
    """Le « aujourd'hui » UTC de la fenêtre, reculé de MARGE_INGESTION_H : un jour n'est demandé qu'une fois fini depuis
    6 h, pour ne jamais noter complet un jour qu'0xArchive n'a pas fini d'ingérer."""
    return (maintenant.astimezone(dt.timezone.utc) - dt.timedelta(hours=MARGE_INGESTION_H)).date()


def fenetre_gratuite(aujourdhui: dt.date) -> list[str]:
    premier = max(DEBUT_SERVI, aujourdhui - dt.timedelta(days=JOURS_GRATUITS))
    return [(premier + dt.timedelta(days=i)).isoformat() for i in range((aujourdhui - premier).days)]


def ordonner(fenetre: list[str], *, sans_source: set[str], complets: set[str]) -> list[str]:
    restants = [j for j in sorted(fenetre) if j not in complets]
    return [j for j in restants if j in sans_source] + [j for j in restants if j not in sans_source]


def symboles_du_jour(symboles: list[dict[str, Any]], jour: str) -> list[str]:
    sortie = []
    for s in symboles:
        if s.get("exchange") != "hyperliquid":
            continue
        couverture = s.get("coverage_by_type") or {}
        if "liquidations" not in (s.get("data_types") or []) and "liquidations" not in couverture:
            continue
        debut = str(couverture.get("liquidations") or s.get("coverage_from") or "")[:10]
        fin = str(s.get("coverage_to") or "")[:10]
        if (debut and debut > jour) or (fin and fin < jour):
            continue
        sortie.append(str(s["symbol"]))
    return sorted(set(sortie))


def _nom(symbole: str) -> str:
    return quote(symbole, safe="") + ".json.gz"


def _chemin_jours(root: Path) -> Path:
    return Path(root) / TD.DOSSIER / SOURCE / JOURS


def jours_complets(root: Path) -> set[str]:
    try:
        d = json.loads(_chemin_jours(root).read_text(encoding="utf-8")).get("jours") or {}
    except (OSError, ValueError):
        return set()
    return {j for j, e in d.items() if isinstance(e, dict) and e.get("complet") and e.get("attendus")}


def _noter_jour(root: Path, jour: str, attendus: list[str]) -> dict[str, Any]:
    fichiers = TD.manifeste(root, SOURCE)["fichiers"]
    valides = [s for s in attendus if (fichiers.get(f"{JEU}/{jour}/{_nom(s)}") or {}).get("statut") == TD.VALIDE]
    try:
        d = json.loads(_chemin_jours(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {"source": SOURCE, "regle": "complet = tous les symboles du jour (liste /v1/symbols) validés", "jours": {}}
    e = {"attendus": len(attendus), "valides": len(valides), "complet": bool(attendus) and len(valides) == len(attendus),
         "manquants": sorted(set(attendus) - set(valides))[:50]}
    d["jours"][jour] = e
    TD._ecrire_atomique(_chemin_jours(root), json.dumps(d, ensure_ascii=False, indent=1).encode("utf-8"))
    return e


def _sans_source(root: Path) -> set[str]:
    """Jours sans AUCUNE source de liquidations, d'après la dernière couverture du labo (lecture seule)."""
    try:
        r = json.loads((Path(root) / TD.DOSSIER / "COUVERTURE_LABO.json").read_text(encoding="utf-8"))
        trous = r["besoins"]["liquidations"]["trous"]
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    jours: set[str] = set()
    for a, b in trous:
        d, fin = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
        while d <= fin:
            jours.add(d.isoformat())
            d += dt.timedelta(days=1)
    return jours


class _Session:
    def __init__(self, client: Any, cle: str, dormir: Callable[[float], None]) -> None:
        self.client, self.cle, self.dormir = client, cle, dormir
        self.requetes, self.restants = 0, None

    def demander(self, route: str, params: dict[str, Any]) -> Any:
        for essai in range(ESSAIS):
            if self.restants is not None and self.restants <= RESERVE_CREDITS:
                raise Arret("RESERVE_DE_CREDITS", f"{self.restants} crédits restants")
            if self.requetes:
                self.dormir(PAUSE_S)
            self.requetes += 1
            r = self.client.get(URL + route, params=params, timeout=120,
                                headers={"X-API-Key": self.cle, "User-Agent": "recherche-lecture-seule"})
            if r.headers.get("x-credits-remaining", "").isdigit():
                self.restants = int(r.headers["x-credits-remaining"])
            if r.status_code == 200:
                return r
            try:
                corps = r.json()
            except ValueError:
                corps = {}
            code = str(corps.get("error_code") or "")
            if r.status_code == 429 and code == "insufficient_credits":
                raise Arret("CREDITS_EPUISES", "crédits du mois épuisés")
            if r.status_code in (429, 503) and essai < ESSAIS - 1:
                attente = corps.get("retry_after") or r.headers.get("Retry-After") or 2 ** essai
                self.dormir(float(attente))
                continue
            if r.status_code in (401, 403):
                raise Arret("CLE_REFUSEE", f"HTTP {r.status_code} {code} {corps.get('reason') or ''}".strip())
            raise Arret("REFUS", f"HTTP {r.status_code} {code} sur {route}")
        raise Arret("REFUS", f"trop d'essais sur {route}")


def telecharger(session: _Session, jour: str, symbole: str) -> tuple[bytes, dict[str, Any]]:
    """Toutes les pages d'un (jour, symbole), brutes, et ce qu'on en vérifie."""
    debut, fin = bornes(jour)
    route = f"/v1/hyperliquid/liquidations/{quote(symbole, safe='')}"
    params: dict[str, Any] = {"start": debut, "end": fin, "limit": LIMITE}
    pages: list[str] = []
    ids: list[str] = []
    motifs: set[str] = set()
    lignes, vus, doublons = 0, set(), 0
    for _ in range(PAGES_MAX):
        r = session.demander(route, params)
        pages.append(r.text)
        j = r.json()
        meta = j.get("meta") or {}
        ids.append(str(meta.get("request_id")))
        if j.get("success") is not True:
            motifs.add("réponse sans success=true")
        for x in j.get("data") or []:
            lignes += 1
            sym = x.get("symbol") or x.get("coin")
            if sym != symbole:
                motifs.add(f"ligne d'un autre symbole : {sym}")
            try:
                t = instant_ms(x.get("timestamp"))
            except (TypeError, ValueError):
                motifs.add("instant illisible")
                continue
            if not debut <= t <= fin:
                motifs.add(f"ligne hors du jour : {x.get('timestamp')}")
            cle = (x.get("trade_id"), x.get("liquidated_user"), x.get("timestamp"), x.get("size"))
            doublons += cle in vus
            vus.add(cle)
        if not meta.get("has_more"):
            break
        if not meta.get("next_cursor"):
            motifs.add("has_more sans next_cursor")
            break
        params = {**params, "cursor": meta["next_cursor"]}
    else:
        motifs.add(f"plus de {PAGES_MAX} pages : arrêt sans fin de liste")
    contenu = {"schema": "hypersmart.oxarchive_liquidations.v1", "url": URL + route, "jour": jour, "symbole": symbole,
               "parametres": {"start": debut, "end": fin, "limit": LIMITE}, "pages": pages}
    octets = gzip.compress(json.dumps(contenu, ensure_ascii=False).encode("utf-8"), compresslevel=9, mtime=0)
    return octets, {"jour": jour, "symbole": symbole, "lignes": lignes, "pages": len(pages), "request_ids": ids,
                    "doublons_exacts": doublons, "motifs": sorted(motifs), "licence": LICENCE}


def executer(root: Path, client: Any = None, *, aujourdhui: dt.date | None = None, cle_chemin: Path = CLE,
             dormir: Callable[[float], None] = time.sleep, budget_s: float = 3 * 3600,
             jours: list[str] | None = None, dire: Callable[[str], None] = lambda s: print(s, flush=True)
             ) -> dict[str, Any]:
    root = Path(root)
    bilan: dict[str, Any] = {"etat": "", "jours": {}, "valides": 0, "rejetes": 0, "deja_la": 0, "lignes": 0,
                             "requetes": 0, "credits_restants": None}
    cle = lire_cle(cle_chemin)
    if cle is None:
        bilan["etat"] = "SANS_CLE"
        return bilan
    if not cle:
        bilan["etat"] = "CLE_VIDE"
        return bilan
    aujourdhui = aujourdhui or jour_de_reference(dt.datetime.now(dt.timezone.utc))
    if jours is None:
        jours = ordonner(fenetre_gratuite(aujourdhui), sans_source=_sans_source(root), complets=jours_complets(root))
    if not jours:
        bilan["etat"] = "RIEN_A_FAIRE"
        return bilan
    import httpx

    propre = client is None
    client = client or httpx.Client(http2=False)
    t0 = time.time()
    session = _Session(client, cle, dormir)
    try:
        r = client.get(URL + "/v1/symbols", params={"exchange": "hyperliquid"}, timeout=120,
                       headers={"User-Agent": "recherche-lecture-seule"})
        r.raise_for_status()
        symboles = r.json().get("symbols") or []
        TD.verser(root, SOURCE, "symboles", f"{aujourdhui.isoformat()}.json.gz", gzip.compress(r.content, mtime=0),
                  {"jour": aujourdhui.isoformat(), "role": "liste des symboles attendus", "licence": LICENCE})
        with TD.lot(root, SOURCE):
            for jour in jours:
                attendus = symboles_du_jour(symboles, jour)
                dire(f"  0xArchive {jour} : {len(attendus)} symbole(s)")
                try:
                    for s in attendus:
                        if time.time() - t0 > budget_s:
                            raise Arret("BUDGET_DE_TEMPS", f"{budget_s:.0f} s")
                        if TD.deja_la(root, SOURCE, JEU, f"{jour}/{_nom(s)}"):
                            bilan["deja_la"] += 1
                            continue
                        octets, meta = telecharger(session, jour, s)
                        m = TD.verser(root, SOURCE, JEU, f"{jour}/{_nom(s)}", octets, meta)
                        bilan["valides" if m["statut"] == TD.VALIDE else "rejetes"] += 1
                        bilan["lignes"] += meta["lignes"]
                finally:                     # même arrêté en plein jour, son état est noté
                    bilan["jours"][jour] = _noter_jour(root, jour, attendus)
        bilan["etat"] = "FINI"
    except Arret as e:
        bilan["etat"], bilan["detail"] = e.etat, e.detail
    finally:
        bilan["requetes"], bilan["credits_restants"] = session.requetes, session.restants
        if propre:
            client.close()
    return bilan


def main(argv: list[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--budget-heures", type=float, default=3.0)
    p.add_argument("--jours", nargs="*", default=None, help="jours AAAA-MM-JJ (défaut : la fenêtre gratuite, trous d'abord)")
    a = p.parse_args(argv)
    bilan = executer(Path(a.racine), budget_s=a.budget_heures * 3600, jours=a.jours)
    print(json.dumps(bilan, ensure_ascii=False)[:2000], flush=True)
    return 0 if bilan["etat"] in ("FINI", "RIEN_A_FAIRE", "BUDGET_DE_TEMPS", "RESERVE_DE_CREDITS") else 1


if __name__ == "__main__":
    raise SystemExit(main())
