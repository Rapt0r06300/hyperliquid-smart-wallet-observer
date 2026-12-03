"""LES IDENTITÉS D'UN PASSAGE, EN MÉMOIRE BORNÉE : répondre comme un `set`, sans jamais dépasser son budget.

Le 3/12/2026, après douze heures de passage, le certificateur occupait 25,4 Go (machine à 0,6 Go libres, labo en pause,
collecteurs menacés). Une partie venait de l'ensemble des identités du passage : UN seul ensemble, 16 octets par ligne
scellée, jamais vidé — 3,2 Go pour 214,9 millions de lignes, et le double à chaque fusion (les anciens tableaux et les
nouveaux coexistent). Un passage plus long n'aurait tenu dans aucune machine.

Ces tests vérifient les trois choses qui comptent :
  * il **répond exactement comme un `set`**, même quand son budget le force à ranger presque tout sur disque
    (sinon un doublon entrerait au coffre, ou pire, une ligne neuve serait écartée) ;
  * il **tient son budget de mémoire** (sinon il n'y avait aucune raison de l'écrire) ;
  * ses fichiers de travail sont **vérifiés à la relecture** et **retirés à la fin**, les siens seulement.
"""
from __future__ import annotations

import random
from pathlib import Path

import pytest

from hl_observer.datasets.identites_bornees import (
    HEURE_MS,
    JOUR_MS,
    SANS_DATE,
    FichierDeTrancheAbime,
    IdentitesBornees,
    retirer_les_restes,
    tranche_d_une_identite,
)

T0 = 1_796_256_000_000        # 3/12/2026 00:00 UTC, en millisecondes


def _bbo(i: int, *, heure: int = 0, coin: str = "BTC") -> tuple:
    """La forme réelle d'une identité de micro-BBO : famille, coin, instant d'échange, somme de contrôle."""
    return ("micro_bbo", coin, T0 + heure * HEURE_MS + i, f"{i:08x}")


def _fill(i: int, *, heure: int = 0) -> tuple:
    return ("fill", f"0xvault{i % 7}", "ETH", T0 + heure * HEURE_MS + i, i, f"0x{i:064x}", i * 3, "2000.5", "0.1", 1)


# ───────────────────────── la tranche d'une identité ─────────────────────────

def test_la_tranche_ne_depend_que_de_l_identite_et_range_par_famille_et_par_heure():
    assert tranche_d_une_identite(_bbo(5)) == tranche_d_une_identite(_bbo(5)) == ("micro_bbo", T0 // HEURE_MS)
    assert tranche_d_une_identite(_bbo(HEURE_MS - 1)) == ("micro_bbo", T0 // HEURE_MS)
    assert tranche_d_une_identite(_bbo(HEURE_MS)) == ("micro_bbo", T0 // HEURE_MS + 1), "l'heure suivante"
    assert tranche_d_une_identite(_fill(5)) == ("fill", T0 // JOUR_MS), "une autre famille, une autre tranche"
    assert tranche_d_une_identite(_fill(5)) != tranche_d_une_identite(_bbo(5))


def test_une_heure_pour_les_deux_familles_denses_un_jour_pour_les_autres():
    """Mesuré sur le coffre le 3/12/2026 : « bbo » 905 millions de lignes et « micro_bbo » 136 millions (un JOUR y
    pèserait des centaines de Mo : tranches d'une heure) ; les autres familles au plus quelques millions par jour, et
    les clairsemées (registre des vaults : 138 lignes sur 68 heures différentes) feraient à l'heure des dizaines de
    milliers de tranches de deux lignes — donc autant de petits fichiers. Elles se rangent au jour."""
    assert tranche_d_une_identite(("bbo", ("HL", "ALGO", T0 + 23 * HEURE_MS, None))) == ("bbo", T0 // HEURE_MS + 23)
    assert tranche_d_une_identite(("micro_bbo", "DOGE", T0 + 23 * HEURE_MS, "e725")) == ("micro_bbo", T0 // HEURE_MS + 23)
    for identite in (("vault_ledger", "0xv", "0xh", T0 + 23 * HEURE_MS, "deposit", 5.0),
                     ("trade", "APE", T0 + 23 * HEURE_MS, 384780927502329, "0x16", "1.2", "3"),
                     ("book", "xyz:BMNR", T0 + 23 * HEURE_MS, 13.989, 14.01),
                     ("assetctx", "BTC", T0 + 23 * HEURE_MS)):
        assert tranche_d_une_identite(identite) == (identite[0], T0 // JOUR_MS), identite
        suivant = (*identite[:1], *[v + JOUR_MS if v == T0 + 23 * HEURE_MS else v for v in identite[1:]])
        assert tranche_d_une_identite(suivant) == (identite[0], T0 // JOUR_MS + 1)


def test_un_numero_de_transaction_place_avant_l_instant_n_est_pas_pris_pour_une_date():
    """DÉFAUT TROUVÉ SUR LES VRAIES DONNÉES (3/12/2026). L'identité d'un « micro_trade » porte son numéro de transaction
    AVANT son instant : ('micro_trade', 'BTC', 733157128456708, 1796248695269, …). Lu comme des microsecondes, un
    numéro sur six tombait sur une année plausible : 20 000 lignes d'un même shard partaient dans 3 130 tranches. Les
    réponses restaient justes, mais chaque tranche aurait eu son fichier. Un instant en millisecondes, tel quel, passe
    toujours avant un nombre qu'il faudrait diviser pour en faire une date."""
    jour = T0 // JOUR_MS
    for numero in (733_157_128_456_708, 1_033_157_128_456_708, 1_800_000_000_000_000, 1_796_256_000_000_000_000):
        assert tranche_d_une_identite(("micro_trade", "BTC", numero, T0 + 5, 59188.0, 0.00077, -1)) == ("micro_trade", jour), numero
    assert tranche_d_une_identite(("fill", "0xv", "XMR", T0 + 5, 498_712_159_455_957, "0xh")) == ("fill", jour)
    assert tranche_d_une_identite(("bbo", ("HL", "ALGO", T0 + 5, 1_800_000_000_000))) == ("bbo", T0 // HEURE_MS)
    assert tranche_d_une_identite(("micro_trade", "BTC", T0 + 400 * JOUR_MS, T0 + 5, 59188.0)) == ("micro_trade", jour), (
        "un numéro qui RESSEMBLE à des millisecondes d'un autre jour : mesuré le 3/12, 45 lignes sur 20 000 d'un vrai shard")


def test_chaque_famille_du_coffre_est_rangee_d_apres_son_instant_jamais_d_apres_un_numero():
    """Pour CHAQUE famille que le coffre sait identifier, l'identité réelle (`coffre_certifie.identite`) d'une ligne dont
    tous les numéros (transaction, ordre, prix, taille, compteur…) ressemblent à un instant d'un AUTRE jour est rangée
    d'après son vrai instant. Si l'identité d'une famille change de forme, ou si une famille s'ajoute avec un numéro
    placé avant son instant, ce test le dit : il suffit alors de compléter `_RANG_DE_L_INSTANT`. (Les réponses de
    l'ensemble n'en dépendent pas — seulement le nombre de tranches, donc de fichiers de travail.)"""
    from hl_observer.datasets import coffre_certifie as CC

    familles = sorted({valeur for nom, valeur in vars(CC).items() if nom.startswith("FAMILLE_") and isinstance(valeur, str)})
    assert len(familles) >= 20, familles
    piege = T0 + 400 * JOUR_MS
    instants = ("ts_ms", "ts_ex", "time", "exchange_ts_ms", "open_ts_ms", "received_at_ms", "snapshot_ts_ms", "first_ts_ms")
    numeros = ("tid", "oid", "n", "n_points", "sequence", "px", "sz", "szi", "price", "size", "bid", "ask", "delta_usd",
               "signe", "side")
    textes = {"vault": "0xv", "coin": "BTC", "hash": "0xh", "user": "0xu", "action_type": "order", "checksum": "abc",
              "type": "deposit", "fenetre": "day", "interval": "1h", "venue": "HL", "sens": "SELL",
              "observation_id": "obs", "stable_event_id": "evt"}
    for famille in familles:
        ligne = {**{champ: T0 + 5 for champ in instants}, **{champ: piege for champ in numeros}, **textes}
        identite = CC.identite(ligne, famille)
        etiquette, rang = tranche_d_une_identite(identite)
        pas = HEURE_MS if etiquette in ("bbo", "micro_bbo") else JOUR_MS
        assert rang == (T0 + 5) // pas, f"{famille} : {identite!r} rangée au rang {rang}, attendu {(T0 + 5) // pas}"


def test_la_tranche_lit_les_millisecondes_les_microsecondes_et_les_nanosecondes_pareil():
    heure = T0 // HEURE_MS
    for instant in (T0 + 7, (T0 + 7) * 1_000, (T0 + 7) * 1_000_000, float(T0 + 7)):
        assert tranche_d_une_identite(("micro_bbo", "BTC", instant, "s")) == ("micro_bbo", heure), instant


def test_la_tranche_trouve_l_instant_ou_qu_il_soit_y_compris_dans_l_identite_imbriquee_des_bbo():
    heure = T0 // HEURE_MS
    jour = T0 // JOUR_MS
    assert tranche_d_une_identite(("explorer_tx", "0xhash", "0xuser", "order", T0)) == ("explorer_tx", jour)
    assert tranche_d_une_identite(("candle", "BTC", "1h", T0)) == ("candle", jour)
    assert tranche_d_une_identite(("vault_portfolio", "0xv", "day", T0, T0 + 5 * JOUR_MS, 24)) == ("vault_portfolio", jour)
    assert tranche_d_une_identite(("bbo", ("HL", "BTC", T0, 12))) == ("bbo", heure), "(venue, coin, ts_ex, sequence)"
    assert tranche_d_une_identite(("allmids", T0, 200)) == ("allmids", jour)


def test_une_identite_sans_instant_lisible_va_dans_la_tranche_sans_date_de_sa_famille():
    for identite in (("bbo", "evenement-abc"), ("fill", "0xv", "ETH", None, 12, "0xh"), ("position", "0xv", "BTC", True, 1.5),
                     ("trade", "BTC", 1_796_256_000, 7),          # des secondes : trop petit pour être distingué d'un numéro
                     ("liq", "BTC", 10 ** 17, "x"),               # ni ms, ni µs, ni ns d'une année plausible
                     ("liq", "BTC", 1_400_000_000_000, "x"),      # mai 2014 : avant toute donnée du projet
                     ("candle", "BTC", "1h", float("nan"))):
        assert tranche_d_une_identite(identite) == (identite[0], SANS_DATE), identite
    assert tranche_d_une_identite(()) == ("?", SANS_DATE) and tranche_d_une_identite("texte") == ("?", SANS_DATE)
    assert tranche_d_une_identite((12, T0)) == ("?", T0 // JOUR_MS), "une étiquette qui n'est pas un texte"


# ───────────────────────── il répond comme un `set`, même presque entièrement sur disque ─────────────────────────

def _melange(n: int, graine: int) -> list[tuple]:
    """Des identités de trois familles, sur quarante heures, avec des reprises (doublons) et du désordre."""
    alea = random.Random(graine)
    identites = []
    for _ in range(n):
        tirage = alea.random()
        heure = alea.randrange(40) if tirage < 0.25 else min(39, int(alea.gauss(20, 3)) % 40)
        i = alea.randrange(600)
        identites.append(_bbo(i, heure=heure, coin=alea.choice(("BTC", "ETH"))) if tirage < 0.7
                         else _fill(i, heure=heure) if tirage < 0.9 else ("bbo", f"evenement-{i}"))
    return identites


@pytest.mark.parametrize("budget", [1, 20_000, 60_000, 10 ** 9])
def test_il_repond_comme_un_SET_quel_que_soit_son_budget(tmp_path: Path, budget: int):
    """Le cœur : mêmes réponses qu'un `set` sur des milliers d'opérations, que tout tienne en mémoire (budget énorme) ou
    que presque rien n'y tienne (budget d'un octet : une seule tranche vivante, tout le reste sur disque)."""
    alea = random.Random(budget)
    ens, temoin = IdentitesBornees(tmp_path / "identites_test", budget_octets=budget, tampons_max=50), set()
    for identite in _melange(6_000 if budget > 10 ** 6 else 2_500, graine=budget):
        assert (identite in ens) == (identite in temoin)
        if alea.random() < 0.7:
            ens.add(identite)
            temoin.add(identite)
            assert identite in ens
        assert len(ens) == len(temoin)
    absentes = [_bbo(10_000 + i, heure=i % 40) for i in range(200)] + [("jamais_vue", "X", T0, "z")]
    assert all(i in ens for i in temoin) and not any(i in ens for i in absentes)
    bilan = ens.bilan()
    assert bilan["identites"] == len(temoin) == len(ens)
    if budget < 10 ** 6:
        assert bilan["deversements"] > 10 and bilan["rechargements"] > 10, "le test doit vraiment passer par le disque"
    else:
        assert bilan["deversements"] == bilan["rechargements"] == 0, "tout tient en mémoire : aucun fichier"
        assert not (tmp_path / "identites_test").exists(), "le dossier de travail n'est créé qu'au premier besoin"
    ens.fermer()


def test_ce_qui_a_ete_range_sur_disque_est_retrouve_et_ne_compte_qu_une_fois(tmp_path: Path):
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=1, gardees=1)
    anciennes = [_bbo(i, heure=0) for i in range(300)]
    for identite in anciennes:
        ens.add(identite)
    for heure in range(1, 6):                         # cinq autres heures : la première part sur disque
        for i in range(50):
            ens.add(_bbo(i, heure=heure))
    assert ens.bilan()["tranches_en_memoire"] == 1 and ens.bilan()["tranches"] == 6
    recharges = ens.bilan()["rechargements"]
    assert all(i in ens for i in anciennes), "une identité rangée sur disque reste connue"
    assert ens.bilan()["rechargements"] == recharges + 1, "un seul rechargement pour toute la tranche"
    for identite in anciennes:
        ens.add(identite)                             # déjà connues : aucun effet
    assert len(ens) == 300 + 5 * 50
    ens.fermer()


def test_chercher_dans_une_tranche_jamais_vue_ne_touche_pas_au_disque(tmp_path: Path):
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=1)
    for heure in range(5):
        for i in range(40):
            ens.add(_bbo(i, heure=heure))
    avant = ens.bilan()
    assert _bbo(1, heure=30) not in ens and ("famille_inconnue", "X", T0, "s") not in ens
    apres = ens.bilan()
    assert (apres["rechargements"], apres["deversements"]) == (avant["rechargements"], avant["deversements"])
    ens.fermer()


# ───────────────────────── il tient son budget ─────────────────────────

def test_la_memoire_prise_reste_sous_le_budget_et_l_estimation_est_honnete(tmp_path: Path):
    """96 000 identités sur 24 heures avec 512 Ko de budget : un ensemble d'un seul bloc en prendrait 1,5 Mo. Ce qui RESTE
    en mémoire, mesuré pour de vrai (`tracemalloc`), ne dépasse pas le budget ; l'estimation interne non plus."""
    import gc
    import tracemalloc

    budget = 512 * 1024
    gc.collect()
    tracemalloc.start()
    depart = tracemalloc.get_traced_memory()[0]
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=budget, tampons_max=20_000)
    pire = 0
    for heure in range(24):
        for i in range(4_000):
            ens.add(_bbo(i, heure=heure))
            pire = max(pire, ens.octets_en_memoire)
    gc.collect()
    reste = tracemalloc.get_traced_memory()[0] - depart
    tracemalloc.stop()
    assert len(ens) == 96_000
    assert pire <= budget, f"estimation au-dessus du budget : {pire:,} > {budget:,}"
    assert reste <= budget, f"mémoire réelle au-dessus du budget : {reste:,} > {budget:,}"
    bilan = ens.bilan()
    assert bilan["octets_sur_disque"] >= 16 * (96_000 - budget // 16), "le reste est bien sur disque"
    assert bilan["plus_grosse_tranche"] == 4_000 and bilan["tranches"] == 24
    ens.fermer()


def test_une_tranche_plus_grosse_que_le_budget_reste_exacte_et_seule_en_memoire(tmp_path: Path):
    """On ne coupe pas une tranche en deux : si une seule dépasse le budget, elle reste entière (réponses exactes) et
    toutes les autres sont rangées. Le bilan le dit, pour que ce soit visible dans le journal du certificateur."""
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=4_000, gardees=1)
    for i in range(30):
        ens.add(_bbo(i, heure=1))
    for i in range(2_000):
        ens.add(("bbo", f"evenement-{i}"))            # sans date : une seule tranche, 32 000 octets une fois rangée
    bilan = ens.bilan()
    assert bilan["tranches_en_memoire"] == 1 and bilan["octets_en_memoire"] > 4_000
    assert all(("bbo", f"evenement-{i}") in ens for i in range(2_000)) and _bbo(3, heure=1) in ens
    ens.fermer()


def test_les_tampons_sont_ranges_avant_de_peser(tmp_path: Path):
    """Une entrée dans un tampon coûte dix fois plus qu'une entrée rangée. Avec des centaines de tranches touchées tour à
    tour, le total des tampons reste sous sa limite, sans attendre que chaque tranche remplisse le sien."""
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=10 ** 9, tampons_max=1_000)
    for i in range(30):
        for heure in range(200):
            ens.add(_bbo(i, heure=heure))
            assert ens.bilan()["en_tampon"] <= 1_000
    assert len(ens) == 6_000 and all(_bbo(29, heure=h) in ens for h in range(200))
    ens.fermer()


def test_baisser_le_budget_libere_tout_de_suite_et_le_remonter_ne_recharge_rien(tmp_path: Path):
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=10 ** 9)
    for heure in range(20):
        for i in range(500):
            ens.add(_bbo(i, heure=heure))
    plein = ens.octets_en_memoire
    assert ens.bilan()["tranches_en_memoire"] == 20 and ens.bilan()["deversements"] == 0
    ens.fixer_le_budget(plein // 4)                   # ranger les tampons suffit : rien ne part sur disque
    assert ens.octets_en_memoire <= plein // 4 and ens.bilan()["deversements"] == 0
    ens.fixer_le_budget(50_000)                       # là, il faut sortir des tranches de la mémoire
    assert ens.octets_en_memoire <= 50_000 and 0 < ens.bilan()["tranches_en_memoire"] < 20
    assert ens.bilan()["deversements"] > 0
    recharges = ens.bilan()["rechargements"]
    ens.fixer_le_budget(10 ** 9)
    assert ens.bilan()["rechargements"] == recharges, "remonter le budget ne recharge rien d'avance"
    assert all(_bbo(i, heure=h) in ens for h in range(20) for i in (0, 499)) and len(ens) == 10_000
    ens.fermer()


def test_une_tranche_relue_et_non_modifiee_n_est_pas_reecrite(tmp_path: Path):
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=1, gardees=1)
    for heure in range(3):
        for i in range(100):
            ens.add(_bbo(i, heure=heure))
    ecrits = ens.bilan()["deversements"]
    assert _bbo(5, heure=0) in ens and _bbo(5, heure=1) in ens      # relues, non modifiées, puis chassées de nouveau
    assert _bbo(5, heure=2) in ens
    assert ens.bilan()["deversements"] == ecrits + 1, "seule la tranche de l'heure 2, jamais écrite, l'a été"
    ens.add(_bbo(999, heure=0))                                     # modifiée cette fois
    assert _bbo(5, heure=1) in ens
    assert ens.bilan()["deversements"] == ecrits + 2
    ens.fermer()


# ───────────────────────── ses fichiers : vérifiés à la relecture, retirés à la fin ─────────────────────────

def _fichiers(dossier: Path) -> list[Path]:
    return sorted(p for p in dossier.iterdir() if p.is_file()) if dossier.is_dir() else []


@pytest.mark.parametrize("degat", ["tronque", "octet_change", "rallonge", "entete"])
def test_un_fichier_de_tranche_abime_arrete_tout_au_lieu_de_repondre_faux(tmp_path: Path, degat: str):
    """Un fichier de travail abîmé ferait oublier des identités (des doublons entreraient au coffre) ou en inventerait
    (des lignes neuves seraient écartées). Le certificateur doit s'arrêter : il reprendra à son dernier point sûr."""
    dossier = tmp_path / "identites_test"
    ens = IdentitesBornees(dossier, budget_octets=1, gardees=1)
    for i in range(200):
        ens.add(_bbo(i, heure=0))
    ens.add(_bbo(0, heure=1))                         # l'heure 0 part sur disque
    (fichier,) = _fichiers(dossier)
    brut = bytearray(fichier.read_bytes())
    if degat == "tronque":
        brut = brut[:-8]
    elif degat == "octet_change":
        brut[-5] ^= 0x01
    elif degat == "rallonge":
        brut += b"\x00" * 16
    else:
        brut[0] ^= 0xFF
    fichier.write_bytes(bytes(brut))
    with pytest.raises(FichierDeTrancheAbime):
        _ = _bbo(3, heure=0) in ens
    with pytest.raises(FichierDeTrancheAbime):
        ens.add(_bbo(3, heure=0))
    ens.fermer()


def test_un_fichier_d_un_etat_plus_ancien_de_la_tranche_est_refuse(tmp_path: Path):
    """Le fichier est sain en lui-même (en-tête et condensé justes) mais il date d'avant les derniers ajouts : le croire
    ferait OUBLIER des identités, donc entrer des doublons. Le nombre d'empreintes attendu le démasque."""
    dossier = tmp_path / "identites_test"
    ens = IdentitesBornees(dossier, budget_octets=1, gardees=1)
    for i in range(100):
        ens.add(_bbo(i, heure=0))
    ens.add(_bbo(0, heure=1))                         # l'heure 0 (100 identités) part sur disque
    (fichier,) = _fichiers(dossier)
    ancien_etat = fichier.read_bytes()
    for i in range(100, 120):
        ens.add(_bbo(i, heure=0))                     # relue, vingt de plus…
    ens.add(_bbo(1, heure=1))                         # … et réécrite (120 identités)
    assert fichier.read_bytes() != ancien_etat
    fichier.write_bytes(ancien_etat)                  # une restauration malheureuse remet le fichier d'avant
    with pytest.raises(FichierDeTrancheAbime):
        _ = _bbo(110, heure=0) in ens
    ens.fermer()


# ───────────────────────── il ne fait pas la navette avec le disque ─────────────────────────

def test_deux_tranches_qui_alternent_restent_en_memoire_meme_au_dela_du_budget(tmp_path: Path):
    """DÉFAUT TROUVÉ PAR LA MESURE À GRANDE ÉCHELLE (3/12/2026). Avec un budget plus petit que les tranches en cours
    d'usage, chaque ligne faisait écrire une tranche entière et en relire une autre : 600 000 identités n'étaient pas
    finies au bout de cinq minutes. Les tranches les plus récemment touchées restent désormais en mémoire quel que soit
    le budget (la mémoire peut alors le dépasser de leur poids) ; seules les plus anciennes sortent."""
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=1)
    for i in range(2_000):
        ens.add(_bbo(i, heure=0))
        ens.add(_bbo(i, heure=1))
        ens.add(_fill(i))
    bilan = ens.bilan()
    assert (bilan["deversements"], bilan["rechargements"], bilan["tranches_en_memoire"]) == (0, 0, 3)
    for heure in range(2, 6):                         # le temps avance : les plus anciennes sortent, trois restent
        ens.add(_bbo(0, heure=heure))
    bilan = ens.bilan()
    assert bilan["tranches_en_memoire"] == 3 and bilan["tranches"] == 7 and bilan["deversements"] == 4
    assert all(_bbo(i, heure=h) in ens for h in (0, 1) for i in (0, 1_999)) and len(ens) == 6_004
    ens.fermer()


def test_le_nombre_de_tranches_gardees_se_regle(tmp_path: Path):
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=1, gardees=2)
    for heure in range(6):
        ens.add(_bbo(0, heure=heure))
    assert ens.bilan()["tranches_en_memoire"] == 2 and ens.bilan()["deversements"] == 4
    ens.fermer()


def test_des_tranches_gardees_plus_grosses_que_le_budget_ne_sont_pas_refusionnees_a_chaque_ajout(tmp_path: Path):
    """Quand il n'y a plus rien à sortir, on ne peut que ranger les tampons — et seulement quand cela rend une part
    visible du budget. Sinon chaque ajout recopierait toute sa tranche (des Mo) : même lenteur, sans le disque."""
    ens = IdentitesBornees(tmp_path / "identites_test", budget_octets=100_000)
    for i in range(10_000):                           # deux tranches de 160 Ko chacune : le budget est dépassé pour de bon
        ens.add(_bbo(i, heure=0))
        ens.add(_bbo(i, heure=1))
    fusions = sum(tranche._fusions for tranche in ens._vives.values())
    assert ens.bilan()["deversements"] == 0 and len(ens) == 20_000
    assert fusions < 600, f"{fusions} fusions pour 20 000 ajouts : les tampons sont rangés bien trop souvent"
    assert ens.bilan()["en_tampon"] * 220 <= 100_000, "mais ils ne dépassent jamais une part du budget"
    ens.fermer()


def test_fermer_retire_ses_fichiers_et_seulement_les_siens(tmp_path: Path):
    dossier = tmp_path / "identites_test"
    with IdentitesBornees(dossier, budget_octets=1, gardees=1) as ens:
        for heure in range(6):
            for i in range(20):
                ens.add(_bbo(i, heure=heure))
        assert len(_fichiers(dossier)) == 5
        etranger = dossier / "pas_a_moi.txt"
        etranger.write_text("ne pas toucher", encoding="utf-8")
    assert _fichiers(dossier) == [etranger], "ses fichiers sont partis, celui d'un autre est resté (et le dossier avec)"
    etranger.unlink()
    with IdentitesBornees(dossier, budget_octets=1, gardees=1) as ens:
        for heure in range(3):
            ens.add(_bbo(1, heure=heure))
    assert not dossier.exists(), "plus rien dedans : le dossier de travail est retiré"
    ens.fermer()                                      # fermer deux fois ne fait rien
    with pytest.raises(RuntimeError):
        ens.add(_bbo(1))
    with pytest.raises(RuntimeError):
        _ = _bbo(1) in ens


def test_les_restes_d_un_passage_interrompu_sont_retires_et_rien_d_autre(tmp_path: Path):
    """Un passage tué ne ferme rien : ses fichiers de travail restent. Le passage suivant les retire — eux seulement."""
    travail = tmp_path / "tmp_certificateur"
    ancien = IdentitesBornees(travail / "identites_20261203T005536Z_aee5a009", budget_octets=1, gardees=1)
    for heure in range(4):
        for i in range(30):
            ancien.add(_bbo(i, heure=heure))          # jamais fermé : le passage a été tué
    restes = _fichiers(travail / "identites_20261203T005536Z_aee5a009")
    assert len(restes) == 3
    (restes[0].with_name(restes[0].name + ".tmp")).write_bytes(b"ecriture coupee")
    autre_dossier = travail / "autre_chose"
    autre_dossier.mkdir()
    (autre_dossier / "t0000001.ids").write_bytes(b"pas dans un dossier d'identites")
    (travail / "identites_avec_un_intrus").mkdir()
    intrus = travail / "identites_avec_un_intrus" / "notes.txt"
    intrus.write_text("x", encoding="utf-8")
    (travail / "identites_avec_un_intrus" / "t0000001.ids").write_bytes(b"y")
    bilan = retirer_les_restes(travail)
    assert bilan["fichiers"] == 5 and bilan["dossiers"] == 1 and bilan["octets"] > 0
    assert not (travail / "identites_20261203T005536Z_aee5a009").exists()
    assert (autre_dossier / "t0000001.ids").exists(), "un dossier qui n'est pas le nôtre n'est pas touché"
    assert intrus.exists() and not (intrus.parent / "t0000001.ids").exists(), "le fichier étranger reste, et son dossier"
    assert retirer_les_restes(travail) == {"fichiers": 0, "octets": 0, "dossiers": 0}
    assert retirer_les_restes(tmp_path / "n_existe_pas") == {"fichiers": 0, "octets": 0, "dossiers": 0}
