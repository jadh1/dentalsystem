---
module: treasury
screen: treasury
route: /treasury
last_verified_commit: 263b34e6
related_endpoints:
  - GET /api/v1/treasury/accounts
  - POST /api/v1/treasury/accounts
  - PATCH /api/v1/treasury/accounts/{account_id}
  - PATCH /api/v1/treasury/accounts/{account_id}/set-default
  - DELETE /api/v1/treasury/accounts/{account_id}
  - GET /api/v1/treasury/accounts/{account_id}/entries
  - POST /api/v1/treasury/transfers
  - POST /api/v1/treasury/accounts/{account_id}/corrections
  - GET /api/v1/treasury/settlements
  - POST /api/v1/treasury/settlements
  - POST /api/v1/treasury/settlements/{settlement_id}/reverse
related_permissions:
  - treasury.read
  - treasury.write
  - treasury.confirm
  - treasury.reverse
related_paths:
  - backend/app/modules/treasury/frontend/pages/treasury/index.vue
  - backend/app/modules/treasury/frontend/components/ConfirmSettlementModal.vue
  - backend/app/modules/treasury/frontend/components/ReverseSettlementModal.vue
---

# Trésorerie

Accessible depuis l'entrée **Trésorerie** du menu (réservé aux
administrateurs). Chaque compte affiche son solde dérivé (solde initial
+ mouvements signés, jamais stocké), dans la devise de la clinique. Une
opération en échec affiche son erreur sans fermer la fenêtre.

## Ce que vous pouvez faire

- **Créer** des comptes caisse ou banque (noms uniques par clinique),
  avec un solde initial facultatif.
- **Définir par défaut** — marquer un compte actif et doté d'une devise
  comme compte par défaut pour cette devise et ce type (ex. « le »
  compte caisse USD par défaut) ; un badge **Par défaut** remplace
  alors l'étiquette de devise et l'action disparaît pour ce compte.
- **Transférer** entre comptes — les deux écritures partagent une seule
  opération et apparaissent dans les deux relevés. Si les deux comptes
  utilisent des devises différentes, un champ **Taux de change**
  apparaît et devient obligatoire ; le compte destinataire est crédité
  de `montant × taux` dans sa propre devise. Un transfert dans la même
  devise n'affiche ni n'accepte jamais de taux.
- **Corriger** un compte avec un motif obligatoire (traçabilité, jamais
  de modification silencieuse).
- **Désactiver** les comptes non utilisés (réversible, depuis l'en-tête
  du relevé) ; les comptes désactivés disparaissent des listes de
  transfert.
- **Confirmer un règlement carte** (carte **Règlements**) — choisissez
  le compte de compensation carte réglé et le compte bancaire
  destinataire, sélectionnez précisément les entrées en attente que ce
  versement couvre réellement (jamais un « tout régler » implicite),
  saisissez les frais du prestataire, puis confirmez. Le brut/net se
  met à jour en direct selon les entrées cochées.
- **Annuler un règlement** — depuis tout règlement qui n'est pas déjà
  entièrement annulé. Un type d'annulation est obligatoire —
  **Correction** (erreur d'enregistrement) ou **Annulation du
  prestataire** (reprise par le prestataire) — le bouton reste désactivé
  tant qu'aucun n'est choisi. Choisir Correction exige en plus une
  réponse explicite oui/non à « les frais ont-ils réellement été
  facturés ? » avant de pouvoir valider ; Annulation du prestataire
  propose à la place un montant de frais remboursés facultatif. Un
  motif est toujours requis.
- Le relevé affiche les dates et les montants signés sur les sorties ;
  un solde négatif s'affiche en rouge (avertissement, jamais un
  blocage). Les montants acceptent la virgule décimale (`25,50`, aussi
  `1.234,50`), et les listes de transfert ne proposent que les comptes
  actifs. Une correction exige un motif (le bouton s'active dès qu'il
  est saisi).
