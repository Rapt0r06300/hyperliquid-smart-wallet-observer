> Mesure historique remplacée. Le banc entraînait le substitut sur la note brute. Voir RESEARCH_CODEX_MULTI_CAMPAGNES_20261215_V2.json pour le calcul corrigé.

# Prédiction du cerveau sur une campagne historique

Mesure exploratoire réalisée le 15 décembre 2026, sur les 384 premières lignes du journal ci-dessous. Le SHA-256 porte sur le journal entier. Aucun résultat de marché ni aucune promotion de champion ne découle de ce banc.

- Journal : `runtime/codex_research/copy_vault_continuous_lab/67cb8a319cda3496032645e78943aa910885bfecf6f4d981f46b4bf87165ddc9/TRIALS.jsonl`
- SHA-256 : `b88f41a16b6234663a26089a4d51c40c7db932871d36f53f5fe0d473c3356e58`
- 96 essais d'apprentissage initial, puis trois blocs de 96. Notes normalisées sur le préfixe passé uniquement.
- 329 résultats mesurables, 55 absents. Trois blocs mesurables.
- Corrélation de rang moyenne du hasard -0,1850, des penchants additifs +0,0735 et du substitut gaussien +0,1032.
- Précision moyenne du meilleur quart du hasard 0,1121, des penchants 0,2864 et du substitut 0,1924.
- Temps observé du banc 0,157 s, avec une seule thread BLAS. Ce temps ne mesure pas un cycle complet.

Le classement dépend de la métrique. Trois blocs d'une même campagne ne suffisent pas pour conclure à une supériorité robuste. Ces notes sont des résultats d'exploration, pas une preuve de PnL OOS ou forward.

## Reproduction depuis la racine

Le journal doit être présent et son empreinte doit correspondre. Sous PowerShell, définir `OPENBLAS_NUM_THREADS=1` et `OMP_NUM_THREADS=1` avant de démarrer Python.

```python
import hashlib, json
from pathlib import Path
from tools import labo_banc_prediction as B, labo_cerveau as C

p = Path("runtime/codex_research/copy_vault_continuous_lab/67cb8a319cda3496032645e78943aa910885bfecf6f4d981f46b4bf87165ddc9/TRIALS.jsonl")
raw = p.read_bytes()
assert hashlib.sha256(raw).hexdigest() == "b88f41a16b6234663a26089a4d51c40c7db932871d36f53f5fe0d473c3356e58"
essais = [C.alleger(json.loads(ligne)) for ligne in raw.splitlines()[:384]]
domaines, _ = C.moteur_du_labo()
r = B.evaluer(essais, C.domaines_utiles(domaines), strates=C.strates(domaines), bloc=96, blocs_d_apprentissage=1)
for nom, mesure in r["methodes"].items():
    print(nom, mesure["rang_moyen"], mesure["meilleur_quart_juste"])
```
