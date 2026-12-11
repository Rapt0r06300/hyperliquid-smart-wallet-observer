#!/usr/bin/env python3
"""VÉRIFIER LES FILLS DE CHAQUE VAULT SUIVI CONTRE LA SOURCE, À LA MILLISECONDE (5/12/2026).

Florent, le 5/12/2026 : « Déjà il ne vérifie pas les données du coffre », « reproduire les données à la seconde »,
« aucun trou dans aucune donnée ». Puis : « Fais ce qui est encore possible ».

LE TROU QUE PERSONNE NE VOYAIT. Un leader qui ne trade pas ne laisse aucune ligne : le silence des fills ne dit rien.
Un fill perdu pendant une coupure de la collecte, non plus. Le rattrapage continu des fills (`backfill_vault_fills.py`)
ne couvre que 15 vaults « retenus » ; les 58 vaults suivis en direct n'étaient vérifiés par personne.

CE QUE FAIT CE MODULE, vault par vault :
1. les identifiants de trade (tid) DÉJÀ au coffre sur la fenêtre à vérifier (fragments scellés seulement) ;
2. TOUS les fills de la fenêtre selon la source (`userFillsByTime`, pagination au curseur du collecteur, débit cédé
   aux collecteurs en direct) — les mêmes fonctions que le rattrapage continu, donc le même format de ligne ;
3. n'écrit QUE les fills absents du coffre (`rattrapage_fills_manquants.jsonl`, scellé à l'étape 2/5 dans la
   famille `fills_backfill`, jamais présentés comme observés en direct) ;
4. avance le curseur du vault : le passage suivant ne revérifie que la suite. Une réponse incomplète (quota, panne,
   page pleine d'un même instant) est DITE et le curseur n'avance pas au-delà de ce qui a été vu.
Limite de la source, dite et non cachée : l'API ne rend que les 10 000 derniers fills d'une adresse.

PAPER / LECTURE SEULE : endpoint public `userFillsByTime`. Aucune clé, aucun ordre, aucune signature.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

SORTIE = Path("runtime") / "data" / "rattrapage_fills_manquants.jsonl"
SORTIE_LEDGER = Path("runtime") / "data" / "rattrapage_ledger_manquants.jsonl"
ETAT = Path("runtime") / "data" / "rattrapage_fills_etat.json"
SUIVIS = Path("runtime") / "data" / "vaults_suivis.json"
SOURCE = "REST_RATTRAPAGE"
HORIZON_J = 7
MARGE_MS = 15 * 60_000
MAX_PAGES = 12
FAMILLES_FILLS = ("fills_forward", "fills_backfill")


def vaults_suivis(root: Path) -> list[str]:
    with contextlib.suppress(FileNotFoundError, ValueError):
        brut = json.loads((root / SUIVIS).read_text(encoding="utf-8"))
        vaults = brut.get("vaults") if isinstance(brut, dict) else brut
        if not isinstance(vaults, list):
            return []
        return sorted({v.lower() for v in vaults if isinstance(v, str) and len(v) == 42
                       and v[:2].lower() == "0x" and all(c in "0123456789abcdefABCDEF" for c in v[2:])})
    return []


def _fragments(root: Path, familles: tuple[str, ...] = FAMILLES_FILLS) -> list[dict[str, Any]]:
    index = json.loads((root / "runtime" / "coffre_certifie" / "LOCAL_INDEX.json").read_text(encoding="utf-8"))
    if not isinstance(index, dict) or not isinstance(index.get("shards"), list):
        raise ValueError("inventaire LOCAL_INDEX invalide")
    resultat = []
    for s in index["shards"]:
        if not isinstance(s, dict) or not isinstance(s.get("famille"), str):
            raise ValueError("entrée LOCAL_INDEX invalide")
        if s["famille"] in familles:
            if not isinstance(s.get("shard"), str) or not s["shard"].strip():
                raise ValueError("fragment LOCAL_INDEX sans chemin")
            resultat.append(s)
    return resultat


def _bornes(s: dict[str, Any]) -> tuple[int | None, int | None]:
    valeurs = [s.get("ts_min_ms"), s.get("ts_max_ms")]
    if any(v is not None and (type(v) is not int or v < 0) for v in valeurs):
        raise ValueError("bornes de fragment mal typées")
    a, b = (v or None for v in valeurs)
    if a is not None and b is not None and a > b:
        raise ValueError("bornes de fragment inversées")
    return a, b


def fin_scellee_ms(root: Path) -> int:
    """Le dernier instant annoncé sur un fragment forward scellé ; ne certifie pas la continuité."""
    return max((_bornes(s)[1] or 0 for s in _fragments(root, ("fills_forward",))), default=0)


def _records(root: Path, familles: tuple[str, ...], debut_ms: int, fin_ms: int):
    from hl_observer.datasets.flux_compresse import ouvrir_lecture

    for s in _fragments(root, familles):
        a, b = _bornes(s)
        if (b is not None and b < debut_ms) or (a is not None and a > fin_ms):
            continue
        p = root / s["shard"]
        with ouvrir_lecture(p, "rb") as flux:
            for n, brut in enumerate(flux, 1):
                if not brut.strip():
                    continue
                try:
                    r = json.loads(brut)
                except ValueError as exc:
                    raise ValueError(f"{p.name}:{n} : ligne JSON illisible") from exc
                if not isinstance(r, dict):
                    raise ValueError(f"{p.name}:{n} : ligne non objet")
                yield r


def _tid_valide(tid: object) -> bool:
    return type(tid) is int and 0 <= tid < 2 ** 63


def index_tids(root: Path, vaults: set[str], debut_ms: int, fin_ms: int) -> dict[str, Any]:
    """Tableaux compacts des identifiants de fills déjà scellés dans la fenêtre."""
    import numpy as np

    par_vault: dict[str, list[int]] = {v: [] for v in vaults}
    for r in _records(root, FAMILLES_FILLS, debut_ms, fin_ms):
        v = str(r.get("vault") or "").lower()
        if v not in par_vault:
            continue
        ts, tid = r.get("ts_ms"), r.get("tid")
        if type(ts) is not int or ts <= 0:
            raise ValueError("fill scellé sans instant valide")
        if debut_ms <= ts <= fin_ms:
            if not _tid_valide(tid):
                raise ValueError("fill scellé sans identifiant numérique valide")
            par_vault[v].append(tid)
    return {v: np.unique(np.asarray(t, dtype=np.int64)) for v, t in par_vault.items()}


def charger_etat(root: Path) -> dict[str, Any]:
    with contextlib.suppress(FileNotFoundError, ValueError):
        etat = json.loads((root / ETAT).read_text(encoding="utf-8"))
        if isinstance(etat, dict):
            for cle in ("vaults", "ledger", "profond", "ledger_profond"):
                if not isinstance(etat.get(cle), dict):
                    etat[cle] = {}
            return etat
    return {"vaults": {}}


def _reprise(recu: object, debut: int, fin: int) -> int:
    curseur = recu.get("verifie_jusqu_a_ms") if isinstance(recu, dict) else None
    return curseur if type(curseur) is int and debut <= curseur <= fin else debut


def sauver_etat(root: Path, etat: dict[str, Any]) -> None:
    from hl_observer.ops import remplacement_patient

    chemin = root / ETAT
    chemin.parent.mkdir(parents=True, exist_ok=True)
    provisoire = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=chemin.parent,
                                         prefix=chemin.name + ".", suffix=".tmp", delete=False) as f:
            provisoire = Path(f.name)
            json.dump(etat, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        remplacement_patient.remplacer(provisoire, chemin)
    finally:
        if provisoire is not None:
            with contextlib.suppress(OSError):
                provisoire.unlink()


def verifier_un_vault(root: Path, vault: str, debut_ms: int, fin_ms: int, *, tids: Any, poster: Callable,
                      limiteur: Any, now_ms: int, max_pages: int = MAX_PAGES) -> dict[str, Any]:
    import backfill_vault_fills as BVF
    import numpy as np

    from hl_observer.collection import vault_fills_backfill as VB

    bruts, info = BVF._paginer_en_avant(poster, vault, debut_ms, fin_ms, limiteur=limiteur, max_pages=max_pages)
    lignes, audit = VB.parser_fills_with_audit(bruts, vault=vault)
    erreur = None
    if audit["rejected_count"]:
        erreur = "LIGNES_SOURCE_INVALIDES"
    elif any(not debut_ms <= x["ts_ms"] <= fin_ms for x in lignes):
        erreur = "FILL_HORS_FENETRE"
    elif any(not _tid_valide(x.get("tid")) for x in lignes):
        erreur = "IDENTIFIANT_SOURCE_INVALIDE"
    uniques: dict[int, dict] = {}
    if erreur is None:
        for x in lignes:
            tid = x["tid"]
            precedent = uniques.get(tid)
            if precedent is not None and precedent != x:
                erreur = "FILL_SOURCE_CONTRADICTOIRE"
                break
            uniques[tid] = x
    if erreur is not None:
        return {"etat": "ECHEC", "motif": erreur, "source": len(lignes),
                "deja_au_coffre": None, "manquants_ajoutes": 0,
                "verifie_jusqu_a_ms": debut_ms, "pages": info["pages"]}
    connus = tids if tids is not None else np.asarray([], dtype=np.int64)
    presents = np.isin(list(uniques), connus)
    manquants = [x for x, present in zip(uniques.values(), presents, strict=True) if not present]
    if manquants:
        (root / SORTIE).parent.mkdir(parents=True, exist_ok=True)
        with (root / SORTIE).open("a", encoding="utf-8") as sortie:
            for x in manquants:
                sortie.write(json.dumps({**x, "source": SOURCE, "groupe": "RATTRAPAGE", "rattrapage_trou": True,
                                         "causal_forward_eligible": False, "backfill_recv_ms": now_ms},
                                        ensure_ascii=False, allow_nan=False) + "\n")
            sortie.flush()
            os.fsync(sortie.fileno())
    etat = info["etat"]
    if etat == "COMPLET" and len(uniques) >= VB.RETENTION_USERFILLS:
        etat = "RETENTION_SOURCE_ATTEINTE"
    if etat == "COMPLET":
        jusqu_a = fin_ms
    elif etat == "QUOTA_EPUISE":
        jusqu_a = _reprise({"verifie_jusqu_a_ms": info["curseur"]}, debut_ms, fin_ms - 1)                # vu jusqu'au curseur : la suite au passage suivant
    else:
        jusqu_a = debut_ms                            # panne ou page pleine d'un même instant : rien d'acquis
    return {"etat": etat, "source": len(uniques), "deja_au_coffre": len(uniques) - len(manquants),
            "manquants_ajoutes": len(manquants), "verifie_jusqu_a_ms": jusqu_a, "pages": info["pages"]}


def executer(root: Path, *, budget_s: float, now_ms: int | None = None, poster: Callable | None = None,
             limiteur: Any = None, journal: Callable[[str], Any] = print,
             maintenant: Callable[[], float] = time.time, arret: Any = None) -> dict[str, Any]:
    """Chaque vault suivi, du plus en retard au plus à jour, dans le budget ; l'état est sauvé après chaque vault.

    ``arret`` (7/12/2026) : la vérification tourne pendant les réparations locales ; un arrêt demandé laisse finir le
    vault en cours (lignes écrites, curseur sauvé), puis s'arrête avant le suivant."""
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    now_ms = int(now_ms if now_ms is not None else maintenant() * 1000)
    poster = poster or BVF._post_userfills
    limiteur = limiteur if limiteur is not None else CF.Limiteur(1.0)
    vaults = vaults_suivis(root)
    if not vaults:
        journal("  [fills] aucun vault suivi : rien à vérifier")
        return {}
    fin = min(now_ms - MARGE_MS, fin_scellee_ms(root))
    plancher = now_ms - HORIZON_J * 86_400_000
    etat = charger_etat(root)
    curseurs = etat.setdefault("vaults", {})
    debuts = {v: _reprise(curseurs.get(v), plancher, fin) for v in vaults}
    a_faire = sorted((v for v in vaults if debuts[v] < fin), key=lambda v: debuts[v])
    if not a_faire:
        journal("  [fills] tous les vaults suivis sont vérifiés jusqu'au dernier fill scellé")
        return {}
    journal(f"  [fills] {len(a_faire)} vault(s) à vérifier contre la source ; index des tid au coffre…")
    tids = index_tids(root, set(a_faire), min(debuts[v] for v in a_faire), fin)
    debut_passe, bilan = maintenant(), {}
    for v in a_faire:
        if maintenant() - debut_passe >= budget_s:
            journal("  [fills] budget atteint : la suite au passage suivant")
            break
        if arret is not None and arret.is_set():
            journal("  [fills] arrêt demandé : la suite au passage suivant")
            break
        r = verifier_un_vault(root, v, debuts[v], fin, tids=tids.get(v), poster=poster, limiteur=limiteur,
                              now_ms=now_ms)
        curseurs[v] = {"verifie_jusqu_a_ms": max(debuts[v], r["verifie_jusqu_a_ms"]), "dernier": r, "ms": now_ms}
        bilan[v] = r
        sauver_etat(root, etat)
        journal(f"  [fills] {v[:10]}… {r['etat']:<18} source {r['source']:>6}, déjà au coffre "
                f"{r['deja_au_coffre']:>6}, AJOUTÉS {r['manquants_ajoutes']:>5}")
    return bilan


def executer_profond(root: Path, *, debut_ms: int, fin_ms: int, now_ms: int | None = None,
                     poster: Callable | None = None, limiteur: Any = None, journal: Callable[[str], Any] = print,
                     arret: Any = None, max_pages: int = MAX_PAGES) -> dict[str, Any]:
    """8/12/2026 — Florent : « Il ne faut pas de trou ! ». La vérification ordinaire ne regarde que les ``HORIZON_J``
    derniers jours : les trous anciens (20-22/11) restaient hors de portée. Ici, une PÉRIODE ANCIENNE choisie est
    vérifiée contre la source pour chaque vault suivi (l'API garde les 10 000 fills les plus récents de chaque compte) ;
    les fills absents du coffre vont dans la même sortie que le Certificateur scelle (marqués rattrapés, jamais « en
    direct ») ; ce qui est fait est noté par vault et par période (reprise si la page est pleine), rien n'est
    redemandé ensuite. Le curseur de la vérification ordinaire n'est pas touché."""
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    poster = poster or BVF._post_userfills
    limiteur = limiteur if limiteur is not None else CF.Limiteur(1.0)
    vaults = vaults_suivis(root)
    debut = int(debut_ms)
    fin = min(int(fin_ms), now_ms - MARGE_MS, fin_scellee_ms(root))
    if not vaults or debut >= fin:
        journal("  [fills profond] rien à vérifier (aucun vault suivi ou période vide)")
        return {}
    etat = charger_etat(root)
    cle = f"{debut}-{fin}"
    faits = etat.setdefault("profond", {})

    def depart(v: str) -> int | None:
        historique = faits.get(v)
        precedent = historique.get(cle) if isinstance(historique, dict) else None
        if not isinstance(precedent, dict):
            return debut
        if precedent.get("etat") == "COMPLET" and _reprise(precedent, debut, fin) == fin:
            return None
        if precedent.get("etat") == "QUOTA_EPUISE":
            return _reprise(precedent, debut, fin)
        return debut

    a_faire = [(v, d) for v in vaults if (d := depart(v)) is not None and d < fin]
    if not a_faire:
        journal(f"  [fills profond] période déjà vérifiée pour les {len(vaults)} vault(s)")
        return {}
    journal(f"  [fills profond] {len(a_faire)} vault(s) à vérifier contre la source ; index des tid au coffre…")
    tids = index_tids(root, {v for v, _d in a_faire}, min(d for _v, d in a_faire), fin)
    bilan: dict[str, Any] = {}
    for v, d in a_faire:
        if arret is not None and arret.is_set():
            journal("  [fills profond] arrêt demandé : la suite au passage suivant")
            break
        r = verifier_un_vault(root, v, d, fin, tids=tids.get(v), poster=poster, limiteur=limiteur, now_ms=now_ms,
                              max_pages=max_pages)
        if not isinstance(faits.get(v), dict):
            faits[v] = {}
        faits[v][cle] = {"etat": r["etat"], "verifie_jusqu_a_ms": max(d, r["verifie_jusqu_a_ms"]),
                                        "source": r["source"], "manquants_ajoutes": r["manquants_ajoutes"],
                                        "pages": r["pages"], "ms": now_ms}
        bilan[v] = r
        sauver_etat(root, etat)
        journal(f"  [fills profond] {v[:10]}… {r['etat']:<18} source {r['source']:>6}, déjà au coffre "
                f"{r['deja_au_coffre']:>6}, AJOUTÉS {r['manquants_ajoutes']:>5}")
    return bilan


# ----------------------------------------------------------------------------- mouvements de fonds (vault_ledger)

def _cle_ledger(r: dict[str, Any]) -> tuple[str, int, str]:
    h, t, typ = r.get("hash"), r.get("ts_ms"), r.get("type")
    if not isinstance(h, str) or not h.strip() or type(t) is not int or t <= 0 \
            or not isinstance(typ, str) or not typ.strip():
        raise ValueError("mouvement sans identité valide")
    return h, t, typ


def index_ledger(root: Path, vaults: set[str], debut_ms: int, fin_ms: int) -> dict[str, set]:
    """{vault: {(hash, instant, type)}} des mouvements scellés dans l'intervalle."""
    connus: dict[str, set] = {v: set() for v in vaults}
    for r in _records(root, ("vault_ledger",), debut_ms, fin_ms):
        v = str(r.get("vault") or "").lower()
        if v in connus:
            cle = _cle_ledger(r)
            if debut_ms <= cle[1] <= fin_ms:
                connus[v].add(cle)
    return connus


def verifier_ledger_un_vault(root: Path, vault: str, debut_ms: int, fin_ms: int, *, connus: set, poster: Callable,
                             limiteur: Any, now_ms: int) -> dict[str, Any]:
    """Fenêtres d'un jour (redécoupées si la réponse est pleine, comme le rattrapage continu) ; seuls les mouvements
    absents du coffre sont écrits ; le curseur s'arrête à la première fenêtre en échec."""
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF
    from hl_observer.collection import vault_fills_backfill as VB
    from hl_observer.collection import vault_ledger as VL

    a_faire = list(reversed(VB.plan_de_requetes(debut_ms, fin_ms, fenetre_ms=24 * VB.MS_PAR_HEURE)))
    vus: dict[tuple, dict[str, Any]] = {}
    premier_echec: int | None = None
    while a_faire:
        a, b = a_faire.pop()
        CF.ceder_au_direct()
        CF.prendre_la_pause(limiteur)
        try:
            brut = poster(vault, a, b)
            if not isinstance(brut, list):
                raise ValueError("réponse ledger non liste")
            if len(brut) >= BVF.CAP_LEDGER:
                if b - a <= 60_000:
                    raise ValueError("réponse ledger encore pleine à la limite du découpage")
                milieu = (a + b) // 2
                a_faire.extend([(milieu + 1, b), (a, milieu)])
                continue
            if any(not isinstance(x, dict) or type(x.get("time")) is not int
                   or not a <= x["time"] <= b for x in brut):
                raise ValueError("mouvement ledger hors fenêtre ou illisible")
            page: dict[tuple, dict] = {}
            for x in VL.parser_ledger(brut, vault=vault):
                cle = _cle_ledger(x)
                precedent = page.get(cle)
                if precedent is not None and precedent != x:
                    raise ValueError("mouvements ledger contradictoires")
                page[cle] = x
            vus.update(page)
        except (OSError, ValueError, TypeError, TimeoutError):
            premier_echec = a
            break
    manquants = [x for k, x in vus.items() if k not in connus and (premier_echec is None or k[1] < premier_echec)]
    if manquants:
        (root / SORTIE_LEDGER).parent.mkdir(parents=True, exist_ok=True)
        with (root / SORTIE_LEDGER).open("a", encoding="utf-8") as sortie:
            for x in manquants:
                sortie.write(json.dumps({**x, "source": SOURCE, "rattrapage_trou": True,
                                         "causal_forward_eligible": False, "backfill_recv_ms": now_ms},
                                        ensure_ascii=False, allow_nan=False) + "\n")
            sortie.flush()
            os.fsync(sortie.fileno())
    return {"etat": "COMPLET" if premier_echec is None else "ECHEC_PARTIEL", "source": len(vus),
            "deja_au_coffre": len(vus) - len(manquants) if premier_echec is None else None,
            "manquants_ajoutes": len(manquants),
            "verifie_jusqu_a_ms": fin_ms if premier_echec is None else max(debut_ms, premier_echec - 1)}


def executer_ledger(root: Path, *, budget_s: float, now_ms: int | None = None, poster: Callable | None = None,
                    limiteur: Any = None, journal: Callable[[str], Any] = print,
                    maintenant: Callable[[], float] = time.time, arret: Any = None) -> dict[str, Any]:
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    now_ms = int(now_ms if now_ms is not None else maintenant() * 1000)
    poster = poster or BVF._post_ledger
    limiteur = limiteur if limiteur is not None else CF.Limiteur(1.0)
    vaults = vaults_suivis(root)
    fin = now_ms - MARGE_MS
    plancher = now_ms - HORIZON_J * 86_400_000
    etat = charger_etat(root)
    curseurs = etat.setdefault("ledger", {})
    debuts = {v: _reprise(curseurs.get(v), plancher, fin) for v in vaults}
    a_faire = sorted((v for v in vaults if debuts[v] < fin), key=lambda v: debuts[v])
    if not a_faire:
        return {}
    connus = index_ledger(root, set(a_faire), min(debuts[v] for v in a_faire), fin)
    debut_passe, bilan = maintenant(), {}
    for v in a_faire:
        if maintenant() - debut_passe >= budget_s:
            journal("  [ledger] budget atteint : la suite au passage suivant")
            break
        if arret is not None and arret.is_set():
            journal("  [ledger] arrêt demandé : la suite au passage suivant")
            break
        r = verifier_ledger_un_vault(root, v, debuts[v], fin, connus=connus.get(v, set()), poster=poster,
                                     limiteur=limiteur, now_ms=now_ms)
        curseurs[v] = {"verifie_jusqu_a_ms": max(debuts[v], r["verifie_jusqu_a_ms"]), "dernier": r, "ms": now_ms}
        bilan[v] = r
        sauver_etat(root, etat)
    ajoutes = sum(int(r["manquants_ajoutes"]) for r in bilan.values())
    journal(f"  [ledger] {len(bilan)} vault(s) vérifié(s), {ajoutes} mouvement(s) de fonds absent(s) ajouté(s)")
    return bilan



def executer_ledger_profond(root: Path, *, debut_ms: int, fin_ms: int, now_ms: int | None = None,
                            poster: Callable | None = None, limiteur: Any = None,
                            journal: Callable[[str], Any] = print, arret: Any = None) -> dict[str, Any]:
    """8/12/2026 — le même trou que les fills : les mouvements de fonds plus vieux que ``HORIZON_J`` jours n'étaient
    jamais revérifiés. Ici, une PÉRIODE ANCIENNE choisie est vérifiée contre la source pour chaque vault suivi ;
    seuls les mouvements absents du coffre vont dans la sortie que le Certificateur scelle ; ce qui est fait est noté
    par vault et par période (reprise au premier échec), rien n'est redemandé ensuite. Le curseur ordinaire du
    ledger n'est pas touché. ⚠ À ne pas lancer en même temps qu'une autre vérification : l'état est un seul fichier."""
    import backfill_vault_fills as BVF

    from hl_observer.collection import collecte_fiable as CF

    now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    poster = poster or BVF._post_ledger
    limiteur = limiteur if limiteur is not None else CF.Limiteur(1.0)
    vaults = vaults_suivis(root)
    debut = int(debut_ms)
    fin = min(int(fin_ms), now_ms - MARGE_MS)
    if not vaults or debut >= fin:
        journal("  [ledger profond] rien à vérifier (aucun vault suivi ou période vide)")
        return {}
    etat = charger_etat(root)
    cle = f"{debut}-{fin}"
    faits = etat.setdefault("ledger_profond", {})

    def depart(v: str) -> int | None:
        historique = faits.get(v)
        precedent = historique.get(cle) if isinstance(historique, dict) else None
        if not isinstance(precedent, dict):
            return debut
        if precedent.get("etat") == "COMPLET" and _reprise(precedent, debut, fin) == fin:
            return None
        return _reprise(precedent, debut, fin)

    a_faire = [(v, d) for v in vaults if (d := depart(v)) is not None and d < fin]
    if not a_faire:
        journal(f"  [ledger profond] période déjà vérifiée pour les {len(vaults)} vault(s)")
        return {}
    journal(f"  [ledger profond] {len(a_faire)} vault(s) à vérifier contre la source ; index du coffre…")
    connus = index_ledger(root, {v for v, _d in a_faire}, min(d for _v, d in a_faire), fin)
    bilan: dict[str, Any] = {}
    for v, d in a_faire:
        if arret is not None and arret.is_set():
            journal("  [ledger profond] arrêt demandé : la suite au passage suivant")
            break
        r = verifier_ledger_un_vault(root, v, d, fin, connus=connus.get(v, set()), poster=poster, limiteur=limiteur,
                                     now_ms=now_ms)
        if not isinstance(faits.get(v), dict):
            faits[v] = {}
        faits[v][cle] = {"etat": r["etat"], "verifie_jusqu_a_ms": max(d, r["verifie_jusqu_a_ms"]),
                                        "source": r["source"], "manquants_ajoutes": r["manquants_ajoutes"],
                                        "ms": now_ms}
        bilan[v] = r
        sauver_etat(root, etat)
        journal(f"  [ledger profond] {v[:10]}… {r['etat']:<14} source {r['source']:>5}, AJOUTÉS "
                f"{r['manquants_ajoutes']:>4}")
    return bilan

__all__ = ["executer", "executer_ledger", "executer_ledger_profond", "executer_profond", "index_ledger", "index_tids", "vaults_suivis", "verifier_ledger_un_vault",
           "verifier_un_vault"]
