"""9/12/2026 — Florent : « il y avait un UI pour le labo où je voyais tout ; refais-le afin de tout voir (rouge et vert
pour perte et gain), beau et très explicatif », « simple à comprendre et voir les améliorations en direct ».
Le tableau (``tools/tableau_du_labo.py``) lit les VRAIS fichiers du labo et n'invente rien."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import tableau_du_labo as T  # noqa: E402

MAINTENANT = 1_796_830_000_000
H = 3_600_000


def _iso(ms: int) -> str:
    import datetime as dt

    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone(dt.timedelta(hours=1))).isoformat(timespec="seconds")


def _labo(racine: Path) -> Path:
    labo = racine / "runtime" / "labo_autonome"
    (labo / "cerveau").mkdir(parents=True)
    (racine / "docs" / "labo").mkdir(parents=True)
    etat = {"exploration": {"du": "19/11", "au": "04/12", "lots": 6, "essais": 384, "comptes": 362, "positifs": 2,
                            "meilleur": {"numero": 150474, "usd_par_jour": 0.1186, "estimation_prudente": -3.5459,
                                         "trades": 42, "jours": 8, "duree_ms": 300000, "mise_usd": 70.0},
                            "raison": "aucun dont l'estimation prudente soit positive"},
            "historique": [{"du": "19/11", "au": "29/11", "lots": 4, "essais": 256, "positifs": 1,
                            "meilleur": {"usd_par_jour": 0.0047, "estimation_prudente": -0.95}, "raison": "r"}],
            "juges": {"hlp_papier": {"code": 0, "derniere_ligne": "derniere marque : 03/12/2026 -> 100.1754 USD  "
                                                                  "(+0.1754 USD en 11.3 jours)"},
                      "leaders_5_min": {"code": 3, "derniere_ligne": "[TROP TOT] 3 jour(s) de test : rien n'est mesure"}},
            "jugements_en_avant_le": "2026-12-04"}
    (labo / "ETAT.json").write_text(json.dumps(etat), encoding="utf-8")
    lot = {"par_source": {}, "essais_du_lot": 64}
    memoire = {"campagnes": {
        "b": {"corpus": "du 19/11 au 04/12", "lots": [dict(lot, lot=1, conclu_le=_iso(MAINTENANT - 2 * H),
                                                          mediane_pb_du_lot=-15.6, meilleur_pb_du_lot=3.5,
                                                          meilleur_pb=3.5)]},
        "a": {"corpus": "du 19/11 au 01/12", "lots": [dict(lot, lot=1, conclu_le=_iso(MAINTENANT - 50 * H),
                                                          mediane_pb_du_lot=-15.7, meilleur_pb_du_lot=-7.4,
                                                          meilleur_pb=-6.2)]}},
        "lecons": {"horizon_ms": {"groupes": [
            {"valeurs": [30000, 60000], "essais": 40, "mediane": -14.6, "sans_resultat": 0.0},
            {"valeurs": [1800000, 3600000], "essais": 40, "mediane": -21.6, "sans_resultat": 0.0}]}}}
    (racine / "docs" / "labo" / "MEMOIRE_DU_LABO.json").write_text(json.dumps(memoire), encoding="utf-8")
    gels = [{"id": "vieux", "usd_par_jour": 0.05, "estimation_prudente_usd_par_jour": -2.0, "trades": 30,
             "jours_actifs": 6, "gel_ms": MAINTENANT - 48 * H, "parameters": {"horizon_ms": 300000}},
            {"id": "recent", "usd_par_jour": 0.10, "estimation_prudente_usd_par_jour": -3.6, "trades": 33,
             "jours_actifs": 8, "gel_ms": MAINTENANT - 1 * H, "parameters": {"horizon_ms": 60000}}]
    (labo / "cerveau" / "GELS_POSITIFS.jsonl").write_text("".join(json.dumps(g) + "\n" for g in gels), encoding="utf-8")
    journal = [{"a": _iso(MAINTENANT - 30 * 60_000), "action": "EXPLORER", "pourquoi": "lot <b>7</b> & <script>x"}]
    (labo / "JOURNAL.ndjson").write_text("".join(json.dumps(j) + "\n" for j in journal), encoding="utf-8")
    (labo / "OU_EN_EST_LE_LABO.txt").write_text("OÙ EN EST LE LABO\n\nEN CE MOMENT\n  Je passe les juges.\n\n"
                                                "LE COFFRE\n  Il porte 4,4 jour(s) de plus que le corpus.\n",
                                                encoding="utf-8")
    (racine / "docs" / "labo" / "REGISTRE_DES_STRATEGIES.csv").write_text(
        "﻿famille;numéro;stratégie;verdict;$/jour pour 100 $ (confirmation);confirmation net pb/trade\n"
        "banc;1;Idée A;rien (perd, ou ne se distingue pas du hasard);-0,5;-12\n"
        "banc;2;Idée B;passe la découverte, échoue en confirmation;0,26;78,9\n"
        "loi;c;Carry;confirmée;;\n", encoding="utf-8")
    return labo


def _page(racine: Path) -> str:
    return T.rendre_page(T.collecter(racine, maintenant_ms=MAINTENANT), maintenant_ms=MAINTENANT)


def _texte(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def test_gain_en_vert_et_perte_en_rouge_avec_leur_signe(tmp_path: Path) -> None:
    _labo(tmp_path)
    page = _page(tmp_path)
    assert re.search(r'class="[^"]*\bgain\b[^"]*"[^>]*>[^<]*\+0,12', page), "le meilleur gain est vert et signé +"
    assert re.search(r'class="[^"]*\bperte\b[^"]*"[^>]*>[^<]*−3,55', page), "l'estimation prudente est rouge et −"
    assert "Pas encore de stratégie rentable prouvée" in _texte(page)


def test_les_ameliorations_recentes_sont_marquees_nouveau(tmp_path: Path) -> None:
    _labo(tmp_path)
    d = T.collecter(tmp_path, maintenant_ms=MAINTENANT)
    assert [g["id"] for g in d["gels"]] == ["recent", "vieux"], "la plus récente d'abord"
    lignes = T.rendre_page(d, maintenant_ms=MAINTENANT).split("<tr")
    recente = [x for x in lignes if "+0,10" in x]
    vieille = [x for x in lignes if "+0,05" in x]
    assert len(recente) == 1 and "NOUVEAU" in recente[0]
    assert len(vieille) == 1 and "NOUVEAU" not in vieille[0]


def test_les_lots_des_deux_corpus_sont_dans_l_ordre_du_temps(tmp_path: Path) -> None:
    _labo(tmp_path)
    lots = T.collecter(tmp_path, maintenant_ms=MAINTENANT)["lots"]
    assert [x["corpus"] for x in lots] == ["du 19/11 au 01/12", "du 19/11 au 04/12"]
    assert _page(tmp_path).count('class="point-lot') == 2


def test_juges_classes_sans_inventer() -> None:
    assert T.classer_juge("(+0.1754 USD en 11.3 jours)")["ton"] == "gain"
    assert T.classer_juge("[TROP TOT] 3 jour(s)")["statut"] == "attente"
    portage = T.classer_juge("HYPE 2.20 j | NET  -0.1227 % du capital | TROP_COURT")
    assert portage["statut"] == "attente" and portage["ton"] == "perte"
    assert T.classer_juge("STATUT PROSPECTIF : MORE_DATA")["ton"] == "neutre"


def test_fichiers_absents_dit_pas_encore_disponible_sans_chiffre_invente(tmp_path: Path) -> None:
    page = _page(tmp_path)
    texte = _texte(page)
    assert "pas encore disponible" in texte
    assert "+0,00 $" not in texte and "−0,00 $" not in texte


def test_texte_du_journal_echappe(tmp_path: Path) -> None:
    _labo(tmp_path)
    page = _page(tmp_path)
    assert "<script>x" not in page and "&lt;script&gt;x" in page


def test_la_page_dit_quand_elle_n_est_plus_mise_a_jour(tmp_path: Path) -> None:
    page = _page(tmp_path)
    assert f"let GENERE_MS = {MAINTENANT};" in page
    assert "tableau est périmé" in page


def test_fraicheur_visible_en_secondes_sans_etiquette_trompeuse() -> None:
    assert T.il_y_a(0.4) == "il y a 0,4 s"
    assert T.il_y_a(3.2) == "il y a 3,2 s"


def test_actualisation_rapide_preserve_la_position_et_les_sections_ouvertes(tmp_path: Path) -> None:
    page = _page(tmp_path)
    assert "const PERIME_S = 5, RECHARGE_S = 1;" in page
    assert 'fetch("/snapshot?since=" + GENERE_MS + "&ts=" + Date.now(), {cache: "no-store"})' in page
    assert "const LIVE_POLL_MS = 250;" in page
    assert 'else if (location.protocol === "file:")' in page
    assert 'ecrireSession("tableau-scroll"' in page
    assert "window.scrollTo(position.x, position.y)" in page
    assert 'lireSession("ouvert-" + d.id)' in page


def test_serveur_live_est_boucle_locale_lecture_seule_et_sert_la_derniere_capture(tmp_path: Path) -> None:
    from urllib.error import HTTPError
    from urllib.request import urlopen

    page = tmp_path / "TABLEAU_DU_LABO.html"
    page.write_text('<meta name="capture-ms" content="1"><html>capture-one</html>', encoding="utf-8")
    server, thread, url = T._serveur_local(page)
    try:
        assert server.server_address[0] == "127.0.0.1"
        with urlopen(url, timeout=2) as response:
            assert response.headers["Cache-Control"].startswith("no-store")
            assert response.read() == b'<meta name="capture-ms" content="1"><html>capture-one</html>'
        page.write_text('<meta name="capture-ms" content="2"><html>capture-two</html>', encoding="utf-8")
        with urlopen(url + "snapshot", timeout=2) as response:
            assert response.read() == b'<meta name="capture-ms" content="2"><html>capture-two</html>'
        with urlopen(url + "snapshot?since=2", timeout=2) as response:
            assert response.status == 204 and response.read() == b""
        try:
            urlopen(url + "not-a-route", timeout=2)
        except HTTPError as exc:
            assert exc.code == 404
        else:
            raise AssertionError("route inattendue exposée")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_arret_du_lanceur_ferme_aussi_le_serveur_local(tmp_path: Path, monkeypatch) -> None:
    from urllib.error import URLError
    from urllib.request import urlopen

    ouvertures: list[str] = []
    monkeypatch.setattr(T, "_deja_ouvert", lambda _lock: None)
    monkeypatch.setattr(T, "_ouvrir", ouvertures.append)

    def arreter_apres_la_premiere_capture(_echeance: float, _intervalle: float) -> float:
        raise KeyboardInterrupt

    monkeypatch.setattr(T, "_attendre_cycle_suivant", arreter_apres_la_premiere_capture)
    sortie = tmp_path / "runtime" / "TABLEAU_DU_LABO.html"
    assert T.main([
        "--racine", str(tmp_path), "--sortie", str(sortie), "--boucle", "1", "--ouvrir",
    ]) == 0
    assert len(ouvertures) == 1 and ouvertures[0].startswith("http://127.0.0.1:")
    try:
        urlopen(ouvertures[0], timeout=0.5)
    except URLError:
        pass
    else:
        raise AssertionError("le serveur local reste actif après l'arrêt du lanceur")
    verrou = json.loads((sortie.parent / "VERROU.json").read_text(encoding="utf-8"))
    assert verrou["pid"] is None


def test_lanceur_du_tableau_demande_un_cycle_rapide() -> None:
    launcher = (RACINE / "TABLEAU-DU-LABO.cmd").read_text(encoding="utf-8")
    assert "--boucle 1 --ouvrir" in launcher


def test_une_lecture_lente_ne_declenche_pas_de_cycles_de_rattrapage_en_rafale(monkeypatch) -> None:
    monotonic_values = iter((12.5, 12.5))
    slept: list[float] = []
    monkeypatch.setattr(T.time, "monotonic", lambda: next(monotonic_values))
    monkeypatch.setattr(T.time, "sleep", slept.append)

    next_deadline = T._attendre_cycle_suivant(10.0, 1.0)

    assert next_deadline == 12.5
    assert slept == [0.0]


def test_ecriture_atomique(tmp_path: Path) -> None:
    _labo(tmp_path)
    sortie = tmp_path / "sortie" / "TABLEAU_DU_LABO.html"
    T.ecrire(tmp_path, sortie, maintenant_ms=MAINTENANT)
    assert sortie.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert not list(sortie.parent.glob("*.nouveau"))


def test_les_meilleures_ne_sont_prises_que_parmi_celles_qui_ont_passe_la_decouverte(tmp_path: Path) -> None:
    """Classer d'après la confirmation des idées qui ont ÉCHOUÉ à la découverte serait choisir sur le jeu de
    confirmation (le biais que le protocole interdit) : elles ne sont jamais montrées comme « meilleures »."""
    (tmp_path / "docs" / "labo").mkdir(parents=True)
    (tmp_path / "docs" / "labo" / "REGISTRE_DES_STRATEGIES.csv").write_text(
        "﻿famille;numéro;stratégie;verdict;$/jour pour 100 $ (confirmation);confirmation net pb/trade;"
        "confirmation trades\n"
        "banc;1;Idée hasard;rien (perd, ou ne se distingue pas du hasard);11,52;48,8;214\n"
        "banc;2;Idée passée;passe la découverte, échoue en confirmation;0,26;78,9;12\n"
        "loi;c;Carry delta-neutre;confirmée;;;\n", encoding="utf-8")
    reg = T.collecter(tmp_path, maintenant_ms=MAINTENANT)["registre"]
    assert [x["strategie"] for x in reg["meilleures"]] == ["Idée passée"]
    assert reg["confirmees"] == ["Carry delta-neutre"]
    texte = _texte(_page(tmp_path))
    assert "Idée hasard" not in texte and "Carry delta-neutre" in texte


def test_le_harnais_lance_une_fois_sans_ouvrir_le_navigateur(tmp_path: Path, monkeypatch) -> None:
    """Le lanceur passe `--boucle 10 --ouvrir %*` : le harnais des .cmd ajoute `--boucle 0 --ne-pas-ouvrir` pour un
    passage unique, sans fenêtre de navigateur."""
    ouvertures: list[Path] = []
    monkeypatch.setattr(T, "_ouvrir", ouvertures.append)
    sortie = tmp_path / "page.html"
    assert T.main(["--racine", str(tmp_path), "--sortie", str(sortie), "--boucle", "10", "--ouvrir",
                   "--boucle", "0", "--ne-pas-ouvrir"]) == 0
    assert sortie.is_file() and ouvertures == []


def test_une_echouee_au_chiffre_positif_montre_son_pire_cas_et_son_texte_entier(tmp_path: Path) -> None:
    """+0,26 $ par jour mais « échouée » : la borne basse (pire cas plausible) est sous 0 ; elle est montrée en rouge, et
    le texte entier de la stratégie (ce qui distingue deux variantes est à la fin)."""
    (tmp_path / "docs" / "labo").mkdir(parents=True)
    longue = "Cryptos : quand le prix s'écarte " + "x" * 200 + " ; seulement si le volume est élevé."
    (tmp_path / "docs" / "labo" / "REGISTRE_DES_STRATEGIES.csv").write_text(
        "﻿famille;numéro;stratégie;verdict;$/jour pour 100 $ (confirmation);confirmation net pb/trade;"
        "confirmation trades;confirmation borne basse pb\n"
        f'banc;1;"{longue}";passe la découverte, échoue en confirmation;0,26;78,9;295;-10,61\n', encoding="utf-8")
    lignes = [x for x in _page(tmp_path).split("<tr") if "+0,26" in x]
    assert len(lignes) == 1
    assert re.search(r'class="[^"]*\bperte\b[^"]*"[^>]*>[^<]*−10,6 pb', lignes[0])
    assert "seulement si le volume est élevé." in lignes[0]


def test_un_juge_hors_perimetre_n_est_pas_trop_tot() -> None:
    j = T.classer_juge("DISABLED_BY_SCOPE — historique conservé, exclu des preuves Copy-Vault.")
    assert j["statut"] == "hors_perimetre" and j["ton"] == "neutre"


def test_l_heure_des_juges_vient_du_journal_jamais_inventee(tmp_path: Path) -> None:
    labo = _labo(tmp_path)
    passage = MAINTENANT - 7 * 60_000
    with open(labo / "JOURNAL.ndjson", "a", encoding="utf-8") as f:
        f.write(json.dumps({"a": _iso(passage), "action": "JUGER_EN_AVANT", "pourquoi": "juges"}) + "\n")
    page = _page(tmp_path)
    bloc = page[page.index("Les juges"):][:1500]
    assert f'data-ms="{passage}"' in bloc
    _labo(tmp_path / "b")
    sans = _page(tmp_path / "b")
    bloc = sans[sans.index("Les juges"):][:1500]
    assert "04/12" in bloc and "data-ms" not in bloc.split("</p>")[0], "sans heure connue : la date seule"
