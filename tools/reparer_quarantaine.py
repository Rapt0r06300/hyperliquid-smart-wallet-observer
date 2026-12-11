r"""Réparation des données mises en quarantaine À TORT par une ancienne règle du certificateur.

    tools\python\python.exe tools\reparer_quarantaine.py --plan            compte, ne verse rien (lecture seule)
    tools\python\python.exe tools\reparer_quarantaine.py                   verse ce qui manque, puis fait sceller

Demande de l'opérateur (23/11/2026) : « si des données semblent cassées, il doit aussi les réparer » ; « ne casse
rien, ne jette aucune donnée viable ». Mesure du jour : 6,5 M lignes en quarantaine, presque toutes des lots du 8 au
16/11, rejetées par des règles CORRIGÉES depuis (le BBO `bid`/`ask` sans `px`, une horloge de passage en retard qui
déclarait « futurs » des trades reçus 108 ms après la bourse). Une partie a été récupérée par des relectures
ultérieures ; une autre non (84 % des trades CopyVault « futurs » sont absents du coffre).

Méthode, ligne par ligne :
1. la ligne mise en quarantaine est RECERTIFIÉE avec les règles d'aujourd'hui ; refusée encore -> elle reste où
   elle est, avec sa raison (rien n'est forcé) ;
2. si elle porte une heure de bourse et une heure de réception, la réception ne précède jamais la bourse (5 s) ;
3. son IDENTITÉ (celle du coffre) est cherchée dans le coffre, sur les shards qui recouvrent sa période : présente
   -> rien à faire ; absente -> elle est versée, une seule fois (une ligne peut avoir été mise en quarantaine par
   plusieurs passages) ;
4. elle entre marquée ``repare_depuis_quarantaine`` (lot, raison d'origine), dans un ruban au nom de son ruban
   d'origine, scellé par le certificateur habituel ; les fichiers de quarantaine ne sont JAMAIS modifiés.
Lecture seule côté marché ; aucune écriture hors de ``runtime/history`` (rubans de transit) et du coffre.
"""
from __future__ import annotations

import argparse
import bisect
import gzip
import hashlib
import json
import os
import sys
import time
import zlib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterator

from hl_observer.datasets.flux_compresse import ouvrir_lecture

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.datasets import coffre_certifie as C  # noqa: E402

QUARANTAINE = Path("runtime") / "coffre_certifie" / "quarantine"
INDEX = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
HISTOIRE = Path("runtime") / "history"
RAPPORT = Path("runtime") / "coffre_certifie" / "REPARATIONS_QUARANTAINE.json"
JOUR = 86_400_000
CAUSALITE_MS = 5_000


def annoter(rec: dict, cle: str, valeur: Any) -> dict:
    """Ajoute la provenance, SAUF à un enregistrement qui porte son propre contrôle d'intégrité : le ``checksum`` des
    flux de microstructure couvre TOUS ses champs (23/11 : 550 227 lignes réparées remises en quarantaine pour
    ``checksum_invalide`` parce qu'une étiquette leur avait été ajoutée). Celui-là passe tel quel ; sa provenance est
    dans le nom du ruban et dans le rapport."""
    return dict(rec) if "checksum" in rec else {**rec, cle: valeur}


def _empreinte(identite: tuple) -> bytes:
    return hashlib.blake2b(repr(identite).encode("utf-8"), digest_size=16).digest()


def lire_quarantaine(root: Path, familles: set[str] | None,
                     avancement: dict[str, int] | None = None) -> Iterator[tuple[str, str, str, str, dict]]:
    """(lot, famille, tronc du ruban d'origine, raison, enregistrement) de chaque ligne en quarantaine.
    ``avancement`` (10/12/2026), s'il est donné, reçoit ``fichiers`` (à relire) et ``fichiers_lus`` (commencés)."""
    import sceller_coffre_local as S

    fichiers = [f for f in sorted((root / QUARANTAINE).rglob("*.jsonl"))
                if "__" in f.name and not (familles and f.name.split("__", 1)[0] not in familles)]
    if avancement is not None:
        avancement["fichiers"] = len(fichiers)
    for k, f in enumerate(fichiers, 1):
        if avancement is not None:
            avancement["fichiers_lus"] = k
        famille, base = f.name.split("__", 1)
        # « bbo_tape_1793….jsonl » -> « bbo_tape » : le nom de quarantaine porte DÉJÀ « .jsonl » (23/11 : un
        # « .jsonl » de trop gardait la rotation dans le nom, que le certificateur n'aurait pas reconnu)
        tronc = S._tronc(base.split("__")[0])
        with f.open(encoding="utf-8", errors="replace") as h:
            for ligne in h:
                try:
                    x = json.loads(ligne)
                except ValueError:
                    continue
                if isinstance(x.get("record"), dict):
                    yield f.parent.name, famille, tronc, str(x.get("raison")), sans_notre_etiquette(x["record"])


#: 6/12/2026 (Florent : « Le certificateur doit réparer ce qu'il y a dans quarantaine ») : une ancienne version de cet
#: outil ajoutait cette étiquette aux lignes à checksum, qui le cassait ; ~550 000 lignes BBO de microstructure sont
#: retournées en quarantaine pour « checksum invalide ». Mesuré : 300/300 redeviennent EXACTES sans cette seule clé.
ETIQUETTE = "repare_depuis_quarantaine"


def _somme_de_controle(enregistrement: dict) -> str:
    import hashlib

    corps = {k: v for k, v in enregistrement.items() if k != "checksum"}
    return hashlib.sha256(json.dumps(corps, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def sans_notre_etiquette(rec: dict) -> dict:
    """La ligne d'ORIGINE si, et seulement si, retirer notre étiquette rend son checksum exact ; sinon, telle quelle."""
    if ETIQUETTE not in rec or "checksum" not in rec:
        return rec
    origine = {k: v for k, v in rec.items() if k != ETIQUETTE}
    return origine if _somme_de_controle(origine) == origine["checksum"] else rec


#: Au plus une minute sans rien dire pendant la relecture de la quarantaine.
AVANCEMENT_S = 60.0


def candidats(root: Path, familles: set[str] | None, now_ms: int) -> tuple[dict, Counter]:
    """Lignes acceptées par les règles d'aujourd'hui, une par identité : {famille: {empreinte: (ts, tronc, rec)}}."""
    import sceller_coffre_local as S

    par: dict[str, dict[bytes, tuple[int, str, dict]]] = defaultdict(dict)
    bilan: Counter = Counter()
    # 10/12/2026 — « Aucun écran ne doit bug » : cette relecture a duré 47 min sans une ligne ; elle dit où elle en est.
    avancement = {"fichiers": 0, "fichiers_lus": 0}
    dernier_mot = time.monotonic()
    for lot, famille, tronc, raison, rec in lire_quarantaine(root, familles, avancement):
        bilan["lues"] += 1
        if time.monotonic() - dernier_mot >= AVANCEMENT_S:
            dernier_mot = time.monotonic()
            acceptees = sum(v for k, v in bilan.items() if k.startswith("acceptee:"))
            print(f"  quarantaine relue : {bilan['lues']:,} ligne(s), {acceptees:,} acceptée(s) ; fichier(s) "
                  f"{avancement['fichiers_lus']}/{avancement['fichiers']}".replace(",", " "), flush=True)
        norm, decision, motif = C.certifier_record(rec, famille=famille, source=str(rec.get("source") or tronc),
                                                   now_ms=now_ms)
        if decision == C.QUARANTAINE:
            bilan[f"toujours_refusee:{motif}"] += 1
            continue
        ex, recu = norm.get("exchange_ts_ms"), norm.get("received_at_ms")
        if isinstance(ex, (int, float)) and isinstance(recu, (int, float)) and recu < ex - CAUSALITE_MS:
            bilan["reception_avant_la_bourse"] += 1
            continue
        ts = S._ts_primaire(norm, famille)
        if not isinstance(ts, (int, float)):
            bilan["sans_horodatage"] += 1
            continue
        cle = _empreinte(C.identite(norm, famille))
        if cle in par[famille]:
            bilan["doublon_dans_la_quarantaine"] += 1
            continue
        par[famille][cle] = (int(ts), tronc)             # empreinte + heure seulement : 4,9 M lignes tiennent en mémoire
        bilan[f"acceptee:{famille}"] += 1
    return par, bilan


def _fenetres(instants: Any) -> tuple[list[int], list[int]]:
    """Chaque instant ± 1 jour, fusionnés en intervalles disjoints et triés : (débuts, fins)."""
    debuts: list[int] = []
    fins: list[int] = []
    for x in sorted(set(instants)):
        if fins and x - JOUR <= fins[-1]:
            fins[-1] = x + JOUR
        else:
            debuts.append(x - JOUR)
            fins.append(x + JOUR)
    return debuts, fins


def _recouvre(debuts: list[int], fins: list[int], s_min: float, s_max: float) -> bool:
    """Vrai si [s_min, s_max] touche l'un des intervalles disjoints triés."""
    k = bisect.bisect_right(debuts, s_max) - 1
    return k >= 0 and fins[k] >= s_min


def retirer_ce_que_le_coffre_a(root: Path, par: dict, bilan: Counter) -> None:
    """Retire de ``par`` toute identité déjà au coffre (shards de la famille qui recouvrent la période).

    7/12/2026 (Florent : certification « ultra rapide », « sans casser les données ») : la « période » était tout
    l'écart entre la plus ancienne et la plus récente ligne (bbo : 4 752 morceaux, 38 Go, pour des lignes de 4 jours).
    Même règle qu'avant — la copie au coffre d'une ligne est à ± 1 jour d'elle —, appliquée à CHAQUE ligne : seuls les
    morceaux qui recouvrent la fenêtre d'au moins une ligne sont relus, une partie de ceux d'avant, jamais d'autres.
    Quoi qu'il arrive, le scelleur reste l'arbitre des doublons : rien ne peut être perdu."""
    index = json.loads((root / INDEX).read_text(encoding="utf-8"))
    for famille, lignes in par.items():
        if not lignes:
            continue
        debuts, fins = _fenetres(v[0] for v in lignes.values())
        shards = [s for s in index.get("shards", []) if s.get("famille") == famille
                  and _recouvre(debuts, fins, s.get("ts_min_ms") or 9e18, s.get("ts_max_ms") or 0)]
        avant = len(lignes)
        for s in shards:
            try:
                with ouvrir_lecture(root / s["shard"], "rt", encoding="utf-8") as g:
                    for ligne in g:
                        try:
                            cle = _empreinte(C.identite(json.loads(ligne), famille))
                        except (ValueError, TypeError):
                            continue
                        lignes.pop(cle, None)
            except OSError:
                bilan[f"shard_illisible:{famille}"] += 1
        bilan[f"deja_au_coffre:{famille}"] += avant - len(lignes)
        bilan[f"a_verser:{famille}"] += len(lignes)
        bilan[f"shards_lus:{famille}"] += len(shards)


def empreinte_de_l_entree(root: Path, familles: set[str]) -> str:
    """Ce dont dépend le résultat, hors coffre : chaque fichier de quarantaine (nom, taille, date), le code des règles
    de certification et des identités (``coffre_certifie.py``), et les familles demandées."""
    import hashlib

    h = hashlib.sha256()
    dossier = root / QUARANTAINE
    for f in sorted(dossier.rglob("*")) if dossier.is_dir() else []:
        if f.is_file():
            st = f.stat()
            h.update(f"{f.relative_to(dossier).as_posix()}|{st.st_size}|{st.st_mtime_ns}\n".encode())
    h.update(Path(C.__file__).read_bytes())
    import inspect

    import sceller_coffre_local as S                   # son horloge primaire choisit les fragments comparés

    # 8/12/2026 : seules les deux fonctions du scelleur dont dépend cette réparation (`_ts_primaire` date une ligne,
    # `_tronc` nomme un ruban ; leurs constantes viennent de coffre_certifie.py, pris en entier ci-dessus). Avant : le
    # fichier ENTIER du scelleur, modifié à chaque amélioration → 1 h 19 refaites à chaque passe pour 0 ligne à verser.
    for fonction in (S._ts_primaire, S._tronc):
        h.update(inspect.getsource(fonction).encode("utf-8"))
    h.update(S._ROTATION.pattern.encode("utf-8"))
    h.update(Path(__file__).read_bytes())               # et ce fichier lui-même
    h.update(json.dumps(sorted(familles)).encode())
    return h.hexdigest()


def _rien_de_neuf(root: Path, entree: str) -> bool:
    """Vrai si le dernier passage RÉEL avait la même entrée et plus rien à verser (tout au coffre ou en attente)."""
    try:
        passages = json.loads((root / RAPPORT).read_text(encoding="utf-8")).get("passages") or []
    except (OSError, ValueError):
        return False
    reels = [p for p in passages if isinstance(p, dict) and not p.get("plan")]
    if not reels or reels[-1].get("empreinte_entree") != entree:
        return False
    return sum(int(v) for k, v in (reels[-1].get("bilan") or {}).items() if str(k).startswith("a_verser:")) == 0


def retirer_ce_qui_attend_le_certificateur(root: Path, par: dict, bilan: Counter) -> None:
    """Retire de ``par`` toute identité déjà versée par une réparation précédente dont le ruban attend encore dans
    runtime/history (5/12/2026 : la réparation ne scelle plus elle-même, le Certificateur le fait dans le même passage ;
    si ce scellement n'a pas eu lieu — fenêtre fermée, panne —, la réparation suivante ne reverse rien en double).
    Un ruban déjà scellé ne change rien : ses identités sont aussi au coffre."""
    historique: dict[str, Any] = {}
    try:
        historique = json.loads((root / RAPPORT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    noms = {str(n) for passage in historique.get("passages") or [] for n in passage.get("rubans") or []}
    for nom in sorted(noms):
        chemin = root / HISTOIRE / nom
        detecte = C.detecter_famille(nom)
        if detecte is None or not chemin.is_file() or not par.get(detecte[0]):
            continue
        famille = detecte[0]
        lignes = par[famille]
        avant = len(lignes)
        try:
            with ouvrir_lecture(chemin, "rt", encoding="utf-8") as g:
                for ligne in g:
                    try:
                        lignes.pop(_empreinte(C.identite(json.loads(ligne), famille)), None)
                    except (ValueError, TypeError):
                        continue
        except OSError:
            bilan[f"ruban_en_attente_illisible:{famille}"] += 1
            continue
        if avant != len(lignes):
            bilan[f"deja_verse_en_attente_du_certificateur:{famille}"] += avant - len(lignes)
            bilan[f"a_verser:{famille}"] -= avant - len(lignes)


def verser(root: Path, par: dict, now_ms: int) -> list[str]:
    """Relit la quarantaine et verse, UNE fois, chaque ligne dont l'identité manque au coffre : un ruban de transit
    par (famille, ruban d'origine), au nom que le certificateur reconnaît. La quarantaine n'est jamais modifiée."""
    restants = {f: set(lignes) for f, lignes in par.items()}
    sorties: dict[tuple[str, str], Any] = {}
    noms: dict[tuple[str, str], tuple[str, Path]] = {}
    comptes: Counter = Counter()
    try:
        for lot, famille, tronc, raison, rec in lire_quarantaine(root, set(restants)):
            norm, decision, _ = C.certifier_record(rec, famille=famille, source=str(rec.get("source") or tronc),
                                                   now_ms=now_ms)
            if decision == C.QUARANTAINE:
                continue
            cle = _empreinte(C.identite(norm, famille))
            if cle not in restants.get(famille, ()):
                continue
            restants[famille].discard(cle)                 # une seule fois, même si plusieurs lots l'ont écartée
            g = (famille, tronc)
            if g not in sorties:
                nom = f"{tronc}_{zlib.crc32(f'{famille}|{tronc}|reparation'.encode()):010d}{int(time.time()):010d}.jsonl.gz"  # zstd-ok: écrit un fragment gzip, converti ensuite par l'étape zstd
                detecte = C.detecter_famille(nom)
                if detecte is None or detecte[0] != famille:
                    print(f"  [!] {famille}/{tronc} : {nom} ne serait pas reconnu ({detecte}) : non versé")
                    sorties[g] = None
                    continue
                part = root / HISTOIRE / (nom + ".part")
                part.parent.mkdir(parents=True, exist_ok=True)
                noms[g] = (nom, part)
                sorties[g] = gzip.open(part, "wt", encoding="utf-8", newline="\n")
            if sorties[g] is None:
                continue
            sorties[g].write(json.dumps(annoter(rec, "repare_depuis_quarantaine", {
                "lot": lot, "raison_initiale": raison, "outil": "tools/reparer_quarantaine.py"}),
                ensure_ascii=False, separators=(",", ":")) + "\n")
            comptes[g] += 1
    finally:
        for h in sorties.values():
            if h is not None:
                h.close()
    rubans: list[str] = []
    for g, (nom, part) in noms.items():
        os.replace(part, root / HISTOIRE / nom)
        rubans.append(nom)
        print(f"  ruban {nom} : {comptes[g]:,} ligne(s) réparée(s)", flush=True)
    return rubans


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        try:  # noqa: SIM105
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--familles", nargs="*", default=[])
    p.add_argument("--plan", action="store_true", help="compte seulement : rien n'est versé ni scellé")
    p.add_argument("--now-ms", type=int, default=0)
    p.add_argument("--sans-scellement", action="store_true",
                   help="option conservée (5/12/2026) : la réparation ne scelle jamais, le Certificateur le fait")
    a = p.parse_args(argv)
    root = Path(a.racine).resolve()
    now_ms = a.now_ms or int(time.time() * 1000)
    # 6/12/2026 (« Améliore la vitesse […] toutes les étapes ») : même quarantaine, mêmes règles et un passage précédent
    # qui n'avait plus rien à verser donnent le même résultat (le coffre ne fait que grandir) : rien à relire.
    entree = empreinte_de_l_entree(root, set(a.familles))
    if not a.plan and _rien_de_neuf(root, entree):
        print("  quarantaine et règles inchangées depuis le dernier passage, qui n'avait plus rien à verser : "
              "rien à relire", flush=True)
        return 0
    par, bilan = candidats(root, set(a.familles) or None, now_ms)
    retirer_ce_que_le_coffre_a(root, par, bilan)
    retirer_ce_qui_attend_le_certificateur(root, par, bilan)
    for k, v in sorted(bilan.items()):
        print(f"  {k:<50} {v:>12,}", flush=True)
    rubans: list[str] = []
    code = 0
    if not a.plan and any(par.values()):
        rubans = verser(root, par, now_ms)
        # 5/12/2026, Florent : « tout doit passer par certificateur ». La réparation ne scelle plus elle-même : ses
        # rubans attendent dans runtime/history, que l'étape de scellement du Certificateur dépose au coffre dans le
        # même passage (elle tourne juste avant cette étape).
        if rubans:
            print(f"  {len(rubans)} ruban(s) prêt(s) dans runtime/history : déposés au coffre par l'étape de "
                  "scellement du Certificateur", flush=True)
    rapport = {"genere_ms": int(time.time() * 1000), "plan": a.plan, "bilan": dict(bilan), "rubans": rubans,
               "empreinte_entree": entree,
               "regle": "recertifiee aujourd'hui + absente du coffre par identite ; quarantaine jamais modifiee"}
    historique = {"passages": []}
    try:
        historique = json.loads((root / RAPPORT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    historique["passages"] = (historique.get("passages") or [])[-19:] + [rapport]
    (root / RAPPORT).write_text(json.dumps(historique, ensure_ascii=False, indent=1), encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
