import os
import subprocess
import sys
import tarfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtCore import QStandardPaths, Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox, QProgressDialog

from services import mise_a_jour
from views.dialogues import bouton_message, signaler_erreur


def dossier_temporaire() -> str:
    return os.path.join(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation), "mise-a-jour")


class MiseAJourController:
    def __init__(self, principal):
        self.principal = principal
        self.view = principal.view
        self.vue = principal.view.page_parametres
        # QtNetwork plutôt que urllib : pas de thread, et certificats du système (absents de Python sur macOS)
        self.reseau = QNetworkAccessManager(self.view)
        self.release: mise_a_jour.Release | None = None  # version plus récente trouvée
        self.vue.label_version.setText(f"Version installée : {QApplication.applicationVersion()}")
        self.vue.btn_mise_a_jour.clicked.connect(lambda: self.installer() if self.release else self.verifier(manuel=True))
        self.view.btn_mise_a_jour.clicked.connect(self.installer)

    def _telecharger(self, url: str) -> QNetworkReply:
        requete = QNetworkRequest(QUrl(url))
        requete.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, "OdinFinance")
        requete.setTransferTimeout(30000)
        return self.reseau.get(requete)

    # --- Recherche ---
    def verifier(self, manuel: bool = False):
        """Cherche une version plus récente. Au démarrage (`manuel` faux), un échec reste silencieux."""
        self.vue.btn_mise_a_jour.setEnabled(False)
        reponse = self._telecharger(mise_a_jour.URL_API)
        reponse.finished.connect(lambda: self._sur_reponse(reponse, manuel))

    def _sur_reponse(self, reponse: QNetworkReply, manuel: bool):
        reponse.deleteLater()
        self.vue.btn_mise_a_jour.setEnabled(True)
        try:
            if reponse.error() != QNetworkReply.NetworkError.NoError:
                raise ValueError(reponse.errorString())
            release = mise_a_jour.lire_release(bytes(reponse.readAll()))
        except ValueError as e:
            if manuel:
                signaler_erreur(self.view, "Recherche impossible",
                                f"GitHub n'a pas pu être consulté : {e}.\nVérifiez votre connexion puis réessayez.")
            return
        installee = QApplication.applicationVersion()
        if mise_a_jour.numero(release.version) <= mise_a_jour.numero(installee):
            self.vue.label_version.setText(f"Version installée : {installee} (à jour)")
            return
        self.release = release
        self.vue.label_version.setText(f"Version installée : {installee}. La version {release.version} est disponible.")
        self.vue.btn_mise_a_jour.setText("Mettre à jour")
        self.view.label_mise_a_jour.setText(f"OdinFinance {release.version} est disponible.")
        self.view.bandeau_mise_a_jour.show()

    # --- Installation ---
    def installer(self):
        version = self.release.version
        cible = mise_a_jour.dossier_installation()
        if not cible or not self.release.url:
            if self._demander(f"OdinFinance {version} ne peut pas être installé automatiquement ici (application lancée "
                              "depuis les sources, renommée ou dans un dossier protégé, ou archive absente).\n"
                              "Ouvrir la page de téléchargement ?", "Ouvrir la page"):
                QDesktopServices.openUrl(QUrl(mise_a_jour.URL_PAGE))
            return
        if not self._demander(f"Installer OdinFinance {version} ?\nVos données sont conservées et une sauvegarde est "
                              "faite avant. L'application redémarre à la fin : terminez d'abord la saisie en cours.",
                              "Mettre à jour"):
            return

        self.progression = QProgressDialog(f"Téléchargement d'OdinFinance {version}…", "Annuler", 0, 0, self.view)
        self.progression.setWindowTitle("Mise à jour")
        self.progression.setWindowModality(Qt.WindowModality.WindowModal)
        self.progression.setAutoClose(False)
        self.progression.setAutoReset(False)
        self.progression.setMinimumDuration(0)
        reponse = self._telecharger(self.release.url)
        reponse.downloadProgress.connect(self._sur_progression)
        self.progression.canceled.connect(reponse.abort)
        reponse.finished.connect(lambda: self._sur_archive(reponse, cible))
        self.progression.show()

    def _demander(self, question: str, action: str) -> bool:
        boite = QMessageBox(QMessageBox.Icon.Question, "Mise à jour", question, parent=self.view)
        accepter = bouton_message(boite, action, QMessageBox.ButtonRole.AcceptRole, "primaire")
        bouton_message(boite, "Plus tard", QMessageBox.ButtonRole.RejectRole)
        boite.exec()
        return boite.clickedButton() is accepter

    def _sur_progression(self, recu: int, total: int):
        if total > 0:
            self.progression.setMaximum(total)
            self.progression.setValue(recu)

    def _sur_archive(self, reponse: QNetworkReply, cible: str):
        reponse.deleteLater()
        try:
            if reponse.error() == QNetworkReply.NetworkError.OperationCanceledError and self.progression.wasCanceled():
                return
            if reponse.error() != QNetworkReply.NetworkError.NoError:
                raise ValueError(reponse.errorString())
            self.progression.setCancelButton(None)
            self.progression.setLabelText("Préparation de la nouvelle version…")
            self.progression.setRange(0, 0)
            archive = bytes(reponse.readAll())
            with ThreadPoolExecutor(1) as fil:  # l'extraction dure plusieurs secondes : la fenêtre reste vivante
                tache = fil.submit(mise_a_jour.preparer, archive, self.release.sha256, dossier_temporaire())
                while not tache.done():
                    QApplication.processEvents()
                    time.sleep(0.02)
            nouvelle = tache.result()
            if not self.principal.sauvegarder("avant mise à jour"):
                return
            mise_a_jour.lancer(nouvelle, mise_a_jour.ARG_INSTALLER, cible, str(os.getpid()))
        except (OSError, ValueError, zipfile.BadZipFile, tarfile.TarError, subprocess.CalledProcessError) as e:
            signaler_erreur(self.view, "Mise à jour impossible",
                            f"La version actuelle est conservée : {e}.\nRéessayez plus tard.")
            return
        finally:
            self.progression.close()
        QApplication.quit()


def executer_installation(app: QApplication):
    """Partie exécutée par la nouvelle version, depuis le dossier temporaire (voir services/mise_a_jour.py)."""
    cible, pid = sys.argv[sys.argv.index(mise_a_jour.ARG_INSTALLER) + 1:][:2]
    fenetre = QLabel("Mise à jour d'OdinFinance en cours…\nL'application va redémarrer.")
    fenetre.setWindowTitle("OdinFinance")
    fenetre.setMargin(32)
    fenetre.show()
    app.processEvents()
    try:
        source = mise_a_jour.dossier_installation()
        if not source:
            raise OSError("fichiers de la nouvelle version introuvables")
        mise_a_jour.attendre_fermeture(int(pid))
        mise_a_jour.installer(source, cible)
    except OSError as e:
        signaler_erreur(fenetre, "Mise à jour impossible",
                        f"L'ancienne version est conservée : {e}.\nFermez toutes les fenêtres d'OdinFinance puis réessayez.")
        mise_a_jour.lancer(cible)
        return
    mise_a_jour.lancer(cible, mise_a_jour.ARG_TERMINEE)
