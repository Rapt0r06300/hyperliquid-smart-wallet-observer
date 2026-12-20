r"""COPIE DU DÉPÔT PUBLIC VERS LE DÉPÔT PRIVÉ, rangée et vérifiée (20/12/2026). Rien n'est supprimé au public.

    tools\python\python.exe -I tools\copier_public_vers_prive.py              (plan : ne touche à rien)
    tools\python\python.exe -I tools\copier_public_vers_prive.py --faire      (copie ce qui manque, reprend aux reçus)

POURQUOI. Florent, 20/12/2026 : « Tout doit être envoyé sur github proprement et rapidement », « Aucune famille oubliée
ni aucun octet ». Le dépôt public (hyperliquid-smart-wallet-observer) garde 2,6 To de NOS données : ticks locaux,
collectes cloud, campagnes de collecte d'octobre (data-v2), capsules de secours (alina-recovery), anciens index. Le coffre
(coffre-local-*) est déjà copié par ``migrer_coffre_prive.py`` : il n'est pas recopié ici.

RANGEMENT.
* Ticks, collectes cloud et le reste : même nom de pièce, dans ``<release>.prive`` (puis ``.prive.suiteN`` au-delà de
  950 pièces). ``coffre_en_ligne.depot_du_tag`` les lit déjà au privé.
* Campagnes data-v2 et capsules alina-recovery (des dizaines de petites pièces par release, 158 000 en tout ; GitHub
  n'accepte qu'environ 500 créations par heure) : UNE archive tar par release (coupée en ``__pK`` sous 1,8 Go), avec son
  manifeste (``MANIFESTE_COPIE_PUBLIC_PRIVE.json`` : dépôt et release d'origine, chaque pièce, sa taille, son empreinte),
  dans ``archive-<famille>-<AAAA-MM>.prive`` (mois de création de la release publique). L'archive est reproductible
  (mêmes octets à chaque construction) : une reprise reconnaît ce qui est déjà au privé.

CONTRÔLES. Chaque pièce téléchargée doit avoir l'empreinte que GitHub publie au public ; chaque pièce envoyée doit avoir
au privé l'empreinte calculée ici ; sinon rien n'est inscrit. Un contenu différent sous un nom déjà pris au privé n'est
jamais écrasé. Le dépôt privé est confirmé (``verifier_depot_prive``) avant le premier téléchargement. Un refus de rythme
de GitHub fait attendre 20 min puis reprendre. Reçus : ``runtime/donnees_en_ligne/COPIE_PUBLIC_PRIVE.ndjson``.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import donnees_vers_releases as DV  # noqa: E402

RACINE = Path(__file__).resolve().parents[1]
CEL = DV.CEL
RECUS = Path("runtime") / "donnees_en_ligne" / "COPIE_PUBLIC_PRIVE.ndjson"
VERROU = Path("runtime") / "donnees_en_ligne" / "COPIE_PUBLIC_PRIVE.lock"
DOSSIER_TMP = Path("runtime") / "donnees_en_ligne" / "tmp_copie_public_prive"
MANIFESTE = "MANIFESTE_COPIE_PUBLIC_PRIVE.json"
SCHEMA = "hypersmart.copie_public_prive.v1"
PIECES_PAR_RELEASE = DV.PIECES_PAR_RELEASE_PLEINE          # 950 : GitHub refuse la 1 001e pièce d'une release
LIMITE_ARCHIVE_O = 1_800_000_000                            # sous les 2 Gio d'une pièce GitHub, en-têtes tar compris
PAUSE_S = 12.0                                              # même rythme que l'envoi du labo
ATTENTE_RYTHME_S = 1200.0
ESSAIS_RYTHME = 6
#: 20/12/2026 : un téléchargement plafonne à 10-12 Mo/s, un envoi à 16-19 Mo/s : plusieurs à la fois
FILS_LECTURE = 2
FILS_ENVOI = 2
#: 20/12/2026 : la copie et l'envoi du labo partagent la limite de GitHub (~500 créations par heure). Un refus arrête net
#: l'envoi des données locales (les plus précieuses) : pendant qu'il tourne, la copie espace ses débuts d'envoi.
PAUSE_PENDANT_ENVOI_S = 24.0
RELIRE_ENVOI_DU_LABO_S = 60.0
#: 20/12/2026 05:30 : la copie lit le journal partagé des créations (``DV.CREATIONS_GITHUB``) et prend la place qui
#: reste sous ce budget prudent (GitHub : ≈ 500 par heure, 80 par minute ; marge pour les autres outils du compte).
#: Les 24 s ne servent plus que si l'envoi qui tient le verrou n'écrit pas ce journal (code d'avant).
BUDGET_HEURE = 400
BUDGET_MINUTE = 30
ATTENTE_CONFIRMATION_S = 120.0                              # un raté passager de GitHub (401, 502…)
ESSAIS_CONFIRMATION = 5
MARGE_DISQUE = 20_000_000_000
_SUITE = re.compile(r"\.suite(?:[2-9]|[1-9][0-9]+)$")       # comme coffre_en_ligne._SUITE_DU_TAG
DEJA_COPIES = ("coffre-local-",)                            # migrer_coffre_prive.py : 827/827 le 19/12/2026
#: (préfixe du tag, famille) : ces releases partent en archive, une par release
EN_ARCHIVE = (("data-v2-campaign", "data-v2-campaign"), ("data-v2-", "data-v2"), ("alina-recovery-", "alina-recovery"))
NOTES = ("Copie PRIVÉE de NOS données publiées avant le 18/12/2026 sur hyperliquid-smart-wallet-observer (copie vérifiée "
         "par empreinte, rien supprimé au public). Archives : une par release d'origine, manifeste "
         f"{MANIFESTE} à l'intérieur.")


def famille_en_archive(tag: str) -> str | None:
    for prefixe, famille in EN_ARCHIVE:
        if tag.startswith(prefixe):
            return famille
    return None


def _rang(tag: str) -> int:
    if tag.startswith("ticks-locaux-"):
        return 0
    if tag.startswith("collecte-cloud-"):
        return 1
    famille = famille_en_archive(tag)
    return 2 if famille is None else (3 if famille.startswith("data-v2") else 4)


def plan(releases: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Les releases publiques à copier, dans l'ordre : ticks, collectes cloud, le reste, campagnes, capsules."""
    travaux = []
    for r in releases:
        tag = str(r["tag"])
        if tag.startswith(DEJA_COPIES) or CEL.depot_du_tag(tag) != CEL.DEPOT:
            continue
        famille = famille_en_archive(tag)
        travaux.append({"src": tag, "cree_le": str(r.get("cree_le") or ""), "mode": "archive" if famille else "meme",
                        "famille": famille})
    return sorted(travaux, key=lambda t: (_rang(t["src"]), t["src"]))


def tag_de_suite(base: str, k: int) -> str:
    return base if k <= 1 else f"{base}.suite{k}"


def recus(root: Path) -> set[tuple[str, str, str]]:
    chemin = Path(root) / RECUS
    if not chemin.is_file():
        return set()
    faits = set()
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        if ligne.strip():
            r = json.loads(ligne)
            faits.add((r["mode"], r["src"], r["nom"]))
    return faits


def _ajouter(root: Path, ligne: dict[str, Any]) -> None:
    chemin = Path(root) / RECUS
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with open(chemin, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _sha(chemin: Path) -> tuple[int, str]:
    h = hashlib.sha256()
    taille = 0
    with open(chemin, "rb") as f:
        while bloc := f.read(1 << 20):
            h.update(bloc)
            taille += len(bloc)
    return taille, h.hexdigest()


def _maintenant() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _parties(membres: list[tuple[str, dict[str, Any]]]) -> list[list[tuple[str, dict[str, Any]]]]:
    parties: list[list[tuple[str, dict[str, Any]]]] = [[]]
    cumul = 0
    for nom, info in membres:
        taille = int(info["taille"])
        if parties[-1] and cumul + taille > LIMITE_ARCHIVE_O:
            parties.append([])
            cumul = 0
        parties[-1].append((nom, info))
        cumul += taille
    return parties


def _archiver(destination: Path, manifeste: dict[str, Any], fichiers: list[tuple[str, Path]]) -> None:
    """Tar reproductible : mêmes entrées -> mêmes octets (dates, propriétaires et droits fixés)."""
    def entete(nom: str, taille: int) -> tarfile.TarInfo:
        info = tarfile.TarInfo(nom)
        info.size, info.mtime, info.mode, info.uid, info.gid, info.uname, info.gname = taille, 0, 0o644, 0, 0, "", ""
        return info

    brut = json.dumps(manifeste, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
    with tarfile.open(destination, "w", format=tarfile.GNU_FORMAT) as tar:
        tar.addfile(entete(MANIFESTE, len(brut)), io.BytesIO(brut))
        for nom, chemin in fichiers:
            with open(chemin, "rb") as f:
                tar.addfile(entete(nom, chemin.stat().st_size), f)


class _Pret:
    """Une pièce prête à partir : téléchargée (ou archive construite), empreintes du public vérifiées."""

    def __init__(self, *, mode: str, src: str, nom: str, base: str, chemin: Path, dossier: Path, digest: str,
                 taille: int, octets: int, ligne: dict[str, Any], message: str, lecture_s: float) -> None:
        self.mode, self.src, self.nom, self.base, self.chemin, self.dossier = mode, src, nom, base, chemin, dossier
        self.digest, self.taille, self.octets, self.ligne, self.message = digest, taille, octets, ligne, message
        self.lecture_s = lecture_s
        self.dst: str | None = None


class _Copie:
    """Des fils qui PRÉPARENT (téléchargent, vérifient, archivent) et des fils qui ENVOIENT au privé, reliés par une file
    courte. 20/12/2026 : un téléchargement plafonnait à 10-12 Mo/s et un envoi à 16-19 Mo/s : plusieurs de chaque à la
    fois. Le choix de la release et la place qu'y prend une pièce en route sont décidés sous un même verrou : aucune
    release ne déborde ; la limite de pièces reste exacte."""

    def __init__(self, gh: Any, root: Path, dossier_tmp: Path, *, pause_s: float, dormir: Callable[[float], Any],
                 horloge: Callable[[], float], libre: Callable[[Path], int], dire: Callable[[str], Any] | None,
                 limite: int | None, fils_lecture: int = 1, fils_envoi: int = 1,
                 envoi_du_labo: Callable[[], bool] | None = None,
                 creations: Callable[[], list[float] | None] | None = None,
                 horloge_murale: Callable[[], float] = time.time) -> None:
        self.gh, self.root, self.tmp = gh, Path(root), Path(dossier_tmp)
        # la SOURCE est lue au public, toujours : GitHubDeuxDepots lit l'index (donnees-en-ligne-index) au privé
        self.source = getattr(gh, "public", None) or gh
        self.pause_s, self.dormir, self.horloge, self.libre, self.dire, self.limite = pause_s, dormir, horloge, libre, dire, limite
        self.fils_lecture, self.fils_envoi = max(1, int(fils_lecture)), max(1, int(fils_envoi))
        self.envoi_du_labo = envoi_du_labo
        self.creations, self.horloge_murale = creations, horloge_murale
        self.faits = recus(self.root)
        self.prives: dict[str, Any] = {}
        self.dernier_envoi: float | None = None
        self._verrou = threading.Lock()           # bilan, reçus, numéros de dossier, pièces en vol
        self._verrou_place = threading.Lock()     # cache du privé, choix de la release, places réservées
        self._verrou_rythme = threading.Lock()    # écart entre deux débuts d'envoi
        self._verrou_taches = threading.Lock()    # la liste des pièces à préparer
        self.reservees: dict[str, int] = {}
        self.en_vol = 0
        self._numero = 0
        self.bilan: dict[str, Any] = {"releases": 0, "deja": 0, "copies": 0, "repris": 0, "octets": 0,
                                      "attentes_rythme": 0, "problemes": [], "arrete": None}

    # -------------------------------------------------------------------------------------------------- outils
    def fini(self) -> bool:
        return bool(self.bilan["arrete"]) or (self.limite is not None and self.bilan["copies"] >= self.limite)

    def assez(self) -> bool:
        """La limite est-elle atteinte, en comptant les pièces déjà en route ?"""
        with self._verrou:
            return self.limite is not None and self.bilan["copies"] + self.en_vol >= self.limite

    def compter(self, cle: str, n: int = 1) -> None:
        with self._verrou:
            self.bilan[cle] += n

    def arreter(self, raison: str) -> None:
        with self._verrou:
            self.bilan["arrete"] = self.bilan["arrete"] or raison[:300]

    def inscrire(self, ligne: dict[str, Any]) -> None:
        with self._verrou:
            _ajouter(self.root, ligne)

    def pieces_prive(self, tag: str, *, relire: bool = False) -> Any:
        if relire or tag not in self.prives:
            self.prives[tag] = self.gh.pieces(tag)
        return self.prives[tag]

    def probleme(self, piece: str, raison: str) -> None:
        with self._verrou:
            self.bilan["problemes"].append({"piece": piece, "raison": raison})
        if self.dire:
            self.dire(f"PROBLÈME {piece} : {raison}")

    def place(self, octets: int) -> bool:
        if self.libre(self.tmp) < octets + MARGE_DISQUE:
            self.arreter(f"disque : pas la place de {octets / 1e9:.2f} Go plus {MARGE_DISQUE / 1e9:.0f} Go gardés libres")
            return False
        return True

    def dossier_neuf(self) -> Path:
        """Un dossier par pièce : le nom de la pièce envoyée est celui du fichier, deux pièces homonymes ne se
        marchent pas dessus."""
        with self._verrou:
            self._numero += 1
            dossier = self.tmp / f"{self._numero:06d}"
        shutil.rmtree(dossier, ignore_errors=True)
        dossier.mkdir(parents=True)
        return dossier

    def ou_va(self, base: str, piece: str, *, reserver: bool = False) -> tuple[str, dict[str, Any] | None]:
        """La release privée d'une pièce dans la suite ``base``, ``base.suite2``… : celle qui l'a déjà, sinon la
        première qui a encore la place (pièces reçues + pièces en route ; l'envoi du labo y dépose aussi les siennes),
        sinon une nouvelle. ``reserver`` : la place est prise pour la pièce jusqu'à ``liberer``.
        Une pièce « commencée » (envoi interrompu : taille annoncée, AUCUNE empreinte) occupe son nom dans sa release
        sans rien contenir : GitHub y refuse un second envoi, la pièce va dans une autre release de la suite (rien
        n'est effacé)."""
        with self._verrou_place:
            libre_ici = None
            k = 1
            while True:
                tag = tag_de_suite(base, k)
                pieces = self.pieces_prive(tag)
                occupees = (len(pieces) if pieces is not None else 0) + self.reservees.get(tag, 0)
                if pieces is not None and piece in pieces:
                    if (pieces[piece] or {}).get("digest"):
                        return tag, pieces[piece]
                elif libre_ici is None and occupees < PIECES_PAR_RELEASE:
                    libre_ici = tag
                if pieces is None and libre_ici is not None:
                    if reserver:
                        self.reservees[libre_ici] = self.reservees.get(libre_ici, 0) + 1
                    return libre_ici, None
                k += 1

    def liberer(self, tag: str) -> None:
        with self._verrou_place:
            self.reservees[tag] = self.reservees.get(tag, 0) - 1

    def deja_au_prive(self, ligne: dict[str, Any], deja: dict[str, Any]) -> None:
        if deja.get("digest") == ligne["digest"] and deja.get("taille") == ligne["taille"]:
            self.inscrire({**ligne, "copie_le": _maintenant(), "deja_recue_au_prive": True})
            self.compter("repris")
        else:
            self.probleme(f"{ligne['dst']}/{ligne['nom']}", "NOM_PRIS_AU_PRIVE_PAR_UN_AUTRE_CONTENU")

    # ----------------------------------------------------------------------- la liste des pièces à préparer
    def taches(self, travaux: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        for travail in travaux:
            if self.fini() or self.assez():
                return
            try:
                publiques = self.source.pieces(travail["src"]) or {}
                yield from (self.taches_meme(travail, publiques) if travail["mode"] == "meme"
                            else self.taches_archive(travail, publiques))
            except Exception as exc:  # noqa: BLE001 — une release en panne ne bloque pas les autres
                self.probleme(travail["src"], f"ERREUR: {exc}"[:300])
                if isinstance(exc, DV.DepotPasPrive) or DV.REFUS_DE_RYTHME.search(str(exc)):
                    self.arreter(str(exc))

    def taches_meme(self, travail: dict[str, Any], publiques: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """Même nom de pièce, dans ``<release>.prive`` (X et X.suite2 du public -> la suite de X.prive)."""
        src = travail["src"]
        base = _SUITE.sub("", src) + CEL.MARQUE_PRIVE
        for nom in sorted(publiques):
            if self.fini() or self.assez():
                return
            if ("meme", src, nom) in self.faits:
                self.compter("deja")
                continue
            info = publiques[nom]
            digest, taille = str(info.get("digest") or ""), int(info["taille"])
            dst, deja = self.ou_va(base, nom)
            ligne = {"mode": "meme", "src": src, "nom": nom, "dst": dst, "digest": digest, "taille": taille}
            if deja is not None:                       # déjà au privé : rien à télécharger
                self.deja_au_prive(ligne, deja)
                continue
            if not digest.startswith("sha256:"):
                self.probleme(f"{src}/{nom}", "PAS_D_EMPREINTE_PUBLIEE_AU_PUBLIC")
                continue
            yield {"mode": "meme", "src": src, "nom": nom, "base": base, "digest": digest, "taille": taille,
                   "ligne": ligne}

    def taches_archive(self, travail: dict[str, Any], publiques: dict[str, Any]) -> Iterator[dict[str, Any]]:
        """Une archive tar reproductible par release (coupée en parties), manifeste dedans, rangée par famille/mois."""
        src = travail["src"]
        mois = (travail["cree_le"] or "0000-00")[:7]
        base = f"archive-{travail['famille']}-{mois}{CEL.MARQUE_PRIVE}"
        parties = _parties(sorted(publiques.items()))
        for k, partie in enumerate(parties, 1):
            if self.fini() or self.assez():
                return
            piece = f"{src}.tar" if len(parties) == 1 else f"{src}__p{k}.tar"
            if ("archive", src, piece) in self.faits:
                self.compter("deja")
                continue
            sans = [nom for nom, info in partie if not str(info.get("digest") or "").startswith("sha256:")]
            if sans:
                self.probleme(f"{src}/{sans[0]}", "PAS_D_EMPREINTE_PUBLIEE_AU_PUBLIC")
                continue
            yield {"mode": "archive", "src": src, "nom": piece, "base": base, "partie": partie, "k": k,
                   "parties": len(parties), "cree_le": travail["cree_le"]}

    # ------------------------------------------------------------------------------- préparer UNE pièce
    def preparer(self, t: dict[str, Any]) -> _Pret | None:
        return self.preparer_meme(t) if t["mode"] == "meme" else self.preparer_archive(t)

    def preparer_meme(self, t: dict[str, Any]) -> _Pret | None:
        src, nom, digest, taille = t["src"], t["nom"], t["digest"], t["taille"]
        if not self.place(taille):
            return None
        dossier = self.dossier_neuf()
        chemin = dossier / nom
        t0 = time.monotonic()
        try:
            self.source.telecharger_piece(src, nom, chemin)
            bon = _sha(chemin) == (taille, digest.removeprefix("sha256:"))
        except BaseException:
            shutil.rmtree(dossier, ignore_errors=True)
            raise
        if not bon:
            shutil.rmtree(dossier, ignore_errors=True)
            self.probleme(f"{src}/{nom}", "TELECHARGEMENT_DIFFERENT_DU_PUBLIC")
            return None
        return _Pret(mode="meme", src=src, nom=nom, base=t["base"], chemin=chemin, dossier=dossier, digest=digest,
                     taille=taille, octets=taille, ligne=t["ligne"], message=f"{taille / 1e6:.0f} Mo copiés, empreinte vérifiée",
                     lecture_s=time.monotonic() - t0)

    def preparer_archive(self, t: dict[str, Any]) -> _Pret | None:
        src, piece, partie = t["src"], t["nom"], t["partie"]
        octets = sum(int(info["taille"]) for _, info in partie)
        if not self.place(2 * octets):
            return None
        dossier = self.dossier_neuf()
        t0 = time.monotonic()
        try:
            (dossier / "pieces").mkdir()
            fichiers = []
            abime = None
            for nom, info in partie:
                chemin = dossier / "pieces" / nom
                self.source.telecharger_piece(src, nom, chemin)
                if _sha(chemin) != (int(info["taille"]), str(info["digest"]).removeprefix("sha256:")):
                    abime = nom
                    break
                fichiers.append((nom, chemin))
            if abime:
                shutil.rmtree(dossier, ignore_errors=True)
                self.probleme(f"{src}/{abime}", "TELECHARGEMENT_DIFFERENT_DU_PUBLIC")
                return None
            manifeste = {"schema": SCHEMA, "source": {"depot": CEL.DEPOT, "tag": src},
                         "cree_le_public": t["cree_le"], "partie": t["k"], "parties": t["parties"],
                         "pieces": [{"nom": nom, "taille": int(info["taille"]), "digest": str(info["digest"])}
                                    for nom, info in partie]}
            archive = dossier / piece
            _archiver(archive, manifeste, fichiers)
            shutil.rmtree(dossier / "pieces", ignore_errors=True)
            taille, sha = _sha(archive)
        except BaseException:
            shutil.rmtree(dossier, ignore_errors=True)
            raise
        ligne = {"mode": "archive", "src": src, "nom": piece, "dst": None, "digest": "sha256:" + sha, "taille": taille,
                 "octets_d_origine": octets, "pieces": manifeste["pieces"]}
        return _Pret(mode="archive", src=src, nom=piece, base=t["base"], chemin=archive, dossier=dossier,
                     digest="sha256:" + sha, taille=taille, octets=octets, ligne=ligne,
                     message=f"{len(partie)} pièces, {octets / 1e6:.0f} Mo, empreintes vérifiées",
                     lecture_s=time.monotonic() - t0)

    # ------------------------------------------------------------------------------------------- ENVOYER
    def envoyer(self, dst: str, chemin: Path) -> None:
        with self._verrou_place:
            if self.pieces_prive(dst) is None:
                self.gh.creer_release(dst, dst, NOTES)
                self.prives[dst] = {}
        for essai in range(ESSAIS_RYTHME + 1):
            with self._verrou_rythme:
                recentes = self.creations() if self.creations is not None else None
                pause = self.pause_s
                if recentes is None and pause and self.envoi_du_labo is not None and self.envoi_du_labo():
                    pause = max(pause, PAUSE_PENDANT_ENVOI_S)
                if pause and self.dernier_envoi is not None:
                    attente = pause - (self.horloge() - self.dernier_envoi)
                    if attente > 0:
                        self.dormir(attente)
                while recentes is not None:                 # la place qui reste sous le budget partagé
                    attente = attente_budget(recentes, self.horloge_murale())
                    if attente <= 0:
                        break
                    self.dormir(min(attente, 60.0))
                    recentes = self.creations()
                self.dernier_envoi = self.horloge()
            try:
                self.gh.envoyer(dst, chemin)
                return
            except Exception as exc:
                if essai < ESSAIS_RYTHME and DV.REFUS_DE_RYTHME.search(str(exc)):
                    self.compter("attentes_rythme")
                    if self.dire:
                        self.dire(f"GitHub demande de ralentir : j'attends {ATTENTE_RYTHME_S / 60:.0f} min")
                    self.dormir(ATTENTE_RYTHME_S)
                    continue
                raise

    def recu_au_prive(self, dst: str, nom: str, digest: str, taille: int) -> bool:
        with self._verrou_place:
            recu = (self.pieces_prive(dst, relire=True) or {}).get(nom) or {}
        return recu.get("digest") == digest and recu.get("taille") == taille

    def livrer(self, pret: _Pret) -> None:
        with self._verrou:
            if self.limite is not None and self.bilan["copies"] + self.en_vol >= self.limite:
                return                                  # la limite est déjà prise par les pièces en route
            self.en_vol += 1
        try:
            dst, deja = self.ou_va(pret.base, pret.nom, reserver=True)
            pret.dst = dst
            ligne = {**pret.ligne, "dst": dst}
            if deja is not None:
                self.deja_au_prive(ligne, deja)
                return
            try:
                t1 = time.monotonic()
                self.envoyer(dst, pret.chemin)
                envoi_s = time.monotonic() - t1
                if not self.recu_au_prive(dst, pret.nom, pret.digest, pret.taille):
                    self.probleme(f"{dst}/{pret.nom}", "EMPREINTE_DIFFERENTE_AU_PRIVE")
                    return
                self.inscrire({**ligne, "copie_le": _maintenant()})
                self.compter("copies")
                self.compter("octets", pret.octets)
            finally:
                self.liberer(dst)                       # relue (ou ratée) : la place n'est plus « en route »
            if self.dire:
                self.dire(f"{dst}/{pret.nom} : {pret.message} (préparé en {pret.lecture_s:.0f} s, envoyé en {envoi_s:.0f} s)")
        finally:
            with self._verrou:
                self.en_vol -= 1

    # --------------------------------------------------------------------------------------------- les fils
    def tourner(self, travaux: list[dict[str, Any]]) -> None:
        file: queue.Queue[_Pret | None] = queue.Queue(maxsize=self.fils_envoi)
        taches = self.taches(travaux)

        def lecteur() -> None:
            try:
                while not (self.fini() or self.assez()):
                    with self._verrou_taches:
                        t = next(taches, None)
                    if t is None:
                        return
                    try:
                        pret = self.preparer(t)
                    except Exception as exc:  # noqa: BLE001 — une pièce en panne ne bloque pas les autres
                        self.probleme(f"{t['src']}/{t['nom']}", f"ERREUR: {exc}"[:300])
                        if isinstance(exc, DV.DepotPasPrive) or DV.REFUS_DE_RYTHME.search(str(exc)):
                            self.arreter(str(exc))
                        continue
                    if pret is not None:
                        file.put(pret)
            except BaseException as exc:  # noqa: BLE001 — jamais un fil muet : tout s'arrête proprement
                self.arreter(f"préparation interrompue : {exc}")

        def envoyeur() -> None:
            while (pret := file.get()) is not None:
                try:
                    if not self.fini():
                        self.livrer(pret)
                except Exception as exc:  # noqa: BLE001 — une pièce en panne ne bloque pas les autres
                    self.probleme(f"{pret.dst or pret.base}/{pret.nom}", f"ERREUR: {exc}"[:300])
                    if isinstance(exc, DV.DepotPasPrive) or DV.REFUS_DE_RYTHME.search(str(exc)):
                        self.arreter(str(exc))
                except BaseException as exc:  # noqa: BLE001
                    self.arreter(f"envoi interrompu : {exc}")
                finally:
                    shutil.rmtree(pret.dossier, ignore_errors=True)

        lecteurs = [threading.Thread(target=lecteur, name=f"copie-lecture-{i}", daemon=True)
                    for i in range(self.fils_lecture)]
        envoyeurs = [threading.Thread(target=envoyeur, name=f"copie-envoi-{i}", daemon=True)
                     for i in range(self.fils_envoi)]
        for fil in lecteurs + envoyeurs:
            fil.start()
        try:
            for fil in lecteurs:
                fil.join()
        except BaseException:
            self.arreter("copie interrompue")
            raise
        finally:
            for fil in lecteurs:                       # interrompue : les lecteurs finissent leur pièce et s'arrêtent
                fil.join()
            for _ in envoyeurs:
                file.put(None)
            for fil in envoyeurs:
                fil.join()


def attente_budget(instants: Iterable[float], maintenant: float, *, par_heure: int = BUDGET_HEURE,
                   par_minute: int = BUDGET_MINUTE) -> float:
    """Secondes à attendre pour qu'une création de plus reste sous le budget (fenêtres glissantes d'une heure et d'une
    minute). Une création compte tant qu'elle a moins d'une heure (ou d'une minute)."""
    attente = 0.0
    for fenetre, budget in ((3600.0, par_heure), (60.0, par_minute)):
        dedans = sorted(t for t in instants if t > maintenant - fenetre)
        if len(dedans) >= budget:
            attente = max(attente, dedans[len(dedans) - budget] + fenetre - maintenant)
    return max(0.0, attente)


class JournalCreations:
    """Lecture par morceaux du journal partagé des créations : seules les lignes ajoutées depuis la dernière lecture
    sont décodées ; une ligne pas encore finie attend la suivante. Les débuts (pid) restent connus même anciens."""

    def __init__(self, chemin: Path) -> None:
        self.chemin, self.position = Path(chemin), 0
        self.instants: list[float] = []
        self.debuts: set[int] = set()

    def lire(self) -> None:
        try:
            with open(self.chemin, "rb") as f:
                f.seek(self.position)
                brut = f.read()
        except FileNotFoundError:
            return
        fin = brut.rfind(b"\n") + 1
        self.position += fin
        for ligne in brut[:fin].splitlines():
            try:
                x = json.loads(ligne)
                t, quoi = float(x["t"]), str(x["quoi"])
            except (ValueError, KeyError, TypeError):
                continue
            if quoi == "debut":
                self.debuts.add(int(x.get("pid") or 0))
            else:
                self.instants.append(t)

    def connait(self, pid: int) -> bool:
        return pid in self.debuts

    def recentes(self, maintenant: float) -> list[float]:
        self.instants = [t for t in self.instants if t > maintenant - 3600.0]
        return list(self.instants)


def creations_partagees(root: Path, *, horloge: Callable[[], float] = time.time) -> Callable[[], list[float] | None]:
    """Les créations de la dernière heure, lues au journal partagé ; ``None`` (prudence d'avant) si l'envoi du labo
    tient son verrou sans écrire ce journal, ou si son verrou est illisible."""
    import labo_envoi_github as E

    journal = JournalCreations(Path(root) / DV.CREATIONS_GITHUB)

    def tenant() -> int | None:
        if not E.verrou_tenu(Path(root)):
            return None
        return int(json.loads((Path(root) / E.VERROU).read_text(encoding="utf-8")).get("pid") or 0)

    def lire() -> list[float] | None:
        try:
            pid = tenant()
        except Exception:  # noqa: BLE001 — verrou illisible : prudence d'avant
            return None
        journal.lire()
        if pid is not None and not journal.connait(pid):
            return None
        return journal.recentes(horloge())

    return lire


def ceder_aux_collecteurs() -> None:
    """20/12/2026 : la copie cède processeur (basse) et disque (très basse) aux collecteurs, comme l'envoi du labo ;
    ses « gh » enfants en héritent."""
    import labo_envoi_github as E

    E.ceder_le_disque()


def envoi_du_labo_en_cours(root: Path) -> Callable[[], bool]:
    """Vrai tant que l'envoi du labo tient son verrou ; relu au plus une fois par minute. Dans le doute : vrai."""
    import labo_envoi_github as E

    memo: dict[str, Any] = {"t": None, "v": True}

    def lire() -> bool:
        maintenant = time.monotonic()
        if memo["t"] is None or maintenant - memo["t"] >= RELIRE_ENVOI_DU_LABO_S:
            try:
                memo["v"] = bool(E.verrou_tenu(Path(root)))
            except Exception:  # noqa: BLE001 — verrou illisible : on partage la limite, par prudence
                memo["v"] = True
            memo["t"] = maintenant
        return memo["v"]

    return lire


def copier(gh: Any, root: Path, dossier_tmp: Path, *, releases: Iterable[dict[str, Any]], faire: bool = True,
           limite: int | None = None, pause_s: float = PAUSE_S, dormir: Callable[[float], Any] = time.sleep,
           horloge: Callable[[], float] = time.monotonic, libre: Callable[[Path], int] | None = None,
           dire: Callable[[str], Any] | None = None, fils_lecture: int = FILS_LECTURE,
           fils_envoi: int = FILS_ENVOI, envoi_du_labo: Callable[[], bool] | None = None,
           creations: Callable[[], list[float] | None] | None = None,
           horloge_murale: Callable[[], float] = time.time) -> dict[str, Any]:
    travaux = plan(releases)
    c = _Copie(gh, root, dossier_tmp, pause_s=pause_s, dormir=dormir, horloge=horloge,
               libre=libre or (lambda p: shutil.disk_usage(p).free), dire=dire, limite=limite,
               fils_lecture=fils_lecture, fils_envoi=fils_envoi, envoi_du_labo=envoi_du_labo,
               creations=creations, horloge_murale=horloge_murale)
    c.bilan["releases"] = len(travaux)
    if not faire or not travaux:
        return c.bilan
    c.tmp.mkdir(parents=True, exist_ok=True)
    for essai in range(ESSAIS_CONFIRMATION):
        try:
            gh._ecriture()           # dépôt privé confirmé AVANT tout téléchargement (verifier_depot_prive)
            break
        except Exception as exc:  # noqa: BLE001
            # un vrai « pas privé » arrête tout de suite ; un raté passager (401 isolé, délai) fait attendre
            if isinstance(exc, DV.DepotPasPrive) or essai == ESSAIS_CONFIRMATION - 1:
                c.bilan["arrete"] = f"dépôt privé non confirmé : {exc}"[:300]
                return c.bilan
            if dire:
                dire(f"confirmation du dépôt privé impossible pour l'instant ({str(exc)[:120]}) : nouvel essai")
            dormir(ATTENTE_CONFIRMATION_S)
    c.tourner(travaux)
    return c.bilan


PAR_PAGE = 30            # petites pages : une page de 100 releases (pièces comprises) dépasse parfois le délai de GitHub
ESSAIS_PAR_PAGE = 6


def _page_par_gh(page: int) -> str:
    return subprocess.run(["gh", "api", f"repos/{CEL.DEPOT}/releases?per_page={PAR_PAGE}&page={page}", "-q",
                           ".[] | {tag: .tag_name, cree_le: .created_at}"], capture_output=True, text=True,
                          encoding="utf-8", timeout=300, check=True).stdout


#: 20/12/2026 05:31 : la liste des releases publiques, gardée d'un lancement à l'autre (le public ne reçoit plus rien)
CACHE_RELEASES_PUBLIQUES = Path("runtime") / "donnees_en_ligne" / "RELEASES_PUBLIQUES.ndjson"


def _lire_cache_releases(cache: Path | None) -> list[dict[str, Any]]:
    if cache is None:
        return []
    try:
        lignes = [json.loads(x) for x in Path(cache).read_text(encoding="utf-8").splitlines() if x.strip()]
    except (OSError, ValueError):
        return []
    return lignes if all(isinstance(x, dict) and x.get("tag") for x in lignes) else []


def releases_publiques(*, executer: Callable[[int], str] = _page_par_gh,
                       dormir: Callable[[float], Any] = time.sleep, cache: Path | None = None) -> list[dict[str, Any]]:
    """Toutes les releases du dépôt public (nom, date de création), page par page ; une page qui échoue est retentée
    (GitHub répond parfois « We couldn't respond to your request in time »). GraphQL s'arrête à 1 000 releases.
    20/12/2026 : avec ``cache``, la lecture s'arrête à la première page dont toutes les releases y sont déjà (les plus
    récentes viennent d'abord) ; un cache illisible est ignoré (tout est relu)."""
    connues = _lire_cache_releases(cache)
    deja = {x["tag"] for x in connues}
    nouvelles: list[dict[str, Any]] = []
    page = 1
    while True:
        for essai in range(ESSAIS_PAR_PAGE):
            try:
                sortie = executer(page)
                break
            except Exception:  # noqa: BLE001
                if essai == ESSAIS_PAR_PAGE - 1:
                    raise
                dormir(20.0 * (essai + 1))
        lignes = [json.loads(x) for x in sortie.splitlines() if x.strip()]
        if not lignes or (deja and all(x["tag"] in deja for x in lignes)):
            break
        nouvelles.extend(x for x in lignes if x["tag"] not in deja)
        page += 1
    vues = {x["tag"] for x in nouvelles}
    releases = nouvelles + [x for x in connues if x["tag"] not in vues]
    if cache is not None and nouvelles:
        Path(cache).parent.mkdir(parents=True, exist_ok=True)
        provisoire = Path(cache).with_suffix(".tmp")
        provisoire.write_bytes("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in releases).encode("utf-8"))
        os.replace(provisoire, cache)
    return releases


def main(argv: list[str] | None = None, *, fabrique: Any = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__.splitlines()[1].strip() if __doc__ else None)
    p.add_argument("--racine", default=str(RACINE))
    p.add_argument("--faire", action="store_true", help="copier ce qui manque (sinon : plan seulement)")
    p.add_argument("--limite", type=int, default=None, help="au plus ce nombre de pièces copiées par ce passage")
    p.add_argument("--pause", type=float, default=PAUSE_S, help="secondes entre deux débuts d'envoi")
    p.add_argument("--fils-lecture", type=int, default=FILS_LECTURE, help="téléchargements en même temps")
    p.add_argument("--fils-envoi", type=int, default=FILS_ENVOI, help="envois en même temps")
    a = p.parse_args(argv)
    root = Path(a.racine)
    ceder_aux_collecteurs()

    def dire(texte: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {texte}", flush=True)

    releases = releases_publiques(cache=root / CACHE_RELEASES_PUBLIQUES)
    travaux = plan(releases)
    familles: dict[str, int] = {}
    for t in travaux:
        cle = t["famille"] or "-".join(t["src"].split("-")[:2])
        familles[cle] = familles.get(cle, 0) + 1
    dire(f"{len(travaux)} releases publiques à copier au privé : {json.dumps(familles, ensure_ascii=False)}")
    if not a.faire:
        return 0
    from hl_observer.ops import verrou_pid

    obtenu, explication = verrou_pid.prendre(root / VERROU, perime_s=48 * 3600.0, quoi="une copie public -> privé")
    if not obtenu:
        dire(f"copie NON lancée : {explication}")
        return 4
    try:
        gh = DV.client_github(None, fabrique=fabrique, journal=root / DV.CREATIONS_GITHUB)
        bilan = copier(gh, root, root / DOSSIER_TMP, releases=releases, limite=a.limite, pause_s=a.pause, dire=dire,
                       fils_lecture=a.fils_lecture, fils_envoi=a.fils_envoi, envoi_du_labo=envoi_du_labo_en_cours(root),
                       creations=creations_partagees(root))
    finally:
        verrou_pid.rendre(root / VERROU)
        with contextlib.suppress(OSError):
            (root / DOSSIER_TMP).rmdir()
    print(json.dumps({**bilan, "problemes": bilan["problemes"][:50], "nombre_de_problemes": len(bilan["problemes"])},
                     ensure_ascii=False, indent=1), flush=True)
    return 1 if bilan["problemes"] or bilan["arrete"] else 0


if __name__ == "__main__":
    sys.exit(main())
