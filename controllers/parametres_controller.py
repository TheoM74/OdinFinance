import os

from PyQt6.QtCore import QDate, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication, QFileDialog

from controllers.commun import editer_avec_dialogue
from database.modeles import ErreurMetier, Exercice
from services.import_excel import lire_bilan
from services.montants import formater_montant
from views.dialogues import DialogueCategorie, DialogueCompte, DialogueTiers, confirmer, signaler_erreur

DUREE_MAX_EXERCICE = 731  # jours : un exercice dure au plus deux ans (premier exercice allongé)


class ParametresController:
    def __init__(self, principal):
        self.principal = principal
        self.queries = principal.queries
        self.vue = v = principal.view.page_parametres
        self.donnees = None

        v.btn_enregistrer_association.clicked.connect(self.enregistrer_association)
        v.nom_association_input.returnPressed.connect(self.enregistrer_association)
        v.btn_ouvrir_dossier.clicked.connect(self.ouvrir_dossier)
        v.btn_importer_base.clicked.connect(self.importer)
        v.btn_nouvel_exercice.clicked.connect(self.nouvel_exercice)
        v.btn_choisir_sauvegarde.clicked.connect(principal.choisir_dossier_sauvegarde)
        v.btn_sauvegarder.clicked.connect(lambda: principal.sauvegarder())

        # Chaque liste : (vue, ajouter, modifier, supprimer, actions)
        for vue, ajouter, modifier, supprimer, actions in (
            (v.table_comptes, v.btn_ajouter_compte, v.btn_modifier_compte, v.btn_supprimer_compte,
             (self.ajouter_compte, self.modifier_compte, self.supprimer_compte)),
            (v.arbre_categories, v.btn_ajouter_categorie, v.btn_modifier_categorie, v.btn_supprimer_categorie,
             (self.ajouter_categorie, self.modifier_categorie, self.supprimer_categorie)),
            (v.table_tiers, v.btn_ajouter_tier, v.btn_modifier_tier, v.btn_supprimer_tier,
             (self.ajouter_tier, self.modifier_tier, self.supprimer_tier)),
        ):
            ajouter.clicked.connect(actions[0])
            modifier.clicked.connect(actions[1])
            supprimer.clicked.connect(actions[2])
            vue.doubleClicked.connect(lambda _, action=actions[1]: action())
            vue.itemSelectionChanged.connect(lambda vue=vue, b=(modifier, supprimer): self._activer(vue, b))
            self._activer(vue, (modifier, supprimer))

    def _activer(self, vue, boutons):
        """Modifier et Supprimer ne sont utilisables qu'avec un élément sélectionné."""
        actif = self.vue.id_selectionne(vue) is not None
        for b in boutons:
            b.setEnabled(actif)

    def rafraichir(self, donnees):
        self.donnees = d = donnees
        v = self.vue
        v.afficher_comptes(d.comptes)
        v.afficher_categories(d.categories)
        v.afficher_tiers(d.tiers)
        ex = d.exercice
        v.afficher_association(d.nom_association, QDate(ex.debut.year, ex.debut.month, ex.debut.day),
                               QDate(ex.fin.year, ex.fin.month, ex.fin.day))
        v.titre_association.setText(f"Association et exercice {ex.libelle}")
        v.label_chemin_base.setText(f"OdinFinance {QApplication.applicationVersion()}\n"
                                    f"Base de données : {self.principal.chemin_base}")
        dossier = self.principal.dossier_sauvegarde()
        v.label_dossier_sauvegarde.setText(
            f"Sauvegardes : {dossier}" if dossier else
            "Sauvegardes : aucun dossier choisi, les copies restent sur ce PC. "
            "Choisissez un dossier OneDrive, Google Drive ou Dropbox pour les mettre à l'abri.")

    def _apres_modification(self, message: str):
        self.principal.recharger()
        self.principal.message(message)

    # --- Association et exercice ---
    def enregistrer_association(self):
        v = self.vue
        v.champ_nom_association.effacer_erreur()
        v.champ_fin.effacer_erreur()
        nom = v.nom_association_input.text().strip()
        debut, fin = v.debut_input.date().toPyDate(), v.fin_input.date().toPyDate()
        valide = True
        if not nom:
            v.champ_nom_association.afficher_erreur("Indiquez le nom de l'association : il figure sur le bilan.")
            valide = False
        if fin <= debut:
            v.champ_fin.afficher_erreur("La fin de l'exercice doit être après son début.")
            valide = False
        elif (fin - debut).days > DUREE_MAX_EXERCICE:
            v.champ_fin.afficher_erreur("Un exercice dure au plus deux ans.")
            valide = False
        if not valide:
            return
        nouveau = Exercice(debut, fin)
        try:
            self.queries.enregistrer_exercice(self.donnees.exercice, nouveau)
        except ErreurMetier as e:
            v.champ_fin.afficher_erreur(str(e))
            return
        self.queries.set_parametre("nom_association", nom)
        self.principal.choisir_exercice(nouveau)
        self._apres_modification(f"Exercice enregistré : du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}.")

    def nouvel_exercice(self):
        suivant = self.donnees.exercices[-1].suivant()
        self.queries.enregistrer_exercice(None, suivant)
        self.principal.choisir_exercice(suivant)
        self._apres_modification(f"Exercice {suivant.libelle} créé : il démarre avec les soldes de clôture du précédent.")

    def ouvrir_dossier(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(self.principal.chemin_base)))

    def importer(self):
        source, _ = QFileDialog.getOpenFileName(
            self.vue, "Importer une base ou un bilan", "",
            "Base OdinFinance ou bilan Excel (*.db *.xlsx);;Base OdinFinance (*.db);;Bilan financier Excel (*.xlsx)")
        if not source:
            return
        try:
            if source.lower().endswith(".xlsx"):
                self._importer_bilan(source)
            else:
                self._importer_base(source)
        except ErreurMetier as e:
            signaler_erreur(self.vue, "Import impossible", str(e))

    def _importer_base(self, source: str):
        if not confirmer(self.vue, "Importer une base",
                         f"Remplacer toutes les données actuelles par celles de « {os.path.basename(source)} » ?\n"
                         "Une sauvegarde des données actuelles est faite avant.", "Remplacer"):
            return
        if not self.principal.sauvegarder("avant import"):
            return
        self.queries.db.importer(source)
        self.principal.settings.remove("exercice")  # l'exercice affiché peut ne plus exister
        self._apres_modification(f"Base « {os.path.basename(source)} » importée. Les données précédentes sont sauvegardées.")

    def _importer_bilan(self, source: str):
        bilan = lire_bilan(source)
        ex = bilan.exercice
        existantes = self.queries.compter_operations_periode(ex)
        question = (f"Importer l'exercice du {ex.debut:%d/%m/%Y} au {ex.fin:%d/%m/%Y} depuis « {os.path.basename(source)} » ?\n"
                    f"{len(bilan.operations)} opération(s) sur {len(bilan.comptes)} compte(s) ; soldes d'ouverture : "
                    + ", ".join(f"{nom} {formater_montant(solde)}" for _, nom, solde in bilan.comptes) + ".")
        if existantes:
            question += f"\n\nLes {existantes} opération(s) déjà saisies sur cet exercice seront remplacées."
        question += "\nUne sauvegarde des données actuelles est faite avant."
        if not confirmer(self.vue, "Importer un bilan Excel", question, "Importer"):
            return
        if not self.principal.sauvegarder("avant import"):
            return
        avertissements = self.queries.importer_exercice(bilan)
        self.principal.choisir_exercice(ex)
        self._apres_modification(f"Exercice {ex.libelle} importé : {len(bilan.operations)} opération(s).")
        if avertissements:
            signaler_erreur(self.vue, "Import terminé : à vérifier", "\n\n".join(avertissements))

    # --- Comptes ---
    def _compte(self):
        identifiant = self.vue.id_selectionne(self.vue.table_comptes)
        return next((c for c in self.donnees.comptes if c.id == identifiant), None)

    def ajouter_compte(self):
        if editer_avec_dialogue(DialogueCompte(self.vue), self.queries.ajouter_compte):
            self._apres_modification("Compte ajouté.")

    def modifier_compte(self):
        compte = self._compte()
        if compte and editer_avec_dialogue(DialogueCompte(self.vue, compte),
                                           lambda *valeurs: self.queries.modifier_compte(compte.id, *valeurs)):
            self._apres_modification("Compte mis à jour.")

    def supprimer_compte(self):
        compte = self._compte()
        if not compte:
            return
        operations = self.queries.compter_operations_compte(compte.id)
        question = f"Supprimer le compte « {compte.nom} » ?"
        if operations:
            question += (f"\n\nSes {operations} opération(s), tous exercices confondus (virements vers ou depuis ce "
                         "compte compris), seront supprimées aussi. Une sauvegarde est faite avant.")
        if not confirmer(self.vue, "Supprimer le compte", question,
                         f"Supprimer le compte et {operations} opération(s)" if operations else "Supprimer"):
            return
        if operations and not self.principal.sauvegarder("avant suppression"):
            return
        self._supprimer(lambda: self.queries.supprimer_compte(compte.id), f"Compte « {compte.nom} » supprimé.")

    # --- Catégories ---
    def _categorie(self):
        identifiant = self.vue.id_selectionne(self.vue.arbre_categories)
        return next((c for c in self.donnees.categories if c.id == identifiant), None)

    def ajouter_categorie(self):
        selection = self._categorie()
        dialogue = DialogueCategorie(self.vue, self.donnees.categories,
                                     type_flux=selection.type_flux if selection else None)
        if editer_avec_dialogue(dialogue, self.queries.ajouter_categorie):
            self._apres_modification("Catégorie ajoutée.")

    def modifier_categorie(self):
        categorie = self._categorie()
        if categorie and editer_avec_dialogue(
                DialogueCategorie(self.vue, self.donnees.categories, categorie),
                lambda *valeurs: self.queries.modifier_categorie(categorie.id, *valeurs)):
            self._apres_modification("Catégorie mise à jour.")

    def supprimer_categorie(self):
        categorie = self._categorie()
        if categorie and confirmer(self.vue, "Supprimer la catégorie",
                                   f"Supprimer la catégorie « {categorie.nom} » ?", "Supprimer"):
            self._supprimer(lambda: self.queries.supprimer_categorie(categorie.id),
                            f"Catégorie « {categorie.nom} » supprimée.")

    # --- Tiers ---
    def _tier(self):
        identifiant = self.vue.id_selectionne(self.vue.table_tiers)
        return next((t for t in self.donnees.tiers if t.id == identifiant), None)

    def ajouter_tier(self):
        if editer_avec_dialogue(DialogueTiers(self.vue), self.queries.ajouter_tier):
            self._apres_modification("Tiers ajouté.")

    def modifier_tier(self):
        tier = self._tier()
        if tier and editer_avec_dialogue(DialogueTiers(self.vue, tier),
                                         lambda *valeurs: self.queries.modifier_tier(tier.id, *valeurs)):
            self._apres_modification("Tiers mis à jour.")

    def supprimer_tier(self):
        tier = self._tier()
        if not tier:
            return
        utilisations = self.queries.compter_operations_tier(tier.id)
        question = f"Supprimer le tiers « {tier.nom} » ?"
        if utilisations:
            question += f"\n{utilisations} opération(s) le mentionnent : elles seront conservées, sans tiers."
        if confirmer(self.vue, "Supprimer le tiers", question, "Supprimer"):
            self._supprimer(lambda: self.queries.supprimer_tier(tier.id), f"Tiers « {tier.nom} » supprimé.")

    def _supprimer(self, action, message: str):
        try:
            action()
        except ErreurMetier as e:
            signaler_erreur(self.vue, "Suppression impossible", str(e))
            return
        self._apres_modification(message)
