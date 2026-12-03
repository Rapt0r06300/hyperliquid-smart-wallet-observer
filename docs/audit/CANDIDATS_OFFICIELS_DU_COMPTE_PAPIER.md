# Candidats officiels du compte PAPER de 100 USD

**Décision de Florent, le 2/12/2026 à 11:44** — à la question « le portage couvert et le dépôt dans HLP entrent-ils dans
le périmètre, toujours sur papier et sans aucun ordre réel ? », réponse : **« Portage et HLP »**.

## Ce que la décision change

- Le **portage couvert** et le **dépôt dans HLP** deviennent des candidats officiels du compte PAPER de 100 USD.
- Un candidat n'est **promu** « stratégie du compte PAPER » que lorsque son critère en avant, écrit d'avance, est atteint.
- **Copy-Vault continue en recherche.**

## Ce qu'elle ne change pas

- Aucun ordre réel, aucune clé, aucune signature : tout reste PAPER, en lecture seule.
- Le périmètre du MOTEUR du labo reste Copy-Vault seul (`simulation/economic_objective.py` : `CANONICAL_FAMILIES = ("copy_vault",)`, gardé par `tests/test_copy_vault_normative_scope.py`). Aucun ancien pipeline de portage n'est réactivé.
- Les critères en avant ne sont ni assouplis ni avancés.

## Les deux candidats

| | Portage couvert (règle gelée) | Dépôt dans HLP |
|---|---|---|
| Règle | funding moyen des 14 derniers jours au-dessus de 12 % par an, 4 places, univers et coûts mesurés figés (gel du 1/12, empreinte `b303afbb5c88`) | déposer et tenir (règle figée le 22/11) |
| Preuves déjà acquises | fenêtre jamais regardée du 19/10 au 29/11 : +0,40 % du capital, +0,01 % à coûts doublés ; sur-ajustement : PBO 5,5 à 10,7 %, Sharpe dégonflé 0,93 à 1,00 ; +2,53 % par an [+0,60 ; +4,52] sur 282 jours | segment de validation positif ; +230 pb par période de 28 jours [113 ; 373] sur l'historique ; dépôt papier : +0,12 USD en 9,8 jours au 2/12 |
| Critère en avant (écrit d'avance) | la même règle, le même juge, sur les jours à partir du 3/12 : net positif aux coûts mesurés ET doublés, au moins 28 jours (protocole écrit le 2/12 à 11:49:57) | 6 périodes de 28 jours closes à partir du 17/12, borne basse de l'intervalle au-dessus de zéro |
| Jugeable | à partir du 31/12/2026, si les jours de décembre de la source externe sont dans le coffre | vers le 3/06/2027 |
| Suivi continu | lots ouverts le 1/12 (funding officiel et prix publics), premier jugement le 29/12 | registre papier de 100 USD, marqué à chaque lecture |
| Outil | `tools/portage_regle_gelee_en_avant.py`, `tools/portage_suivi_en_avant.py` | `tools/goal2_hlp.py` |
| Gain attendu pour 100 USD | 2,5 à 4,5 USD par an | environ 5 à 10 USD par an, en baisse depuis trois ans |
| Risque principal | le jour rare (écart entre les deux jambes, bourse) ; régime de funding qui repart | une grosse perte un jour de liquidations ; retrait bloqué 4 jours |

## Règle de promotion (écrite le 2/12/2026, avant tout résultat en avant)

1. Un candidat promu devient la stratégie du compte PAPER. Si les deux le sont : moitié-moitié.
2. Tant qu'aucun ne l'est, le statut reste `MORE_DATA`.
3. Un jugement négatif retire le candidat ; il n'est pas rejugé avec une autre règle sur les mêmes jours.

## Pour juger

Double-clic sur `runtime\JUGER_LES_CANDIDATS_PAPIER_20261202.cmd` (validé le 2/12 comme un double-clic : 50 s, aucune erreur). Chaque étape répond « trop tôt » ou « en attente » tant que ses jours ne sont pas là, et n'écrit son premier jugement qu'une seule fois.

## Depuis le 2/12/2026 à 13:51 : le labo autonome passe ces juges tout seul

Le pilote du labo (`runtime\LABO_AUTONOME.cmd`, mode `autonome` de `LANCER_LAB_QUANT_COPY_VAULT.cmd`) passe chaque jour
les juges de ce document, plus ceux des tests en avant de Copy-Vault. Chacun répond « trop tôt » ou « en attente » tant
que ses jours manquent et n'écrit son verdict qu'une seule fois. Il n'y a donc plus rien à double-cliquer aux dates
ci-dessus : `runtime\JUGER_LES_CANDIDATS_PAPIER_20261202.cmd` reste utilisable à la main, sans rien abîmer.
Où il en est se lit dans `runtime\labo_autonome\OU_EN_EST_LE_LABO.txt`. Il ne promeut rien : un candidat ne passe
que par son critère écrit d'avance.
