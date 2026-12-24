---
module: payments
screen: staged-collections
route: /payments/staged-collections
related_endpoints:
  - GET /api/v1/payments/staged-collections
  - POST /api/v1/payments/staged-collections
  - POST /api/v1/payments/staged-collections/{id}/cancel
  - POST /api/v1/payments
related_permissions:
  - payments.record.read
  - payments.record.write
related_paths:
  - backend/app/modules/payments/frontend/pages/payments/staged-collections/index.vue
  - backend/app/modules/payments/frontend/components/ConfirmStagedCollectionModal.vue
  - backend/app/modules/payments/router.py
last_verified_commit: 10b5cd72
---

# Virements en attente

Un virement bancaire ou un prélèvement ne se saisit jamais à l'instant
— contrairement à l'espèces ou à la carte, l'argent n'est pas encore
en main, seulement amorcé. Cet écran liste chaque opération mise en
attente de cette façon et permet de la confirmer (une fois réellement
vérifiée sur le relevé bancaire) ou de l'annuler (le virement n'est
jamais arrivé, ou a été saisi par erreur).

## D'où viennent ces opérations

La mise en attente se fait depuis le flux normal d'encaissement — la
fenêtre « Encaisser » d'un devis ou d'une facture. Choisir
**Virement** ou **Prélèvement** là-bas n'enregistre jamais un
paiement directement ; cela crée une entrée en attente ici à la
place, et la fenêtre d'encaissement l'indique elle-même (« Mettre en
attente le virement »).

## Confirmer une opération

1. Ouvrez **Paiements → Virements en attente**.
2. Repérez la ligne (filtrez par statut, méthode ou patient si la
   liste est longue — elle n'affiche par défaut que les lignes **En
   attente**).
3. Cliquez sur **Confirmer**. Le montant, la méthode et la devise
   sont fixés depuis la mise en attente d'origine et affichés en
   lecture seule. Choisissez où le montant s'applique (crédit à
   compte, ou un devis précis), confirmez la date de paiement, et
   ajoutez une référence ou des notes si utile.
4. Cliquez sur **Confirmer le paiement**. Cela crée le paiement réel
   — exactement comme n'importe quel autre encaissement — et la
   ligne passe à **Confirmé**.

## Annuler une opération

Cliquez sur l'action ✕ d'une ligne en attente (une boîte de dialogue
de confirmation s'affiche). À utiliser quand le virement n'est jamais
arrivé ou a été mis en attente par erreur. Aucun paiement n'est
jamais créé pour une ligne annulée, et une ligne annulée ne peut plus
être confirmée ensuite — remettez-la en attente si l'argent arrive
finalement.

## Permissions

| Ce que vous voyez / pouvez faire | Permission |
|-----------------------------------|------------|
| Voir la liste | `payments.record.read` |
| Confirmer ou annuler une opération en attente | `payments.record.write` |

## Dépannage

- **Une ligne reste En attente depuis longtemps.** C'est normal — un
  virement peut prendre plusieurs jours à arriver. Rien n'expire
  automatiquement ici ; confirmez-la dès que le relevé le montre, ou
  annulez-la si elle n'arrive jamais.
- **La confirmation échoue avec une erreur de montant ou de
  devise.** Le montant et la devise d'origine sont fixés et ne
  peuvent pas être modifiés ici — si le virement réel est arrivé
  différent, annulez cette ligne et mettez-en une nouvelle en
  attente avec les bons chiffres.
- **Un patient ne voit ses propres virements en attente nulle part
  ailleurs.** Cet écran est aujourd'hui le seul endroit où les
  opérations en attente sont listées — l'historique du patient
  n'affiche une opération qu'une fois confirmée en paiement réel.
