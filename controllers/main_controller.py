import os
import sqlite3
from dataclasses import dataclass
from datetime import date

from PyQt6.QtCore import QSettings, QStandardPaths, QUrl
from PyQt6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PyQt6.QtWidgets import QFileDialog, QMessageBox

from controllers.journal_controller import JournalController
from controllers.commun import remplir_combo
from controllers.mise_a_jour_controller import MiseAJourController
from controllers.parametres_controller import ParametresController
from controllers.recap_controller import RecapController
from controllers.synthese_controller import SyntheseController
from database.modeles import Categorie, Compte, Exercice, Operation, Tiers
from database.queries import TresoQueries
from services import sauvegarde
from services.export_excel import exporter_bilan
from views.dialogues import bouton_message, signaler_erreur
from views.main_window import MainWindow
from views.theme import CYBERPUNK, GestionnaireTheme, Theme


@dataclass(frozen=True)
class Donnees:
    """Instantané de la base, partagé par les écrans après chaque modification."""
    nom_association: str
    exercice: Exercice  # exercice affiché
    exercices: list[Exercice]
    comptes: list[Compte]
    categories: list[Categorie]
    tiers: list[Tiers]
    operations: list[Operation]  # toutes les années : les soldes d'ouverture en dépendent

    @property
    def operations_exercice(self) -> list[Operation]:
        return [op for op in self.operations if self.exercice.contient(op.date)]


class MainController:
    def __init__(self, view: MainWindow, queries: TresoQueries, themes: GestionnaireTheme,
                 settings: QSettings, chemin_base: str):
        self.view = view
        self.queries = queries
        self.themes = themes
        self.settings = settings
        self.chemin_base = chemin_base
        self.donnees: Donnees | None = None

        self.synthese = SyntheseController(self)
        self.recap = RecapController(self)
        self.journal = JournalController(self)
        self.parametres = ParametresController(self)
        self.mise_a_jour = MiseAJourController(self)
        view.choix_exercice.currentIndexChanged.connect(self._sur_choix_exercice)

        view.btn_theme.clicked.connect(themes.basculer)
        view.btn_exporter.clicked.connect(self.exporter_bilan)
        QShortcut(QKeySequence("Ctrl+T"), view, activated=themes.basculer)
        QShortcut(QKeySequence("Ctrl+E"), view, activated=self.exporter_bilan)
        themes.theme_change.connect(self._sur_changement_theme)

        page = int(settings.value("page", 0))
        view.afficher_page(page if 0 <= page < view.pages.count() else 0)
        view.navigation.currentChanged.connect(lambda i: settings.setValue("page", i))

        self.recharger()
        self._libeller_bouton_theme(themes.theme)

    # --- Données ---
    def choisir_exercice(self, exercice: Exercice):
        self.settings.setValue("exercice", exercice.debut.isoformat())

    def recharger(self):
        """Relit la base et met à jour les écrans. Les exercices manquants (année écoulée) sont créés au passage."""
        aujourd_hui = date.today()
        exercices = self.queries.assurer_exercices(aujourd_hui)
        choisi = str(self.settings.value("exercice", ""))
        exercice = (next((e for e in exercices if e.debut.isoformat() == choisi), None)
                    or next((e for e in exercices if e.contient(aujourd_hui)), exercices[-1]))
        self.donnees = Donnees(
            nom_association=self.queries.get_parametre("nom_association"),
            exercice=exercice,
            exercices=exercices,
            comptes=self.queries.get_tous_comptes(),
            categories=self.queries.get_toutes_categories(),
            tiers=self.queries.get_tous_tiers(),
            operations=self.queries.get_toutes_operations(),
        )
        combo = self.view.choix_exercice
        remplir_combo(combo, [(e.libelle, e.debut.isoformat()) for e in reversed(exercices)])
        combo.blockSignals(True)
        combo.setCurrentIndex(combo.findData(exercice.debut.isoformat()))
        combo.blockSignals(False)
        combo.setToolTip(f"Exercice du {exercice.debut:%d/%m/%Y} au {exercice.fin:%d/%m/%Y} (dates modifiables dans Paramètres)")
        self.view.setWindowTitle(f"OdinFinance · {self.donnees.nom_association} · exercice {exercice.libelle}")
        self._afficher()

    def _sur_choix_exercice(self):
        debut = self.view.choix_exercice.currentData()
        if debut:
            self.settings.setValue("exercice", debut)
            self.recharger()
            self.message(f"Exercice {self.donnees.exercice.libelle} affiché.")

    def _afficher(self):
        for ecran in (self.synthese, self.recap, self.journal, self.parametres):
            ecran.rafraichir(self.donnees)

    # --- Sauvegarde ---
    def dossier_sauvegarde(self) -> str | None:
        """Dossier choisi par l'utilisateur (de préférence synchronisé avec un cloud), None s'il n'en a pas choisi."""
        dossier = self.settings.value("dossier_sauvegarde")
        return str(dossier) if dossier else None

    def sauvegarder(self, motif: str = "") -> str | None:
        """Copie la base dans le dossier de sauvegarde, ou à défaut dans le dossier « sauvegardes » local.
        Renvoie le chemin de la copie, None si elle a échoué (l'erreur est affichée)."""
        dossier = self.dossier_sauvegarde() or os.path.join(os.path.dirname(self.chemin_base), "sauvegardes")
        try:
            chemin = sauvegarde.sauvegarder(self.chemin_base, dossier)
        except (OSError, sqlite3.Error) as e:
            signaler_erreur(self.view, "Sauvegarde impossible",
                            f"La copie n'a pas pu être écrite dans « {dossier} » : {e}.\n"
                            "Vérifiez que le dossier existe et que le service de synchronisation est lancé.")
            return None
        self.message(f"Sauvegarde {motif + ' ' if motif else ''}enregistrée : {chemin}")
        if self.donnees:
            self.recap.rafraichir(self.donnees)  # date de la dernière sauvegarde
        return chemin

    def choisir_dossier_sauvegarde(self):
        actuel = self.dossier_sauvegarde() or QStandardPaths.writableLocation(QStandardPaths.StandardLocation.HomeLocation)
        dossier = QFileDialog.getExistingDirectory(
            self.view, "Dossier de sauvegarde (OneDrive, Google Drive, Dropbox…)", actuel)
        if dossier:
            self.settings.setValue("dossier_sauvegarde", dossier)
            self.sauvegarder("initiale")

    def message(self, texte: str):
        self.view.afficher_message(texte)

    # --- Thème ---
    def _libeller_bouton_theme(self, theme: Theme):
        texte = "Thème classique" if theme.id == CYBERPUNK.id else "Thème Cyberpunk"
        self.view.btn_theme.setToolTip(f"Passer au {texte.lower()} (Ctrl+T)")
        self.view.btn_theme.setAccessibleName(f"Passer au {texte.lower()}")

    def _sur_changement_theme(self, theme: Theme):
        self._libeller_bouton_theme(theme)
        if self.donnees:
            self._afficher()  # les couleurs des montants dans les tableaux dépendent du thème

    # --- Export ---
    def exporter_bilan(self):
        d = self.donnees
        dossier = self.settings.value("dossier_export") or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation)
        chemin, _ = QFileDialog.getSaveFileName(
            self.view, "Exporter le bilan financier",
            os.path.join(dossier, f"Bilan_financier_{d.exercice.annee}.xlsx"), "Classeur Excel (*.xlsx)")
        if not chemin:
            return
        if not chemin.lower().endswith(".xlsx"):
            chemin += ".xlsx"
        try:
            exporter_bilan(chemin, d.nom_association, d.exercice, d.comptes, d.categories, d.operations, d.tiers)
        except PermissionError:
            signaler_erreur(self.view, "Export impossible",
                            "Le fichier est sans doute ouvert dans Excel. Fermez-le puis relancez l'export.")
            return
        except OSError as e:
            signaler_erreur(self.view, "Export impossible", f"Le fichier n'a pas pu être écrit : {e.strerror}.")
            return

        self.settings.setValue("dossier_export", os.path.dirname(chemin))
        self.message(f"Bilan {d.exercice.annee} exporté : {chemin}")
        boite = QMessageBox(QMessageBox.Icon.Information, "Bilan exporté",
                            f"Le bilan financier {d.exercice.annee} a été enregistré.", parent=self.view)
        ouvrir = bouton_message(boite, "Ouvrir le fichier", QMessageBox.ButtonRole.AcceptRole, "primaire")
        bouton_message(boite, "Fermer", QMessageBox.ButtonRole.RejectRole)
        boite.exec()
        if boite.clickedButton() is ouvrir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(chemin))
