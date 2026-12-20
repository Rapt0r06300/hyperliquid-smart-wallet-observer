"""15/12/2026 : le lecteur des téléchargements demande ses fichiers EN PARALLÈLE quand le site le permet (compte de
Florent), avec exactement les mêmes règles qu'un par un : mêmes lignes, même bilan, mêmes témoins."""
from __future__ import annotations

import threading
import time

from hl_observer.backtesting.lecteur_telechargements import CACHE, LecteurTelechargements
from tests.test_lecteur_telechargements import JOUR, LEADER, T0, FauxSite, _sqd, _trades

HEURE = 3_600_000
COINS = ("BTC", "ETH", "SOL", "HYPE", "kPEPE", "DOGE")


def _jour_de_leaders(racine):
    lignes, tid = [], 1
    for i, coin in enumerate(COINS):
        for h in range(3):
            lignes.append({"user": LEADER, "coin": coin, "px": "100", "t": T0 + h * HEURE + 1_000 + i, "tid": tid})
            tid += 1
    _sqd(racine, lignes)


def _site():
    fichiers, tid = {}, 1
    for i, coin in enumerate(COINS):
        for h in range(3):
            if coin == "DOGE" and h == 1:              # une heure que le site n'a pas
                tid += 1
                continue
            nom = coin.upper() if coin.startswith("k") else coin
            t = T0 + h * HEURE + 1_000 + i
            fichiers[f"hyperliquid_futures/{JOUR}/{12 + h:02d}/{nom}_trades.parquet"] = _trades(coin, [(tid, t, t + 400)])
            tid += 1
    return fichiers


class SiteVerrouille(FauxSite):
    """Compte les demandes en vol en même temps."""

    def __init__(self, fichiers, latence_s=0.02):
        super().__init__(fichiers)
        self.latence_s, self.en_vol, self.pic = latence_s, 0, 0
        self._verrou = threading.Lock()

    def __call__(self, cle):
        with self._verrou:
            self.en_vol += 1
            self.pic = max(self.pic, self.en_vol)
        try:
            time.sleep(self.latence_s)
            return super().__call__(cle)
        finally:
            with self._verrou:
                self.en_vol -= 1


def _lire(racine, site, paralleles, **kw):
    lecteur = LecteurTelechargements(racine, vaults={LEADER}, lire_chd=site, pause_s=0, paralleles=paralleles,
                                     horloge=lambda: T0 / 1000 + 30 * 86_400, **kw)
    lignes = list(lecteur.lignes_fills(T0, T0 + 3 * HEURE - 1))
    return lecteur, lignes


def test_en_parallele_memes_lignes_meme_bilan_memes_demandes_qu_un_par_un(tmp_path):
    seul, ensemble = tmp_path / "seul", tmp_path / "ensemble"
    for r in (seul, ensemble):
        _jour_de_leaders(r)
    site_seul, site_ensemble = FauxSite(_site()), SiteVerrouille(_site())
    l1, lignes1 = _lire(seul, site_seul, 1)
    l2, lignes2 = _lire(ensemble, site_ensemble, 8)
    assert lignes1 == lignes2 and len(lignes1) > 0
    assert l1.audit["fichiers"] == l2.audit["fichiers"]
    assert l1.audit["fills"] == l2.audit["fills"]
    assert sorted(site_seul.demandes) == sorted(site_ensemble.demandes)
    assert site_ensemble.pic >= 4                                   # vraiment en même temps
    assert l1.prendre_les_empreintes() == l2.prendre_les_empreintes()
    temoins = lambda r: sorted(p.relative_to(r / CACHE).as_posix() for p in (r / CACHE).rglob("*"))  # noqa: E731
    assert temoins(seul) == temoins(ensemble)                       # mêmes fichiers et témoins « introuvable »


def test_un_par_un_reste_un_par_un(tmp_path):
    _jour_de_leaders(tmp_path)
    site = SiteVerrouille(_site())
    _lire(tmp_path, site, 1)
    assert site.pic == 1


def test_une_erreur_passagere_au_prechargement_est_refaite_une_par_une_sans_rien_perdre(tmp_path):
    _jour_de_leaders(tmp_path)
    fichiers = _site()
    cle = f"hyperliquid_futures/{JOUR}/13/ETH_trades.parquet"

    class SiteCapricieux(FauxSite):
        def __init__(self):
            super().__init__(fichiers)
            self.refus = 1

        def __call__(self, c):
            if c == cle and self.refus:
                self.refus -= 1
                self.demandes.append(c)
                raise RuntimeError("coupure passagère")
            return super().__call__(c)

    reference = tmp_path / "ref"
    _jour_de_leaders(reference)
    _, attendues = _lire(reference, FauxSite(_site()), 1)
    _, lignes = _lire(tmp_path, SiteCapricieux(), 8)
    assert lignes == attendues


def test_une_heure_recente_absente_n_est_pas_notee_introuvable_en_parallele(tmp_path):
    _jour_de_leaders(tmp_path)
    site = SiteVerrouille({})
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=site, pause_s=0, paralleles=8,
                                     horloge=lambda: T0 / 1000 + 4 * 3_600)
    assert list(lecteur.lignes_fills(T0, T0 + 3 * HEURE - 1)) == []
    assert not list((tmp_path / CACHE).rglob("*.introuvable"))
    assert lecteur.audit["fichiers"]["pas_encore_publies"] > 0 and lecteur.audit["fichiers"]["absents"] == 0


def test_l_avancement_est_dit_jusqu_au_dernier_fichier(tmp_path):
    _jour_de_leaders(tmp_path)
    vus = []
    _lire(tmp_path, SiteVerrouille(_site()), 8, progres=vus.append)
    assert vus and vus[-1]["fait"] == vus[-1]["total"] > 0
    assert vus[-1]["etape"] == "trades" and "debit_s" in vus[-1]


# --- 15/12/2026 : contre-audit C de Grok Bot sur `precharger` / `fichier` -------------------------------------------
def _lecteur(racine, site, horloge):
    return LecteurTelechargements(racine, vaults={LEADER}, lire_chd=site, pause_s=0, paralleles=8, horloge=horloge)


def test_un_fichier_precharge_efface_avant_sa_relecture_est_redemande_au_site(tmp_path):
    # n° 3 : le ménage peut retirer un fichier préchargé avant que `fichier` le relise. Jamais de FileNotFoundError :
    # le fichier est redemandé au site, comme un par un, et compté comme téléchargé.
    site = FauxSite(_site())
    lecteur = _lecteur(tmp_path, site, lambda: T0 / 1000 + 30 * 86_400)
    heure = T0 // HEURE
    lecteur.precharger([("trades", heure, "BTC")], etape="trades")
    for f in (tmp_path / CACHE).rglob("*.parquet"):
        f.unlink()
    t = lecteur.fichier("trades", heure, "BTC")
    assert t is not None and t.num_rows == 1
    assert lecteur.audit["fichiers"]["telecharges"] == 1


def test_un_verdict_d_un_prechargement_abandonne_n_est_pas_resservi_plus_tard(tmp_path):
    # n° 2 : une étape interrompue laisse ses verdicts ; le préchargement suivant repart de zéro, et un vieux
    # « pas encore publié » n'est jamais rendu à la place de ce que le site a publié depuis.
    fichiers = {}
    site = FauxSite(fichiers)
    lecteur = _lecteur(tmp_path, site, lambda: T0 / 1000 + 3_600)      # l'heure de 12 h n'est pas encore publiée
    heure = T0 // HEURE
    lecteur.precharger([("trades", heure, "BTC")], etape="trades")     # verdict jamais relu (étape abandonnée)
    fichiers.update(_site())                                         # le site publie l'heure ensuite
    lecteur.precharger([("trades", heure + 1, "ETH")], etape="trades")
    t = lecteur.fichier("trades", heure, "BTC")
    assert t is not None and t.num_rows == 1


def test_le_fichier_temporaire_d_un_autre_ecrivain_ne_bloque_pas_l_ecriture(tmp_path):
    # n° 4 : deux écrivains du même fichier (bord d'heure, kPEPE/KPEPE sous Windows) ne partagent plus un « .tmp ».
    lecteur = _lecteur(tmp_path, FauxSite(_site()), lambda: T0 / 1000 + 30 * 86_400)
    heure = T0 // HEURE
    dossier, chemin, *_ = lecteur._emplacement("trades", heure, "BTC")
    chemin.with_suffix(".tmp").mkdir(parents=True)                   # le « .tmp » commun, pris par un autre
    t = lecteur.fichier("trades", heure, "BTC")
    assert t is not None and chemin.is_file()
    assert not [p for p in dossier.iterdir() if p.is_file() and p.name.endswith(".tmp")]


def test_le_prechargement_ne_garde_pas_en_memoire_les_fichiers_deja_ecrits(tmp_path, monkeypatch):
    """16/12/2026 13:10, mesuré : 70 s après le début de la tranche 93, le calcul est passé à 14,6 Go puis 18,9 Go et le
    garde l'a suspendu (même chose à 04:48 et 06:38, ce qui a figé le labo six heures). Chaque tâche du préchargement
    gardait son résultat (statut, OCTETS, TABLE décodée) jusqu'à la fin de l'étape : 2 270 fichiers horaires en mémoire
    à la fois. Seul le statut sert : `fichier` relit le cache. Il ne doit jamais y en avoir plus que de fils au travail."""
    import gc
    import weakref

    class Gros:
        pass

    vivants: list[weakref.ref] = []
    verrou = threading.Lock()

    def du_site(self, type_, heure, symbole):
        gros = Gros()
        with verrou:
            vivants.append(weakref.ref(gros))
        time.sleep(0.002)
        return "telecharge", gros, gros

    monkeypatch.setattr(LecteurTelechargements, "_du_site", du_site)
    lecteur = LecteurTelechargements(tmp_path, vaults={LEADER}, lire_chd=lambda _c: None, pause_s=0, paralleles=4)
    pics: list[int] = []
    monkeypatch.setattr(lecteur, "_dire", lambda *a, **k: pics.append(sum(r() is not None for r in vivants)))
    lecteur.precharger([("trades", T0 // 3_600_000 + h, f"C{n}") for h in range(5) for n in range(40)], etape="trades")
    gc.collect()
    assert len(vivants) == 200 and lecteur._prets and set(lecteur._prets.values()) == {"telecharge"}
    assert max(pics) <= 4 + 1, f"{max(pics)} résultats gardés en même temps pour 4 fils"
