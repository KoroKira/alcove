# Administration des comptes Alcove

La création publique de comptes est désactivée. Les visiteurs sont invités à
écrire à l'adresse configurée par `REGISTRATION_CONTACT_EMAIL`; l'opérateur
décide ensuite de créer ou non leur compte.

## Ouvrir la console

Depuis Alcove, ouvrir le profil puis cliquer sur **Gérer les comptes
utilisateurs**, ou aller directement sur :

<https://auth-alcove.codicam.fr/admin/alcove/console/>

Se connecter avec le compte opérateur `guilhem`. Ses permissions Keycloak sont
limitées à la consultation et à la gestion des utilisateurs du realm `alcove`.
Il ne possède pas les droits permettant de modifier les clients OIDC ou les
clés du realm.

## Créer un compte

1. Ouvrir **Users**, puis **Create new user**.
2. Renseigner `Username`, `Email`, `First name` et `Last name`.
3. Laisser **Enabled** activé et enregistrer.
4. Dans **Credentials**, choisir **Set password**.
5. Définir un mot de passe initial robuste et laisser **Temporary** activé.
6. Transmettre séparément l'identifiant et le mot de passe initial à la
   personne. Elle devra le remplacer lors de sa première connexion.

L'utilisateur applicatif et son espace privé sont créés au premier callback de
connexion réussi. Il ne reçoit jamais les pads, conversations ou embeddings
d'un autre compte.

## Suspendre ou réactiver un compte

Dans **Users**, ouvrir le compte puis désactiver **Enabled**. Préférer cette
action à la suppression : elle bloque la prochaine authentification tout en
préservant l'identité et les données. Réactiver le même interrupteur pour rendre
l'accès de nouveau possible.

Les sessions Alcove déjà ouvertes expirent selon leur TTL. Pour une révocation
immédiate, utiliser aussi l'onglet **Sessions** de l'utilisateur et fermer ses
sessions actives.

## Réinitialiser le mot de passe

Dans **Credentials**, utiliser **Reset password**, saisir un mot de passe
initial robuste et activer **Temporary**. Ne jamais envoyer ce mot de passe dans
le même message que l'identifiant si un canal séparé est disponible.

## Supprimer un compte

La commande **Delete user** supprime l'identité Keycloak et bloque
définitivement sa connexion. Elle ne supprime volontairement pas ses données
Alcove : pads, fichiers, historique, conversations et embeddings restent
associés à son UUID pour éviter toute perte accidentelle.

Une recréation avec le même nom reçoit un nouvel UUID et ne récupère donc pas
automatiquement les anciennes données. Pour une suppression complète ou une
réattribution, effectuer d'abord une sauvegarde puis une opération PostgreSQL
contrôlée. En usage courant, suspendre le compte est la procédure recommandée.


## Invitations (invite-only)

Free registration is disabled in Keycloak (`registrationAllowed=false`).
Visitors request an invitation from the landing page form; requests are
stored as `pending` and never create an account automatically. The operator
reviews them in Alcove Settings → Invitations (admin role only), approves or
rejects, and sends the generated single-use link (7-day expiry, token stored
only as a SHA-256 hash, revocable from the same panel/API). Accepting a link
creates the Keycloak account with the password chosen by the invitee.

API: `POST /api/invitations/request` (public, rate-limited, neutral response),
`GET/POST /api/invitations/admin`, `DELETE /api/invitations/admin/{id}`,
`GET /api/invitations/admin/requests`,
`POST /api/invitations/admin/requests/{id}/approve|reject`,
`POST /api/invitations/accept`.

Provisioning: create a confidential Keycloak client with service account
enabled, only the `realm-management/manage-users` client role, and the
built-in `kc-admin-api` client scope assigned as a **default** scope
(Keycloak 26.8.2+ rejects Admin API tokens without it with a bare 401,
even when every role is correct), then set
`KEYCLOAK_ADMIN_CLIENT_ID` / `KEYCLOAK_ADMIN_CLIENT_SECRET` in the central
`.env`. Optional `INVITATION_NOTIFY_WEBHOOK_URL` receives a JSON POST per new
request; otherwise requests are visible in Settings and logged server-side.
Rollback: remove those env vars (acceptance returns 503, existing accounts
unaffected), revert the merge, and drop the two invitation tables via the
migration downgrade if desired.

## MFA (TOTP) et perte de facteur

Guide complet : [MFA_PKCE.md](MFA_PKCE.md). En résumé : chaque utilisateur
peut activer un TOTP et des codes de récupération depuis la console de
compte Keycloak ; l'opérateur impose l'enrôlement aux comptes `admin` via
`scripts/configure-keycloak-mfa.sh --apply --enforce-admins` (dry-run par
défaut, décision explicite, jamais automatique). La réinitialisation d'un
facteur perdu exige une vérification d'identité hors canal, la suppression
des credentials `otp` **et** `recovery-authn-codes`, puis la réimposition
immédiate de l'enrôlement : elle ne doit jamais rouvrir un accès par mot
de passe seul pour un admin.
