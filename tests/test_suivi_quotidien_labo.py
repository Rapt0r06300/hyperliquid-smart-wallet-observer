"""Le passage quotidien léger du labo : il se reporte quand la mémoire manque, et ne lance rien d'autre."""
from __future__ import annotations

import sys
import types
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for chemin in (RACINE / "src", RACINE / "tools"):
    if str(chemin) not in sys.path:
        sys.path.insert(0, str(chemin))

import suivi_quotidien_labo as S  # noqa: E402


def test_le_passage_se_reporte_si_la_memoire_manque(tmp_path, monkeypatch):
    faux = types.SimpleNamespace(virtual_memory=lambda: types.SimpleNamespace(available=0.5 * 1e9))
    monkeypatch.setitem(sys.modules, "psutil", faux)
    bilan = S.passage(tmp_path, memoire_min_go=2.0)
    assert list(bilan["etapes"]) == ["tout"] and bilan["etapes"]["tout"].startswith("REPORTE")
    assert not any(tmp_path.iterdir())                      # rien n'est écrit quand le passage est reporté


def test_le_passage_ne_se_relance_ni_trop_tot_ni_en_rafale(tmp_path):
    import json

    t = 1_795_000_000.0
    assert S.a_lancer(tmp_path, t)                                         # jamais fait : dû
    (tmp_path / S.MARQUEUR).parent.mkdir(parents=True)
    (tmp_path / S.MARQUEUR).write_text(json.dumps({"ts": t - 5 * 3600}), encoding="utf-8")
    assert not S.a_lancer(tmp_path, t)                                     # fait il y a 5 h : pas dû
    (tmp_path / S.MARQUEUR).write_text(json.dumps({"ts": t - 21 * 3600}), encoding="utf-8")
    assert S.a_lancer(tmp_path, t)                                         # fait il y a 21 h : dû
    appels = []

    def faux_popen(commande, **options):
        appels.append((commande, options))
        assert (tmp_path / S.LANCEMENT).is_file()                          # témoin écrit AVANT le lancement

    assert S.lancer_si_du(tmp_path, popen=faux_popen, maintenant=t) is True
    assert len(appels) == 1 and appels[0][0][-2:] == ["--root", str(tmp_path)]
    assert appels[0][0][3].endswith("suivi_quotidien_labo.py")
    assert S.lancer_si_du(tmp_path, popen=faux_popen, maintenant=t + 600) is False      # lancé il y a 10 min : pas de rafale
    assert S.lancer_si_du(tmp_path, popen=faux_popen, maintenant=t + 2 * 3600) is True  # une heure passée, toujours dû
    assert len(appels) == 2


def test_le_magasin_se_complete_brique_par_brique_et_une_brique_en_echec_n_arrete_pas_les_autres(tmp_path, monkeypatch):
    import magasin_barres as MB

    appels = []
    monkeypatch.setattr(MB, "produire_flux", lambda root, maximum=None: appels.append(("flux", maximum)) or {"nouveaux": 3})
    monkeypatch.setattr(MB, "produire_etats", lambda root, famille, maximum=None: {"nouveaux": 0, "arret": "memoire insuffisante"})
    monkeypatch.setattr(MB, "produire_secondes", lambda root, maximum=None: (_ for _ in ()).throw(OSError("disque")))
    monkeypatch.setattr(MB, "produire_carnet", lambda root, maximum=None: {"nouveaux": 7})
    texte = S.completer_le_magasin(tmp_path, plafond=5)
    assert appels == [("flux", 5)]                                    # le plafond par passage est transmis
    assert "flux +3" in texte and "etat_asset_ctx +0 (memoire : reporte)" in texte
    assert "secondes ECHEC OSError" in texte and "carnet_bbo +7" in texte          # l'échec d'une brique n'arrête pas la suivante


def test_le_passage_quotidien_suit_les_pistes_en_avant_avant_le_tableau_des_verdicts():
    """1/12 : les pistes declarees (DRV, NVDA) sont jugees EN AVANT ; le labo doit les suivre tout seul, chaque jour."""
    source = Path(S.__file__).read_text(encoding="utf-8")
    suivi = source.index("PA.suivre_tout(root, ecrire=True)")
    tableau = source.index("import verdicts_du_jour as VJ")
    assert "if PA.captures(root):" in source[:suivi], "sans capture, aucune requete n'est faite"
    assert suivi < tableau, "le tableau des verdicts doit lire le suivi du jour"
    assert 'bilan["etapes"]["suivi_pistes_en_avant"] = f"ECHEC' in source[suivi:tableau], "une panne n'arrete pas le passage"
