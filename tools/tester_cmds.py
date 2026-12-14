#!/usr/bin/env python3
"""TESTER LES .cmd AVEC LOGS COMPLETS — tout est capture pour le debug.

Lance chaque lanceur .cmd du projet en capturant ABSOLUMENT TOUT (stdout + stderr
fusionnes, code de sortie, duree) dans un log dedie `runtime/logs/cmd/<nom>__<ts>.log`,
detecte les erreurs (grosses ET petites) et ecrit un sommaire `_SOMMAIRE.log`.

Non destructif par defaut : les .cmd dangereux (push GitHub, installation de noeud)
ne sont PAS lances automatiquement (categorie 'danger' -> note seulement). Les .cmd
longs (collecteur/labo/moteur) tournent avec un plafond de temps puis sont arretes
proprement.

Usage :
    python tools/tester_cmds.py --categorie sur     # rapides/surs (defaut)
    python tools/tester_cmds.py --categorie long    # collecteur/labo/moteur (30 min each)
    python tools/tester_cmds.py --categorie lourd   # preflight AlinaSync (~85 min, mesure)
    python tools/tester_cmds.py --categorie tous
    python tools/tester_cmds.py --seul SUIVI_COFFRE  # un seul par son nom
    python tools/tester_cmds.py --categorie long --minutes 5   # plafond court pour un smoke
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
LOGDIR = RACINE / "runtime" / "logs" / "cmd"

# Registre : nom, fichier .cmd, args, timeout_s, categorie ('sur'|'long'|'lourd'|'danger')
# 'long'  = service continu -> plafonne puis ARRET PROPRE DES COLLECTEURS.
# 'lourd' = travail fini mais tres long (heures) -> plafond ATTENDU, collecteurs
#           INTOUCHES, jamais dans la passe rapide. A lancer par l operateur.
REGISTRE: list[tuple[str, str, list[str], float, str]] = [
    ("SUIVI_COFFRE",          "SUIVI_COFFRE.cmd",                  [],            45,   "sur"),
    ("RAPPORT_COLLECTEURS",   "RAPPORT-COLLECTEURS.cmd",           [],           150,   "sur"),
    # 21/11/2026 -- L ENTREE RAPIDE HONNETE. En sortant Certificateur_data de `sur`
    # (voir juste dessous), la passe rapide tombait a 3 entrees et mon propre test
    # test_la_passe_rapide_reste_rapide refusait : "la regle ne couvre plus la passe".
    # Baisser ce seuil pour accommoder mon changement aurait affaibli une garde. Le
    # lanceur expose `--plan`, qui AFFICHE ce qui manque et s arrete : mesure du 21/11,
    # 2 secondes, exit=0, zero requete reseau. C est exactement ce que `sur` demande --
    # une commande qui doit se terminer, et qui se termine. Meme patron que
    # RATTRAPAGE_plan, et meme .cmd teste sous deux invocations comme ALINA_SYNC.
    ("Certificateur_plan",    "Certificateur Coffre Fort.cmd",     ["--plan"],    90,   "sur"),
    # 21/11/2026 -- MESURE. Cette entree etait classee `sur` avec 360 s et ressortait
    # "A VOIR" a chaque passe (exit=None, CRITIQUE=0 ERREUR=0 AVERT=0) : indistinguable
    # d une panne. Le verdict n y est pour rien -- le docstring de etat_du_resultat dit
    # exprès qu une commande `sur` DOIT se terminer, et c est la bonne regle. C est la
    # CLASSIFICATION qui etait fausse : `--data` certifie tout runtime/data, et au bout
    # des 360 s il etait a 44 coins sur 263 du seul rattrapage des bougies 1d (log
    # Certificateur_data__20261121T050018). A ce rythme les bougies seules demandent
    # ~35 min, plus la passe de scellement (mesuree a 44,3 Mo/s sur ~27 Go, soit ~10 min).
    # D ou `lourd` : plafond genereux, hors passe rapide, et surtout `lourd` ne TUE PAS
    # les collecteurs (contrairement a `long`) -- or ce travail lit runtime/data pendant
    # qu ils ecrivent. 5400 s laisse de la marge sans bloquer la batterie lourde 4 h.
    ("Certificateur_data",    "Certificateur Coffre Fort.cmd",     ["--data"],  5400,   "lourd"),
    # 20/11/2026 -- MESURE, PAS ESTIMATION. Cette entree etait classee `sur` avec
    # 900 s. Or `--preflight-only` emprunte TOUJOURS le mode EXACT_SHA_SCAN de
    # restore_alina : il verifie en SHA-256 chaque asset present
    # localement, soit 21 407 assets sur 520 releases. Debit mesure apres le chemin
    # rapide : 2,66 asset/s sur une fenetre de 1 000 assets, soit ~117 MINUTES
    # (7 020 s) -- concordant avec un passage reel reste 82 min dans cette boucle sans
    # produire une seule ligne. Un plafond de 900 s la tuait donc A CHAQUE PASSE, et
    # son echec se lisait comme une panne. Le plafond retenu est ~2x le pire cas
    # MESURE : une garde calibree au ras de la mesure n a pas de marge du tout.
    # Elle ne pouvait pas non plus passer en `long` : cette categorie ARRETE LES
    # COLLECTEURS apres le test, ce qui couperait une collecte en cours pour un
    # travail qui n a rien d un service. D ou `lourd`.
    ("ALINA_SYNC_preflight",  "ALINA_SYNC_COMPLETE.cmd", ["--preflight-only"], 14400,  "lourd"),
    # 13/12/2026 — double-clic de LANCER_COLLECTEURS = TÉLÉCHARGER (TELECHARGER_DONNEES.cmd, réseau + écritures) :
    # `danger`, jamais lancé par le harnais. La collecte en direct se teste avec `--direct`, comme avant.
    ("COLLECTEUR",            "LANCER_COLLECTEURS_COPY_VAULT.cmd", ["--direct"], 1800,  "long"),
    ("COLLECTEUR_telecharge", "LANCER_COLLECTEURS_COPY_VAULT.cmd", [],             0,   "danger"),
    ("LABO",                  "LANCER_LAB_QUANT_COPY_VAULT.cmd",   ["once"],    1800,   "long"),
    ("MOTEUR_HYPERSMART",     "LANCER_HYPERSMART.cmd",             [],          1800,   "long"),
    # 16/11/2026 — ajoutes : ils existaient a la racine sans etre testes par personne.
    # RATTRAPAGE en `--plan` est strictement sur : il mesure et affiche, zero requete reseau.
    # 1/12/2026 : RATTRAPAGE.cmd est fusionne dans le Certificateur (simple renvoi) ; `--plan` y reste sur :
    # le Certificateur sort apres le plan, avant tout scellement.
    ("RATTRAPAGE_plan",       "RATTRAPAGE.cmd",                    ["--plan"],    240,   "sur"),
    # Nom historique : alias d'aide du certificat manuel. Le test ne lance jamais le scellage.
    ("CERTIFIER_EN_CONTINU",  "CERTIFIER_EN_CONTINU.cmd",          ["--help"],   120,   "sur"),
    # 22/11/2026 — ETA_COLLECTE rafraichit SANS FIN par defaut (c'est tout son interet : un ETA
    # vivant qui RECULE si le debit faiblit). Le tester tel quel bloquerait le harnais jusqu'au
    # delai ; `--une-fois` rend une mesure puis sort, et le lanceur transmet bien `%*`. Lecture
    # seule, zero requete reseau, aucun collecteur touche : categorie `sur`.
    ("ETA_COLLECTE_une_fois", "ETA_COLLECTE.cmd",                  ["--une-fois"], 240,  "sur"),
    # 9/12/2026 — TABLEAU-DU-LABO réécrit sa page SANS FIN et ouvre le navigateur ; `--boucle 0 --ne-pas-ouvrir`
    # (transmis par `%*` APRÈS les options du lanceur) écrit la page une fois et sort. Lecture seule : `sur`.
    ("TABLEAU_DU_LABO_une_fois", "TABLEAU-DU-LABO.cmd",           ["--boucle", "0", "--ne-pas-ouvrir"], 120, "sur"),
    # 23/11/2026 — COFFRE_DONNEES_EXTERNES telecharge (reseau) et verse au coffre : jamais en passe rapide.
    # `--plan` lit les manifestes et affiche le reste a faire, SANS reseau ni ecriture (verrouille par
    # tests/test_coffre_donnees_externes.py::test_le_plan_n_ecrit_rien) : categorie `sur`.
    ("COFFRE_EXTERNE_plan",   "COFFRE_DONNEES_EXTERNES.cmd",       ["--plan"],    90,   "sur"),
    # 5/12/2026 — sans argument, COFFRE_DONNEES_EXTERNES renvoie vers le Certificateur (« lancé via le certificateur ») :
    # c'est une passe COMPLÈTE, qui peut durer des heures et publie le code : `danger`, jamais lancée par le harnais.
    ("COFFRE_EXTERNE",        "COFFRE_DONNEES_EXTERNES.cmd",       [],             0,   "danger"),
    # 30/11/2026 — TELECHARGER_TOUT_CRYPTOHFTDATA : `--plan --hors-ligne` relit le catalogue enregistre, sans reseau, sans
    # cle, sans rien telecharger : `sur`. Le telechargement lui-meme (cle de Florent, des centaines de Go) : `danger`.
    ("CRYPTOHFTDATA_plan",    "TELECHARGER_TOUT_CRYPTOHFTDATA.cmd", ["--plan", "--hors-ligne"], 120, "sur"),
    ("CRYPTOHFTDATA",         "TELECHARGER_TOUT_CRYPTOHFTDATA.cmd", [],          0,   "danger"),
    # 13/12/2026 — TELECHARGER_DONNEES (télécharger au lieu de collecter) : `--help` affiche l'aide et rend la main, sans
    # réseau ni écriture : `sur`. Le téléchargement lui-même (des dizaines de Go, puis admission au coffre) : `danger`,
    # jamais lancé par le harnais ; il se valide par un vrai double-clic.
    ("TELECHARGER_aide",      "TELECHARGER_DONNEES.cmd",           ["--help"],    30,   "sur"),
    ("TELECHARGER",           "TELECHARGER_DONNEES.cmd",           [],             0,   "danger"),
    # 26/11/2026 — OPTIMISE : `--plan` fait les controles et affiche le plan, RIEN n est lance : `sur`.
    # Le passage complet pousse sur GitHub (effet externe) : `danger`, jamais en auto.
    # RETIRE : OPTIMISE.cmd mis a la corbeille par Florent le 26/11/2026 a 22:07 (« laisse tomber ») ; tools/optimise.py garde, non branche.
    # ("OPTIMISE_plan",         "OPTIMISE.cmd",                      ["--plan"],    120,   "sur"),
    # ("OPTIMISE",              "OPTIMISE.cmd",                      [],             0,   "danger"),
    # Dangereux : effets externes -> jamais en auto.
    ("POUSSER_GITHUB",        "POUSSER-GITHUB.cmd",          [],             0,   "danger"),
    ("Installer_Noeud_HL",    "Installer Noeud HL.cmd",            [],             0,   "danger"),
    ("Noeud_HL",              "Noeud-HL.cmd",                      [],             0,   "danger"),
]

# Env : NO_PAUSE (pas de blocage) + MAX verbosite pour faire remonter un max d'erreurs.
ENV_NO_PAUSE = {
    # CV_NO_OPEN : LE BLOCAGE DE 60 MINUTES (20/11/2026). `RAPPORT-COLLECTEURS.cmd` finit en
    # 19 s puis fait `start "" notepad ...` sur ses deux rapports -- et il garde CORRECTEMENT
    # ces ouvertures derriere `CV_NO_OPEN`. C est le harnais qui ne posait pas la variable.
    # Notepad herite alors du tuyau de sortie et ne le ferme JAMAIS : le lecteur attend un EOF
    # qui n arrive pas, et la passe sure restait bloquee la, apres deux lanceurs sur douze,
    # pendant une heure, en ouvrant des fenetres sur le bureau de l operateur. Un lanceur sain
    # rendu intestable par l outil cense le tester.
    "CV_NO_OPEN": "1",
    "CV_NO_PAUSE": "1", "HYPERSMART_PUSH_NO_PAUSE": "1",
    # 4/12/2026 : le Certificateur publie le code puis lance AlinaSync (étape 1bis). Le harnais lance vraiment
    # « Certificateur Coffre Fort.cmd --data » : il ne doit JAMAIS publier (POUSSER_GITHUB est rangé « danger »).
    "CV_SANS_PUBLICATION": "1",
    "ALINA_QUANT_NO_PAUSE": "1", "HYPERSMART_NO_PAUSE": "1",
    "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8",
    "PYTHONWARNINGS": "always",   # montre TOUS les warnings python (Deprecation incluses)
    "PYTHONFAULTHANDLER": "1",    # dump sur crash natif
    "ALINA_DEBUG": "1", "ALINA_VERBOSE": "1", "CV_VERBOSE": "1",  # si les outils les respectent
}

#: Une ligne qui s annonce elle-meme comme un AVERTISSEMENT Python.
#:
#: 20/11/2026 — le certificateur ressortait « CRITIQUE=1 » pour cette seule ligne :
#:
#:     ResourceWarning: Enable tracemalloc to get the object allocation traceback
#:
#: Le mot `traceback` y apparait dans un CONSEIL, pas dans une trace. C est le troisieme
#: faux positif de la meme famille en un jour (apres « 0 refus » et le champ `operation`
#: nomme « ...critical-files... ») : le detecteur lisait du TEXTE D AIDE comme un
#: diagnostic. La regle est principielle plutot que par mot-clef — `XxxWarning: ` est la
#: facon dont Python declare un avertissement — et elle s applique AVANT les motifs, sans
#: quoi CRITIQUE, qui vient en premier, gagnerait toujours.
#:
#: ⚠ Elle ne masque RIEN : la ligne reste comptee, en AVERT. Un vrai
#: « Traceback (most recent call last): » ne porte aucun `Warning: ` et reste CRITIQUE.
_AVERTISSEMENT_PYTHON = re.compile(r'\b\w*Warning: ')

#: Une ligne de journal de lanceur qui declare sa propre reussite. Les deux champs sont
#: exiges ENSEMBLE : un `status="SUCCESS"` seul pourrait accompagner un code de sortie non nul,
#: et ce desaccord-la doit rester visible plutot que d etre masque.
_SUCCES_DECLARE = re.compile(r'status="SUCCESS"(?=.*exit_code="0")', re.I)

# Motifs d'erreur AGRESSIFS (on veut le MAX : grosses ET petites). 1re categorie qui matche gagne.
MOTIFS = [
    ("CRITIQUE", re.compile(
        r"traceback|most recent call last|CRITICAL|FATAL|unhandled|segfault|core dump|panic|"
        r"n['’]est pas reconnu|is not recognized|ModuleNotFound|ImportError|SyntaxError|"
        r"NameError|AttributeError|KeyError|TypeError|ValueError|IndexError|RuntimeError|"
        r"ZeroDivision|RecursionError|MemoryError|OSError|WinError|\berrno\b|"
        # UN COMPTEUR A ZERO EST UNE BONNE NOUVELLE (20/11/2026). `\brefus` classait
        # « [candles] 1d termine : 157 bougies | 0 refus encaisse(s) » en CRITIQUE : un
        # message de REUSSITE, et c est l ABSENCE de refus qui le declenchait. SUIVI_COFFRE
        # ressortait ainsi avec « CRITIQUE=5 » en sortant en code 0 -- un outil de
        # surveillance qui crie au loup apprend a l operateur a l ignorer. Les deux
        # lookbehinds sont de largeur fixe (zero + espace, puis « aucun ») donc « 10 refus »
        # et « 150 refus » restent attrapes : on ne remplace pas un faux positif par un
        # faux negatif, qui serait bien pire. Verifie dans les DEUX sens par
        # `tests/test_tester_cmds_motifs.py`.
        r"ALINA_\w*FAIL|\bNO_GO\b|(?<!\b0 )(?<!aucun )\brefus|\bassert(ion)?\b", re.I)),
    ("ERREUR", re.compile(
        r"\bERRE?URS?\b|\bERRORS?\b|\bFAIL(ED|URE|S)?\b|\bexception\b|"
        r"returncode=[1-9]|exit code [1-9]|non[- ]?zero exit|"
        r"\[ERREUR\]|\[X\]|\[KO\]|\[NO_GO\]|\bimpossible\b|echou|échou|introuvable|manquant|"
        r"cannot |can['’]t |could ?n['’]?o?t |no such |not found|denied|refused|"
        r"unauthorized|forbidden|timed out|\bexpired\b|expir[eé]e?\b|corrupt|"
        r"\binvalid\b|\binvalide\b|HTTP[\s/]*(error[\s/]*)?[45]\d\d|\bstatus[\s=:]+[45]\d\d|"
        r"JSONDecode|malformed|\brejected\b|\brejet[eé]|\baborted?\b", re.I)),
    ("AVERT", re.compile(
        r"\bWARN(ING)?\b|\bAVERT|deprecat|\bfallback\b|degraded|\bstale\b|"
        r"\[INFO\].*(absent|manquant)", re.I)),
]


def _tri_partage():
    """Le tri de `rapport_collecteurs`, IMPORTE — pas recopie.

    16/11/2026 — LE VERDICT DU HARNAIS ETAIT ILLISIBLE. Les cinq lanceurs de la passe sure
    ressortaient « A VOIR » avec 5 a 12 lignes CRITIQUE chacun, et aucune n'etait reelle :

    * `[candles] 1d termine : ... | 0 refus encaisse(s)` -> attrape par le motif `refus` ;
    * `log_schema="3" ... operation="python-version-dependencies-critical"` -> par `CRITICAL`,
      alors que la ligne porte `status="SUCCESS"` et date du 12/11 ;
    * les rapports qui PARLENT d'erreurs (RAPPORT-COLLECTEURS imprime le journal d'erreurs) ->
      comptes comme erreurs du lanceur lui-meme.

    Cinq lanceurs « A VOIR » dont zero en panne, c'est un verdict qu'on cesse de lire. Le meme mal
    a ete corrige le matin meme dans `rapport_collecteurs` ; on importe sa regle au lieu d'en
    entretenir une seconde, pour qu'elles ne puissent pas diverger.
    """
    import importlib.util

    try:
        spec = importlib.util.spec_from_file_location(
            "rapport_pour_tri", RACINE / "tools" / "rapport_collecteurs.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.classer
    except Exception:                      # noqa: BLE001 — le harnais ne doit jamais planter
        return None


_CLASSER = _tri_partage()


def scanner(texte: str) -> tuple[dict[str, int], dict[str, list[str]]]:
    comptes = {k: 0 for k, _ in MOTIFS}
    lignes: dict[str, list[str]] = {k: [] for k, _ in MOTIFS}
    for ln in texte.splitlines():
        # Filtre partage : bruit attendu, compteurs a zero, lignes de succes, routine WS.
        if _CLASSER is not None and _CLASSER(ln) is None:
            continue
        if _AVERTISSEMENT_PYTHON.search(ln):
            comptes["AVERT"] += 1
            if len(lignes["AVERT"]) < 40:
                lignes["AVERT"].append(ln.rstrip())
            continue
        for k, rx in MOTIFS:
            if rx.search(ln):
                comptes[k] += 1
                if len(lignes[k]) < 40:
                    lignes[k].append(ln.rstrip())
                break
    return comptes, lignes


def empreinte_logs_projet() -> dict[str, int]:
    """La TAILLE de chaque log du projet AVANT le run.

    LE DEFAUT MESURE (20/11/2026). `scanner_logs_projet` filtrait les FICHIERS par
    date de modification, puis lisait 600 Ko de QUEUE de chacun. Un journal
    append-only comme `runtime/logs/launchers/ALINA_SYNC_COMPLETE.log` suffisait donc
    a rejouer TOUT son passe des qu une seule ligne y etait ajoutee : un passage du
    preflight a rapporte **128 erreurs**, datees du 14/11, 16/11, 19/11 et du matin du
    20/11 -- c est-a-dire les refus deja connus et deja expliques. Le compte ne pouvait
    que croitre, a jamais, et un controle qui crie au loup apprend a l operateur a
    l ignorer. On ne lira desormais que les octets AJOUTES pendant le run.
    """
    base = RACINE / "runtime" / "logs"
    tailles: dict[str, int] = {}
    if not base.exists():
        return tailles
    try:
        fichiers = list(base.rglob("*.log"))
    except OSError:
        return tailles
    for chemin in fichiers:
        try:
            tailles[str(chemin.resolve())] = chemin.stat().st_size
        except OSError:
            continue
    return tailles


def scanner_logs_projet(depuis_ts: float, *, max_par_fichier: int = 60,
                        tail_octets: int = 600_000,
                        tailles_avant: dict[str, int] | None = None):
    """Scanne runtime/logs/*.log MODIFIES pendant le run pour un MAX d'erreurs.

    C'est la que vivent les vraies erreurs des collecteurs (pas dans le stdout).
    Lit la fin de chaque log (tail) pour rester rapide. Renvoie (trouve, comptes).
    """
    base = RACINE / "runtime" / "logs"
    trouve: dict[str, list[str]] = {}
    comptes = {k: 0 for k, _ in MOTIFS}
    if not base.exists():
        return trouve, comptes
    try:
        fichiers = list(base.rglob("*.log"))
    except OSError:
        return trouve, comptes
    propre_dir = (base / "cmd").resolve()
    # Rapports DERIVES : ils reformatent/consolident deja des lignes d'autres logs
    # (double comptage + bruit). On scanne les logs BRUTS, pas les rapports.
    derives = {"rapport_collecteurs.log"}
    for p in fichiers:
        try:
            if propre_dir in p.resolve().parents:   # ne pas scanner NOS propres logs (auto-reference)
                continue
            if p.name in derives:
                continue
            st = p.stat()
        except OSError:
            continue
        if st.st_mtime < depuis_ts - 2:   # modifie pendant ce run seulement
            continue
        # Seuls les octets AJOUTES pendant le run. Un fichier absent de l empreinte a
        # ete CREE pendant le run : tout son contenu est neuf, donc on part de 0.
        depart = 0
        if tailles_avant is not None:
            try:
                depart = int(tailles_avant.get(str(p.resolve()), 0))
            except OSError:
                depart = 0
            if st.st_size <= depart:
                continue                      # rien n a ete ajoute
        else:
            depart = max(0, st.st_size - tail_octets)
        # Plafond de lecture conserve : un ajout enorme ne doit pas tout charger.
        depart = max(depart, st.st_size - tail_octets)
        try:
            with p.open("rb") as fh:
                fh.seek(depart)
                data = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        lignes: list[str] = []
        for ln in data.splitlines():
            # UNE REUSSITE DECLAREE N EST PAS UNE PANNE (20/11/2026). Le schema des lanceurs
            # porte son verdict en clair : `status="SUCCESS"` avec `exit_code="0"`. Son champ
            # `operation` contient des NOMS de controles -- « ...critical-files-watchdog... » --
            # et le classifieur lisait cette ETIQUETTE comme un message d erreur. Mesure :
            # SUIVI_COFFRE annoncait « CRITIQUE=5 » en sortant en code 0.
            #
            # ⚠ POURQUOI PAS LE FILTRE PARTAGE `_CLASSER` ICI : il vient de
            # `rapport_collecteurs` et rend `None` pour tout ce qu il NE CONNAIT PAS comme
            # evenement de collecteur. Essaye le 20/11 : il avalait `ALINA_SYNC_FAIL`, LA
            # panne qui bloquait la synchronisation ce jour-la. « Inoffensif » et « je n ai
            # pas su lire » ne se confondent pas, et un faux negatif sur une vraie panne est
            # bien pire que le faux positif qu on corrige. Regle ETROITE, donc, et explicite.
            if _SUCCES_DECLARE.search(ln):
                continue
            if _AVERTISSEMENT_PYTHON.search(ln):
                comptes["AVERT"] += 1
                if len(lignes) < max_par_fichier:
                    lignes.append(f"[AVERT] {ln.strip()[:220]}")
                continue
            for k, rx in MOTIFS:
                if rx.search(ln):
                    comptes[k] += 1
                    if len(lignes) < max_par_fichier:
                        lignes.append(f"[{k}] {ln.strip()[:220]}")
                    break
        if lignes:
            try:
                nom = str(p.relative_to(RACINE))
            except ValueError:
                nom = str(p)
            trouve[nom] = lignes
    return trouve, comptes


def _arreter_collecteurs_propre() -> str:
    """Arrete proprement les collecteurs via le helper de l'ecran temps reel."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "aff", str(RACINE / "tools" / "affichage_temps_reel.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        tues = m._arreter_collecteurs(RACINE)
        return f"arret propre : {len(tues)} process tue(s)"
    except Exception as e:  # noqa
        return f"arret propre ECHEC : {e!r}"


def plafond_attendu(categorie: str) -> bool:
    """Categories dont le plafond est le DENOUEMENT PREVU, non un echec."""
    return categorie in ("long", "lourd")


def doit_arreter_les_collecteurs(categorie: str) -> bool:
    """EFFET DESTRUCTIF : cet arret TUE les collecteurs en cours.

    Reserve aux services continus, qu on ne peut pas laisser tourner apres leur
    test. Un travail `lourd` n est PAS un service : lui appliquer cet arret
    couperait une collecte de donnees irremplacable pour un simple test de lanceur.
    """
    return categorie == "long"


def etat_du_resultat(resultat: dict) -> str:
    """OK / PLAFOND / A VOIR -- et surtout : ne JAMAIS confondre les deux derniers.

    LE DEFAUT (20/11/2026). Le verdict etait `code in (0, "SKIP")`, or un timeout rend
    `code = None`. Les quatre entrees de categorie `long` sont PLAFONNEES PAR CONCEPTION
    ("plafonne puis arret propre") : elles ressortaient donc toutes "A VOIR" a chaque passe,
    exactement comme une vraie panne. Un outil de surveillance qui crie au loup sur le
    comportement attendu apprend a l operateur a ignorer ses alertes -- c est pire que pas
    d outil, et c est la troisieme fois que ce projet se fait avoir par la meme famille.

    CE QUI RESTE INTACT. Un plafond n excuse rien d autre : une seule ligne CRITIQUE suffit a
    rendre "A VOIR", et un plafond atteint par une commande de categorie `sur` reste "A VOIR"
    -- une commande dite sure DOIT se terminer. "PLAFOND" n est pas "OK" non plus : l etat est
    distinct, donc l operateur voit que le travail a ete coupe, jamais qu il a abouti.
    """
    critiques = int(resultat["comptes"]["CRITIQUE"])
    if critiques == 0 and resultat["code"] in (0, "SKIP"):
        return "OK"
    if critiques == 0 and resultat.get("tue") and plafond_attendu(
            str(resultat.get("categorie") or "")):
        return "PLAFOND"
    return "A VOIR"


def tester_un(nom: str, fichier: str, args: list[str], timeout: float, categorie: str) -> dict:
    LOGDIR.mkdir(parents=True, exist_ok=True)
    # Empreinte AVANT tout lancement : la reference de << ce qui est neuf >>.
    tailles_avant = empreinte_logs_projet()
    ts = time.strftime("%Y%m%dT%H%M%S")
    log = LOGDIR / f"{nom}__{ts}.log"
    cible = RACINE / fichier
    env = {**os.environ, **ENV_NO_PAUSE}

    entete = [
        "=" * 70, f"  TEST .cmd : {nom}", "=" * 70,
        f"fichier    : {cible}", f"existe     : {cible.exists()}",
        f"args       : {args}", f"categorie  : {categorie}",
        f"timeout    : {int(timeout)}s", f"debut      : {ts}", "=" * 70, "",
    ]

    if categorie == "danger":
        corps = (f"[NON LANCE] '{nom}' a des effets externes (push GitHub / installation / noeud).\n"
                 f"Il n'est jamais execute automatiquement. Lance-le manuellement, ou demande\n"
                 f"explicitement son mode sur, pour generer son log complet.\n")
        log.write_text("\n".join(entete) + corps, encoding="utf-8")
        return {"nom": nom, "log": log, "code": "SKIP", "tue": False, "duree": 0.0,
                "comptes": {"CRITIQUE": 0, "ERREUR": 0, "AVERT": 0}, "categorie": categorie}

    if not cible.exists():
        log.write_text("\n".join(entete) + f"[INTROUVABLE] {cible}\n", encoding="utf-8")
        return {"nom": nom, "log": log, "code": "ABSENT", "tue": False, "duree": 0.0,
                "comptes": {"CRITIQUE": 1, "ERREUR": 0, "AVERT": 0}, "categorie": categorie}

    buf: list[str] = []
    code = None
    tue = False
    t0 = time.time()

    def _lire(pipe) -> None:
        # Lecture CONTINUE : capture tout, meme si le process est tue (sortie non perdue).
        try:
            for ligne in iter(pipe.readline, ""):
                buf.append(ligne)
        except (OSError, ValueError):
            pass

    try:
        comspec = os.environ.get("COMSPEC", "cmd.exe")
        # cmd /c + chemin en element de liste : list2cmdline quote correctement
        # le chemin (avec espaces) pour CreateProcess, qui ne lance pas un .cmd seul.
        p = subprocess.Popen([comspec, "/c", str(cible), *args], cwd=str(RACINE), env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace")
        th = threading.Thread(target=_lire, args=(p.stdout,), daemon=True)
        th.start()
        try:
            # On attend la FIN DU PROCESS principal, pas l'EOF du tube : une fenetre
            # GUI detachee (notepad, SUIVI) qui herite du tube ne doit pas nous bloquer.
            p.wait(timeout=timeout)
            code = p.returncode
        except subprocess.TimeoutExpired:
            tue = True
            code = None
        # Kill arbre dans tous les cas : libere les fenetres GUI detachees qui tiennent
        # le tube, et stoppe un service encore vivant (categorie long).
        try:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                           capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
        th.join(timeout=8)
        try:
            p.stdout.close()
        except OSError:
            pass
    except OSError as e:
        buf.append(f"[LANCEMENT IMPOSSIBLE] {e!r}")
    sortie = "".join(buf)
    dt = time.time() - t0

    note_arret = ""
    if doit_arreter_les_collecteurs(categorie):
        note_arret = _arreter_collecteurs_propre()

    comptes_out, lignes_out = scanner(sortie)
    logs_proj, comptes_proj = scanner_logs_projet(t0, tailles_avant=tailles_avant)
    comptes = {k: comptes_out[k] + comptes_proj[k] for k in comptes_out}
    pied = ["", "=" * 70,
            f"fin        : exit={code}{'  (PLAFOND TEMPS -> arret)' if tue else ''}",
            f"duree      : {dt:.0f}s",
            f"erreurs TOTAL : CRITIQUE={comptes['CRITIQUE']}  ERREUR={comptes['ERREUR']}  AVERT={comptes['AVERT']}",
            f"  detail : stdout(C={comptes_out['CRITIQUE']} E={comptes_out['ERREUR']} A={comptes_out['AVERT']})"
            f"  logs-projet(C={comptes_proj['CRITIQUE']} E={comptes_proj['ERREUR']} A={comptes_proj['AVERT']})"]
    if note_arret:
        pied.append(f"arret      : {note_arret}")
    pied.append("=" * 70)
    for k, _ in MOTIFS:
        if lignes_out[k]:
            pied.append(f"\n----- STDOUT / {k} ({comptes_out[k]}) -----")
            pied.extend("  " + x for x in lignes_out[k])
    if logs_proj:
        pied.append("\n" + "#" * 70)
        pied.append("# ERREURS DANS LES LOGS DU PROJET (fichiers touches pendant ce run)")
        pied.append("#" * 70)
        for fich, lns in sorted(logs_proj.items()):
            pied.append(f"\n--- {fich} ({len(lns)}) ---")
            pied.extend("  " + x for x in lns)
    log.write_text("\n".join(entete) + sortie + "\n".join(pied) + "\n", encoding="utf-8")
    return {"nom": nom, "log": log, "code": code, "tue": tue, "duree": dt,
            "comptes": comptes, "categorie": categorie}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--categorie", default="sur", choices=["sur", "long", "lourd", "danger", "tous"])
    ap.add_argument("--seul", default=None, help="tester un seul .cmd par son nom de registre")
    ap.add_argument("--minutes", type=float, default=None, help="plafond temps (minutes) pour cette passe")
    a = ap.parse_args(argv)

    LOGDIR.mkdir(parents=True, exist_ok=True)
    choix = [r for r in REGISTRE
             if (a.seul and r[0] == a.seul) or
                (not a.seul and (a.categorie == "tous" or r[4] == a.categorie))]
    if not choix:
        print(f"Aucun .cmd ne correspond (seul={a.seul}, categorie={a.categorie}).", flush=True)
        return 2

    print(f"Logs complets -> {LOGDIR}", flush=True)
    resultats = []
    for nom, fichier, args, timeout, cat in choix:
        if a.minutes is not None and cat != "danger":
            timeout = a.minutes * 60
        print(f"\n>>> {nom} ({cat})  [timeout {int(timeout)}s]", flush=True)
        r = tester_un(nom, fichier, args, timeout, cat)
        c = r["comptes"]
        print(f"    exit={r['code']}  duree={r['duree']:.0f}s  "
              f"CRITIQUE={c['CRITIQUE']} ERREUR={c['ERREUR']} AVERT={c['AVERT']}", flush=True)
        print(f"    log: {r['log']}", flush=True)
        resultats.append(r)

    # Sommaire
    somm = LOGDIR / "_SOMMAIRE.log"
    lignes = [f"SOMMAIRE DES TESTS .cmd — {time.strftime('%Y-%m-%d %H:%M:%S')}", "=" * 70]
    for r in resultats:
        c = r["comptes"]
        etat = etat_du_resultat(r)
        lignes.append(f"[{etat:7}] {r['nom']:22} exit={str(r['code']):6} "
                      f"dur={r['duree']:5.0f}s  CRIT={c['CRITIQUE']} ERR={c['ERREUR']} AVERT={c['AVERT']}"
                      f"  -> {r['log'].name}")
    with somm.open("a", encoding="utf-8") as fh:  # append : on garde l'historique
        fh.write("\n".join(lignes) + "\n\n")
    print("\n" + "\n".join(lignes), flush=True)
    print(f"\nSommaire: {somm}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
