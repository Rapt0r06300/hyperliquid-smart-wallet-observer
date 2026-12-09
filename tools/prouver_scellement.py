r"""Preuve de scellement PAR IDENTITÉ des fichiers « à prouver » du recensement : 100 % sans un seul doublon.

    tools\python\python.exe tools\prouver_scellement.py --plan       mesure, n'écrit que le rapport
    tools\python\python.exe tools\prouver_scellement.py              prouve, verse les seules lignes absentes, fait sceller

Un fichier est « à prouver » quand son contenu a sans doute été scellé, mais que l'état du certificateur n'en garde
plus la trace (session antérieure à la règle de l'archiveur du 11/11/2026, rotation dont le préfixe est sorti de
l'historique). Le sceller en entier redéposerait ce que le coffre a déjà (vu le 23/11 : 784 648 lignes BBO) ;
l'ignorer laisserait peut-être des lignes hors du coffre. Ici, chaque ligne est certifiée avec les règles d'aujourd'hui
et son IDENTITÉ (celle du coffre) est cherchée dans les shards de la même famille qui recouvrent sa période :
- toutes présentes -> le fichier est PROUVÉ scellé (``runtime/coffre_certifie/PREUVES_SCELLEMENT.json``, que le
  recensement lit : taille et date du fichier doivent correspondre) ;
- des absentes -> elles seules sont versées, une fois, marquées ``prouve_absent_du_coffre``, dans un ruban de
  transit scellé par le certificateur habituel. Les fichiers prouvés ne sont jamais modifiés.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import time
import zlib
from collections import Counter
from pathlib import Path
from typing import Any

from hl_observer.datasets.flux_compresse import ouvrir_lecture

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from hl_observer.datasets import coffre_certifie as C  # noqa: E402

INDEX = Path("runtime") / "coffre_certifie" / "LOCAL_INDEX.json"
PREUVES = Path("runtime") / "coffre_certifie" / "PREUVES_SCELLEMENT.json"
#: 9/12/2026 : le 8/12, l'étape a planté après 45 min et son erreur n'était écrite qu'à l'écran (perdue). Chaque
#: erreur est désormais gardée ici, avec sa trace complète.
JOURNAL_ERREURS = Path("runtime") / "logs" / "coffre_certifie" / "preuves_erreurs.log"
HISTOIRE = Path("runtime") / "history"
MARGE_MS = 3_600_000


def _noter_erreur(root: Path, quoi: str, erreur: BaseException) -> None:
    """Ajoute l'erreur et sa trace complète au journal ; ne lève jamais (le journal ne doit pas masquer l'erreur)."""
    import traceback

    try:
        chemin = root / JOURNAL_ERREURS
        chemin.parent.mkdir(parents=True, exist_ok=True)
        trace = "".join(traceback.format_exception(type(erreur), erreur, erreur.__traceback__))
        with chemin.open("a", encoding="utf-8") as f:
            f.write(f"=== {time.strftime('%d/%m/%Y %H:%M:%S')} — {quoi} ===\n{trace}\n")
    except OSError:
        pass


def _ecrire_preuves(root: Path, preuves: dict) -> None:
    tmp = (root / PREUVES).with_name(PREUVES.name + ".tmp")
    tmp.write_text(json.dumps(preuves, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, root / PREUVES)


def _emp(identite: tuple) -> bytes:
    return hashlib.blake2b(repr(identite).encode("utf-8"), digest_size=16).digest()


def _ouvrir(chemin: Path):
    return ouvrir_lecture(chemin, "rt", encoding="utf-8", errors="replace")   # gzip, zstd ou clair


class Coffre:
    """Empreintes d'identité des shards d'une famille, lues à la demande et gardées en cache."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.index = json.loads((root / INDEX).read_text(encoding="utf-8"))
        self._cache: dict[str, set[bytes]] = {}

    def shards(self, famille: str, tmin: int, tmax: int) -> list[dict]:
        return [s for s in self.index.get("shards", []) if s.get("famille") == famille
                and (s.get("ts_max_ms") or 0) >= tmin - MARGE_MS and (s.get("ts_min_ms") or 9e18) <= tmax + MARGE_MS]

    def empreintes(self, shard: dict, famille: str) -> set[bytes]:
        cle = shard["shard"]
        if cle not in self._cache:
            ens: set[bytes] = set()
            try:
                with ouvrir_lecture(self.root / cle, "rt", encoding="utf-8") as g:
                    for ligne in g:
                        try:
                            ens.add(_emp(C.identite(json.loads(ligne), famille)))
                        except (ValueError, TypeError):
                            continue
            except OSError:
                pass
            if len(self._cache) > 64:                       # mémoire bornée : on garde les shards récents
                self._cache.pop(next(iter(self._cache)))
            self._cache[cle] = ens
        return self._cache[cle]


def prouver_un(root: Path, rel: str, famille: str, coffre: Coffre, now_ms: int, sortie) -> dict[str, Any]:
    """Compte présentes / absentes ; écrit les absentes dans ``sortie`` (ou rien si ``sortie`` est None)."""
    import sceller_coffre_local as S

    chemin = root / rel
    etat_initial = chemin.stat()

    def etat_stable() -> os.stat_result:
        etat = chemin.stat()
        if (
            etat_initial.st_dev, etat_initial.st_ino, etat_initial.st_size,
            etat_initial.st_mtime_ns, etat_initial.st_ctime_ns,
        ) != (
            etat.st_dev, etat.st_ino, etat.st_size, etat.st_mtime_ns, etat.st_ctime_ns,
        ):
            raise OSError(f"SOURCE_CHANGED_DURING_PROOF: {rel}")
        return etat

    lignes: list[tuple[int, bytes, dict]] = []
    bilan: Counter = Counter()
    with _ouvrir(chemin) as f:
        for brut in f:
            brut = brut.strip()
            if not brut:
                continue
            bilan["lues"] += 1
            try:
                rec = json.loads(brut)
            except ValueError:
                bilan["json_invalide"] += 1
                continue
            norm, decision, motif = C.certifier_record(rec, famille=famille, source=str(rec.get("source") or famille),
                                                       now_ms=now_ms)
            if decision == C.QUARANTAINE:
                bilan[f"refusee:{motif}"] += 1
                continue
            ts = S._ts_primaire(norm, famille)
            lignes.append((int(ts) if isinstance(ts, (int, float)) else 0, _emp(C.identite(norm, famille)), rec))
    if not lignes:
        etat_stable()
        return {"fichier": rel, **bilan, "presentes": 0, "absentes": 0}
    datees = [t for t, _, _ in lignes if t]
    tmin, tmax = (min(datees), max(datees)) if datees else (0, 9e18)
    connues: set[bytes] = set()
    for s in coffre.shards(famille, tmin, tmax):
        connues |= coffre.empreintes(s, famille)
    vues: set[bytes] = set()
    presentes = absentes = 0
    for _, cle, rec in lignes:
        if cle in connues:
            presentes += 1
        elif cle not in vues:
            absentes += 1
            vues.add(cle)
            if sortie is not None:
                from reparer_quarantaine import annoter  # même règle : jamais toucher un checksum

                sortie.write(json.dumps(annoter(rec, "prouve_absent_du_coffre", {
                    "fichier": rel, "outil": "tools/prouver_scellement.py"}),
                    ensure_ascii=False, separators=(",", ":")) + "\n")
    st = etat_stable()
    return {"fichier": rel, **bilan, "presentes": presentes, "absentes": absentes, "famille": famille,
            "taille": st.st_size, "mtime_ns": st.st_mtime_ns}


def main(argv: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        try:  # noqa: SIM105
            flux.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--plan", action="store_true")
    p.add_argument("--vivants", action="store_true", help="prouve aussi les rotations des dossiers de collecte vivants")
    p.add_argument("--now-ms", type=int, default=0)
    p.add_argument("--sans-scellement", action="store_true",
                   help="option conservée (5/12/2026) : la preuve ne scelle jamais, le Certificateur le fait")
    a = p.parse_args(argv)
    root = Path(a.racine).resolve()
    now_ms = a.now_ms or int(time.time() * 1000)
    from hl_observer.datasets import recensement_donnees as R

    # 6/12/2026 (« certification aussi » ultra rapide) : seule la liste « À PROUVER » sert ici (le parcours des
    # fichiers) ; l'audit des magasins (24 à 27 min mesurées) n'y servait à rien — mêmes verdicts sans lui.
    rapport = R.recenser(root, max_listes=1_000_000, audit_des_magasins=False)
    a_prouver = rapport["listes"].get("A_PROUVER", [])
    print(f"  {len(a_prouver)} fichier(s) a prouver", flush=True)
    coffre = Coffre(root)
    preuves = {}
    try:
        preuves = json.loads((root / PREUVES).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    rubans: list[str] = []
    resultats = []
    echecs = 0
    for x in sorted(a_prouver, key=lambda x: x["fichier"]):
        if x["fichier"].startswith(("runtime/data/", "runtime/research_lab/data/")) and not a.vivants:
            # 23/11 : une rotation VIVANTE est aussi scellée par la campagne, qui précharge désormais les identités ;
            # la prouver ici ferait la course avec elle (148 526 micro-BBO doublés ce jour-là)
            continue
        rel = x["fichier"]
        fam = (x.get("famille") or [None])[0]
        if fam is None:
            continue
        sortie = part = nom = None
        if not a.plan:
            tronc = Path(rel).name.split(".")[0]
            import re
            tronc = re.sub(r"_\d{10,}$", "", tronc)
            nom = f"{tronc}_{zlib.crc32(rel.encode()):010d}{int(time.time() * 1000) % 10**13:013d}.jsonl.gz"  # zstd-ok: écrit un fragment gzip, converti ensuite par l'étape zstd
            detecte = C.detecter_famille(nom)
            if detecte is None or detecte[0] != fam:
                # famille reconnue par son CONTENU (ex. vault_episodes = fills_backfill) : le ruban prend le nom connu de
                # sa famille, la provenance reste dans l'étiquette de chaque ligne
                canon = next((n[:-6] for n, (f, _s) in C._FICHIERS_CONNUS.items() if f == fam), None)
                if canon:
                    nom = f"{canon}_{zlib.crc32(rel.encode()):010d}{int(time.time() * 1000) % 10**13:013d}.jsonl.gz"  # zstd-ok: écrit un fragment gzip, converti ensuite par l'étape zstd
                    detecte = C.detecter_famille(nom)
            if detecte is None or detecte[0] != fam:
                print(f"  [!] {rel} : le ruban {nom} ne serait pas reconnu ({detecte}) : fichier laissé à prouver")
                continue
            part = root / HISTOIRE / (nom + ".part")
            part.parent.mkdir(parents=True, exist_ok=True)
            sortie = gzip.open(part, "wt", encoding="utf-8", newline="\n")
        try:
            r = prouver_un(root, rel, fam, coffre, now_ms, sortie)
        except BaseException as erreur:
            if sortie is not None:
                sortie.close()
            if part is not None:
                part.unlink(missing_ok=True)
            if not isinstance(erreur, Exception):
                raise                       # arrêt demandé (Ctrl+C...) : on s'arrête net, comme avant
            # 9/12/2026 : UN fichier en échec n'emporte plus tout le travail de l'étape. Lui n'est pas noté prouvé
            # (il reste « à prouver », réessayé au passage suivant) ; son erreur est gardée ; l'étape rendra 1.
            echecs += 1
            _noter_erreur(root, f"fichier {rel}", erreur)
            print(f"  [!] {rel} : {type(erreur).__name__}: {erreur} -> laissé « à prouver », réessayé au passage "
                  f"suivant (détail : {JOURNAL_ERREURS.as_posix()})", flush=True)
            continue
        finally:
            if sortie is not None and not sortie.closed:
                sortie.close()
        resultats.append(r)
        print(f"  {rel[:90]:<90} presentes {r['presentes']:>9,} absentes {r['absentes']:>9,}", flush=True)
        if not a.plan:
            if r["absentes"]:
                os.replace(part, root / HISTOIRE / nom)
                rubans.append(nom)
            elif part is not None and part.exists():
                part.unlink()
            preuves[rel] = {"taille": r.get("taille"), "mtime_ns": r.get("mtime_ns"), "famille": fam,
                            "presentes": r["presentes"], "absentes_versees": r["absentes"],
                            "ruban_des_absentes": nom if r["absentes"] else None, "prouve_ms": now_ms}
            _ecrire_preuves(root, preuves)  # 9/12/2026 : noté au fil de l'eau, plus seulement à la toute fin
    code = 1 if echecs else 0
    # 5/12/2026, Florent : « tout doit passer par certificateur ». La preuve ne scelle plus elle-même : les lignes
    # absentes attendent dans runtime/history, que l'étape de scellement du Certificateur dépose au coffre dans le même
    # passage (la preuve tourne juste avant cette étape). La preuve est notée : elles ne seront jamais reversées.
    if rubans:
        print(f"  {len(rubans)} ruban(s) de lignes absentes prêt(s) dans runtime/history : déposés au coffre par "
              "l'étape de scellement du Certificateur", flush=True)
    # 9/12/2026 : l'écriture unique de fin est remplacée par l'écriture après chaque fichier prouvé (ci-dessus).
    tot = Counter()
    for r in resultats:
        tot["presentes"] += r["presentes"]
        tot["absentes"] += r["absentes"]
    print(f"  bilan : {len(resultats)} fichier(s), {tot['presentes']:,} lignes deja au coffre, {tot['absentes']:,} absentes"
          + ("" if a.plan else f" (versees dans {len(rubans)} ruban(s))"), flush=True)
    if echecs:
        print(f"  {echecs} fichier(s) en échec, laissés « à prouver » : détail dans {JOURNAL_ERREURS.as_posix()}",
              flush=True)
    return code


def lancer(argv: list[str] | None = None) -> int:
    """Point d'entrée du Certificateur : comme ``main``, mais une erreur hors des fichiers (recensement...) laisse
    aussi sa trace dans le journal avant de remonter (9/12/2026)."""
    try:
        return main(argv)
    except Exception as erreur:
        p = argparse.ArgumentParser(add_help=False)
        p.add_argument("--racine", default=str(RACINE))
        racine = Path(p.parse_known_args(argv)[0].racine).resolve()
        _noter_erreur(racine, "étape des preuves (hors fichiers)", erreur)
        raise


if __name__ == "__main__":
    raise SystemExit(lancer())
