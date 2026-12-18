# SSO entreprise : fédération OIDC et LDAP testées

Alcove n'est **jamais** proposé en SaaS public : aucun compte n'est créé sur
l'infrastructure de l'éditeur. Ce guide fédère une instance Alcove installée
**chez le client** (self-managed gratuit sous licence MIT, ou installation /
infogérance sur l'infrastructure du client) à l'annuaire du client. Le client
reste propriétaire de l'infrastructure, des comptes, des sauvegardes et des
clés ; son annuaire reste la source de vérité des identités.

Deux fédérations sont **documentées et testées de bout en bout** (preuve du
2026-12-18, Keycloak 26.8.3, voir « Preuve » plus bas) :

1. **OIDC fédéré** : le Keycloak de l'instance Alcove délègue la connexion à
   l'IdP OIDC du client (Microsoft Entra ID, Okta, Keycloak, ou tout IdP
   OIDC conforme) par *identity brokering*.
2. **LDAP** : le Keycloak de l'instance lit l'annuaire LDAP du client en
   **lecture seule** ; les utilisateurs se connectent avec leur mot de passe
   d'annuaire.

**SAML et SCIM ne sont ni configurés ni promis** : ils existent dans Keycloak
mais n'ont pas été testés comme fonctionnalité Alcove. Ne les annoncer à un
client qu'après un test de bout en bout équivalent à celui décrit ici.

L'outil de configuration est `scripts/configure-keycloak-sso.sh` : dry-run
par défaut (rapport sans écriture), `--apply` pour écrire, idempotent
(relançable sans danger), secrets lus depuis le `.env` central et jamais
affichés. Il refuse de travailler si l'inscription publique du realm est
ouverte : la fédération ne rouvre jamais l'inscription.

## Choisir le mode de provisionnement (OIDC)

| Mode | Premier login SSO | Contrôle d'accès | Quand |
| --- | --- | --- | --- |
| `--auto-provision` (défaut) | Le compte Alcove est créé automatiquement | **À l'IdP** : n'assigner l'application Alcove qu'aux groupes autorisés | Cas standard entreprise : l'annuaire décide qui entre |
| `--invitation-only` | Seul un compte **déjà invité** (même email) peut se lier ; un inconnu est refusé et aucun compte n'est créé | Invitation Alcove + annuaire | Instance fermée où chaque compte est validé un par un |

Dans les deux modes, l'inscription publique reste fermée
(`registrationAllowed=false`, vérifié par le script et par le test).

En mode invitation stricte, l'utilisateur invité confirme son profil, confirme
la liaison, puis se ré-authentifie **une fois** avec son mot de passe Alcove
existant ; les logins SSO suivants sont directs. Ce mode exige
`SSO_OIDC_TRUST_EMAIL=true` : sans email fédéré considéré comme vérifié,
Keycloak ne reconnaît pas le compte invité à lier et refuse l'utilisateur
(prouvé par le test). N'activer `trustEmail` que si l'IdP du client garantit
la propriété des emails (cas normal d'un annuaire d'entreprise).

## Rôles : groupe d'annuaire → admin Alcove

Alcove ne connaît qu'un rôle realm : `admin` (tout le reste est un utilisateur
ordinaire ; les droits fins se jouent par workspace). Le script mappe **un
groupe d'annuaire** vers ce rôle :

- OIDC : claim `groups` (configurable) contenant `alcove-admins`
  (configurable) → rôle `admin`. Synchronisation `FORCE` : quitter le groupe
  à l'IdP retire le rôle admin au login SSO suivant.
- LDAP : groupe `cn=alcove-admins` sous le sous-arbre des groupes → groupe
  Keycloak du même nom portant le rôle `admin`, appartenance resynchronisée
  depuis l'annuaire (sync explicite + résolution au login).

Un utilisateur fédéré hors du groupe admin se connecte sans aucun privilège
particulier (prouvé par le test dans les deux fédérations).

## OIDC pas à pas

Prérequis : instance Alcove installée ([INSTALL_CLIENT.md](INSTALL_CLIENT.md)),
accès administrateur à l'IdP du client, Keycloak de l'instance joignant
l'issuer OIDC en HTTPS (le document de découverte est récupéré **par
Keycloak**, pas par le navigateur).

1. **Côté IdP**, enregistrer une application OIDC confidentielle :
   - Redirect URI : `https://<domaine-auth>/realms/alcove/broker/entreprise/endpoint`
     (`entreprise` est l'alias par défaut, configurable).
   - Grant : authorization code. PKCE S256 est activé côté broker ; l'IdP
     doit l'accepter (défaut chez Entra ID, Okta, Keycloak).
   - Scopes : `openid profile email`, plus le claim des groupes (voir
     ci-dessous).
   - Restreindre l'assignation de l'application aux groupes autorisés
     (indispensable en mode auto-provision).
   - Récupérer `client_id`, secret, et l'URL de l'issuer.
2. **Claim groupes selon l'IdP** (le script lit `groups` par défaut) :
   - *Keycloak comme IdP* : ajouter un protocol mapper
     `oidc-group-membership-mapper` (claim `groups`, `full.path=false`) sur le
     client, dans l'ID token et le userinfo.
   - *Entra ID* : activer le claim optionnel `groups` (token configuration),
     en émettant les **noms** de groupes si possible ; à défaut, les object
     IDs sont émis et `SSO_OIDC_ADMIN_GROUP` doit contenir l'object ID du
     groupe admin. Attention à l'*overage* : au-delà d'environ 200 groupes,
     Entra remplace le claim par une référence à Microsoft Graph, que ce
     mapping ne résout pas ; limiter l'assignation aux groupes utiles.
   - *Okta* : ajouter un claim `groups` filtré (par exemple préfixe
     `alcove-`) dans l'authorization server / l'application.
   Ces réglages Entra/Okta sont la procédure standard de ces IdP ; le test de
   bout en bout livré ici prouve le mécanisme contre un Keycloak IdP séparé,
   pas contre un tenant Entra/Okta réel (voir Limites).
3. **Côté Alcove**, ajouter au `.env` central (0600, jamais commité) :

   ```sh
   SSO_OIDC_ISSUER=https://login.microsoftonline.com/<tenant>/v2.0
   SSO_OIDC_CLIENT_ID=<client-id>
   SSO_OIDC_CLIENT_SECRET=<secret>
   SSO_OIDC_ADMIN_GROUP=alcove-admins
   SSO_OIDC_TRUST_EMAIL=true   # si l'annuaire garantit les emails
   ```

4. **Dry-run puis apply**, sur l'hôte de l'instance :

   ```sh
   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-sso.sh --oidc
   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-sso.sh --oidc --apply
   # ou, pour le mode fermé :
   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-sso.sh --oidc --invitation-only --apply
   ```

5. **Vérifier** : ouvrir Alcove, le bouton « SSO entreprise » apparaît sur la
   page de connexion Keycloak ; se connecter avec un compte du groupe admin
   (rôle admin visible dans Alcove), puis avec un compte hors groupe (aucun
   privilège), puis — en mode invitation stricte — avec un compte non invité
   (refus, aucun compte créé : vérifier dans la console Keycloak).

Retour arrière : désactiver le fournisseur d'identité dans la console
Keycloak (ou repasser `--auto-provision` / `--invitation-only` pour changer
de mode) ; les comptes déjà liés gardent leur accès par mot de passe Alcove
s'ils en ont un.

## LDAP pas à pas

Prérequis : annuaire LDAP joignable depuis l'hôte Keycloak, de préférence en
**LDAPS** (`ldaps://…:636`). Le `ldap://` en clair n'est accepté par le script
que sur adresse privée/loopback, avec avertissement : le mot de passe du
compte de bind et ceux des utilisateurs traverseraient le réseau en clair.
Préparer un **compte de service en lecture seule** dédié (bind DN), limité à
la recherche dans les sous-arbres ci-dessous.

Le périmètre de connexion est le sous-arbre `SSO_LDAP_USERS_DN` : un
utilisateur hors de ce sous-arbre ne peut pas se connecter (prouvé par le
test). Un filtre supplémentaire optionnel (`SSO_LDAP_SEARCH_FILTER`, par
exemple sur `memberOf`) peut restreindre davantage si l'annuaire le supporte.

1. Ajouter au `.env` central :

   ```sh
   SSO_LDAP_URL=ldaps://annuaire.example.org:636
   SSO_LDAP_BIND_DN=cn=alcove-lecture,dc=example,dc=org
   SSO_LDAP_BIND_CREDENTIAL=<mot-de-passe-du-compte-de-service>
   SSO_LDAP_USERS_DN=ou=people,dc=example,dc=org
   SSO_LDAP_GROUPS_DN=ou=groups,dc=example,dc=org
   SSO_LDAP_ADMIN_GROUP=alcove-admins
   ```

   Valeurs par défaut adaptées à OpenLDAP (`uid`, `entryUUID`,
   `inetOrgPerson`, groupes `groupOfNames`/`member`). Pour Active Directory :
   `SSO_LDAP_USERNAME_ATTRIBUTE=sAMAccountName`,
   `SSO_LDAP_UUID_ATTRIBUTE=objectGUID`,
   `SSO_LDAP_USER_OBJECT_CLASSES=person,organizationalPerson,user`,
   `SSO_LDAP_GROUP_OBJECT_CLASSES=group`, `SSO_LDAP_VENDOR=ad`. Ces réglages
   AD sont ceux documentés par Keycloak ; ils n'ont **pas** été testés contre
   un AD réel dans cette preuve (voir Limites).
2. Dry-run puis apply (l'apply déclenche une synchronisation complète et
   affiche les compteurs importés/mis à jour/échecs) :

   ```sh
   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-sso.sh --ldap
   ALCOVE_ENV_FILE=/srv/alcove/.env scripts/configure-keycloak-sso.sh --ldap --apply
   ```

3. **Vérifier** : se connecter à Alcove avec un compte d'annuaire du groupe
   admin (rôle admin), un compte ordinaire (aucun privilège), et un compte
   hors du sous-arbre autorisé (refusé).

La fédération est en **lecture seule** (`editMode=READ_ONLY`,
`syncRegistrations=false`) : Alcove n'écrit jamais dans l'annuaire du client
et n'y crée aucun compte. Les utilisateurs sont importés dans Keycloak à la
synchronisation ou au premier login ; leur mot de passe reste vérifié par
l'annuaire à chaque connexion.

Retour arrière : désactiver ou supprimer la fédération dans la console
Keycloak ; les comptes importés restent dans Keycloak mais ne peuvent plus
s'authentifier par l'annuaire.

## Déprovisionnement (départ d'un utilisateur)

Sans SCIM (non promis, voir plus haut), la désactivation se fait dans
l'annuaire du client :

- **OIDC** : désactiver le compte ou retirer l'assignation à l'application à
  l'IdP empêche tout nouveau login SSO. Une session Alcove déjà ouverte reste
  valide jusqu'à expiration de son refresh token ; pour couper immédiatement,
  désactiver aussi le compte dans la console Keycloak de l'instance.
- **LDAP** : désactiver/supprimer le compte dans l'annuaire empêche toute
  nouvelle connexion (le mot de passe est vérifié par l'annuaire). Même
  remarque pour les sessions déjà ouvertes.
- Retirer un utilisateur du groupe admin retire le rôle au login suivant
  (OIDC) ou à la resynchronisation/login (LDAP), pas rétroactivement sur une
  session ouverte.

## Preuve (2026-12-18)

`scripts/test-sso-entreprise-e2e.py` rejoue la preuve sur infrastructure
jetable en loopback uniquement (deux Keycloak 26.8.3 séparés : realm Alcove
broker + IdP d'entreprise simulé ; un OpenLDAP seedé) et conduit les vrais
formulaires de connexion. **25/25 checks** au 2026-12-18 :

- dry-run sans écriture, apply, second apply idempotent, aucun secret dans
  les sorties du script ;
- inscription publique fermée avant et après fédération (endpoint
  d'inscription refusé) ;
- OIDC : groupe admin → rôle `admin` dans le token Alcove, hors groupe →
  aucun rôle, nonce et issuer du realm broker vérifiés ;
- LDAP : mot de passe d'annuaire, groupe admin → rôle `admin`, hors groupe →
  aucun rôle, hors sous-arbre autorisé → refusé ;
- invitation stricte : inconnu refusé sans création de compte, compte invité
  lié au premier login SSO puis connexion directe, retour au mode
  auto-provision.

Le script contient les commandes Docker exactes pour rejouer la preuve.
Aucun test n'a touché une instance de production.

## Limites explicites

- **SAML / SCIM** : non configurés, non testés, non promis.
- **Entra ID / Okta / AD réels** : le mécanisme est prouvé contre un IdP
  Keycloak séparé et un OpenLDAP ; les réglages spécifiques Entra/Okta/AD
  ci-dessus suivent la documentation de ces produits mais restent à valider
  sur le tenant/annuaire du premier client concerné, avant tout engagement.
- **Overage de groupes Entra** (claim remplacé par une référence Graph) : non
  résolu par ce mapping ; limiter les groupes assignés.
- **Sessions ouvertes** : la désactivation à l'annuaire ne coupe pas une
  session Alcove déjà ouverte (voir Déprovisionnement).
- **MFA** : la MFA TOTP Alcove ([MFA_PKCE.md](MFA_PKCE.md)) s'applique aux
  comptes locaux ; pour les comptes fédérés, la MFA relève de l'IdP du client
  (OIDC) — c'est le comportement attendu en entreprise, à confirmer avec le
  client.
- Vocabulaire : ce guide décrit des mécanismes testés, il ne constitue ni une
  certification ni une promesse de conformité (RGPD, AI Act, CRA, NIS2,
  SecNumCloud) ; voir [trust/CONFORMITE.md](trust/CONFORMITE.md).
