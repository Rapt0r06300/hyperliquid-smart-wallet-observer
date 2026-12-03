"""L'ENSEMBLE D'IDENTITÉS COMPACT : se comporter comme un `set`, pour dix-huit fois moins de mémoire.

Le 18/11/2026, un scellement du coffre a atteint **9,13 Go** et fait tomber la machine à 1,8 Go de
RAM libre, menaçant des collecteurs qui tournaient depuis 21 heures. La cause : un `set` de tuples
d'identité, dont un `hash` de transaction de 66 caractères pour les fills.

Ces tests vérifient les deux choses qui comptent : qu'il **répond comme un `set`** (sans quoi la
déduplication changerait de résultat), et qu'il **tient la promesse de mémoire** (sans quoi il n'y
avait aucune raison de l'écrire).
"""
from __future__ import annotations

import random

from hl_observer.datasets.empreintes_compactes import (
    TAMPON_MAX,
    EnsembleDIdentites,
    empreinte,
)


def _identite(i: int) -> tuple:
    """La forme réelle d'une identité de fill : famille, hash de 66 caractères, vault, instant."""
    return ("fills_forward", "0x%064x" % i, "vault%d" % (i % 50), 1_700_000_000_000 + i)


# ───────────────────────── l'empreinte ─────────────────────────

def test_l_empreinte_est_DETERMINISTE():
    """Une reprise doit retrouver ses doublons : deux exécutions, la même empreinte."""
    assert empreinte(_identite(7)) == empreinte(_identite(7))


def test_deux_identites_DIFFERENTES_ont_des_empreintes_differentes():
    vues = {empreinte(_identite(i)) for i in range(5_000)}
    assert len(vues) == 5_000, "aucune collision sur 5 000 identités"


def test_l_empreinte_fait_bien_128_bits():
    haut, bas = empreinte(_identite(1))
    assert 0 <= haut < 2 ** 64 and 0 <= bas < 2 ** 64


def test_des_identites_de_FORMES_differentes_sont_distinguees():
    """Les familles n'ont pas toutes la même forme de clé."""
    formes = [
        ("vault_snapshot", "0xA", 1_000),
        ("vault_snapshot", "0xA", 1_000, "dex"),
        ("explorer_tx", "0xh", "0xu", "open", 1_000),
        ("micro_bbo", "BTC", 1_000, "somme"),
    ]
    assert len({empreinte(f) for f in formes}) == len(formes)


# ───────────────────────── il répond comme un `set` ─────────────────────────

def test_ce_qu_on_ajoute_est_RETROUVE():
    ens = EnsembleDIdentites()
    for i in range(100):
        ens.add(_identite(i))
    assert all(_identite(i) in ens for i in range(100))


def test_ce_qu_on_n_a_PAS_ajoute_est_absent():
    ens = EnsembleDIdentites(_identite(i) for i in range(100))
    assert all(_identite(i) not in ens for i in range(100, 200))


def test_ajouter_DEUX_FOIS_ne_compte_qu_une_fois():
    ens = EnsembleDIdentites()
    ens.add(_identite(1))
    ens.add(_identite(1))
    assert len(ens) == 1


def test_un_ensemble_VIDE_ne_contient_rien():
    ens = EnsembleDIdentites()
    assert len(ens) == 0 and _identite(1) not in ens


def test_il_se_comporte_comme_un_SET_sur_des_milliers_d_operations():
    """La comparaison qui compte : même réponse qu'un `set` ordinaire, opération par opération."""
    alea = random.Random(20261118)
    reference: set = set()
    compact = EnsembleDIdentites()
    for _ in range(8_000):
        i = alea.randrange(2_000)
        cle = _identite(i)
        assert (cle in compact) == (cle in reference), i
        if alea.random() < 0.6:
            reference.add(cle)
            compact.add(cle)
    assert len(compact) == len(reference)


def test_la_FUSION_du_tampon_ne_perd_rien():
    """Le tampon se vide dans les tableaux triés : aucune identité ne doit disparaître."""
    ens = EnsembleDIdentites()
    total = TAMPON_MAX + 2_500
    for i in range(total):
        ens.add(_identite(i))
    assert len(ens) == total
    assert all(_identite(i) in ens for i in (0, 1, TAMPON_MAX - 1, TAMPON_MAX, total - 1))
    assert ens.bilan()["fusions"] >= 1, "le tampon a bien été fusionné au moins une fois"


def test_la_construction_depuis_un_ITERABLE_marche():
    ens = EnsembleDIdentites(_identite(i) for i in range(50))
    assert len(ens) == 50 and _identite(25) in ens


# ───────────────────────── il tient la promesse de mémoire ─────────────────────────

def test_il_consomme_BEAUCOUP_moins_qu_un_set_de_tuples():
    """Sans ce gain, il n'y avait aucune raison d'écrire ce conteneur.

    On mesure ce qui RESTE après insertion, pas le pic : le scelleur garde cet ensemble pendant
    tout le scellement, et c'est cette mémoire-là qui a fait tomber la machine à 1,8 Go libres.
    Le pic du conteneur compact est plus élevé que son reste — il alloue une empreinte par appel,
    aussitôt jetée — et mesurer le pic m'avait d'abord fait croire qu'il ne gagnait rien.

    L'identité est créée À LA VOLÉE dans les deux cas, comme le fait le scelleur : c'est ce qui
    distingue les deux formes, puisque le `set` RETIENT ces tuples et le compact non.
    """
    import gc
    import tracemalloc

    n = 40_000
    restes = {}
    for nom in ("set", "compact"):
        gc.collect()
        tracemalloc.start()
        depart = tracemalloc.get_traced_memory()[0]
        if nom == "set":
            conteneur: object = set()
            for i in range(n):
                conteneur.add(_identite(i))  # type: ignore[attr-defined]
        else:
            conteneur = EnsembleDIdentites()
            for i in range(n):
                conteneur.add(_identite(i))  # type: ignore[attr-defined]
            conteneur.bilan()                # type: ignore[attr-defined]
        gc.collect()
        restes[nom] = tracemalloc.get_traced_memory()[0] - depart
        tracemalloc.stop()
        del conteneur

    assert restes["compact"] * 10 < restes["set"], (
        f'attendu au moins dix fois moins : {restes["compact"]:,} contre {restes["set"]:,}')
    assert restes["compact"] / n < 30, (
        f'attendu ~16 octets par entrée, mesuré {restes["compact"] / n:.1f}')

def test_le_bilan_dit_ce_qu_il_contient_et_ce_qu_il_a_coute():
    ens = EnsembleDIdentites(_identite(i) for i in range(1_000))
    bilan = ens.bilan()
    assert bilan["identites"] == 1_000
    assert bilan["octets_approximatifs"] == 16_000
    assert "fusions" in bilan


def test_le_bilan_VIDE_le_tampon_donc_il_est_stable_apres_appel():
    ens = EnsembleDIdentites(_identite(i) for i in range(10))
    assert ens.bilan()["identites"] == 10
    assert ens.bilan()["identites"] == 10, "appeler deux fois ne change rien"


# ───────────────────────── 2/12/2026 : une fusion ne reparcourt plus tout l'ensemble ─────────────────────────
#
# LE DÉFAUT MESURÉ. Le 2/12/2026 le certificateur scellait un fichier « bbo » (542 746 lignes) toutes les six à huit
# minutes, alors que lire, certifier, réécrire et compresser ce fichier demande 19 secondes. La cause : `_fusionner`
# reconstruisait les deux tableaux **élément par élément, en Python**, à chaque tampon plein — 689 ns par identité DÉJÀ
# rangée (3,4 s pour 5 millions, 13,8 s pour 20 millions), onze fois par fichier. Le coût d'un fichier grandissait donc
# avec tout ce qui avait été scellé avant lui : le passage ralentissait chaque heure et n'aurait pas fini en deux mois.

def _fusion_de_reference(hauts, bas, tampon):
    """L'ANCIENNE fusion (18/11/2026), gardée comme référence : deux sources triées, un élément à la fois."""
    from array import array

    ajout = sorted(tampon)
    h, b = array("Q"), array("Q")
    i = j = 0
    while i < len(hauts) and j < len(ajout):
        ancien = (hauts[i], bas[i])
        if ancien <= ajout[j]:
            h.append(ancien[0])
            b.append(ancien[1])
            i += 1
        else:
            h.append(ajout[j][0])
            b.append(ajout[j][1])
            j += 1
    while i < len(hauts):
        h.append(hauts[i])
        b.append(bas[i])
        i += 1
    while j < len(ajout):
        h.append(ajout[j][0])
        b.append(ajout[j][1])
        j += 1
    return h, b


def test_la_nouvelle_fusion_donne_EXACTEMENT_les_memes_tableaux_que_l_ancienne():
    """Même contenu, même ordre, au bit près — y compris quand des empreintes partagent leurs 64 bits de poids fort."""
    from array import array

    alea = random.Random(20261202)
    for essai in range(60):
        n, k = alea.randrange(0, 400), alea.randrange(1, 120)
        serre = essai % 2 == 0                      # peu de valeurs de poids fort : force les égalités
        def paire(serre=serre):
            return (alea.randrange(8) if serre else alea.getrandbits(64), alea.getrandbits(64))
        anciens = sorted({paire() for _ in range(n)})
        nouveaux = {paire() for _ in range(k)} - set(anciens)
        if not nouveaux:
            continue
        ens = EnsembleDIdentites()
        ens._hauts, ens._bas = array("Q", [p[0] for p in anciens]), array("Q", [p[1] for p in anciens])
        ens._tampon = set(nouveaux)
        attendu = _fusion_de_reference(ens._hauts, ens._bas, nouveaux)
        ens._fusionner()
        assert (ens._hauts, ens._bas) == attendu, f"essai {essai}"
        assert all(ens._dans_les_tableaux(p) for p in [*anciens, *nouveaux])
        assert not ens._tampon and len(ens) == len(anciens) + len(nouveaux)


def test_une_fusion_ne_reparcourt_plus_tout_l_ensemble_element_par_element():
    """Deux millions d'identités rangées, un tampon plein : l'ancienne fusion demandait 1,4 s (689 ns par identité
    rangée) ; la nouvelle recopie les tranches intactes par blocs. Meilleur de trois, pour une machine chargée."""
    import time
    from array import array

    n = 2_000_000
    alea = random.Random(1)
    hauts = array("Q", sorted(alea.getrandbits(63) for _ in range(n)))
    bas = array("Q", bytes(8 * n))
    meilleur = float("inf")
    for _ in range(3):
        ens = EnsembleDIdentites()
        ens._hauts, ens._bas = array("Q", hauts), array("Q", bas)
        ens._tampon = {(alea.getrandbits(63), 1) for _ in range(TAMPON_MAX)}
        depart = time.perf_counter()
        ens._fusionner()
        meilleur = min(meilleur, time.perf_counter() - depart)
        assert len(ens._hauts) == len(ens._bas) == n + TAMPON_MAX
    assert meilleur < 0.6, f"une fusion de {TAMPON_MAX:,} dans {n:,} a pris {meilleur:.2f} s"


def test_le_tampon_grandit_avec_l_ensemble_et_reste_borne():
    """Plus l'ensemble est grand, plus une fusion recopie d'octets : le tampon grandit donc avec lui (un trente-deuxième),
    pour que les fusions restent rares, sans jamais dépasser un million d'entrées."""
    from hl_observer.datasets.empreintes_compactes import TAMPON_PLAFOND, seuil_du_tampon

    assert seuil_du_tampon(0) == TAMPON_MAX == seuil_du_tampon(TAMPON_MAX * 32)
    assert seuil_du_tampon(8_000_000) == 250_000
    assert seuil_du_tampon(64_000_000) == TAMPON_PLAFOND == seuil_du_tampon(10 ** 10) == 1_000_000


def test_un_grand_ensemble_attend_un_tampon_plus_gros_avant_de_fusionner():
    from array import array

    n = 3_200_000                                   # seuil du tampon : 100 000
    ens = EnsembleDIdentites()
    ens._hauts, ens._bas = array("Q", bytes(8 * n)), array("Q", range(n))
    for i in range(60_000):
        ens.add(_identite(i))
    assert ens._fusions == 0 and len(ens._tampon) == 60_000, "sous son seuil, le tampon n'est pas encore fusionné"
    for i in range(60_000, 100_000):
        ens.add(_identite(i))
    assert ens._fusions == 1 and not ens._tampon and len(ens) == n + 100_000
    assert all(_identite(i) in ens for i in (0, 59_999, 60_000, 99_999)) and _identite(100_000) not in ens


# ───────────────────────── 3/12/2026 : 310 millions d'empreintes de CONTENU dans un `set` ordinaire ────────────
#
# LE DÉFAUT MESURÉ. Le 3/12/2026, après douze heures de passage, le certificateur occupait 25,4 Go : la machine était à
# 0,6 Go libres, le labo en pause, les collecteurs menacés. Son journal donne le compte : 214,9 millions de lignes
# gardées (3,2 Go d'identités compactes, 16 octets chacune) et **310 millions d'empreintes de contenu** — les 8 octets
# qui disent « cette ligne est déjà au coffre à l'octet près » — rangées dans un `set` Python ordinaire. Mesure : un
# `set` d'entiers de 64 bits coûte 70 à 106 octets par entrée, soit ≈ 22 Go. Le même contenu tient en 8 octets par
# entrée dans un tableau trié.

def test_l_ensemble_d_entiers_repond_comme_un_SET_sur_des_milliers_d_operations():
    from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers

    alea = random.Random(20261203)
    ens, temoin = EnsembleDEntiers(seuil=lambda ranges: 37), set()      # petit seuil : des dizaines de fusions
    for _ in range(6_000):
        valeur = alea.choice((alea.getrandbits(64), alea.randrange(50), 2 ** 64 - 1 - alea.randrange(50)))
        if alea.random() < 0.6:
            ens.add(valeur)
            temoin.add(valeur)
        assert (valeur in ens) == (valeur in temoin)
        assert len(ens) == len(temoin)
    assert all(v in ens for v in temoin) and not any(v in ens for v in (2 ** 63 + 12345, 51, 999_999_999) if v not in temoin)
    assert ens.fusions > 20, "le test doit traverser des fusions, sinon il ne vérifie que le tampon"


def test_l_ensemble_d_entiers_se_remplit_en_bloc_se_vide_et_repart():
    from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers

    ens = EnsembleDEntiers()
    assert not ens and 5 not in ens, "vide : il doit valoir « faux », le certificateur teste `if contenus_coffre`"
    ens.update(range(1_000))
    ens.update([5, 6, 7])                                                # déjà là : compté une seule fois
    assert ens and len(ens) == 1_000 and 999 in ens and 1_000 not in ens
    ens.clear()
    assert not ens and len(ens) == 0 and 5 not in ens
    ens.add(5)
    assert len(ens) == 1 and 5 in ens and 6 not in ens


def test_l_ensemble_d_entiers_refuse_ce_qui_ne_tient_pas_sur_64_bits():
    """Une empreinte hors de 0 … 2^64-1 n'entrerait pas dans le tableau : la refuser À L'ENTRÉE, pas à la fusion suivante
    (l'erreur arriverait des milliers de lignes plus tard, sans dire laquelle)."""
    import pytest

    from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers

    ens = EnsembleDEntiers()
    for mauvais in (-1, 2 ** 64):
        with pytest.raises(ValueError):
            ens.add(mauvais)
    assert len(ens) == 0


def test_l_ensemble_d_entiers_pese_bien_moins_qu_un_set():
    """Ce qui RESTE après le chargement : 8 octets par empreinte, contre 70 à 106 dans un `set` (mesuré le 3/12)."""
    import gc
    import tracemalloc

    from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers

    n = 230_000                                     # 30 000 de plus que le dernier seuil de fusion : sans `compacter`,
    alea = random.Random(3)                         # elles resteraient dans le tampon, à 100 octets chacune
    valeurs = [alea.getrandbits(64) for _ in range(n)]
    restes = {}
    for nom in ("set", "compact"):
        gc.collect()
        tracemalloc.start()
        depart = tracemalloc.get_traced_memory()[0]
        if nom == "set":
            conteneur: object = set()
            for v in valeurs:
                conteneur.add(int(str(v)))          # type: ignore[attr-defined]  # un entier NEUF, comme une empreinte calculée
        else:
            conteneur = EnsembleDEntiers()
            for v in valeurs:
                conteneur.add(int(str(v)))          # type: ignore[attr-defined]
            conteneur.compacter()                   # type: ignore[attr-defined]
        gc.collect()
        restes[nom] = tracemalloc.get_traced_memory()[0] - depart
        tracemalloc.stop()
        del conteneur
    assert restes["compact"] * 6 < restes["set"], f'{restes["compact"]:,} contre {restes["set"]:,}'
    assert restes["compact"] / n < 12, f'attendu ~8 octets par entrée, mesuré {restes["compact"] / n:.1f}'


def test_le_poids_estime_d_un_ensemble_compte_son_tampon_a_son_vrai_prix():
    """Un budget de mémoire se tient avec des poids HONNÊTES : une entrée encore dans le tampon coûte dix à vingt fois
    plus qu'une entrée rangée. L'estimation ne doit jamais être en dessous de la mémoire réellement prise."""
    import gc
    import tracemalloc

    from hl_observer.datasets.empreintes_compactes import EnsembleDEntiers

    for fabrique, valeur in ((EnsembleDIdentites, _identite), (EnsembleDEntiers, lambda i: (i * 2654435761) % 2 ** 64)):
        for compacte in (False, True):
            gc.collect()
            tracemalloc.start()
            depart = tracemalloc.get_traced_memory()[0]
            ens = fabrique()
            for i in range(30_000):                  # sous le seuil de fusion : tout est dans le tampon
                ens.add(valeur(i))
            if compacte:
                ens.compacter()
            gc.collect()
            reel = tracemalloc.get_traced_memory()[0] - depart
            tracemalloc.stop()
            estime = ens.octets_estimes()
            assert reel <= estime <= 3 * reel + 4096, f"{fabrique.__name__} compacté={compacte} : réel {reel:,}, estimé {estime:,}"


def test_ajouter_une_empreinte_dit_si_elle_est_nouvelle_et_compacter_ne_change_aucune_reponse():
    """Ce dont l'ensemble borné (``identites_bornees``) a besoin : travailler sur l'empreinte déjà calculée, savoir si
    elle était nouvelle, ranger le tampon sur demande et reconstruire un ensemble depuis ses deux tableaux."""
    import pytest

    ens = EnsembleDIdentites()
    paires = [empreinte(_identite(i)) for i in range(500)]
    assert all(ens.ajouter_empreinte(p) for p in paires), "chaque nouvelle empreinte est annoncée nouvelle"
    assert not any(ens.ajouter_empreinte(p) for p in paires), "une empreinte déjà là n'est pas nouvelle"
    assert len(ens) == 500 and ens.en_tampon == 500
    ens.compacter()
    assert ens.en_tampon == 0 and len(ens) == 500
    assert all(ens.contient_empreinte(p) for p in paires) and not ens.contient_empreinte(empreinte(_identite(500)))
    assert all(_identite(i) in ens for i in range(500)), "l'interface d'origine répond pareil"
    hauts, bas = ens.tableaux()
    copie = EnsembleDIdentites.depuis_tableaux(hauts, bas)
    assert len(copie) == 500 and all(copie.contient_empreinte(p) for p in paires)
    assert not copie.contient_empreinte(empreinte(_identite(500)))
    with pytest.raises(ValueError):
        EnsembleDIdentites.depuis_tableaux(hauts, bas[:-1])
