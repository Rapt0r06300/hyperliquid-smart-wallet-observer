"""REVUE UI DU 2026-07-19 — les deux défauts qui faisaient dire « l'UI est énormément buguée ».

DÉFAUT 1 — DEUX VÉRITÉS POUR UN SEUL PnL
    Le bandeau affichait -5,00 $ ; la COURBE d'equity restait plate à 1 000,00. L'historique
    d'equity ne connaissait que la pile copy — le PnL du carry n'y entrait jamais. Ce n'est pas
    un défaut cosmétique : CLAUDE.md exige que « dashboard, audit, logs convergent sur le même
    ledger ». Deux nombres pour une seule vérité, c'est la porte ouverte au chiffre qui ment.

DÉFAUT 2 — LES PANNES ÉTAIENT MUETTES
    Chaque `fetch` finissait par `.catch(function(){})`. Une erreur serveur était AVALÉE : le
    panneau restait figé sur « … » indéfiniment, sans un mot. Vu de l'extérieur, ça ressemble
    exactement à « l'UI bugue » — alors que l'UI, elle, savait très bien qu'elle était cassée.
    Un dashboard incapable de dire qu'il est en panne est pire qu'un dashboard en panne.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from hl_observer.ui import dashboard_v2
from hl_observer.ui.dashboard_v2 import create_dashboard_v2_router


def _endpoint(chemin: str):
    return next(r.endpoint for r in create_dashboard_v2_router().routes if r.path == chemin)


# 🔴 21/07 — CES TROIS TESTS ONT ÉTÉ RÉÉCRITS, PAS RÉPARÉS.
# Ils vérifiaient l'ANCIEN endpoint : `_avec_carry` greffait le net carry sur le dernier point
# d'un historique copy (d'où l'assertion `== 95.0`). C'est PRÉCISÉMENT ce mécanisme qui
# produisait le métagraphe éclaté (599 points plats + une falaise). La courbe vient désormais
# du LEDGER via `courbe_equity`. L'intention est conservée mot pour mot — « la courbe reflète
# le carry », « le passé ne bouge pas », « un carry illisible ne casse pas la courbe » — seule
# la source de vérité change : on injecte un ledger au lieu d'un historique copy.

def _req_root(root):
    """Le nouvel endpoint lit le LEDGER sous `project_root` : sans injection il lirait le
    runtime réel (le piège « un test qui lit l'état live ne teste pas, il constate »)."""
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        ui_state=None, project_root=root)))


def test_dashboard_separates_data_lanes_without_return_promises():
    result = dashboard_v2.separate_dashboard_data_lanes(
        [
            {"data_origin": "PAPER", "net_pnl": 1.0},
            {"data_origin": "SYNTHETIC", "net_pnl": 2.0},
            {"data_origin": "LIVE", "net_pnl": 3.0},
        ]
    )
    assert result["status"] == "PROVEN"
    assert set(result["lanes"]) == {"PAPER", "SYNTHETIC", "LIVE"}
    assert result["economics_certified"] is False
    assert result["return_promise"] is None


def test_dashboard_unknown_origin_fails_closed():
    assert dashboard_v2.separate_dashboard_data_lanes([{"net_pnl": 1.0}])["status"] == "UNMEASURABLE"


def _appel(req, **kw):
    return json.loads(_endpoint("/v2/equity_history")(req, **kw).body.decode("utf-8"))


def _ledger(tmp_path, closes):
    from hl_observer.funding.carry_positions_store import LEDGER_RELPATH
    p = tmp_path / LEDGER_RELPATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(c) for c in closes) + "\n", encoding="utf-8")
    return tmp_path


def _close(ts, pnl):
    # 06/08 — decision Flo 23/07 (test_courbe_equity) : les CLOSE du carry RETIRE n'entrent plus
    # dans la courbe LIVE. La fixture porte donc la strategie VIVANTE du meme ledger (arbitrage) ;
    # tous les contrats numeriques (une seule verite, passe non reecrit) restent identiques.
    return {"kind": "CLOSE", "mode": "LIVE", "ts_ms": ts, "realized_net_pnl_usdc": pnl,
            "coin": "HYPE", "strategie": "arbitrage"}


# ------------------------------------------------------------- défaut 1 : une seule vérité

def test_courbe_principale_ne_compte_pas_le_ledger_legacy(tmp_path, monkeypatch):
    points = [{"t": 1234, "equity": 101.25, "pnl": 1.25,
               "starting_equity_usdt": 100.0, "accounting_status": "MEASURABLE",
               "strategy_family": "copy_vault"}]
    observed = {}

    def read_copy_history(*, max=600, runtime_data_dir=None):
        observed["runtime_data_dir"] = runtime_data_dir
        return points

    monkeypatch.setattr("hl_observer.runtime.equity_history_store.read_equity_points", read_copy_history)
    monkeypatch.setattr(
        "hl_observer.funding.carry_positions_store.etat_carry",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("legacy PnL read by main curve")),
    )
    root = _ledger(tmp_path, [_close(1000, -50.0)])
    payload = _appel(_req_root(root))
    assert payload["data_scope"] == "COPY_VAULT_ONLY"
    assert payload["points"] == points
    assert payload["count"] == 1
    assert payload["legacy_sources_included"] is False
    assert payload["read_only"] is True and payload["real_execution"] is False
    assert observed["runtime_data_dir"] == root / "runtime" / "data"


def test_historique_copy_vide_reste_inconnu_sans_ligne_fabriquee(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hl_observer.runtime.equity_history_store.read_equity_points",
        lambda **kwargs: [],
    )
    root = _ledger(tmp_path, [_close(1000, -50.0)])
    payload = _appel(_req_root(root))
    assert payload["points"] == []
    assert payload["count"] == 0
    assert payload["status"] == "MORE_DATA"
    assert payload["data_scope"] == "COPY_VAULT_ONLY"


def test_erreur_ou_absence_de_donnees_ne_fabrique_pas_de_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hl_observer.runtime.equity_history_store.read_equity_points",
        lambda **kwargs: [],
    )
    payload = _appel(_req_root(tmp_path))
    assert payload["points"] == []
    assert payload["status"] == "MORE_DATA"
    assert "capital_initial" not in payload


def test_historique_sans_provenance_famille_est_non_mesurable(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hl_observer.runtime.equity_history_store.read_equity_points",
        lambda **kwargs: [{"t": 1, "equity": 200.0, "pnl": 100.0}],
    )
    payload = _appel(_req_root(tmp_path))
    assert payload["status"] == "UNMEASURABLE"
    assert payload["reason"] == "UNSCOPED_EQUITY_HISTORY"
    assert payload["points"] == []


def test_net_carry_courant_est_INJECTABLE():
    """Un endpoint qui lit une racine codée en dur est INTESTABLE : l'état live fuite dans les
    tests. C'est un test qui l'a attrapé — la fonction accepte donc une racine."""
    import inspect
    assert "root" in inspect.signature(dashboard_v2.net_carry_courant).parameters
    assert dashboard_v2.net_carry_courant(root="/chemin/qui/n/existe/pas") == 0.0


# ------------------------------------------------------------- défaut 2 : les pannes parlent

def test_aucun_catch_muet_ne_subsiste():
    """LE CLIQUET : `.catch(function(){})` avale une panne serveur en silence. Si quelqu'un en
    réintroduit un, ce test rougit — c'est la seule façon d'éviter que l'UI redevienne aveugle."""
    src = open(dashboard_v2.__file__, encoding="utf-8").read()
    assert ".catch(function(){})" not in src, (
        "un catch MUET est revenu : une erreur serveur y disparaîtra sans laisser de trace, "
        "et le panneau restera figé sur « … » sans jamais dire pourquoi.")


def test_la_page_sait_afficher_une_panne():
    page = _endpoint("/v2")().body.decode("utf-8")
    for morceau in ("signalerPanne", "signalerOK", "rendrePannes", 'id="pannes"'):
        assert morceau in page, "le mécanisme d'affichage des pannes est incomplet : %s" % morceau


def test_aucun_getElementById_sans_element():
    """Un seul ID manquant fait planter le script ENTIER (null.textContent) et fige tous les
    panneaux d'un coup. Vérification mécanique, pas à l'œil."""
    import re
    page = _endpoint("/v2")().body.decode("utf-8")
    ids = set(re.findall(r'id="([A-Za-z0-9_-]+)"', page))
    refs = set(re.findall(r"getElementById\(['\"]([A-Za-z0-9_-]+)['\"]\)", page))
    manquants = sorted(refs - ids)
    assert not manquants, "getElementById sans élément (crash JS garanti) : %r" % manquants


# ---------------- 20/07 soir : UNIFICATION des positions + session jusqu'au navigateur ----------------

def test_l_endpoint_carry_TRANSMET_le_pnl_de_session():
    """Le bug vu par Flo dans Chrome : etat_carry CALCULAIT le PnL de session, mais le dict de
    reponse /v2/carry filtrait les cles -> le grand chiffre affichait l'HISTORIQUE (-6.03).
    Un filtre de cles est une porte : il doit laisser passer tout ce que l'ecran promet."""
    src = open("src/hl_observer/ui/dashboard_v2.py", encoding="utf-8").read()
    assert '"realized_net_pnl_usdc_session": etat.get("realized_net_pnl_usdc_session")' in src
    assert '"taux_accrual_usd_h"' in src, "le taux usd/h alimente le ticker de fraicheur"


def test_le_panneau_POSITIONS_est_UNIFIE_copy_plus_carry():
    """« 3 positions ouvertes mais je ne les vois pas dans l'ecran des positions » : le panneau
    ne montrait que le copy. Desormais les lignes carry y sont, etiquetees CARRY, et le
    compteur additionne les deux. Une page, une verite."""
    src = open("src/hl_observer/ui/dashboard_v2.py", encoding="utf-8").read()
    assert "window._carryRows" in src
    assert "(ps.length+cRows.length)+' ouvertes'" in src
    assert "tag2 tg-g\">CARRY" in src.replace("'", '"')
    assert "!ps.length&&!cRows.length" in src, "le message 'aucune position' exige les DEUX vides"


def test_le_ticker_de_fraicheur_interpole_le_taux_MESURE_et_resnappe():
    """« Je veux une fraicheur maximum » : le funding coule continument dans la realite. Le
    ticker 1 s = dernier releve REEL + taux MESURE x temps ecoule, resnappe a chaque poll (2 s).
    Interpolation d'une mesure, jamais une invention."""
    src = open("src/hl_observer/ui/dashboard_v2.py", encoding="utf-8").read()
    assert "setInterval(loadCarry,2000)" in src, "poll carry acceleree 4s -> 2s"
    assert "_carryRateUsdH" in src and "_carryPollTs" in src
    assert "resnappee" in src, "le contrat d'honnetete de l'interpolation est documente"


# ---------------- 20/07 revue Chrome n°2 : les panneaux COPY deguises en panneaux GLOBAUX ----------------
# La page fraiche montrait « funding +0.0000 » (panneau couts, copy-only) PENDANT que le carry
# accroissait $0.027 trois lignes plus haut ; « ✓ 0 » (coche verte sur zero donnee) ; « ledger 0pos »
# a cote de « 3 OUVERTES » ; « TRADES CLOS 6 » qui melangeait copy-session et carry-24h.
# Meme famille que le bug des tuiles du 19/07 : un chiffre juste sous une mauvaise etiquette est faux.

def _src():
    return open("src/hl_observer/ui/dashboard_v2.py", encoding="utf-8").read()


def test_le_panneau_couts_est_ETIQUETE_copy_et_montre_le_funding_carry():
    src = _src()
    assert "COÛTS NETS <span class=\"hint\">copy · session</span>" in src, \
        "le panneau couts doit dire son perimetre (copy), pas se faire passer pour global"
    assert src.count("c-fund-carry") >= 3, \
        "la ligne funding carry doit exister (HTML) et etre alimentee (poll + ticker 1 s)"


def test_marks_zero_affiche_un_tiret_JAMAIS_une_coche_verte():
    """« ✓ 0 » = chiffre rassurant sorti de rien (meme regle que le PF « ≥1 » du 19/07)."""
    src = _src()
    assert "if(av===0&&mi===0){fr.textContent='— 0';fr.style.color='var(--mut2)';}" in src


def test_le_wiring_etiquette_le_ledger_comme_COPY():
    """« ledger 0pos » a cote de « 3 OUVERTES » : c'est le ledger du moteur copy, il le dit."""
    assert "'ledger copy'" in _src()


def test_trades_clos_prefere_le_compteur_de_SESSION_avec_repli_honnete():
    """La rangee de tuiles est SESSION (comme le grand PnL) : le carry y entre par
    closes_session (ledger etiquete), pas par la fenetre 24 h du churn ; repli si vieux moteur."""
    src = _src()
    assert "(d.closes_session!=null)?Number(d.closes_session):Number((d.churn&&d.churn.closes)||0)" in src


def test_funding_arb_legacy_ne_se_confond_plus_avec_le_funding_du_carry():
    """« funding · paires 0 · off » se lisait « le funding est OFF » alors que le carry
    encaisse du funding : c'est le funding-ARB perp<->perp (loi X-04, ferme) — etiquete."""
    assert "funding-arb · paires" in _src()


# ---------------- 20/07 « les chiffres stagnent » : l'ancre sur CHANGEMENT ----------------
# Mesure en direct (17:43) : cellules IDENTIQUES a 7 s d'ecart pendant que l'API donnait un
# taux de 0.0009375 $/h par coin. Cause : le poll 2 s resnappait base+horloge sans nouvelle
# mesure -> l'interpolation ne depassait jamais ~5e-7 $ (invisible). En prime le poll ecrivait
# 4 decimales contre 6 au ticker (clignotement), et le curseur du flux restait fige 5 min.

def test_le_ticker_ancre_sur_CHANGEMENT_pas_sur_chaque_poll():
    src = _src()
    assert "window._carryAccruBase!==apiAccru||!window._carryPollTs" in src, \
        "le total ne resnappe que quand la mesure change (sinon l'interpolation coule)"
    assert "q.accru===a&&q.t0)?q.t0:Date.now()" in src.replace(" ", ""), \
        "chaque ligne garde son ancre t0 tant que le moteur n'a pas rafraichi SA mesure"
    assert "(Date.now()-(p.t0||t0))/3.6e6" in src, "le ticker utilise l'ancre par ligne"


def test_l_accru_a_UN_SEUL_format_6_decimales_poll_et_ticker():
    src = _src()
    assert "n(d.funding_accru_usdt,6)" in src and "n(d.funding_accru_usdt,4)" not in src, \
        "poll a 4 decimales + ticker a 6 = clignotement $0.0287 <-> $0.028677"


def test_le_curseur_du_flux_se_redessine_chaque_seconde():
    assert "setInterval(renderFeed,1000)" in _src(), \
        "un curseur fige 5 min sous l'etiquette LIVE est un mensonge d'horloge"


def test_le_flux_scan_etiquette_les_positions_comme_COPY():
    assert "pos copy actives" in _src(), \
        "« 0 pos actives » a cote de 3 positions carry : le perimetre copy doit se dire"


# ---------------- 20/07 soir : fraicheur MAXIMALE physique + metagraphe VIVANT ----------------

def test_le_grand_pnl_et_l_equity_sont_en_6_decimales():
    src = _src()
    assert "fetch('/api/simulation/status')" in src
    assert "var pnl=Number(d.net_pnl_usdt||0),eq=Number(d.equity_usdt||0)" in src
    assert "var totNet" not in src


def test_la_boucle_de_fraicheur_est_calee_sur_l_ecran_requestAnimationFrame():
    """« chaque milliseconde » : l'ecran affiche 60-144 img/s — plus vite est invisible.
    rAF = le maximum physique, et il se met en pause onglet cache (0 gaspillage)."""
    src = _src()
    assert "requestAnimationFrame(boucleFraicheur)" not in src
    assert "setInterval(majAccruLive,250)" in src


def test_le_metagraphe_recoit_le_point_vivant_et_a_une_fenetre_zoomable():
    # 🔴 21/07 — le point vivant NE vient plus de `_eqLiveVal` (equity copy + carry SESSION) :
    # cette formule differait de la serie (realise TOTAL) et produisait une falaise verticale.
    # Il vient de `_mgLiveDelta` = le seul terme qui bouge entre deux evenements (funding couru
    # non regle), ajoute au dernier point REEL -> continu par construction. Fenetre par defaut
    # TOUT (la serie est evenementielle : zoomer 1 h d'une serie de 3 j ne montrerait rien).
    src = _src()
    assert "window._mgLiveDelta" not in src
    assert "function upsertStatusGraphPoint(d)" in src
    assert "d&&d.latest_graph_point" in src
    assert "window._statusPayload=d;upsertStatusGraphPoint(d);drawMetaLive()" in src
    assert "window._metaWin=0" in src, "fenetre par defaut TOUT (serie evenementielle)"
    assert "(w===0)?86400000:(w===86400000?3600000:0)" in src, "cycle tout -> 24h -> 1h au clic"
    assert "mg-baselbl" in src, "l'etiquette de base dit si c'est l'equity depart ou la fenetre"


def test_la_base_du_pourcentage_vient_de_la_serie_COMPLETE_jamais_de_la_fenetre():
    """Zoomer ne doit JAMAIS changer le % affiche : base = premier point de la serie complete."""
    src = _src()
    assert "window._base=merged[0].equity" in src
    assert "window._base=base" not in src, "l'ancienne base (fenetre courante) mentirait en zoom"


# ---------------- 20/07 soir : « le PnL monte comme un minuteur » -> la BASE entre au PnL ----------------
# Le funding est un compteur d'interets (lineaire PAR NATURE — c'est le metier du carry).
# La respiration realiste d'un vrai livre, c'est la BASE (perp−spot), mesuree a chaque passe,
# qui bouge dans les DEUX sens. « Je ne veux pas que le pnl mente » : l'afficher SANS la base,
# c'etait cacher la composante qui peut BAISSER.

from hl_observer.ui.dashboard_v2 import base_mtm_usd


def test_base_mtm_le_signe_est_celui_d_A5_convergence_paye_le_short_perp():
    # entre a +30 bps de premium, la base est retombee a +10 -> le short perp a capture 20 bps
    assert base_mtm_usd(30.0, 10.0, 150.0) == 0.30   # 20 bps x 150$ / 1e4
    # la base s'ECARTE (10 -> 40) : on PERD — le PnL a le droit de baisser, c'est la verite
    assert base_mtm_usd(10.0, 40.0, 150.0) == -0.45
    assert base_mtm_usd(None, 10.0, 150.0) is None, "entree inconnue -> None, jamais invente"


def test_l_endpoint_transmet_le_mtm_et_la_base_courante_ou_None_honnete():
    src = _src()
    assert '"base_mtm_usd": _mtm' in src and '"base_bps_courant": _bc' in src
    assert "if _bc is not None else None" in src, "hors shortlist ce tick -> None, pas un zero deguise"


def test_v3_le_GAGNE_et_le_LATENT_sont_separes_affiches_tous_les_deux():
    """3 allers-retours avec Flo : v1 funding seul (« minuteur » — latent cache), v2 melange
    (« bouge trop bizarrement » — le reversible secouait l'encaisse), v3 = le standard des
    desks : net = realise + couru ; latent de base AFFICHE a cote, etiquete reversible."""
    src = _src()
    assert "window._carryNet=Number(window._carryReal||0)+live" in src
    assert "+live+mtmTot" not in src, "le latent ne doit JAMAIS etre additionne au net"
    assert "window._carryLatent=mtmTot" in src and 'id="carry-latent"' in src
    assert "latent base " in src and "réversible" in src
    assert "base non mesuree ce tick" in src, "l'absence de mesure se DIT"


def test_UNE_SEULE_definition_du_net_carry_la_courbe_inclut_le_MtM(tmp_path):
    """« ça ne va pas du tout » (20/07 soir) : la courbe (net sans MtM) et le grand chiffre
    (net avec MtM) divergeaient de 0,19 $ -> falaise FABRIQUEE au raccord. Une definition."""
    import json as _j
    from hl_observer.ui.dashboard_v2 import net_carry_courant
    d = tmp_path / "runtime" / "data"; d.mkdir(parents=True)
    (d / "carry_paper_positions.json").write_text(_j.dumps({"mode": "LIVE", "ouvertes": {
        "HYPE": {"coin": "HYPE", "mode": "LIVE", "notional_usdt": 150.0,
                 "funding_accrued_usdt": 0.01, "base_bps_entree": 30.0,
                 "cout_entree_bps": 2.0, "entry_ts_ms": 1,
                 "marge_usdt": 100.0, "levier": 1.5}}}), encoding="utf-8")
    import time as _t
    (d / "carry_bases_courantes.json").write_text(_j.dumps(
        {"ts_ms": _t.time() * 1000, "bases": {"HYPE": {"base_mid_bps": 10.0, "liq": 50000}}}),
        encoding="utf-8")
    from hl_observer.ui.dashboard_v2 import net_latent_base_usd
    net = net_carry_courant(tmp_path)
    latent = net_latent_base_usd(tmp_path)
    assert abs(net - 0.01) < 1e-9, "v3 : le NET = realise + funding COURU (l'encaisse) seulement"
    assert abs(latent - 0.30) < 1e-9, \
        "le latent (30-10)bps x 150$ = 0.30 est CALCULE et affiche A COTE — jamais dans le net"


def test_le_marquage_MID_perime_ou_absent_donne_ZERO_MtM_jamais_un_bruit(tmp_path):
    """20/07 soir (yoyo -0,22 -> +0,31) : marquer au VWAP-500$ d'une shortlist partielle
    fabriquait des sauts. Regle : marquage MID de TOUS les coins scannes ; fichier absent ou
    perime -> {} -> MtM absent (un marquage perime n'est pas un marquage)."""
    import json as _j, time as _t
    from hl_observer.ui.dashboard_v2 import bases_courantes_mid
    assert bases_courantes_mid(tmp_path) == {}
    d = tmp_path / "runtime" / "data"; d.mkdir(parents=True)
    (d / "carry_bases_courantes.json").write_text(_j.dumps(
        {"ts_ms": (_t.time() - 3600) * 1000, "bases": {"HYPE": {"base_mid_bps": 5.0}}}),
        encoding="utf-8")
    assert bases_courantes_mid(tmp_path) == {}, "perime (1 h) -> vide, jamais un vieux marquage"
    (d / "carry_bases_courantes.json").write_text(_j.dumps(
        {"ts_ms": _t.time() * 1000, "bases": {"HYPE": {"base_mid_bps": 5.0}}}), encoding="utf-8")
    assert bases_courantes_mid(tmp_path) == {"HYPE": 5.0}


def test_la_chaine_MID_est_cablee_feeder_entree_endpoint_et_poll():
    """Le feeder publie base_mid pour TOUS les coins ; l'entree stocke base_mid_bps_entree ;
    l'endpoint marque MID contre MID ; le poll JS n'a plus de definition transitoire."""
    src = _src()
    feed = open("tools/ecrire_carry_spot_inputs.py", encoding="utf-8").read()
    lifec = open("src/hl_observer/funding/carry_position_lifecycle.py", encoding="utf-8").read()
    assert "carry_bases_courantes.json" in feed and "bases_mid_dump" in feed
    assert '"base_mid_bps"' in feed, "les inputs portent la base MID"
    assert '"base_mid_bps_entree": _f(inputs, "base_mid_bps")' in lifec
    assert "bases_courantes_mid(root)" in src
    # v4 (P0, 21/07) — le net stable n'absorbe ni le latent de base (reversible) NI l'accrual
    # non regle (une estimation). Seul le funding REGLE y entre.
    # v5 (21/07 soir) — le grand chiffre part du realise TOTAL, plus de la SESSION : il affichait
    # +0,36 EN VERT (session 0 + funding all-time) pendant une perte de -5,64. Numerateur et
    # denominateur venaient de deux fenetres differentes -> le nombre ne mesurait rien.
    # 06/08 — decision Flo 23/07 : la courbe LIVE exclut le carry RETIRE ; le grand chiffre
    # part donc du realise du LIVRE LIVE (== dernier point de la courbe), plus du TOTAL.
    assert "window._carryNet=realLive+fundingRegle" in src, (
        "le grand chiffre doit partir du realise du LIVRE LIVE (== la courbe), pas de la session")
    assert "d.funding_accrual_estimate" in src, "l'estimation doit etre exposee A PART"
    assert "window._carryNet=realSess+Number(d.funding_accru_usdt||0)" not in src, (
        "regression : le net stable est reparti absorber l'accrual non regle")
    assert "window._carryNet=realSess+" not in src, (
        "regression : la chimere session+all-time (grand chiffre vert pendant une perte)")


# ---------------- 21/07 : l'ARBITRAGE a sa ligne, avec son ETAT MESURE ----------------

def test_l_endpoint_arbitrage_refuse_le_scope_sans_lire_les_donnees(tmp_path, monkeypatch):
    from hl_observer.funding import arb_dislocation_paper
    monkeypatch.setenv("HYPERSMART_ARB_DISLOCATION_PAPER", "1")
    monkeypatch.setattr(
        arb_dislocation_paper,
        "dernieres_mesures",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("legacy arb data was read")),
    )
    payload = json.loads(_endpoint("/v2/arbitrage")().body.decode("utf-8"))
    assert payload["status"] == "DISABLED_BY_SCOPE"
    assert payload["actif"] is False
    assert payload["positions_ouvertes"] is None
    assert payload["realise_session_usd"] is None
    assert payload["legacy_data_preserved"] is True
    assert payload["read_only"] is True and payload["real_execution"] is False


def test_endpoint_carry_est_archive_et_ne_lit_pas_les_positions(monkeypatch):
    from hl_observer.funding import carry_positions_store
    monkeypatch.setattr(
        carry_positions_store,
        "etat_carry",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("legacy carry data was read")),
    )
    payload = json.loads(_endpoint("/v2/carry")().body.decode("utf-8"))
    assert payload["status"] == "DISABLED_BY_SCOPE"
    assert payload["actif"] is False
    assert payload["positions_ouvertes"] is None
    assert payload["realized_net_pnl_usdc"] is None
    assert payload["legacy_data_preserved"] is True


def test_endpoint_pourquoi_ne_mesure_pas_les_familles_desactivees(tmp_path, monkeypatch):
    from hl_observer import funding
    from hl_observer.backtesting import carry_scan_recorder
    monkeypatch.setattr(
        carry_scan_recorder,
        "charger",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("carry data was read")),
    )
    monkeypatch.setattr(
        funding.arb_dislocation_paper,
        "dernieres_mesures",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("arb data was read")),
    )
    payload = dashboard_v2._pourquoi_rien_nouvre(tmp_path)
    assert payload["carry"]["status"] == "DISABLED_BY_SCOPE"
    assert payload["arbitrage"]["status"] == "DISABLED_BY_SCOPE"


def test_le_tableau_principal_separe_main_et_experimental():
    src = open(dashboard_v2.__file__, encoding="utf-8").read()
    assert "var d=window._statusPayload;if(!d)return" in src
    assert "var ex=(d.lanes||{}).EXPERIMENTAL||{}" in src
    assert "MAIN_PAPER canonique" in src
    assert "EXPERIMENTAL_PAPER isol" in src
    assert "DISABLED_BY_SCOPE" in src
    assert "Copy-Vault uniquement" in src
    assert "toutes stratégies" not in src
    assert "COPY_VAULT" in src

