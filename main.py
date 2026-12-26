import os
import shutil
import sys

from PyQt6.QtCore import QLocale, QSettings, QStandardPaths, QTimer
from PyQt6.QtWidgets import QApplication

from controllers.main_controller import MainController
from controllers.mise_a_jour_controller import dossier_temporaire, executer_installation
from database.db_manager import DBManager, chemin_base_historique
from database.queries import TresoQueries
from services.mise_a_jour import ARG_INSTALLER, ARG_TERMINEE
from views.main_window import MainWindow
from views.theme import GestionnaireTheme

VERSION = "2.2.0"
NOM_BASE = "tresorerie.db"


def chemin_base_donnees() -> str:
    """La base vit dans le dossier de données de l'utilisateur (et non plus dans le dossier de l'application,
    effacé à chaque mise à jour et en lecture seule sur macOS). Une base 1.x existante y est copiée."""
    dossier = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    chemin = os.path.join(dossier, NOM_BASE)
    ancienne = chemin_base_historique(NOM_BASE)
    if not os.path.exists(chemin) and os.path.exists(ancienne):
        os.makedirs(dossier, exist_ok=True)
        shutil.copy2(ancienne, chemin)
    return chemin


def main():
    app = QApplication(sys.argv)
    app.setOrganizationName("OdinFinance")
    app.setApplicationName("OdinFinance")
    app.setApplicationVersion(VERSION)
    QLocale.setDefault(QLocale(QLocale.Language.French, QLocale.Country.France))

    if "--autotest" in sys.argv:
        from verification import verifier
        sys.exit(verifier(app))
    if ARG_INSTALLER in sys.argv:
        executer_installation(app)
        return

    settings = QSettings()
    themes = GestionnaireTheme(app, settings)
    themes.appliquer()

    chemin_base = chemin_base_donnees()
    queries = TresoQueries(DBManager(chemin_base))

    view = MainWindow()
    if settings.value("geometrie"):
        view.restoreGeometry(settings.value("geometrie"))
    app.aboutToQuit.connect(lambda: settings.setValue("geometrie", view.saveGeometry()))
    controller = MainController(view, queries, themes, settings, chemin_base)  # référence gardée jusqu'à la fin
    app.aboutToQuit.connect(lambda: controller.sauvegarder("de fermeture"))

    view.show()
    controller.mise_a_jour.verifier()
    if ARG_TERMINEE in sys.argv:
        controller.message(f"OdinFinance a été mis à jour en version {VERSION}.")
        # Après un délai : l'installateur, lancé depuis ce dossier, doit d'abord se terminer
        QTimer.singleShot(5000, lambda: shutil.rmtree(dossier_temporaire(), ignore_errors=True))
    code = app.exec()
    themes.detacher()
    sys.exit(code)


if __name__ == "__main__":
    main()
