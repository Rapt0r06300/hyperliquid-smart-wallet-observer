"""Le chargement de phase 2 doit tenir a cote des collecteurs SANS changer une seule valeur lue.

MESURE DU 2/12/2026 (corpus 19 -> 29/11 : 92 317 metaordres, 871 170 carnets lus, 665 582 gardes) : pic de 4,31 Go.
La machine oscille entre 5 et 8,5 Go libres pendant que les collecteurs tournent, et le garde arrete le labo sous
3 Go : a 4,3 Go le labo ne part pas, ou il est pagine (34 minutes sans finir un candidat a 01:36).

Ce que pese un carnet relu du JSON, mesure sur une tranche : 3 210 octets, dont 595 de chaines IDENTIQUES d'un
carnet a l'autre (schema, source, connexion...), et des listes de niveaux allouees plus large que leur contenu.
S'y ajoutaient 0,55 Go de copies superficielles faites par la regle « une connexion par coin » alors que l'appelant
jette l'original aussitot.

Chaque test ci-dessous verifie d'abord que les VALEURS sont intactes : un allegement qui change une valeur serait
un faux resultat de plus.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from hl_observer.backtesting import copy_vault_labo_deux_phases as deux_phases
from hl_observer.backtesting.copy_vault_coffre_vers_labo import une_seule_connexion_par_coin
from hl_observer.backtesting.copy_vault_labo_deux_phases import (
    FICHIER_CARNETS,
    FICHIER_METAORDRES,
    charger_tranches_preparees,
    preparer_tranche,
)


def _carnet(ts: int, connexion: str = "l2-lane-aaaa") -> dict:
    return {
        "ts_ms": ts, "coin": "BTC", "bid": 100.0, "ask": 100.1, "connection_id": connexion,
        "schema_version": "hypersmart.copy_vault_l2.v1", "source": "HYPERLIQUID_L2_WS", "source_line": f"book_l2:{ts}",
        "bids5": [[100.0, 1.5], [99.9, 2.0], [99.8, 0.5], [99.7, 4.0], [99.6, 1.0]],
        "asks5": [[100.1, 0.5], [100.2, 1.0], [100.3, 2.5], [100.4, 3.0], [100.5, 0.25]],
        "causal_observation": True,
    }


def _ordre(ts: int, vault: str = "0xabc") -> dict:
    evenement = {"action": "ADD", "source": "LIVE_WS", "event_id": f"evt-{ts}", "ts_ms": ts, "taille_usd": 40.0}
    return {
        "coin": "BTC", "signal_ts_ms": ts, "side": "long", "notional_usd": "40", "vault": vault, "action": "ADD",
        "signal_source": "LIVE_WS", "metaorder_id": f"meta-{ts}", "first_event_id": f"evt-{ts}",
        "member_event_ids": [f"evt-{ts}"], "member_events": [evenement],
    }


def _une_tranche(racine: Path) -> None:
    preparer_tranche(
        metaordres=[_ordre(1_000), _ordre(2_000)],
        carnets={"BTC": [_carnet(1_000), _carnet(2_000)]},
        sortie=racine / "t01", identite="t01", tranche=(0, 2_500),
    )


def _relu_sans_le_chargeur(chemin: Path) -> list[dict]:
    return [json.loads(ligne) for ligne in chemin.read_text(encoding="utf-8").splitlines() if ligne.strip()]


def test_le_chargement_allege_rend_exactement_ce_qui_est_ecrit(tmp_path: Path) -> None:
    _une_tranche(tmp_path)
    metaordres, carnets, _ = charger_tranches_preparees(tmp_path)

    ecrits = [c for bloc in _relu_sans_le_chargeur(tmp_path / "t01" / FICHIER_CARNETS) for c in bloc["carnets"]]
    assert carnets["BTC"] == ecrits, "memes cles, memes valeurs, meme ordre"
    assert metaordres == _relu_sans_le_chargeur(tmp_path / "t01" / FICHIER_METAORDRES)
    for carnet in carnets["BTC"]:
        for cote in ("bids5", "asks5"):
            assert type(carnet[cote]) is list and all(type(n) is list for n in carnet[cote]), "toujours des listes"
            assert all(type(x) is float for n in carnet[cote] for x in n)


def test_une_chaine_repetee_d_un_carnet_a_l_autre_n_existe_qu_une_fois(tmp_path: Path) -> None:
    _une_tranche(tmp_path)
    _, carnets, _ = charger_tranches_preparees(tmp_path)
    premier, second = carnets["BTC"]

    for cle in ("connection_id", "schema_version", "source", "coin"):
        assert premier[cle] == second[cle]
        assert premier[cle] is second[cle], f"{cle} : une seule chaine en memoire pour une valeur repetee"
    assert (premier["source_line"], second["source_line"]) == ("book_l2:1000", "book_l2:2000"), "l'unique reste intact"


def test_une_chaine_repetee_d_un_metaordre_a_l_autre_n_existe_qu_une_fois(tmp_path: Path) -> None:
    _une_tranche(tmp_path)
    metaordres, _, _ = charger_tranches_preparees(tmp_path)
    premier, second = metaordres

    for cle in ("vault", "coin", "action", "signal_source", "side"):
        assert premier[cle] is second[cle], f"{cle} : une seule chaine en memoire"
    assert premier["member_events"][0]["action"] is second["member_events"][0]["action"]
    assert premier["member_events"][0]["source"] is second["member_events"][0]["source"]
    # Le meme identifiant ecrit trois fois dans un metaordre (premier evenement, liste, evenement) : un seul objet.
    assert premier["member_event_ids"][0] is premier["member_events"][0]["event_id"]
    assert premier["first_event_id"] is premier["member_events"][0]["event_id"]
    assert (premier["metaorder_id"], second["metaorder_id"]) == ("meta-1000", "meta-2000")


def test_les_listes_de_niveaux_n_occupent_que_la_place_de_leur_contenu(tmp_path: Path) -> None:
    """Le decodeur JSON construit ses listes par ajouts successifs : chacune reserve plus de cases qu'elle n'en
    remplit (4 pour 2 valeurs, 8 pour 5 niveaux). Sur 871 170 carnets, c'est 0,17 Go de cases vides."""
    _une_tranche(tmp_path)
    _, carnets, _ = charger_tranches_preparees(tmp_path)
    juste_2, juste_5 = sys.getsizeof([0.0, 0.0]), sys.getsizeof([None] * 5)
    for carnet in carnets["BTC"]:
        for cote in ("bids5", "asks5"):
            assert sys.getsizeof(carnet[cote]) <= juste_5, "la liste des 5 niveaux"
            assert all(sys.getsizeof(niveau) <= juste_2 for niveau in carnet[cote]), "chaque niveau [prix, taille]"


def test_la_regle_d_une_connexion_par_coin_peut_rendre_les_memes_objets_sans_les_copier() -> None:
    longue = [{"ts_ms": 1000 * k, "connection_id": "longue"} for k in range(0, 200)]
    relais = [{"ts_ms": 1000 * k + 500, "connection_id": f"relais-{k // 20}"} for k in range(0, 200)]
    seule = [{"ts_ms": 1000 * k, "connection_id": "seule"} for k in range(0, 5)]
    entree = {"BTC": longue + relais, "ETH": seule}

    copies, audit_copies = une_seule_connexion_par_coin(entree)
    memes, audit_memes = une_seule_connexion_par_coin(entree, copier=False)

    assert memes == copies and audit_memes == audit_copies, "meme selection, meme audit"
    assert all(a is b for a, b in zip(memes["BTC"], longue, strict=True)), "sans copie : les objets d'origine"
    assert all(a is b for a, b in zip(memes["ETH"], seule, strict=True))
    assert all(a is not b for a, b in zip(copies["BTC"], longue, strict=True)), "par defaut : toujours des copies"
    assert all(a is not b for a, b in zip(copies["ETH"], seule, strict=True))


def test_la_phase_2_ne_copie_pas_un_corpus_qu_elle_jette_aussitot(tmp_path: Path, monkeypatch) -> None:
    _une_tranche(tmp_path)
    demandes: list[dict] = []
    reelle = deux_phases.une_seule_connexion_par_coin

    def espion(carnets, **options):
        demandes.append(dict(options))
        return reelle(carnets, **options)

    monkeypatch.setattr(deux_phases, "une_seule_connexion_par_coin", espion)
    _, carnets, _ = deux_phases.entrees_de_phase_2(tmp_path, causaux_seulement=False)

    # Deux appels depuis le 2/12 : le choix avant lecture (sur un squelette), puis le controle sur ce qui est lu.
    assert demandes and all(demande == {"copier": False} for demande in demandes), (
        "l'original n'est plus reference : le copier doublait 0,55 Go pour rien")
    assert [c["ts_ms"] for c in carnets["BTC"]] == [1_000, 2_000]


# ----------------------------------------------------------------------- les signaux distincts ne sont pas des doublons

def _signal(identifiant: str, *, vault: str, direction: int, ts: int = 1_000, coin: str = "BTC") -> dict:
    """Un metaordre tel que la phase 1 l'ecrit VRAIMENT : ni `side` ni `notional_usd`, mais un identifiant."""
    return {"metaorder_id": identifiant, "coin": coin, "signal_ts_ms": ts, "direction": direction, "vault": vault,
            "leader_notional_usd_at_signal": 100.0, "causal_forward_eligible": True}


def test_deux_signaux_distincts_au_meme_instant_sur_le_meme_coin_sont_gardes_tous_les_deux(tmp_path: Path) -> None:
    """DEFAUT MESURE LE 2/12/2026. La cle de dedoublonnage lisait `side` et `notional_usd`, deux champs que les vrais
    metaordres ne portent pas : elle se reduisait a (coin, instant). Or l'instant d'un signal est son heure de
    RECEPTION, et un meme lot de reception apporte les ordres de plusieurs vaults : sur le corpus du 19 au 29/11,
    44 726 des 92 317 signaux (48 %) etaient ecartes comme « doublons », 10 856 cles melant des vaults differents,
    parfois de sens opposes. Aucun n'etait un vrai doublon : les 92 317 identifiants sont tous differents."""
    preparer_tranche(
        metaordres=[_signal("a", vault="0x1", direction=1), _signal("b", vault="0x2", direction=-1),
                    _signal("c", vault="0x1", direction=1, ts=2_000)],
        carnets={"BTC": [_carnet(1_000), _carnet(2_000)]},
        sortie=tmp_path / "t01", identite="t01", tranche=(0, 2_500),
    )
    metaordres, _, audit = charger_tranches_preparees(tmp_path)
    assert [o["metaorder_id"] for o in metaordres] == ["a", "b", "c"], "deux vaults, deux sens : deux signaux"
    assert audit["metaordres"] == 3 and audit["metaordres_doublons_ecartes"] == 0


def test_le_meme_signal_ecrit_dans_deux_tranches_voisines_n_est_compte_qu_une_fois(tmp_path: Path) -> None:
    for nom, bornes in (("t01", (0, 1_500)), ("t02", (1_000, 2_500))):          # deux tranches qui se recouvrent
        preparer_tranche(
            metaordres=[_signal("a", vault="0x1", direction=1)], carnets={"BTC": [_carnet(1_000)]},
            sortie=tmp_path / nom, identite=nom, tranche=bornes,
        )
    metaordres, _, audit = charger_tranches_preparees(tmp_path)
    assert [o["metaorder_id"] for o in metaordres] == ["a"]
    assert audit["metaordres_doublons_ecartes"] == 1, "le vrai doublon, lui, reste ecarte et compte"
