---
module: expenses
screen: index
route: /expenses
related_endpoints:
  - GET /api/v1/expenses
  - GET /api/v1/expenses/monthly-totals
  - POST /api/v1/expenses
  - PATCH /api/v1/expenses/{expense_id}
  - POST /api/v1/expenses/{expense_id}/corrections
  - POST /api/v1/expenses/{expense_id}/mark-paid
  - POST /api/v1/expenses/{expense_id}/mark-unpaid
  - DELETE /api/v1/expenses/{expense_id}
  - POST /api/v1/expenses/{expense_id}/receipts
  - GET /api/v1/expenses/{expense_id}/receipts
  - GET /api/v1/expenses/{expense_id}/receipts/{receipt_id}/download
related_permissions:
  - expenses.read
  - expenses.write
related_paths:
  - backend/app/modules/expenses/frontend/pages/expenses/index.vue
  - backend/app/modules/expenses/frontend/components/CorrectExpenseModal.vue
  - backend/app/modules/expenses/frontend/components/ExpenseReceiptsModal.vue
last_verified_commit: 54c6eff1
---

# Liste des dépenses

Suivi des coûts fixes et récurrents de bureau — loyer, charges,
salaires, fournitures, équipement, assurance, entretien et autres.

## Permissions

- Le module est **réservé aux administrateurs par défaut** ; la
  clinique peut accorder `expenses.read` / `expenses.write` à d'autres
  rôles depuis l'interface d'administration des modules.
- `expenses.read` — consulter la liste et les totaux mensuels.
- `expenses.write` — ajouter, corriger, marquer payée/impayée et
  supprimer des dépenses.

## Ce que fait cet écran

- **Filtrer** la liste par catégorie.
- **Ajouter une dépense** — ouvre une fenêtre pour la catégorie, le
  montant, la date et une description facultative.
- **Totaux mensuels** — un badge par catégorie pour le mois en cours.
- Chaque ligne affiche son **mode de paiement** (espèces, virement,
  carte, chèque, autre) et son **statut** (badge Payée/Impayée).
- **Marquer comme payée / impayée** — bascule le statut d'une dépense.
- **Corriger** — ouvre une correction auditée (catégorie, montant,
  date, mode de paiement ; un motif est requis). Chaque correction est
  enregistrée de façon permanente, jamais une réécriture silencieuse.
- **Justificatifs** — importer un justificatif PDF/JPEG/PNG et
  télécharger un justificatif déjà importé. Les justificatifs sont en
  ajout seul — aucun remplacement ni suppression.
- **Lignes générées automatiquement** (créées à partir des frais d'un
  règlement de trésorerie) affichent un badge **Générée
  automatiquement** au lieu de tout bouton d'action — elles ne peuvent
  être ni corrigées, ni marquées payée/impayée, ni supprimées depuis
  cet écran.
- **Supprimer** par ligne, derrière `expenses.write`, avec une
  confirmation avant toute suppression. Indisponible pour les lignes
  générées automatiquement.
- **Pagination** — côté serveur, 20 lignes par page.
