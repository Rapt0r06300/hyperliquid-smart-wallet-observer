"""Reprise d'une archive .gz : toutes les longueurs connues hachées en UNE lecture (7/12/2026).

Mesuré pendant la passe du 7/12 : la fin du scellement = des centaines de rotations bbo_tape (~75 Mo) à ~15-20 s
chacune, en « VÉRIFICATION PRÉFIXE » : jusqu'à 8 longueurs de début connues étaient essayées l'une après l'autre,
chacune en décompressant le fichier depuis le début. Une seule lecture suffit : l'empreinte est notée au passage de
chaque longueur. Même réponse, par construction (Florent : « ultra rapide sans casser les données »).
"""
from __future__ import annotations

import gzip
import hashlib
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
for _p in (RACINE / "src", RACINE / "tools"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sceller_coffre_local as S  # noqa: E402


def _archive(dossier: Path, contenu: bytes) -> Path:
    p = dossier / "bbo_tape_1796551350919925200.jsonl.gz"
    p.write_bytes(gzip.compress(contenu))
    return p


def _etat(longueurs_et_sha: list[tuple[int, str]]) -> dict:
    return {f"runtime/data/bbo_shards_archive/bbo_tape_17960000000000000{i:02d}.jsonl.gz":
            {"prefixe_octets": n, "prefixe_sha256": sha, "certif_version": 1, "sha256": "x"}
            for i, (n, sha) in enumerate(longueurs_et_sha)}


def _ouvertures(monkeypatch) -> list[str]:
    vues: list[str] = []
    vraie = S.ouvrir_lecture

    def compter(chemin, *a, **k):
        vues.append(str(chemin))
        return vraie(chemin, *a, **k)

    monkeypatch.setattr(S, "ouvrir_lecture", compter)
    return vues


def test_huit_longueurs_connues_une_seule_lecture_et_la_meme_reponse(tmp_path: Path, monkeypatch) -> None:
    contenu = b"".join(b'{"ligne": %d}\n' % i for i in range(20_000))
    source = _archive(tmp_path, contenu)
    bon = 150_000
    autres = [(n, hashlib.sha256(b"autre" + bytes(n % 7)).hexdigest()) for n in (149_000, 151_000, 148_000,
                                                                                   152_000, 147_000, 153_000, 146_000)]
    etat = _etat([(bon, hashlib.sha256(contenu[:bon]).hexdigest()), *autres])
    vues = _ouvertures(monkeypatch)
    assert S._reprise_append_only(source, None, etat) == bon, "la longueur déjà scellée est reconnue"
    assert len(vues) == 1, f"{len(vues)} lectures du fichier : une seule suffit"


def test_aucune_longueur_reconnue_rend_zero_et_une_longueur_trop_grande_est_ignoree(tmp_path: Path, monkeypatch) -> None:
    contenu = b"".join(b'{"ligne": %d}\n' % i for i in range(5_000))
    source = _archive(tmp_path, contenu)
    trop_long = len(contenu) + 10
    etat = _etat([(1_000, "0" * 64), (2_000, "1" * 64), (trop_long, "2" * 64)])
    vues = _ouvertures(monkeypatch)
    assert S._reprise_append_only(source, None, etat) == 0, "rien de reconnu : tout est rescellé, jamais sauté"
    assert len(vues) <= 1
    etat_juste = _etat([(1_000, "0" * 64), (len(contenu), hashlib.sha256(contenu).hexdigest())])
    assert S._reprise_append_only(source, None, etat_juste) == len(contenu), "l'archive entière déjà scellée"


def test_la_periode_d_une_archive_est_la_meme_qu_avec_la_lecture_standard(tmp_path: Path) -> None:
    """7/12/2026 : la période d'une rotation se lit sur TOUTES ses lignes (jamais supposée) ; avec la lecture JSON
    standard, 3,0 s pour une rotation de 17 Mo, 1,5 s avec le lecteur rapide. Mêmes lignes acceptées (une ligne que le
    lecteur rapide refuse, comme un entier géant, est relue par la lecture standard), même période."""
    import json

    lignes = [json.dumps({"ts_ex": 1_796_000_000_000 + i, "coin": "BTC"}) for i in range(1000)]
    lignes += ['{"ts_ex": 100000000000000000000, "coin": "ETH"}', "pas du json", '{"coin": "SOL"}']
    source = tmp_path / "bbo_tape_1796551350919925200.jsonl.gz"
    source.write_bytes(gzip.compress(("\n".join(lignes) + "\n").encode()))

    def reference() -> tuple[int | None, int | None]:
        debut = fin = None
        for brut in S._lire_lignes(source):
            try:
                t = S._horodatage_large(json.loads(brut), "bbo")
            except (ValueError, TypeError, AttributeError, KeyError):
                continue
            if t is None:
                continue
            while t > 10 ** 13:
                t //= 1000
            debut = t if debut is None else min(debut, t)
            fin = t if fin is None else max(fin, t)
        return debut, fin

    assert S._periode_des_lignes(source, "bbo") == reference()


def test_le_scelleur_publie_l_etape_des_ticks_dans_le_suivi(tmp_path: Path, monkeypatch) -> None:
    """7/12/2026 : l'étape 3/3 écrit son avancement dans SUIVI_COFFRE.json (lu par l'écran de suivi)."""
    import json

    import verifier_store_ticks

    vus: list[dict] = []

    def faux(root, *, budget_s, progression=None, **_k):
        if progression is not None:
            progression({"ticks_dossiers_faits": 5, "ticks_dossiers_connus": 9, "ticks_controles": 7,
                         "ticks_anomalies": 0, "ticks_dossier": "x/y/z"})
            vus.append(json.loads((tmp_path / S.STATUT_RELPATH).read_text(encoding="utf-8")))
        return {"present": False}

    monkeypatch.setattr(verifier_store_ticks, "verifier_store", faux)
    S._verifier_magasin_ticks(tmp_path, tmp_path / "runtime" / "coffre_certifie", 604800, None)
    assert len(vus) == 1, "la vérification des ticks reçoit de quoi publier son avancement"
    assert vus[0]["stage"] == "VERIFICATION_TICKS" and vus[0]["ticks_dossiers_faits"] == 5
    assert vus[0]["active"] is True and vus[0]["termine"] is False
