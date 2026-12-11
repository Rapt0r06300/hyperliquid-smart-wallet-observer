"""PONT DU LABO (9/12/2026) : le labo ne lit plus que ce qu'il garde, et rend EXACTEMENT la même chose.

DEMANDE DE FLORENT, 9/12/2026 : « au démarrage du labo, le démarrage et la récup des données est vraiment lente, il
faudrait créer un vrai pont avec un flux ultra rapide entre le labo et le coffre fort ».

MESURE (9/12, plan du labo de 79 tranches) : la phase 1 décode 2,56 milliards de lignes du coffre pour en garder une
petite partie ; elle relit fills_forward 6,6 fois, fills_backfill 12,8 fois, book_l2 6,2 fois. Chaque tranche prend 1,5
à 3,5 minutes, même pour une heure de données.

LE PONT : pour chaque lot du coffre, une copie DÉRIVÉE rangée par (marché, heure), déposée par le Certificateur (étape
3ter) dans ``derives/pont_du_labo``. ``coffre_tranches.flux`` ne décompresse plus que les cases du bon marché et de la
bonne heure. Ces tests verrouillent la seule chose qui compte : pont ou pas, ``flux`` rend les MÊMES lignes, dans le
MÊME ordre, avec les MÊMES compteurs ; et tout pont douteux est ignoré (relecture du lot source, comme avant).
"""
from __future__ import annotations

#: 10/12/2026 — PONT DU LABO ABANDONNÉ (Florent : « laisse tomber l'idée du pont, revient à la normale »). Plus branché
#: sur ``coffre_tranches.flux`` ni produit par le Certificateur ; le labo relit les lots du coffre comme avant.
#: Le branchement retiré est gardé dans ``docs/audit/PONT_DU_LABO_ABANDONNE_20261210.patch``.
import pytest  # noqa: E402

pytestmark = pytest.mark.skip(reason="pont du labo abandonné le 10/12/2026 (décision de Florent)")

import hashlib
import json
import random
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
if str(RACINE / "src") not in sys.path:
    sys.path.insert(0, str(RACINE / "src"))

from hl_observer.backtesting import coffre_tranches as T  # noqa: E402
from hl_observer.backtesting import pont_du_labo as P  # noqa: E402
from hl_observer.datasets.flux_compresse import ouvrir_ecriture_zstd  # noqa: E402

H = 3_600_000
T0 = 1_795_000_000_000 - (1_795_000_000_000 % H)


def _ecrire(tmp_path: Path, nom: str, brut: bytes, *, famille: str) -> dict:
    """Un lot zstd tel que le coffre les porte, avec son entrée d'index (SHA compris)."""
    rel = f"runtime/coffre_certifie/local/shards/{famille}/{nom}.jsonl.zst"
    chemin = tmp_path / rel
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with ouvrir_ecriture_zstd(chemin, niveau=3) as fh:
        fh.write(brut)
    return {"famille": famille, "shard": rel, "sha256": hashlib.sha256(chemin.read_bytes()).hexdigest(),
            "octets": chemin.stat().st_size, "ts_min_ms": T0, "ts_max_ms": T0 + 10 * H}


def _lignes_bbo(n: int, graine: int) -> list[bytes]:
    r = random.Random(graine)
    coins = ["BTC", "ETH", "SOL", "xyz:TSLA", "kPEPE", "Ünï"]
    sortie = []
    for i in range(n):
        t = T0 + r.randrange(0, 8 * H)
        sortie.append(json.dumps({"coin": r.choice(coins), "recv_wall_ts_ms": t, "bid_px": 1.0 + i,
                                  "ask_px": 2.0 + i, "seq": i}, ensure_ascii=r.random() < 0.5,
                                 separators=(",", ":") if r.random() < 0.7 else (", ", ": ")).encode())
    return sortie


def _pieges() -> list[bytes]:
    """Tout ce que ``flux`` traite à part : il faut le reproduire au compteur près."""
    return [
        b"",                                                        # ligne vide : ni rendue ni comptée
        b"   \t ",                                                  # blancs seuls
        b"{pas du json}",                                           # invalide : ni rendue ni comptée
        b"[1, 2, 3]",                                               # pas un objet
        b"42",
        b'{"recv_wall_ts_ms": %d}' % (T0 + 5),                      # sans coin -> « hors coin » si filtre
        b'{"coin": "", "recv_wall_ts_ms": %d}' % (T0 + 6),          # coin vide
        b'{"coin": null, "recv_wall_ts_ms": %d}' % (T0 + 7),
        b'{"coin": "BTC"}',                                         # sans horloge
        b'{"coin": "BTC", "recv_wall_ts_ms": 1.795e12}',            # horloge flottante = sans horloge
        b'{"coin": "BTC", "recv_wall_ts_ms": true}',                # booléen = sans horloge
        b'{"coin": "BTC", "recv_wall_ts_ms": "%d"}' % (T0 + 8),     # texte = sans horloge
        b'{"coin": "ETH", "recv_wall_ts_ms": %d, "coin": "BTC"}' % (T0 + 9),   # clé en double : la dernière gagne
        b'{"x": {"coin": "SOL", "recv_wall_ts_ms": %d}, "coin": "ETH", "recv_wall_ts_ms": %d}' % (T0 + 10, T0 + 11),
        b'{"coin": "BTC", "recv_wall_ts_ms": %d}' % (T0 - 1),       # bornes exactes
        b'{"coin": "BTC", "recv_wall_ts_ms": %d}' % (T0 + 3 * H),
        b'{"coin": "BTC", "recv_wall_ts_ms": %d}' % (T0 + 3 * H - 1),
        b'{"coin": 7, "recv_wall_ts_ms": %d}' % (T0 + 12),          # coin non texte
        b"\xef\xbb\xbf{\"coin\": \"BTC\", \"recv_wall_ts_ms\": %d}" % (T0 + 13),  # BOM : json.loads refuse
        b'  {"coin": "SOL", "recv_wall_ts_ms": %d}  ' % (T0 + 14),  # blancs autour
    ]


def _shard(tmp_path, nom="lot", *, famille="bbo", n=3000, graine=1, avec_pieges=True, fin_sans_saut=False):
    lignes = _lignes_bbo(n, graine)
    if avec_pieges:
        r = random.Random(graine + 100)
        for p in _pieges():
            lignes.insert(r.randrange(0, len(lignes) + 1), p)
    brut = b"\n".join(lignes) + (b"" if fin_sans_saut else b"\n")
    return _ecrire(tmp_path, nom, brut, famille=famille)


def _lire(tmp_path, entree, *, coins, debut, fin, famille="bbo"):
    c: dict = {}
    rendues = list(T.flux(tmp_path, [entree], famille=famille, coins=coins, debut_ms=debut, fin_ms=fin, compteurs=c))
    return rendues, c


def _requetes():
    r = random.Random(5)
    yield None, None, None
    yield ["BTC"], T0, T0 + 3 * H - 1
    yield ["BTC", "ETH", ""], T0 - 1, T0 + 3 * H
    yield [], T0 + H // 2, None
    yield ["ZZZ"], None, T0 + H
    for _ in range(25):
        coins = r.sample(["BTC", "ETH", "SOL", "xyz:TSLA", "kPEPE", "Ünï", "ABSENT"], r.randrange(0, 5)) or None
        debut = T0 + r.randrange(-H, 8 * H)
        yield coins, debut, debut + r.randrange(0, 4 * H)


# ─────────────── la garantie : avec ou sans pont, exactement la même lecture ───────────────
@pytest.mark.parametrize("fin_sans_saut", [False, True])
def test_avec_ou_sans_pont_flux_rend_les_memes_lignes_dans_le_meme_ordre_et_les_memes_compteurs(tmp_path, fin_sans_saut):
    entree = _shard(tmp_path, fin_sans_saut=fin_sans_saut)
    avant = [_lire(tmp_path, entree, coins=c, debut=d, fin=f) for c, d, f in _requetes()]
    bilan = P.construire(tmp_path, entree)
    assert bilan["statut"] == "CONSTRUIT", bilan
    T.oublier_les_ponts()
    apres = [_lire(tmp_path, entree, coins=c, debut=d, fin=f) for c, d, f in _requetes()]
    assert P.statistiques()["lots_lus_par_le_pont"] > 0, "le pont doit réellement servir"
    for (l1, c1), (l2, c2) in zip(avant, apres, strict=True):
        assert l2 == l1
        assert c2 == c1


def test_le_pont_garde_la_meme_lecture_sur_toutes_les_familles_du_labo(tmp_path):
    r = random.Random(3)
    for famille in P.FAMILLES_DU_PONT:
        horloge = T.horloge_de(famille)
        lignes = [json.dumps({"coin": r.choice(["BTC", "ETH"]), horloge: T0 + r.randrange(0, 5 * H), "i": i}).encode()
                  for i in range(500)]
        entree = _ecrire(tmp_path, f"lot_{famille}", b"\n".join(lignes) + b"\n", famille=famille)
        avant = _lire(tmp_path, entree, coins=["BTC"], debut=T0 + H, fin=T0 + 2 * H, famille=famille)
        assert P.construire(tmp_path, entree)["statut"] == "CONSTRUIT"
        T.oublier_les_ponts()
        assert _lire(tmp_path, entree, coins=["BTC"], debut=T0 + H, fin=T0 + 2 * H, famille=famille) == avant


def test_une_case_hors_fenetre_ou_hors_marche_n_est_pas_decompressee(tmp_path):
    entree = _shard(tmp_path, avec_pieges=False, n=4000)
    P.construire(tmp_path, entree)
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    _lire(tmp_path, entree, coins=["BTC"], debut=T0 + H, fin=T0 + H + 60_000)
    s = P.statistiques()
    assert s["trames_lues"] <= 2, s          # une heure, un marché (au plus deux segments)
    assert s["trames_sautees"] > 20, s


# ─────────────── refuser plutôt que se tromper ───────────────
# 10/12/2026 — MESURÉ au premier rangement complet : 4 364 lots sur 12 431 étaient REFUSÉS, tous pour la même raison :
# des fins de ligne Windows (« \r\n », autant de \r que de \n). Le labo les lit en mode texte (fins de ligne
# universelles : « \r\n » et « \r » seul coupent la ligne) ; le pont découpe désormais EXACTEMENT pareil.
def _lot_aux_fins_de_ligne_melangees(graine: int, *, cr_final: bool) -> bytes:
    r = random.Random(graine)
    lignes = _lignes_bbo(1500, graine) + _pieges()
    r.shuffle(lignes)
    morceaux = []
    for ligne in lignes:
        morceaux += [ligne, r.choice([b"\r\n", b"\r\n", b"\n", b"\r", b"\r\r\n", b"\n\r"])]
    return b"".join(morceaux) + (b"\r" if cr_final else b"")


@pytest.mark.parametrize("bloc", [1, 2, 7, 8 << 20])
@pytest.mark.parametrize("cr_final", [False, True])
def test_un_lot_aux_fins_de_ligne_windows_a_son_pont_et_se_lit_a_l_identique(tmp_path, monkeypatch, bloc, cr_final):
    monkeypatch.setattr(P, "_BLOC", bloc)                  # un « \r » tombe aussi pile en fin de bloc
    entree = _ecrire(tmp_path, "crlf", _lot_aux_fins_de_ligne_melangees(11, cr_final=cr_final), famille="bbo")
    avant = [_lire(tmp_path, entree, coins=c, debut=d, fin=f) for c, d, f in _requetes()]
    assert len(avant[0][0]) > 1400
    bilan = P.construire(tmp_path, entree)
    assert bilan["statut"] == "CONSTRUIT", bilan
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert [_lire(tmp_path, entree, coins=c, debut=d, fin=f) for c, d, f in _requetes()] == avant
    assert P.statistiques()["lots_lus_par_le_pont"] > 0


def test_un_lot_tout_en_crlf_comme_au_coffre_garde_la_meme_lecture(tmp_path):
    lignes = _lignes_bbo(3000, 21)
    entree = _ecrire(tmp_path, "windows", b"\r\n".join(lignes) + b"\r\n", famille="bbo")
    avant = [_lire(tmp_path, entree, coins=c, debut=d, fin=f) for c, d, f in _requetes()]
    assert P.construire(tmp_path, entree)["statut"] == "CONSTRUIT"
    T.oublier_les_ponts()
    assert [_lire(tmp_path, entree, coins=c, debut=d, fin=f) for c, d, f in _requetes()] == avant


def test_un_lot_dont_le_sha_ne_correspond_pas_n_a_pas_de_pont(tmp_path):
    entree = _shard(tmp_path)
    faux = {**entree, "sha256": "0" * 64}
    bilan = P.construire(tmp_path, faux)
    assert bilan["statut"] == "REFUSE" and "SHA" in bilan["motif"]


def test_une_trame_abimee_fait_relire_le_lot_source_sans_rien_rendre_deux_fois(tmp_path):
    entree = _shard(tmp_path)
    attendu = _lire(tmp_path, entree, coins=["BTC", "ETH"], debut=T0, fin=T0 + 4 * H)
    P.construire(tmp_path, entree)
    pont, _table = P.chemins(tmp_path, "bbo", entree["sha256"])
    donnees = bytearray(pont.read_bytes())
    donnees[len(donnees) // 2] ^= 0xFF
    pont.write_bytes(bytes(donnees))
    T.oublier_les_ponts()
    assert _lire(tmp_path, entree, coins=["BTC", "ETH"], debut=T0, fin=T0 + 4 * H) == attendu


@pytest.mark.parametrize("abime", ["controle", "source", "famille", "schema", "illisible"])
def test_une_table_douteuse_est_ignoree(tmp_path, abime):
    entree = _shard(tmp_path)
    attendu = _lire(tmp_path, entree, coins=["SOL"], debut=T0, fin=T0 + 2 * H)
    P.construire(tmp_path, entree)
    _pont, table = P.chemins(tmp_path, "bbo", entree["sha256"])
    contenu = json.loads(table.read_text(encoding="utf-8"))
    if abime == "controle":
        contenu["cadres"][0][P.CHAMPS_CADRE.index("n")] += 1
    elif abime == "source":
        contenu["source_sha256"] = "1" * 64
    elif abime == "famille":
        contenu["famille"] = "book_l2"
    elif abime == "schema":
        contenu["schema"] = "autre"
    table.write_text("{" if abime == "illisible" else json.dumps(contenu), encoding="utf-8")
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert _lire(tmp_path, entree, coins=["SOL"], debut=T0, fin=T0 + 2 * H) == attendu
    assert P.statistiques()["lots_lus_par_le_pont"] == 0


def test_un_lot_source_modifie_reste_refuse_meme_si_son_pont_est_sain(tmp_path):
    """Le pont ne remplace pas la vérification du lot : un lot dont le SHA diverge est refusé ENTIER, comme avant."""
    entree = _shard(tmp_path)
    P.construire(tmp_path, entree)
    chemin = tmp_path / entree["shard"]
    chemin.write_bytes(chemin.read_bytes() + b"\x00")
    T.oublier_les_ponts()
    rendues, c = _lire(tmp_path, entree, coins=None, debut=None, fin=None)
    assert rendues == [] and c["shards_refuses"][0]["motif"] == "SHA_DIVERGENT"


def test_sans_verification_du_sha_le_pont_n_est_pas_utilise(tmp_path):
    """Le pont est lié au SHA du lot : sans vérifier ce SHA, rien ne prouve que le pont décrit ce fichier."""
    entree = _shard(tmp_path)
    P.construire(tmp_path, entree)
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    c: dict = {}
    list(T.flux(tmp_path, [entree], famille="bbo", coins=["BTC"], verifier_sha=False, compteurs=c))
    assert P.statistiques()["lots_lus_par_le_pont"] == 0


def test_construire_deux_fois_ne_refait_rien_et_n_ecrase_pas(tmp_path):
    entree = _shard(tmp_path)
    assert P.construire(tmp_path, entree)["statut"] == "CONSTRUIT"
    _pont, table = P.chemins(tmp_path, "bbo", entree["sha256"])
    avant = table.stat().st_mtime_ns
    assert P.construire(tmp_path, entree)["statut"] == "DEJA_LA"
    assert table.stat().st_mtime_ns == avant


def test_une_famille_hors_du_pont_n_est_pas_construite(tmp_path):
    entree = _shard(tmp_path, famille="asset_ctx")
    assert P.construire(tmp_path, entree)["statut"] == "HORS_PONT"


def test_la_memoire_reste_bornee_sur_un_gros_lot(tmp_path, monkeypatch):
    """Au-delà du plafond, les plus grosses cases partent en trames : plusieurs trames par case, lecture identique."""
    monkeypatch.setattr(P, "OCTETS_EN_ATTENTE_MAX", 20_000)
    entree = _shard(tmp_path, n=6000)
    avant = [_lire(tmp_path, entree, coins=c, debut=d, fin=f) for c, d, f in _requetes()]
    bilan = P.construire(tmp_path, entree)
    cles = [(c[0], c[1]) for c in bilan["table"]["cadres"]]      # (marché, heure, …) : voir P.CHAMPS_CADRE
    assert len(cles) > len(set(cles)), "le plafond doit avoir coupé des cases en plusieurs trames"
    T.oublier_les_ponts()
    assert [_lire(tmp_path, entree, coins=c, debut=d, fin=f) for c, d, f in _requetes()] == avant


def test_construire_les_manquants_parcourt_l_index_et_dit_ce_qu_il_fait(tmp_path):
    a = _shard(tmp_path, "a", graine=1)
    b = _shard(tmp_path, "b", graine=2, famille="book_l2")
    c = _shard(tmp_path, "c", graine=3, famille="asset_ctx")
    index = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index.write_text(json.dumps({"shards": [a, b, c]}), encoding="utf-8")
    dits: list[str] = []
    bilan = P.construire_les_manquants(tmp_path, dire=dits.append, travailleurs=1)
    assert bilan["construits"] == 2 and bilan["deja_la"] == 0 and bilan["refuses"] == 0
    assert P.construire_les_manquants(tmp_path, dire=dits.append, travailleurs=1)["deja_la"] == 2
    assert any("pont du labo" in d for d in dits)


def _table_resignee(table: Path, modifier) -> None:
    """Modifie la table PUIS recalcule son contrôle : seule la vérification visée peut encore l'attraper."""
    contenu = json.loads(table.read_text(encoding="ascii"))
    modifier(contenu)
    contenu["controle"] = P._controle(contenu)
    table.write_text(json.dumps(contenu), encoding="ascii")


@pytest.mark.parametrize("champ, valeur", [("sha256", "f" * 64), ("brut", 1), ("n", 1)])
def test_une_trame_qui_ne_correspond_plus_a_sa_table_n_est_pas_lue(tmp_path, champ, valeur):
    entree = _shard(tmp_path)
    attendu = _lire(tmp_path, entree, coins=None, debut=None, fin=None)
    P.construire(tmp_path, entree)
    _pont, table = P.chemins(tmp_path, "bbo", entree["sha256"])
    _table_resignee(table, lambda c: c["cadres"][0].__setitem__(P.CHAMPS_CADRE.index(champ), valeur))
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert _lire(tmp_path, entree, coins=None, debut=None, fin=None) == attendu
    assert P.statistiques()["lots_lus_par_le_pont"] == 0 and P.statistiques()["ponts_ignores"] == 1


def test_le_pont_d_un_autre_lot_n_est_jamais_lu_a_la_place(tmp_path):
    a = _shard(tmp_path, "a", graine=1)
    b = _shard(tmp_path, "b", graine=2)
    attendu_b = _lire(tmp_path, b, coins=None, debut=None, fin=None)
    P.construire(tmp_path, a)
    pont_a, table_a = P.chemins(tmp_path, "bbo", a["sha256"])
    pont_b, table_b = P.chemins(tmp_path, "bbo", b["sha256"])
    pont_b.write_bytes(pont_a.read_bytes())
    table_b.write_text(table_a.read_text(encoding="ascii"), encoding="ascii")     # contrôle intact, mais lot A
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert _lire(tmp_path, b, coins=None, debut=None, fin=None) == attendu_b
    assert P.statistiques()["lots_lus_par_le_pont"] == 0


@pytest.mark.parametrize("abime", ["table", "pont"])
def test_un_pont_douteux_est_reconstruit_et_pas_compte_deja_la(tmp_path, abime):
    entree = _shard(tmp_path)
    P.construire(tmp_path, entree)
    pont, table = P.chemins(tmp_path, "bbo", entree["sha256"])
    if abime == "table":
        table.write_text("{", encoding="ascii")
    else:
        pont.rename(pont.with_name("mis_de_cote.pont"))                     # rien n'est effacé, même dans le test
    assert P.construire(tmp_path, entree)["statut"] == "CONSTRUIT"
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    _lire(tmp_path, entree, coins=["BTC"], debut=T0, fin=T0 + H)
    assert P.statistiques()["lots_lus_par_le_pont"] == 1


def test_une_lecture_trop_grosse_pour_la_memoire_relit_le_lot_source_en_flux(tmp_path, monkeypatch):
    """Le pont lit ses trames avant de rendre la première ligne ; ``flux`` lisait ligne à ligne. Au-delà du plafond,
    on garde la lecture en flux du lot source : même résultat, mémoire plate comme avant."""
    entree = _shard(tmp_path, n=4000)
    attendu = _lire(tmp_path, entree, coins=None, debut=None, fin=None)
    P.construire(tmp_path, entree)
    monkeypatch.setattr(P, "PLAFOND_OCTETS_LUS", 10_000)
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert _lire(tmp_path, entree, coins=None, debut=None, fin=None) == attendu
    s = P.statistiques()
    assert s["lots_lus_par_le_pont"] == 0 and s["lots_trop_gros_pour_le_pont"] == 1
    _lire(tmp_path, entree, coins=["BTC"], debut=T0, fin=T0 + 60_000)            # petite lecture : le pont sert
    assert P.statistiques()["lots_lus_par_le_pont"] == 1


def test_les_travailleurs_en_parallele_rangent_pareil_que_seul(tmp_path):
    entrees = [_shard(tmp_path, f"p{i}", graine=10 + i, famille=("bbo", "book_l2", "fills_forward")[i % 3])
               for i in range(4)]
    attendus = [_lire(tmp_path, e, coins=["BTC", "SOL"], debut=T0, fin=T0 + 2 * H, famille=e["famille"]) for e in entrees]
    index = tmp_path / "runtime/coffre_certifie/LOCAL_INDEX.json"
    index.write_text(json.dumps({"shards": entrees}), encoding="utf-8")
    bilan = P.construire_les_manquants(tmp_path, dire=lambda _t: None, travailleurs=2)
    assert bilan["construits"] == 4 and bilan["travailleurs"] == 2 and bilan["refuses"] == 0, bilan
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert [_lire(tmp_path, e, coins=["BTC", "SOL"], debut=T0, fin=T0 + 2 * H, famille=e["famille"])
            for e in entrees] == attendus
    assert P.statistiques()["lots_lus_par_le_pont"] == 4


# ───────────────────────── 10/12/2026 : un pont est lié aux RÈGLES D'HORLOGE sous lesquelles il a été rangé ─────────────
# Le pont décide sans les lire qu'une case est « hors fenêtre » ou « sans horloge », d'après les horloges du jour du
# rangement. Si les règles du coffre changent (horloge primaire, replis, ``_entier``, ``instant_de``), un vieux pont
# rendrait autre chose que la lecture directe, sans le dire : il doit être ignoré, puis rangé à nouveau.
def _nouvelle_regle(monkeypatch):
    monkeypatch.setitem(T.HORLOGE_PAR_FAMILLE, "bbo", "seq")       # une autre horloge primaire


def test_un_pont_range_sous_d_autres_regles_d_horloge_n_est_plus_lu(tmp_path, monkeypatch):
    entree = _shard(tmp_path)
    with monkeypatch.context() as m:
        _nouvelle_regle(m)
        attendu = _lire(tmp_path, entree, coins=None, debut=0, fin=10 ** 6)
    assert len(attendu[0]) > 1000                                  # la nouvelle règle date bien autrement
    assert P.construire(tmp_path, entree)["statut"] == "CONSTRUIT"  # rangé sous les règles d'aujourd'hui
    _nouvelle_regle(monkeypatch)
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert _lire(tmp_path, entree, coins=None, debut=0, fin=10 ** 6) == attendu
    assert P.statistiques()["lots_lus_par_le_pont"] == 0
    assert P.construire(tmp_path, entree)["statut"] == "CONSTRUIT"  # pas DEJA_LA : rangé à nouveau
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert _lire(tmp_path, entree, coins=None, debut=0, fin=10 ** 6) == attendu
    assert P.statistiques()["lots_lus_par_le_pont"] == 1


def test_une_table_d_avant_le_champ_des_regles_reste_lue_tant_que_les_regles_n_ont_pas_change(tmp_path, monkeypatch):
    """Les tables rangées les 9-10/12 n'ont pas le champ : elles l'ont été sous les règles figées ce jour-là."""
    entree = _shard(tmp_path)
    attendu = _lire(tmp_path, entree, coins=["BTC"], debut=T0, fin=T0 + 2 * H)
    P.construire(tmp_path, entree)
    _pont, table = P.chemins(tmp_path, "bbo", entree["sha256"])
    _table_resignee(table, lambda c: c.pop("regles"))
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    assert _lire(tmp_path, entree, coins=["BTC"], debut=T0, fin=T0 + 2 * H) == attendu
    assert P.statistiques()["lots_lus_par_le_pont"] == 1
    _nouvelle_regle(monkeypatch)
    T.oublier_les_ponts()
    P.remettre_les_statistiques()
    _lire(tmp_path, entree, coins=["BTC"], debut=T0, fin=T0 + 2 * H)
    assert P.statistiques()["lots_lus_par_le_pont"] == 0


def test_les_regles_figees_sont_celles_du_coffre_d_aujourd_hui():
    for famille in P.FAMILLES_DU_PONT:
        assert P.REGLES_SANS_CHAMP[famille] == P.regles_d_horloge(famille), famille


def test_une_table_deja_en_cache_suit_aussi_les_regles_du_moment(tmp_path, monkeypatch):
    entree = _shard(tmp_path)
    P.construire(tmp_path, entree)
    T.oublier_les_ponts()
    _lire(tmp_path, entree, coins=None, debut=0, fin=10 ** 6)          # la table entre dans le cache du processus
    with monkeypatch.context() as m:
        _nouvelle_regle(m)
        P.remettre_les_statistiques()
        _lire(tmp_path, entree, coins=None, debut=0, fin=10 ** 6)      # même processus, cache NON vidé
        assert P.statistiques()["lots_lus_par_le_pont"] == 0
