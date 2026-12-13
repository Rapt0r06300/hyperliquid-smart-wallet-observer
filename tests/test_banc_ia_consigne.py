"""Comment l'IA du banc est configurée (4/12/2026). Florent : « Quel amélioration ferait tu à l'IA ? », « Tout sauf 4 »,
puis « C'est là justement où tu vois que l'IA n'est pas top, tu dois mieux la configurer ».

MESURÉ dans le registre (99 passages, 1 174 mesures) : on lui demandait d'inventer des hypothèses à l'aveugle (« 1 174
déjà mesurées sur 2 520 », sans dire lesquelles) ; sur ses 12 propositions, souvent 1 à 4 seulement étaient neuves et
valides, parfois aucune. Désormais :
  0. elle CHOISIT dans une liste courte de candidates valides et jamais mesurées (voisines des plus solides + quelques-unes
     au hasard), par leur numéro : ses choix sont tous utilisables ;
  1. les mesures lui sont montrées par BORNE BASSE (le pire plausible), avec leur nombre de trades ;
  2. elle reçoit les lois déjà mesurées ;
  3. elle reçoit son bilan : en découverte par source, et les verdicts EN AVANT établis — jamais la confirmation ;
  5. elle peut proposer des idées HORS de la grammaire : écrites pour Florent, jamais testées automatiquement.
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _c in (RACINE / "src", RACINE / "tools"):
    if str(_c) not in sys.path:
        sys.path.insert(0, str(_c))

import banc_des_hypotheses as O  # noqa: E402

from hl_observer.research import banc_hypotheses as B  # noqa: E402
from hl_observer.research import lois_mesurees as L  # noqa: E402

CONFIRMATION_SECRETE = 777.7          # aucune valeur de confirmation ne doit jamais atteindre l'IA


def _mesure(h: B.Hypothese, source: str, net: float, borne: float, trades: int) -> dict:
    return {"ident": h.ident, "source": source, "hypothese": h.en_dict(), "bilan": {
        "decouverte": {"net_moyen_pb": net, "borne_basse_pb": borne, "trades": trades, "grappes": 12},
        "confirmation": {"net_moyen_pb": CONFIRMATION_SECRETE, "borne_basse_pb": CONFIRMATION_SECRETE, "trades": 99}}}


def _hypotheses(n: int) -> list[B.Hypothese]:
    return B.toutes_les_hypotheses()[:n]


def _texte(*args, **kwargs) -> str:
    return O.consigne_pour_l_ia(*args, **kwargs)[-1]["content"]


def test_les_candidates_sont_valides_jamais_mesurees_et_d_abord_voisines_des_plus_solides() -> None:
    toutes = B.toutes_les_hypotheses()
    solide = next(h for h in toutes if h.univers == "crypto" and h.declencheur == "mouvement")
    mesures = [_mesure(solide, "suite", 4.0, 2.0, 500)] + [_mesure(h, "suite", -9.0, -15.0, 80) for h in toutes[1:300]]
    deja = {m["ident"] for m in mesures}
    candidats = O.candidats_pour_l_ia(mesures, deja=deja, univers_permis={"crypto"}, n=30, graine=3)
    idents = {c["hypothese"].ident for c in candidats}
    assert len(candidats) == 30 and len(idents) == 30
    assert idents.isdisjoint(deja), "jamais une hypothèse déjà mesurée"
    assert idents <= {h.ident for h in toutes}, "toujours dans la grammaire"
    assert all(c["hypothese"].univers == "crypto" for c in candidats), "jamais un univers sans assez de jours"
    grammaire = {h.ident for h in toutes}
    voisines = {v.ident for v in B.voisins(solide) if v.univers == "crypto" and v.ident in grammaire} - deja
    assert voisines and voisines <= idents and "voisine" in candidats[0]["origine"]
    assert O.candidats_pour_l_ia(mesures, deja=deja, univers_permis={"crypto"}, n=30, graine=3) == candidats, "reproductible"


def test_l_ia_choisit_par_numero_et_tous_ses_choix_sont_utilisables(tmp_path: Path) -> None:
    candidats = O.candidats_pour_l_ia([], deja=set(), univers_permis={"crypto"}, n=10, graine=1)
    vus = []

    def demander(messages, schema):
        vus.append(schema)
        return {"choix": [{"candidat": 3, "pourquoi": "borne basse la moins mauvaise"}, {"candidat": 99, "pourquoi": "hors liste"},
                          {"candidat": 3, "pourquoi": "doublon"}, {"candidat": 1, "pourquoi": "exploration"}]}

    propositions, note = O.propositions_de_l_ia([], 4, demander=demander, candidats=candidats)
    assert [B.Hypothese.depuis(p).ident for p in propositions] == [candidats[2]["hypothese"].ident,
                                                                  candidats[0]["hypothese"].ident]
    assert propositions[0]["pourquoi"] == "borne basse la moins mauvaise" and "2 choix" in note
    assert vus[0]["properties"]["choix"]["items"]["properties"]["candidat"]["maximum"] == 10


def test_les_mesures_sont_classees_par_borne_basse_avec_leur_nombre_de_trades() -> None:
    chanceuse, solide = _hypotheses(2)
    texte = _texte([_mesure(chanceuse, "suite", 9.0, -6.0, 12), _mesure(solide, "suite", 3.0, 1.0, 900)], 4)
    assert texte.index(solide.ident) < texte.index(chanceuse.ident), "la solide passe devant la chanceuse"
    assert "borne basse" in texte and "900 trades" in texte and "12 trades" in texte


def test_l_ia_recoit_les_lois_deja_mesurees() -> None:
    texte = _texte([], 4)
    assert "LOIS DÉJÀ MESURÉES" in texte
    for loi in L.LOIS:
        assert loi.titre[:40] in texte, f"loi absente : {loi.cle}"


def test_son_bilan_vient_de_la_decouverte_et_des_verdicts_en_avant_etablis_jamais_de_la_confirmation() -> None:
    hs = _hypotheses(12)
    mesures = ([_mesure(h, "ia", -9.0, -14.0, 80) for h in hs[:5]] + [_mesure(h, "suite", -4.0, -8.0, 80) for h in hs[5:10]]
               + [_mesure(h, "voisin", -6.0, -9.0, 80) for h in hs[10:]])
    en_avant = [{"ident": hs[0].ident, "source": "ia", "verdict": "REFUTEE_EN_AVANT", "net_moyen_pb": -3.2, "trades": 140}]
    texte = _texte(mesures, 4, en_avant=en_avant)
    assert "TON BILAN" in texte and "-9" in texte and "-4" in texte
    assert "réfutée en avant" in texte and "-3.2" in texte
    assert str(CONFIRMATION_SECRETE) not in texte, "jamais la confirmation"


def test_les_verdicts_en_avant_etablis_se_lisent_dans_le_registre() -> None:
    a, b, c = _hypotheses(3)
    lignes = [{"type": "MESURE", "ident": a.ident, "source": "ia"}, {"type": "MESURE", "ident": b.ident, "source": "suite"},
              {"type": "MESURE", "ident": c.ident, "source": "ia"},
              {"type": "EN_AVANT", "ident": a.ident, "jugement": {"verdict": "EN_COURS", "net_moyen_pb": 1.0, "trades": 5}},
              {"type": "EN_AVANT", "ident": a.ident, "jugement": {"verdict": "PROMETTEUSE_EN_AVANT", "net_moyen_pb": 2.5,
                                                                  "trades": 60}},
              {"type": "EN_AVANT", "ident": b.ident, "jugement": {"verdict": "REFUTEE_EN_AVANT", "net_moyen_pb": -1.0, "trades": 70}},
              {"type": "EN_AVANT", "ident": c.ident, "jugement": {"verdict": "TROP_TOT", "net_moyen_pb": None, "trades": 3}}]
    v = O.verdicts_en_avant_etablis(lignes)
    assert [(x["ident"], x["source"], x["verdict"]) for x in v] == [(a.ident, "ia", "PROMETTEUSE_EN_AVANT"),
                                                                     (b.ident, "suite", "REFUTEE_EN_AVANT")]


def test_la_consigne_tient_dans_le_contexte_du_modele_meme_avec_beaucoup_de_mesures() -> None:
    hs = B.toutes_les_hypotheses()
    mesures = [_mesure(h, ("ia", "suite", "voisin")[k % 3], -5.0 + k % 7, -9.0 + k % 5, 50 + k) for k, h in enumerate(hs[:2000])]
    en_avant = [{"ident": h.ident, "source": "ia", "verdict": "REFUTEE_EN_AVANT", "net_moyen_pb": -1.0, "trades": 60}
                for h in hs[:200]]
    candidats = O.candidats_pour_l_ia(mesures, deja={m["ident"] for m in mesures}, univers_permis=set(B.UNIVERS),
                                      n=O.CANDIDATS, graine=1)
    messages = O.consigne_pour_l_ia(mesures, 8, en_avant=en_avant, candidats=candidats)
    taille = sum(len(m["content"]) for m in messages)
    # 5/12/2026 : le manuel (≈ 4 500 caractères) est désormais en tête. ≈ 3,3 caractères par jeton : 22 000 caractères
    # ≈ 6 700 jetons, ce qui laisse la place à la réflexion et à la réponse même dans le contexte du 8b de secours
    # (12 288 jetons) ; le 14b a 16 384 jetons. Une consigne tronquée serait de toute façon refusée (rapport d'Ollama).
    assert taille < 22_000, f"{taille} caractères : la réflexion du modèle n'aurait plus de place dans son contexte"


def test_les_idees_hors_grammaire_sont_ecrites_pour_florent_et_jamais_testees(tmp_path: Path) -> None:
    assert "idees_hors_grammaire" in O.SCHEMA_IA["properties"] and O.SCHEMA_IA["required"] == ["choix"]
    candidats = O.candidats_pour_l_ia([], deja=set(), univers_permis={"crypto"}, n=5, graine=1)
    idee = {"idee": "mesurer l'écart entre le comptant et le contrat de HYPE", "donnees": "cotations du comptant",
            "pourquoi": "le portage en dépend"}

    def demander(_messages, _schema):
        return {"choix": [{"candidat": 1, "pourquoi": "test"}], "idees_hors_grammaire": [idee]}

    propositions, _note = O.propositions_de_l_ia([], 4, demander=demander, racine=tmp_path, candidats=candidats)
    assert [p["pourquoi"] for p in propositions] == ["test"], "les idées ne deviennent jamais des propositions"
    fichier = tmp_path / O.IDEES
    texte = fichier.read_text(encoding="utf-8")
    assert idee["idee"] in texte and "cotations du comptant" in texte and "jamais testées" in texte
    O.propositions_de_l_ia([], 4, demander=demander, racine=tmp_path, candidats=candidats)
    assert fichier.read_text(encoding="utf-8").count(idee["idee"]) == 1, "une idée déjà notée ne se répète pas"


def test_trois_avis_puis_un_vote_puis_la_relecture_critique_qui_peut_retirer(tmp_path: Path) -> None:
    candidats = O.candidats_pour_l_ia([], deja=set(), univers_permis={"crypto"}, n=8, graine=2)
    appels = []

    def demander(messages, _schema):
        appels.append(messages[-1]["content"])
        if "RELECTURE" in messages[-1]["content"]:
            return {"choix": [{"candidat": 2, "pourquoi": "garde"}, {"candidat": 5, "pourquoi": "garde"}]}
        rang = {1: [2, 5, 7], 2: [5, 2, 1], 3: [2, 1, 5]}[len(appels)]
        return {"choix": [{"candidat": k, "pourquoi": f"avis {len(appels)}"} for k in rang]}

    propositions, note = O.propositions_de_l_ia([], 3, demander=demander, candidats=candidats)
    assert len(appels) == O.AVIS + 1, "trois avis indépendants puis une relecture"
    assert "RELECTURE" in appels[-1] and "LOIS DÉJÀ MESURÉES" in appels[-1]
    assert [B.Hypothese.depuis(p).ident for p in propositions] == [candidats[1]["hypothese"].ident,
                                                                  candidats[4]["hypothese"].ident], \
        "vote : 2 puis 5 puis 1 ; la relecture a retiré le 1"
    assert "vote" in note and "relecture" in note


def test_la_note_distingue_tout_retirer_et_repondre_hors_de_la_liste_votee() -> None:
    """11/12/2026 : sur l'historique externe, la relecture a « retiré » les 12 choix votés à 3 passages sur 4. Deux causes
    possibles, que la note ne distinguait pas : l'IA ne garde rien (un jugement), ou elle rend des numéros qui ne sont pas
    dans la liste votée (par exemple les rangs 1 à 12 au lieu des numéros des candidates). La note le dit désormais."""
    candidats = O.candidats_pour_l_ia([], deja=set(), univers_permis={"crypto"}, n=8, graine=2)

    def repondre(relecture):
        def demander(messages, _schema):
            if "RELECTURE" in messages[-1]["content"]:
                return relecture
            return {"choix": [{"candidat": k, "pourquoi": "avis"} for k in (2, 5)]}
        return O.propositions_de_l_ia([], 2, demander=demander, candidats=candidats)

    rien, note_rien = repondre({"choix": []})
    assert rien == [] and "2 retirée(s)" in note_rien and "hors de la liste" not in note_rien
    hors, note_hors = repondre({"choix": [{"candidat": 1, "pourquoi": "rang 1"}, {"candidat": 3, "pourquoi": "rang 2"}]})
    assert hors == [] and "2 numéro(s) hors de la liste votée" in note_hors


def test_le_vote_compte_les_rangs_et_departage_par_la_prevision() -> None:
    assert O.voter([[1, 2, 3], [2, 1, 3], [2, 3, 1]], combien=2) == [2, 1]
    assert O.voter([[1], [2]], combien=2, prevision={1: -5.0, 2: 3.0}) == [2, 1], "égalité : la meilleure prévision"


def test_la_prevision_vient_de_la_decouverte_et_dit_sur_combien_de_mesures_elle_s_appuie() -> None:
    hs = B.toutes_les_hypotheses()
    bons = [h for h in hs if h.sens == "contrer"][:40]
    mauvais = [h for h in hs if h.sens == "suivre"][:40]
    mesures = [_mesure(h, "suite", 5.0, 1.0, 100) for h in bons] + [_mesure(h, "suite", -15.0, -20.0, 100) for h in mauvais]
    a_prevoir = [next(h for h in hs if h.sens == "contrer" and h not in bons),
                 next(h for h in hs if h.sens == "suivre" and h not in mauvais)]
    p = O.prevoir(mesures, a_prevoir)
    assert p[a_prevoir[0].ident]["net_pb"] > p[a_prevoir[1].ident]["net_pb"]
    d = a_prevoir[0].en_dict()
    attendu = min(sum(1 for h in bons + mauvais if str(h.en_dict()[c]) == str(d[c])) for c in O.REGLAGES)
    assert p[a_prevoir[0].ident]["appui"] == attendu, "appui = mesures du réglage le moins vu"
    assert O.prevoir([], a_prevoir)[a_prevoir[0].ident]["net_pb"] is None, "sans mesures : aucune prévision inventée"


def test_chaque_choix_de_l_ia_porte_sa_version_pour_etre_juge_contre_le_hasard() -> None:
    assert O.VERSION_IA.startswith("v3") and "candidates" in O.VERSION_IA

def test_le_passage_garde_la_duree_et_la_fin_de_chaque_appel_a_l_ia(monkeypatch) -> None:
    """9/12/2026 : un passage a attendu l'IA plus de 30 min sans trace. La note du passage (écrite au registre) dit
    combien d'appels, leur durée totale, le plus long, et ceux coupés ou sans réponse."""
    import contextlib

    import labo_ia_locale as ia

    candidats = O.candidats_pour_l_ia([], deja=set(), univers_permis={"crypto"}, n=8, graine=2)
    durees = iter([30.0, 45.0, 900.0, 12.0])

    def demander(messages, _schema, **k):
        rapport = k["rapport"]
        rapport["duree_s"] = next(durees)
        if rapport["duree_s"] == 900.0:
            rapport["panne"] = "TimeoutError"
            return None
        rapport.update(jetons_consigne=5000, jetons_reponse=800, fin="stop")
        if "RELECTURE" in messages[-1]["content"]:
            return {"choix": [{"candidat": 2, "pourquoi": "garde"}]}
        return {"choix": [{"candidat": 2, "pourquoi": "a"}, {"candidat": 5, "pourquoi": "b"}]}

    monkeypatch.setattr(ia, "ou_tourner", lambda: ("carte", ""))          # 12/12/2026 : carte, processeur ou rien
    monkeypatch.setattr(ia, "serveur_a_la_demande", lambda: contextlib.nullcontext(True))
    monkeypatch.setattr(ia, "meilleur_modele", lambda: "qwen3:14b")
    monkeypatch.setattr(ia, "demander", demander)
    _propositions, note = O.propositions_de_l_ia([], 3, candidats=candidats)
    assert "4 appels en 987 s" in note and "le plus long 900 s" in note and "1 sans réponse (TimeoutError)" in note


def test_l_ia_voit_la_part_du_marche_a_cote_du_net_de_decouverte() -> None:
    """9/12/2026 : les tenues longues sur les cryptos mesuraient surtout la tendance du marché. L'IA voit le net hors
    marché de la DÉCOUVERTE ; jamais rien de la confirmation."""
    hs = _hypotheses(6)
    mesures = []
    for k, h in enumerate(hs):
        m = _mesure(h, "suite", 9.0 + k, 1.0, 300)
        m["bilan"]["decouverte"].update(marche_moyen_pb=8.0 + k, hors_marche_moyen_pb=1.0)
        mesures.append(m)
    texte = _texte(mesures, 4)
    assert "dont marché 8 pb, hors marché 1 pb" in texte
    assert "hors marché médian 1 pb" in texte, "ce que le banc a appris dit aussi le hors-marché"
    assert str(CONFIRMATION_SECRETE) not in texte
    appris = B.ce_que_le_banc_a_appris(mesures)
    assert all(a["hors_marche_median_pb"] == 1.0 for a in appris)


def test_l_ia_ne_recoit_jamais_la_jumelle_d_un_essai_deja_mesure() -> None:
    """10/12/2026 : « prime » et « funding » ignorent la fenêtre ; la version 30 min d'un essai fait à 5 min (ou
    l'inverse, au registre d'avant) est le MÊME essai : ni candidate, ni comptée deux fois dans « déjà mesurées »."""
    fait_30 = B.Hypothese("crypto", "prime", 10.0, 30, "suivre", 4320, "aucun")
    jumelle_5 = B.Hypothese("crypto", "prime", 10.0, 5, "suivre", 4320, "aucun")
    fait_5 = B.Hypothese("crypto", "prime", 10.0, 5, "contrer", 4320, "aucun")
    mesures = [_mesure(fait_30, "suite", 9.0, 5.0, 300), _mesure(fait_5, "suite", 1.0, -3.0, 300),
               _mesure(B.Hypothese("crypto", "prime", 10.0, 30, "contrer", 4320, "aucun"), "suite", 1.0, -3.0, 300)]
    deja = {m["ident"] for m in mesures}
    candidats = O.candidats_pour_l_ia(mesures, deja=deja, univers_permis={"crypto"}, n=3000, graine=3)
    cles = [B.cle_effective(c["hypothese"].ident) for c in candidats]
    assert B.cle_effective(jumelle_5.ident) not in cles and len(cles) == len(set(cles))
    assert len(candidats) == sum(1 for h in B.toutes_les_hypotheses() if h.univers == "crypto") - 2
    assert O.essais_distincts(mesures) == 2

def test_l_ia_apprend_des_gels_a_l_essai_par_leur_jugement_en_avant_jamais_par_leur_confirmation() -> None:
    """11/12/2026 : un gel À L'ESSAI est défini par sa confirmation ; le montrer à l'IA lui apprendrait la période de
    confirmation (ses choix suivants y paraîtraient bons par fuite). Elle n'en voit que le jugement EN AVANT établi."""
    a, b = _hypotheses(2)
    lignes = [{"type": "MESURE", "ident": a.ident, "source": "suite"}, {"type": "MESURE", "ident": b.ident, "source": "ia"},
              {"type": "GEL_EXPLORATOIRE", "ident": a.ident, "bilan": {"confirmation": {"net_moyen_pb": CONFIRMATION_SECRETE}}},
              {"type": "GEL_EXPLORATOIRE", "ident": b.ident},
              {"type": "EN_AVANT_EXPLORATOIRE", "ident": a.ident,
               "jugement": {"verdict": "REFUTEE_EN_AVANT", "net_moyen_pb": -2.5, "trades": 90}},
              {"type": "EN_AVANT_EXPLORATOIRE", "ident": b.ident, "jugement": {"verdict": "TROP_TOT", "trades": 4}}]
    v = O.verdicts_en_avant_etablis(lignes)
    assert [(x["ident"], x["verdict"], x["a_l_essai"]) for x in v] == [(a.ident, "REFUTEE_EN_AVANT", True)]
    texte = _texte([_mesure(a, "suite", -1.0, -2.0, 80)], 4, en_avant=v)
    assert "à l'essai" in texte and "réfutée en avant" in texte and "-2.5" in texte
    assert str(CONFIRMATION_SECRETE) not in texte and "GEL_EXPLORATOIRE" not in texte


def test_la_consigne_explique_le_mouvement_propre() -> None:
    texte = _texte([], 4)
    assert "declencheur relatif" in texte and "MOINS celui de son univers" in texte


def test_chaque_candidate_dit_son_appui_et_l_appui_s_explique_une_fois() -> None:
    """11/12/2026 : « réglage le moins vu » répété sur 40 lignes coûtait ~500 caractères d'un contexte borné ; même
    information, expliquée une fois en tête de la liste."""
    hs = _hypotheses(3)
    candidats = [{"hypothese": h, "origine": "au hasard"} for h in hs]
    texte = _texte([], 2, candidats=candidats, prevision={h.ident: {"net_pb": -1.0, "appui": 7} for h in hs})
    assert texte.count("appui 7 mesures") == 3
    assert texte.count("réglage le moins vu") == 1
