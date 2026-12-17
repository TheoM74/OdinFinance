import os
from datetime import date

from services import sauvegarde
from services.bilan import compte_resultat, resume_exercice, tiers_principaux, totaux_par_mois

TOP = 5


class RecapController:
    def __init__(self, principal):
        self.principal = principal
        self.vue = v = principal.view.page_recap
        v.btn_sauvegarder.clicked.connect(lambda: principal.sauvegarder())
        v.btn_choisir_dossier.clicked.connect(principal.choisir_dossier_sauvegarde)

    def rafraichir(self, donnees):
        d, v = donnees, self.vue
        aujourd_hui = date.today()
        v.afficher_exercices([resume_exercice(e, d.comptes, d.operations, aujourd_hui) for e in d.exercices], d.exercice)

        operations = d.operations_exercice
        v.titre_mois.setText(f"Mois par mois · {d.exercice.libelle}")
        v.graphique.afficher(totaux_par_mois(d.exercice, operations))
        resultat = compte_resultat(d.categories, operations, garder_vides=False)
        classer = lambda lignes: sorted(((l.categorie.nom, l.total) for l in lignes), key=lambda x: -x[1])[:TOP]
        v.afficher_postes(classer(resultat.charges), classer(resultat.produits), tiers_principaux(operations, TOP))
        self._afficher_sauvegardes(d)

    def _afficher_sauvegardes(self, d):
        dossier = self.principal.dossier_sauvegarde()
        if dossier:
            copies = sauvegarde.lister(dossier) if os.path.isdir(dossier) else []
            derniere = sauvegarde.date_copie(copies[0]) if copies else None
            texte = (f"Dossier : {dossier}\nDernière sauvegarde : "
                     + (f"{derniere:%d/%m/%Y à %H:%M}" if derniere else "aucune pour l'instant")
                     + f" · {len(copies)} copie(s) conservée(s) sur {sauvegarde.COPIES_GARDEES}")
            alerte = not copies
        else:
            texte = ("Aucun dossier de sauvegarde choisi : les copies restent sur ce PC. Choisissez un dossier "
                     "synchronisé (OneDrive, Google Drive, Dropbox) pour protéger les données en cas de panne.")
            alerte = True
        taille = os.path.getsize(self.principal.chemin_base) / 1024 if os.path.exists(self.principal.chemin_base) else 0
        self.vue.afficher_sauvegarde(
            texte, alerte,
            f"Base : {len(d.operations)} opération(s) au total, {taille:.0f} Ko. "
            "Une copie est faite à chaque fermeture et avant chaque import ou suppression de compte.")
