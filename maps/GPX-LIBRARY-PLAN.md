# Bibliothèque GPX personnelle — plan initial

**Statut :** cadrage, aucune implémentation ni ingestion lancée (2026-10-25).

## Décision produit proposée

Dans le panneau Traces de `maps.example.invalid`, afficher une bibliothèque durable de
parcours que l'on peut chercher, prévisualiser sur la carte, conserver, classer,
renommer, exporter en GPX et retirer. Quand une vue des Alpes reste stable,
proposer automatiquement quelques parcours proches provenant de sources
autorisées. La découverte est automatique ; l'enregistrement dans la
bibliothèque reste un choix explicite. La bibliothèque est personnelle et
synchronisée entre les navigateurs qui accèdent au Maps privé.

Le viewer actuel charge les GPX locaux en mémoire pour une seule session. Ses
traces dessinées sont dans `localStorage` (50 maximum). Il n'a ni base de
données writable, ni identité individuelle au-delà de la Basic Auth partagée.
La nouvelle bibliothèque doit donc être une ressource serveur distincte du
brouillon et ne doit pas effacer les traces déjà conservées par le navigateur.

## Sources et règles

| Source        | Découverte et GPX                                                                                            | Règle de départ                                                                                                                                                                                                                                                                                                       |
| ------------- | ------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Skitour       | API officielle : `/api/topos?ll=lat,lon`, puis `/api/topo/{id}` ; la réponse fournit `gpx` (URL ou `0`).     | Premier connecteur. Clé propre à l'application, côté serveur. Quotas publiés : 60 requêtes/minute et 1 000/jour. Lier chaque topo à sa page et citer l'auteur. Commencer par les topos collaboratifs CC BY-SA 4.0 ; ne pas confondre avec les sorties personnelles CC BY-NC-ND 4.0.                                   |
| Skitourenguru | Catalogue de routes et GPX publiés ; les identifiants de la collection Alps permettent de retrouver les GPX. | Second connecteur, après vérification sur un petit échantillon. Utiliser les téléchargements publiés pour un usage privé non commercial ; ne pas appeler leurs API ou serveurs cartographiques sans leur accord. Conserver l'attribution et la géométrie d'origine. Ne pas republier les GPX dans les liens partagés. |
| Fichier local | Import GPX déjà présent dans Maps.                                                                           | Ajouter une action « Conserver » ; garder le fichier d'origine et ses segments.                                                                                                                                                                                                                                       |

Références officielles : [API et licences Skitour](https://skitour.fr/api/),
[exemple de topo JSON avec URL GPX](https://skitour.fr/api/json/topo.json),
[catalogue et licences des routes Skitourenguru](https://github.com/skitourenguru/Routes),
[téléchargement GPX par identifiant](https://wiki.skitourenguru.com/de/articles/a0068.html),
[conditions de téléchargement Skitourenguru](https://wiki.skitourenguru.com/de/articles/a0017.html).

## Parcours utilisateur v1

1. À z12 ou plus dans une vue alpine stable, Maps cherche des topos Skitour
   proches du centre et affiche au plus 20 suggestions avec titre, source,
   auteur, massif, difficulté et départ quand disponibles. Un bouton « Chercher
   ici » permet de relancer la découverte. Le cache par zone évite un appel API
   à chaque déplacement ; un compteur empêche de dépasser le quota Skitour.
2. « Aperçu » télécharge le GPX via le serveur et l'affiche temporairement sur
   la carte sans le sauvegarder. « Conserver » enregistre le parcours ; le
   doublon `source + id` est reconnu. Une URL GPX absente donne une fiche avec
   lien vers la source, pas une géométrie inventée.
3. La bibliothèque montre les parcours enregistrés avec recherche locale,
   filtres source et favoris. Une fiche peut être affichée/masquée, cadrée sur
   la carte, exportée en GPX ou supprimée. Le lien vers la source reste visible.
4. Un GPX importé manuellement peut être conservé. Les traces dessinées déjà
   présentes dans `localStorage` restent intactes ; leur migration est une
   action explicite, avec détection des doublons et sans suppression locale.

La v1 évite le miroir intégral des catalogues, le téléchargement de sorties
personnelles Skitour, les notes de risque avalanche dynamiques et le partage
de géométries tierces dans l'URL Maps.

## Contrat technique minimal

- Un volume writable dédié à Maps contient une base SQLite ; sauvegarde en
  ligne et restauration sont ajoutées au job Restic du NUC avant la mise en
  production. La Basic Auth protège les endpoints, mais l'accès est partagé
  entre ses détenteurs : une bibliothèque multi-utilisateur demanderait une
  identité distincte.
- `library_item` garde un identifiant interne, `source`, `source_id`, URL de
  provenance, auteur/attribution/licence, titre, date d'import, GPX original,
  empreinte SHA-256, emprise, longueur et dénivelé calculables, favoris/tags.
  Les segments, altitudes et horodatages présents dans le GPX sont conservés ;
  aucune altitude manquante n'est inventée.
- Le serveur interroge uniquement des hôtes source autorisés, limite taille et
  temps des téléchargements, valide le XML et les coordonnées et n'expose
  jamais la clé Skitour au navigateur. Il cache les résultats de découverte
  par zone, journalise quotas/erreurs sans GPX ni identifiants privés et applique
  une limite de débit inférieure à celle de la source.
- Les réponses de découverte sont légères (métadonnées et points de départ) ;
  les géométries GPX arrivent seulement lors de l'aperçu ou de l'enregistrement.
  La liste locale reste utilisable quand les sources externes sont indisponibles.

## Étapes vérifiables

1. **Contrat des sources.** Avec une clé Skitour obtenue par le propriétaire,
   vérifier un topo avec GPX, un topo sans GPX, les attributs d'auteur et les
   quotas réels ; vérifier un GPX Skitourenguru et sa provenance/licence. Aucun
   secret ne va dans Git. Résultat : échantillons anonymisés et choix des
   champs sûrs à conserver.
2. **Bibliothèque locale serveur.** Ajouter le stockage et l'API de liste,
   import, détail, export et suppression ; démontrer qu'un GPX multi-segments
   reste identique après sauvegarde, redémarrage et export. Tester doublons,
   GPX invalide et restauration du snapshot SQLite.
3. **Interface.** Ajouter Bibliothèque à Traces, aperçu éphémère et actions de
   conservation/export/suppression. Vérifier sur desktop et mobile une liste
   vide, une liste remplie, une source indisponible et la coexistence avec les
   traces `localStorage`.
4. **Découverte Skitour.** Rafraîchir après une vue stable, avec cache de zone,
   quotas et attribution. Vérifier qu'un pan répété ne multiplie pas les appels
   et qu'un topo sans GPX ne crée pas une fausse trace.
5. **Skitourenguru.** Ajouter un index local des routes offertes au
   téléchargement et n'importer le GPX qu'à la demande. Vérifier la licence de
   chaque collection utilisée, l'identifiant GPX et l'absence de géométrie
   tierce dans les liens partagés.

**Critère de réussite initial :** trouver un topo Skitour près de la carte,
prévisualiser son GPX, le conserver, puis le retrouver et l'exporter depuis un
autre navigateur après redémarrage du conteneur, avec attribution visible et
sans nouvelle requête Skitour lors de la simple ouverture de la bibliothèque.
