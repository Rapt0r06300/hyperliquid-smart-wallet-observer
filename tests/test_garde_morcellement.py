"""Garde du morcellement des rubans de collecte (5/12/2026).

Mesure du jour : ``copy_vault_trades_lane.jsonl`` en 1 650 747 morceaux sur le disque et
``copy_vault_l2_lane.jsonl`` en 1 777 801 : NTFS refusait de les agrandir (WinError 665). Les collecteurs
« marché » (depuis le 1/12 10:05) et « L2 des leaders » (depuis le 3/12 20:21) n'écrivaient plus rien,
sous un bilan « vide » et « rien à signaler ». La garde compte les morceaux et refait le fichier d'un seul
tenant, AUX MÊMES OCTETS (empreinte SHA-256 comparée avant et après), avant la limite.

DÉCISION DE FLORENT, 5/12 16:14 (« Malheur pourquoi ça copie j'ai presque plus de place sur l'ordi », puis « Les
deux ») : AUCUNE archive de l'ancien fichier. Ses octets sont identiques à ceux du nouveau ; garder une seconde copie
coûtait ~36 Go pour rien. Pendant la refonte, il faut au plus UNE taille de fichier en plus, rendue à la fin.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import garde_morcellement as G  # noqa: E402

DATE_NS = 1_764_583_500_123_456_700
MUET = {"journal": lambda *_: None}


def _ruban(dossier: Path, nom: str = "copy_vault_trades_lane.jsonl", lignes: int = 40_000) -> Path:
    p = dossier / "runtime" / "data" / nom
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"".join(b'{"tid":%d,"px":"1.5"}\n' % i for i in range(lignes)))
    os.utime(p, ns=(DATE_NS, DATE_NS))
    return p


def _aucune_copie_ne_reste(dossier: Path) -> bool:
    return not [f for f in dossier.rglob("*") if f.is_file() and not f.name.endswith(".jsonl")]


@pytest.mark.skipif(os.name != "nt", reason="le comptage des morceaux interroge NTFS")
def test_les_morceaux_d_un_fichier_se_comptent(tmp_path: Path) -> None:
    p = _ruban(tmp_path)
    n = G.compter_morceaux(p)
    assert isinstance(n, int) and n >= 1, "un fichier de ~1 Mo occupe au moins un morceau"
    assert G.compter_morceaux(tmp_path / "absent.jsonl") is None, "un fichier absent ne se compte pas"


def test_la_refonte_garde_les_memes_octets_et_la_meme_date_sans_copie_en_plus(tmp_path: Path) -> None:
    p = _ruban(tmp_path)
    avant = p.read_bytes()
    r = G.refaire_d_un_seul_tenant(p, **MUET)
    assert r["etat"] == "ECHANGE", r
    assert p.read_bytes() == avant, "les mêmes octets, ni plus ni moins"
    assert os.stat(p).st_mtime_ns == DATE_NS, "le Certificateur reconnaît un fichier inchangé à taille + date"
    assert _aucune_copie_ne_reste(tmp_path), "ni archive ni copie provisoire : le disque est rendu tel quel"


def test_la_refonte_n_a_besoin_que_d_une_taille_de_fichier_en_plus(tmp_path: Path, monkeypatch) -> None:
    p = _ruban(tmp_path)
    taille = p.stat().st_size

    class Disque:
        free = taille + G.MARGE_DISQUE + 1

    monkeypatch.setattr(G.shutil, "disk_usage", lambda _chemin: Disque())
    assert G.refaire_d_un_seul_tenant(p, **MUET)["etat"] == "ECHANGE"
    Disque.free = taille + G.MARGE_DISQUE - 1
    assert G.refaire_d_un_seul_tenant(p, **MUET)["etat"] == "ABANDON_DISQUE"


def test_la_refonte_n_utilise_jamais_de_second_nom(tmp_path: Path, monkeypatch) -> None:
    """MESURE DU 5/12, 16:10 : sur le vrai ruban des trades (1,65 M morceaux), créer un second nom (lien dur) échoue
    avec la MÊME erreur 665 — le fichier ne peut plus rien recevoir."""
    p = _ruban(tmp_path)
    avant = p.read_bytes()

    def lien_refuse(*_a, **_k):
        raise OSError(665, "Impossible de terminer l'opération du fait d'une limitation du système de fichiers")

    monkeypatch.setattr(os, "link", lien_refuse)
    r = G.refaire_d_un_seul_tenant(p, **MUET)
    assert r["etat"] == "ECHANGE", r
    assert p.read_bytes() == avant and os.stat(p).st_mtime_ns == DATE_NS


def test_une_copie_provisoire_d_un_passage_arrete_est_nettoyee(tmp_path: Path) -> None:
    p = _ruban(tmp_path)
    reste = p.with_name(p.name + ".defrag.tmp")             # laissée par la réparation arrêtée du 5/12
    reste.write_bytes(b"copie partielle")
    r = G.refaire_d_un_seul_tenant(p, **MUET)
    assert r["etat"] == "ECHANGE", r
    assert not list(p.parent.glob("*.tmp"))


def test_une_refonte_en_cours_dans_un_autre_processus_n_est_pas_derangee(tmp_path: Path) -> None:
    p = _ruban(tmp_path)
    en_cours = p.with_name(f"{p.name}.defrag.{os.getpid()}.tmp")   # un processus VIVANT (celui du test)
    en_cours.write_bytes(b"x")
    r = G.refaire_d_un_seul_tenant(p, **MUET)
    assert r["etat"] == "REFUS_EN_COURS" and en_cours.exists()


@pytest.mark.skipif(os.name != "nt", reason="sous Windows, un fichier ouvert par open() ne peut pas être remplacé")
def test_un_fichier_tenu_ouvert_n_est_pas_echange_et_rien_ne_traine(tmp_path: Path) -> None:
    p = _ruban(tmp_path)
    avant = p.read_bytes()
    with open(p, "rb"):
        r = G.refaire_d_un_seul_tenant(p, patience_s=1.0, **MUET)
    assert r["etat"] == "ABANDON_FICHIER_TENU", r
    assert p.read_bytes() == avant
    assert _aucune_copie_ne_reste(tmp_path), "un abandon ne laisse rien : un nouveau passage repart de zéro"


def test_un_echange_refuse_un_instant_est_retente(tmp_path: Path, monkeypatch) -> None:
    """5/12 16:34 : les trois échanges réels ont été refusés d'un coup (copies identiques, puis « ABANDON_FICHIER_TENU »
    sans motif) ; un lecteur en direct rouvre ces rubans sans cesse. L'échange se retente dans le délai de patience."""
    p = _ruban(tmp_path)
    avant = p.read_bytes()
    vrai_replace, refus = os.replace, []

    def replace_refuse_deux_fois(src, dst):
        if str(dst) == str(p) and len(refus) < 2:
            refus.append(1)
            raise PermissionError(13, "Accès refusé")
        return vrai_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace_refuse_deux_fois)
    r = G.refaire_d_un_seul_tenant(p, patience_s=5.0, **MUET)
    assert r["etat"] == "ECHANGE" and len(refus) == 2, r
    assert p.read_bytes() == avant and _aucune_copie_ne_reste(tmp_path)


def test_un_echange_toujours_refuse_dit_pourquoi(tmp_path: Path, monkeypatch) -> None:
    p = _ruban(tmp_path)
    vrai_replace = os.replace

    def replace_toujours_refuse(src, dst):
        if str(dst) == str(p):
            raise PermissionError(13, "Accès refusé")
        return vrai_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace_toujours_refuse)
    r = G.refaire_d_un_seul_tenant(p, patience_s=1.0, **MUET)
    assert r["etat"] == "ABANDON_FICHIER_TENU" and "Accès refusé" in r["erreur"]
    assert _aucune_copie_ne_reste(tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="partage de fichiers Windows")
def test_un_lecteur_sans_partage_est_vu_mais_pas_un_collecteur(tmp_path: Path) -> None:
    from hl_observer.collection.collecte_fiable import ajouter_atomique

    p = _ruban(tmp_path)
    assert not G._tenu_sans_partage(p)
    with open(p, "rb"):                                   # un lecteur Python : l'échange échouerait
        assert G._tenu_sans_partage(p)
    assert not G._tenu_sans_partage(p)
    ajouter_atomique(p, '{"tid":40000}\n')               # un collecteur ouvre avec partage total : jamais bloquant
    assert not G._tenu_sans_partage(p)


def test_un_fichier_qui_grandit_pendant_la_copie_n_est_pas_echange(tmp_path: Path, monkeypatch) -> None:
    p = _ruban(tmp_path)
    copier = G._copier

    def copier_pendant_une_ecriture(source: Path, cible: Path) -> None:
        copier(source, cible)
        with open(source, "ab") as f:                      # un collecteur ajoute une ligne pendant la copie
            f.write(b'{"tid":-1}\n')

    monkeypatch.setattr(G, "_copier", copier_pendant_une_ecriture)
    r = G.refaire_d_un_seul_tenant(p, **MUET)
    assert r["etat"] == "ABANDON_ORIGINAL_A_GRANDI", r
    assert p.read_bytes().endswith(b'{"tid":-1}\n'), "la ligne du collecteur est bien dans l'original"
    assert not list(p.parent.glob("*.tmp"))


def test_depuis_l_incident_la_garde_ne_touche_plus_a_aucun_fichier(tmp_path: Path, monkeypatch) -> None:
    """INCIDENT DU 5/12 16:20 : un échange refusé par Windows sur un ruban à la limite a coupé la FIN de l'ancien
    fichier (L2 13,50 → ~11,6 Go, BBO 7,35 → ~4,6 Go ; octets scellés au coffre). Réparation suspendue : même avec
    ``reparer=True``, la garde mesure, alerte et dit pourquoi, sans ouvrir un fichier en écriture."""
    gros = _ruban(tmp_path, "copy_vault_trades_lane.jsonl")
    sain = _ruban(tmp_path, "vault_fills_poll.jsonl")
    avant = gros.read_bytes()
    morceaux = {gros.name: 1_650_747, sain.name: 84_889}
    monkeypatch.setattr(G, "compter_morceaux", lambda chemin: morceaux[Path(chemin).name])
    monkeypatch.setattr(os, "replace", lambda *_a, **_k: pytest.fail("aucun échange ne doit être tenté"))
    lignes: list[str] = []
    rapport = G.surveiller(tmp_path, reparer=True, taille_min=1, journal=lignes.append)
    par_nom = {r["fichier"]: r for r in rapport}
    assert G.REPARATION_SUSPENDUE is True
    assert par_nom[gros.name]["etat"] == "A_REFAIRE" and "suspendue" in par_nom[gros.name]["erreur"]
    assert par_nom[sain.name]["etat"] == "SAIN"
    assert gros.read_bytes() == avant and _aucune_copie_ne_reste(tmp_path)
    assert any("suspendue" in x for x in lignes), "le motif s'affiche à l'écran"


def test_sans_reparer_la_garde_dit_seulement_ce_qu_elle_ferait(tmp_path: Path, monkeypatch) -> None:
    gros = _ruban(tmp_path)
    avant = gros.read_bytes()
    monkeypatch.setattr(G, "compter_morceaux", lambda chemin: 1_777_801)
    rapport = G.surveiller(tmp_path, reparer=False, taille_min=1, **MUET)
    assert rapport[0]["etat"] == "A_REFAIRE"
    assert gros.read_bytes() == avant and _aucune_copie_ne_reste(tmp_path)


def test_le_rattrapage_du_certificateur_passe_par_la_garde_avant_tout(tmp_path: Path, monkeypatch) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("rattrapage_complet_garde", RACINE / "tools" / "rattrapage_complet.py")
    RC = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(RC)
    monkeypatch.setattr(RC, "coins_du_livre", lambda root: [])
    monkeypatch.setattr(RC, "charger_etat_collecteurs", lambda root: {})
    monkeypatch.setattr(RC, "decider_scellement", lambda faits, **kw: (False, "test"))
    monkeypatch.setattr(RC, "executer", lambda commande, **kw: {"code": 0, "duree_s": 0.0, "lignes": 0,
                                                                "arret_memoire": None})
    appels: list[bool] = []
    monkeypatch.setattr(G, "surveiller", lambda root, *, reparer, **kw: appels.append(reparer) or [])
    RC.main(["--root", str(tmp_path), "--budget-s", "1"])
    RC.main(["--root", str(tmp_path), "--budget-s", "1", "--plan"])
    assert appels == [True, False], "un passage répare ; --plan (l'inventaire seul) ne fait que mesurer"
    assert RC.ORDRE_DU_RATTRAPAGE[0].startswith("0. Rubans de collecte")


def test_une_ecriture_refusee_laisse_une_alerte_lisible_et_l_erreur_remonte(tmp_path: Path) -> None:
    """Le 5/12, l'écriture refusée passait pour une coupure du réseau (« vide », « rien à signaler »)."""
    from hl_observer.collection import collecte_fiable as CF

    data = tmp_path / "runtime" / "data"
    impossible = data / "copy_vault_trades_lane.jsonl"
    impossible.mkdir(parents=True)                       # un DOSSIER à la place du fichier : l'écriture échoue
    with pytest.raises(OSError):
        CF.ajouter_atomique(impossible, '{"tid":1}\n')
    alerte = tmp_path / "runtime" / CF.DOSSIER_ALERTES_ECRITURE / "copy_vault_trades_lane.jsonl.json"
    import json

    a = json.loads(alerte.read_text(encoding="utf-8"))
    assert a["fichier"] == str(impossible) and a["nombre"] >= 1 and a["erreur"]
    assert a["derniere_ms"] >= a["premiere_ms"] > 0


def test_la_garde_affiche_les_ecritures_refusees(tmp_path: Path, monkeypatch) -> None:
    import json
    import time as _t

    dossier = tmp_path / "runtime" / "alertes_ecriture"
    dossier.mkdir(parents=True)
    maintenant = int(_t.time() * 1000)
    (dossier / "copy_vault_l2_lane.jsonl.json").write_text(json.dumps({
        "fichier": "runtime/data/copy_vault_l2_lane.jsonl", "erreur": "OSError: [WinError 665]",
        "nombre": 11965, "premiere_ms": maintenant - 3_600_000, "derniere_ms": maintenant - 5_000}),
        encoding="utf-8")
    lignes: list[str] = []
    G.surveiller(tmp_path, reparer=False, taille_min=1, journal=lignes.append)
    assert any("ÉCRITURE REFUSÉE" in x and "copy_vault_l2_lane.jsonl" in x and "11 965" in x for x in lignes), lignes


def test_le_certificateur_lance_la_garde_en_etape_0_meme_sans_rattrapage() -> None:
    """Florent, 5/12 : « REPARER_FICHIERS_MORCELES.cmd [...] aurait dû être ajouté à certification coffre.cmd »."""
    texte = (RACINE / "Certificateur Coffre Fort.cmd").read_text(encoding="utf-8", errors="replace")
    appel = texte.find("tools\\garde_morcellement.py")
    assert appel != -1, "le Certificateur doit appeler la garde lui-même"
    assert appel < texte.find("tools\\rattrapage_complet.py"), "étape 0 : avant le rattrapage (1/5)"
    bloc = texte[texte.rfind("rem --- ETAPE 0", 0, appel):texte.find("rem --- ETAPE 1 :", appel)]
    assert "if defined RATTRAPAGE" not in bloc, "la garde tourne même avec --sans-rattrapage"
    assert "--reparer" in bloc and "PLAN_SEUL" in bloc, "un passage répare ; --plan ne fait que mesurer"


def test_le_seuil_laisse_de_la_marge_sous_la_panne_mesuree() -> None:
    assert G.SEUIL_MORCEAUX <= 1_000_000 < 1_650_747, "les deux pannes du 5/12 étaient à 1,65 M et 1,78 M"
    assert G.SEUIL_ALERTE < G.SEUIL_MORCEAUX
