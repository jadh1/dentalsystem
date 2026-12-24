---
module: expenses
last_verified_commit: 54c6eff1
---

# Dépenses

Suivi des coûts fixes et récurrents de la clinique : loyer, charges,
salaires, fournitures, équipement, assurance, entretien et autres.
Chaque dépense comporte une date et une description facultative ; un
récapitulatif mensuel agrège les totaux par catégorie.

**Sensible par défaut** : seul le rôle `admin` voit le module au
départ (loyer et salaires sont proches des données de paie). La
clinique peut accorder `expenses.read` / `expenses.write` à d'autres
rôles depuis l'interface d'administration des modules.

## Écrans

- [Liste des dépenses](./screens/index.md) : filtre par catégorie,
  création de dépense, totaux mensuels par catégorie, marquage
  payée/impayée, corrections auditées, import/téléchargement de
  justificatifs, et suppression avec confirmation. Une ligne créée
  automatiquement à partir des frais d'un règlement de trésorerie
  s'affiche entièrement en lecture seule (aucun contrôle de
  correction/marquage/suppression).

## Importer depuis un CSV

`POST /api/v1/expenses/import.csv` (multipart `file`, `expenses.write`) :

```bash
curl -X POST "https://clinic/api/v1/expenses/import.csv?dry_run=false" \
  -H "Authorization: Bearer $TOKEN" -F file=@expenses.csv
```

Colonnes : `category*` (rent|utilities|salaries|supplies|equipment|
insurance|maintenance|other), `amount*` (décimal > 0, `.` ou `,`),
`expense_date*` (YYYY-MM-DD ou DD/MM/YYYY), `description`.
Délimiteur `,` ou `;` (détecté automatiquement), UTF-8, max 1000 lignes
/ 1 Mio. La validation est tout-ou-rien. Forme du rapport : `{total,
valid, created, errors}`.
