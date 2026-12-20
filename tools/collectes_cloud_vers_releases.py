r"""COLLECTES CLOUD -> RELEASES PERMANENTES (15/12/2026).

    tools\python\python.exe tools\collectes_cloud_vers_releases.py                (plan : ne touche à rien)
    tools\python\python.exe tools\collectes_cloud_vers_releases.py --faire        (copie ce qui manque)

Les collectes cloud (workflows ``*-lanes``) rangent leurs données en ARTEFACTS GitHub Actions, que GitHub EFFACE après
14 jours. Florent, 15/12/2026 : « le labo doit pouvoir avoir accès aux données github, même celles des collectes en
cours » ; « il faut réussir à tout télécharger, même les tics […] sans les garder définitivement pour la place du
disque ».

Chaque artefact de DONNÉES (jamais ``coverage-*``) d'un run de ces workflows est copié, octet pour octet (le zip tel que
GitHub le rend), dans la release ``collecte-cloud-<workflow>-<AAAA-MM>`` sous le nom ``<workflow>__<run>__<artefact>.zip``.
Règles :
* le zip téléchargé doit avoir l'empreinte sha256 que GitHub publie pour l'artefact, sinon il n'est JAMAIS envoyé ;
* après l'envoi, l'empreinte que GitHub publie pour la pièce doit être la même, sinon c'est signalé (et recommencé au
  passage suivant) ;
* une pièce déjà là, avec la bonne empreinte, n'est pas renvoyée ; rien ne reste sur le disque.

Le labo relit une pièce avec ``rapatrier`` : téléchargée, comparée à l'empreinte publiée, REFUSÉE si elle diffère.
Le même outil tourne dans le cloud (workflow ``collectes-cloud-vers-releases``) : rien ne dépend du PC.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

DEPOT = os.environ.get("GITHUB_REPOSITORY") or "Rapt0r06300/hyperliquid-smart-wallet-observer"
WORKFLOWS = ("copy-vault-l2-lanes", "copy-vault-market-lanes", "copy-vault-contexte-lanes", "userfills-live-lanes",
             "copy-vault-poll-lanes", "cloud-lane-daily-observation")
JOURS_EN_ARRIERE = 14
# GitHub refuse au-delà d'environ 500 créations par heure (« secondary rate limit ») ; insister prolonge le refus.
PAUSE_ENTRE_ENVOIS_S = 10.0
REFUS_DE_RYTHME = re.compile(r"rate limit|abuse detection|retry-after", re.IGNORECASE)


class PieceRefusee(RuntimeError):
    """Une pièce rapatriée ne correspond pas à l'empreinte que GitHub publie pour elle."""


def tag_pour(workflow: str, cree: str) -> str:
    return f"collecte-cloud-{workflow}-{cree[:7]}"


def nom_de_piece(workflow: str, run_id: Any, artefact: str) -> str:
    nom = f"{workflow}__{run_id}__{artefact}.zip"
    if not re.fullmatch(r"[A-Za-z0-9._-]+", nom):
        raise PieceRefusee("nom de pièce interdit")
    return nom


def _sha256(chemin: Path) -> str:
    h = hashlib.sha256()
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
    return "sha256:" + h.hexdigest()


def archiver(gh: Any, workflows: tuple[str, ...] | list[str], *, depuis: str, dossier: Path,
             faire: bool = True, pause_s: float = 0.0, dormir: Any = time.sleep) -> dict[str, Any]:
    """Copie dans les releases chaque artefact de données encore présent ; dit ce qui a été fait. Un envoi tous les
    ``pause_s`` au plus ; au premier refus de GitHub pour le rythme, tout s'arrête (``bilan["arrete"]``)."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    bilan: dict[str, Any] = {"vus": 0, "deja": 0, "a_archiver": 0, "archives": 0, "refuses": 0, "octets": 0,
                             "problemes": [], "arrete": None}
    pieces_par_tag: dict[str, dict[str, dict] | None] = {}
    for workflow in workflows:
        if bilan["arrete"]:
            break
        for run in gh.runs(workflow, depuis):
            if bilan["arrete"]:
                break
            for art in gh.artefacts_du_run(run["id"]):
                if bilan["arrete"]:
                    break
                if art["name"].startswith("coverage") or art.get("expired"):
                    continue
                bilan["vus"] += 1
                tag, nom = tag_pour(workflow, run["cree"]), nom_de_piece(workflow, run["id"], art["name"])
                if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(art.get("digest") or "")):
                    bilan["refuses"] += 1
                    bilan["problemes"].append({"piece": nom, "raison": "EMPREINTE_SOURCE_ABSENTE_OU_INVALIDE"})
                    continue
                if tag not in pieces_par_tag:
                    pieces_par_tag[tag] = gh.pieces(tag)
                deja = (pieces_par_tag[tag] or {}).get(nom)
                if deja and deja.get("digest") == art.get("digest"):
                    bilan["deja"] += 1
                    continue
                if deja is not None:
                    bilan["problemes"].append({"piece": nom, "raison": "CONFLIT_PIECE_DISTANTE_PRESERVEE"})
                    continue
                bilan["a_archiver"] += 1
                if not faire:
                    continue
                temporaire = tempfile.TemporaryDirectory(dir=dossier)
                chemin = Path(temporaire.name) / nom
                if pause_s:
                    dormir(pause_s)
                try:
                    gh.telecharger_artefact(art["id"], chemin)
                    if not art.get("digest") or _sha256(chemin) != art["digest"]:
                        bilan["refuses"] += 1
                        bilan["problemes"].append({"piece": nom, "raison": "EMPREINTE_DIFFERENTE_AU_TELECHARGEMENT"})
                        continue
                    if pieces_par_tag[tag] is None:
                        gh.creer_release(tag, f"Collecte cloud {workflow} {run['cree'][:7]}",
                                         "Copie permanente des artefacts de données de la collecte cloud (GitHub les "
                                         "efface après 14 jours). Chaque pièce = le zip de l'artefact, empreinte "
                                         "vérifiée avant et après l'envoi. PAPER / lecture seule.")
                        pieces_par_tag[tag] = {}
                    gh.envoyer(tag, chemin)
                    distant = (gh.pieces(tag) or {}).get(nom) or {}
                    pieces_par_tag[tag] = gh.pieces(tag)
                    if distant.get("digest") != art["digest"]:
                        bilan["problemes"].append({"piece": nom, "raison": "EMPREINTE_DIFFERENTE_SUR_GITHUB"})
                        continue
                    bilan["archives"] += 1
                    bilan["octets"] += chemin.stat().st_size
                except Exception as exc:  # noqa: BLE001 — une pièce en panne ne bloque pas les autres
                    bilan["problemes"].append({"piece": nom, "raison": f"ERREUR: {exc}"[:300]})
                    if REFUS_DE_RYTHME.search(str(exc)):
                        bilan["arrete"] = f"GitHub refuse pour le rythme : {exc}"[:300]
                finally:
                    temporaire.cleanup()
    return bilan


def rapatrier(gh: Any, tag: str, nom: str, dossier: Path) -> Path:
    """Télécharge une pièce archivée et la rend seulement si elle a l'empreinte que GitHub publie pour elle."""
    attendu = ((gh.pieces(tag) or {}).get(nom) or {}).get("digest")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", nom) or nom in (".", ".."):
        raise PieceRefusee("nom de pièce interdit")
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / nom
    if not attendu:
        raise PieceRefusee(f"{tag}/{nom} : empreinte distante absente")
    if chemin.exists() or chemin.is_symlink():
        if chemin.is_symlink() or not chemin.is_file() or _sha256(chemin) != attendu:
            raise PieceRefusee(f"{tag}/{nom} : fichier local différent, conservé")
        return chemin
    with tempfile.TemporaryDirectory(dir=dossier) as temporaire:
        source = Path(temporaire) / nom
        gh.telecharger_piece(tag, nom, source)
        if _sha256(source) != attendu:
            raise PieceRefusee(f"{tag}/{nom} : empreinte différente de celle publiée par GitHub")
        os.link(source, chemin)  # création exclusive, même si un autre lecteur arrive entre-temps
    return chemin


def _membres_surs(archive: Any) -> dict[str, Any]:
    """Valide les noms avant toute extraction ou comparaison du cache."""
    from pathlib import PurePosixPath

    fichiers = {}
    noms = set()
    for membre in archive.infolist():
        nom = membre.filename.rstrip("/")
        parties = PurePosixPath(nom).parts
        if (not parties or nom.startswith("/") or "\\" in nom or ":" in nom
                or any(p in ("", ".", "..") or p.endswith((" ", ".")) for p in nom.split("/"))
                or stat.S_ISLNK(membre.external_attr >> 16) or nom.casefold() in noms):
            raise PieceRefusee(f"nom ou type de membre interdit : {membre.filename}")
        noms.add(nom.casefold())
        if not membre.is_dir():
            fichiers[nom] = membre
    return fichiers


def _verifier_deballage(zip_: Path, cible: Path) -> None:
    """Compare les octets du cache à l'archive dont le SHA a déjà été vérifié."""
    import zipfile

    with zipfile.ZipFile(zip_) as z:
        attendus = _membres_surs(z)
        if cible.is_symlink() or getattr(cible, "is_junction", lambda: False)() or not cible.is_dir():
            raise PieceRefusee("cache absent ou lié à un autre dossier")
        trouves = set()
        for dossier, dirs, noms in os.walk(cible, followlinks=False):
            for nom in dirs + noms:
                chemin = Path(dossier) / nom
                if chemin.is_symlink() or getattr(chemin, "is_junction", lambda: False)():
                    raise PieceRefusee("lien interdit dans le cache")
            for nom in noms:
                chemin = Path(dossier) / nom
                relatif = chemin.relative_to(cible).as_posix()
                if relatif not in attendus or not chemin.is_file():
                    raise PieceRefusee(f"fichier inattendu dans le cache : {relatif}")
                membre = attendus[relatif]
                if chemin.stat().st_size != membre.file_size:
                    raise PieceRefusee(f"taille différente dans le cache : {relatif}")
                with chemin.open("rb") as local, z.open(membre) as source:
                    for bloc in iter(lambda: source.read(1 << 20), b""):
                        if local.read(len(bloc)) != bloc:
                            raise PieceRefusee(f"octets différents dans le cache : {relatif}")
                trouves.add(relatif)
        if trouves != set(attendus):
            raise PieceRefusee("fichiers manquants dans le cache")


def _deballer(zip_: Path, cible: Path) -> None:
    """Déballe dans un dossier temporaire propre à cet appel, sans effacer un cache existant."""
    import zipfile

    with zipfile.ZipFile(zip_) as z, tempfile.TemporaryDirectory(dir=cible.parent) as temporaire:
        _membres_surs(z)
        partiel = Path(temporaire) / "contenu"
        z.extractall(partiel)
        if cible.exists() or cible.is_symlink():
            raise PieceRefusee("cache déjà présent pendant le déballage")
        os.rename(partiel, cible)


def rapatrier_fenetre(gh: Any, workflow: str, *, depuis: str, dossier: Path,
                      jusqu_a: str | None = None) -> dict[str, Any]:
    """Les données d'une collecte cloud sur une période (jours UTC des runs, bornes comprises), pour le labo :
    pour chaque artefact de données d'un run, la copie ARCHIVÉE dans les releases si elle existe, sinon l'artefact
    encore VIVANT (collecte en cours, pas encore archivée). Chaque zip est comparé à l'empreinte publiée par GitHub
    avant d'être déballé dans ``dossier/<workflow>__<run>__<artefact>/`` ; un zip différent est refusé, rien n'est
    déballé. Les fusions existantes (``fusionner_carnets``, ``fusionner_bbo``…) lisent ce dossier tel quel."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    bilan: dict[str, Any] = {"dossiers": [], "refuses": [], "deja": 0, "arrete": None}
    pieces_par_tag: dict[str, dict[str, dict]] = {}
    for run in gh.runs(workflow, depuis):
        if jusqu_a and run["cree"][:10] > jusqu_a:
            continue
        tag = tag_pour(workflow, run["cree"])
        if tag not in pieces_par_tag:
            pieces_par_tag[tag] = gh.pieces(tag) or {}
        prefixe = f"{workflow}__{run['id']}__"
        archivees = {n: d for n, d in pieces_par_tag[tag].items() if n.startswith(prefixe) and n.endswith(".zip")}
        vivants = {a["name"]: a for a in gh.artefacts_du_run(run["id"])
                   if not a["name"].startswith("coverage") and not a.get("expired")}
        for art in sorted({n[len(prefixe):-len(".zip")] for n in archivees} | set(vivants)):
            nom = nom_de_piece(workflow, run["id"], art)
            cible = dossier / nom[:-len(".zip")]
            try:
                with tempfile.TemporaryDirectory(dir=dossier) as temporaire:
                    zip_ = Path(temporaire) / nom
                    if nom in archivees:
                        attendu = archivees[nom].get("digest")
                        if not attendu:
                            raise PieceRefusee(f"{nom} : empreinte distante absente")
                        gh.telecharger_piece(tag, nom, zip_)
                    else:
                        attendu = vivants[art].get("digest")
                        if not attendu:
                            raise PieceRefusee(f"{nom} : empreinte distante absente")
                        gh.telecharger_artefact(vivants[art]["id"], zip_)
                    if _sha256(zip_) != attendu:
                        raise PieceRefusee(f"{nom} : empreinte différente de celle publiée par GitHub")
                    if cible.exists() or cible.is_symlink():
                        _verifier_deballage(zip_, cible)
                        bilan["deja"] += 1
                    else:
                        _deballer(zip_, cible)
                    bilan["dossiers"].append(cible)
            except Exception as exc:  # noqa: BLE001 — une pièce refusée ne bloque pas les autres
                bilan["refuses"].append({"piece": nom, "raison": str(exc)[:300]})
                if REFUS_DE_RYTHME.search(str(exc)):
                    bilan["arrete"] = f"GitHub refuse pour le rythme : {exc}"[:300]
                    return bilan
    return bilan


#: 20/12/2026 06:05 : chaque « gh » (réseau seulement, ≈ 3 % d'un cœur) part en priorité sous-normale. Mesure : processeur
#: à 99 %, un téléchargement en priorité basse tirait 0,1 à 0,4 Mo/s, en sous-normale 2,4 Mo/s. Les calculs restent bas.
PRIORITE_GH = int(getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))


class GitHubParGh:
    """Le vrai GitHub, par la CLI ``gh`` (locale, ou ``GH_TOKEN`` dans le cloud)."""

    def __init__(self, depot: str = DEPOT) -> None:
        self.depot = depot
        self.gh = shutil.which("gh") or "gh"

    def _api(self, chemin: str, *, paginer: bool = False) -> Any:
        args = [self.gh, "api"] + (["--paginate", "--slurp"] if paginer else []) + [chemin]
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", creationflags=PRIORITE_GH)
        if r.returncode != 0:
            if "Not Found" in r.stderr or "HTTP 404" in r.stderr:
                return None
            raise RuntimeError(r.stderr.strip()[:300])
        return json.loads(r.stdout)                 # avec --slurp : la liste de toutes les pages

    def runs(self, workflow: str, depuis: str) -> list[dict[str, Any]]:
        pages = self._api(f"repos/{self.depot}/actions/workflows/{workflow}.yml/runs?per_page=100&created=%3E%3D{depuis}",
                          paginer=True) or []
        return [{"id": r["id"], "cree": r["created_at"], "workflow": workflow}
                for page in pages for r in page.get("workflow_runs", []) if r.get("status") == "completed"]

    def artefacts_du_run(self, run_id: Any) -> list[dict[str, Any]]:
        pages = self._api(f"repos/{self.depot}/actions/runs/{run_id}/artifacts?per_page=100", paginer=True) or []
        return [a for page in pages for a in page.get("artifacts", [])]

    def telecharger_artefact(self, artefact_id: Any, chemin: Path) -> None:
        with open(chemin, "wb") as f:
            r = subprocess.run([self.gh, "api", f"repos/{self.depot}/actions/artifacts/{artefact_id}/zip"], stdout=f,
                               stderr=subprocess.PIPE, creationflags=PRIORITE_GH)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.decode("utf-8", "replace").strip()[:300])

    def pieces(self, tag: str) -> dict[str, dict[str, Any]] | None:
        rel = self._api(f"repos/{self.depot}/releases/tags/{tag}")
        if rel is None:
            return None
        pages = self._api(f"repos/{self.depot}/releases/{rel['id']}/assets?per_page=100", paginer=True) or []
        return {a["name"]: {"taille": a["size"], "digest": a.get("digest"), "id": a["id"]}
                for page in pages for a in (page if isinstance(page, list) else [page])}

    def creer_release(self, tag: str, titre: str, notes: str) -> None:
        r = subprocess.run([self.gh, "release", "create", tag, "--repo", self.depot, "--title", titre, "--notes", notes,
                            "--latest=false"], capture_output=True, text=True, encoding="utf-8",
                           creationflags=PRIORITE_GH)
        if r.returncode != 0 and "already exists" not in r.stderr:
            raise RuntimeError(r.stderr.strip()[:300])

    def envoyer(self, tag: str, chemin: Path) -> None:
        r = subprocess.run([self.gh, "release", "upload", tag, str(chemin), "--repo", self.depot],
                           capture_output=True, text=True, encoding="utf-8", creationflags=PRIORITE_GH)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip()[:300])

    def renommer_piece(self, identifiant: int, nom: str) -> None:
        """Renomme un asset existant sans supprimer ses octets."""
        if not re.fullmatch(r"[A-Za-z0-9._-]+", nom) or nom in (".", ".."):
            raise PieceRefusee("nom de pièce interdit")
        r = subprocess.run([self.gh, "api", "--method", "PATCH",
                            f"repos/{self.depot}/releases/assets/{int(identifiant)}", "-f", f"name={nom}"],
                           capture_output=True, text=True, encoding="utf-8", creationflags=PRIORITE_GH)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip()[:300])

    def telecharger_piece(self, tag: str, nom: str, chemin: Path) -> None:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", nom) or nom in (".", ".."):
            raise PieceRefusee("nom de pièce interdit")
        chemin = Path(chemin)
        chemin.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=chemin.parent) as temporaire:
            r = subprocess.run([self.gh, "release", "download", tag, "--repo", self.depot, "--pattern", nom,
                                "--dir", temporaire], capture_output=True, text=True, encoding="utf-8",
                               creationflags=PRIORITE_GH)
            if r.returncode != 0:
                raise RuntimeError(r.stderr.strip()[:300])
            source = Path(temporaire) / nom
            if not source.is_file():
                raise RuntimeError("pièce téléchargée introuvable")
            os.link(source, chemin)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--faire", action="store_true", help="copier ce qui manque (sinon : plan seulement)")
    p.add_argument("--rapatrier", choices=WORKFLOWS, help="pour le labo : rapatrier une collecte sur une période")
    p.add_argument("--depuis", help="avec --rapatrier : premier jour UTC (AAAA-MM-JJ)")
    p.add_argument("--jusqu-a", dest="jusqu_a", help="avec --rapatrier : dernier jour UTC (défaut : aujourd'hui)")
    p.add_argument("--jours", type=int, default=JOURS_EN_ARRIERE)
    p.add_argument("--pause", type=float, default=PAUSE_ENTRE_ENVOIS_S, help="secondes entre deux envois")
    p.add_argument("--dossier", default=os.environ.get("RUNNER_TEMP") or str(Path.cwd() / "runtime" / "tmp_collectes"))
    a = p.parse_args(argv)
    if a.rapatrier:
        if not a.depuis:
            p.error("--rapatrier demande --depuis")
        res = rapatrier_fenetre(GitHubParGh(), a.rapatrier, depuis=a.depuis, jusqu_a=a.jusqu_a, dossier=Path(a.dossier))
        print(json.dumps({"dossiers": len(res["dossiers"]), "deja": res["deja"], "refuses": res["refuses"],
                          "arrete": res["arrete"], "ou": str(Path(a.dossier))}, ensure_ascii=False, indent=1), flush=True)
        return 1 if res["refuses"] or res["arrete"] else 0
    depuis = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=a.jours)).strftime("%Y-%m-%d")
    bilan = archiver(GitHubParGh(), WORKFLOWS, depuis=depuis, dossier=Path(a.dossier) / "collectes_cloud",
                     faire=a.faire, pause_s=a.pause)
    print(json.dumps(bilan, ensure_ascii=False, indent=1), flush=True)
    return 1 if bilan["refuses"] or bilan["problemes"] else 0


if __name__ == "__main__":
    sys.exit(main())
