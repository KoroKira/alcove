# Capture et inbox

## Quoi existe
Share target mobile PWA (URL/texte, aperçu dossier/tags, provenance),
extension navigateur de capture et Augmented Browsing local opt-in,
ajout par lien, inbox de capture triée par agent gouverné (propositions,
validation groupée), sources RSS suivies en digest borné dédupliqué,
suggestions à l'ingest en chips à valider, alerte doublon.

## Comment l'utilisateur y arrive
Partage système du téléphone vers Alcove, extension, bouton Ajouter,
boîte de réception dans la navigation.

## Comment l'agent conduit
Simuler un partage par l'URL de capture avec dummy, vérifier l'aperçu
modifiable puis le pad privé créé avec provenance, sans téléchargement
de la page partagée. URL javascript: rejetée. Inbox : proposition agent
visible, rien appliqué avant validation groupée. iOS réel non prouvable
en headless : le dire.

## Ce qui ment d'habitude
Capture prouvée en API, share target cassé sur vrai téléphone.
Agent de tri qui applique sans geste. Fetch de flux qui contourne le
durcissement SSRF.
