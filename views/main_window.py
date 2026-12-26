from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QMainWindow, QStackedWidget, QTabBar, QVBoxLayout, QWidget

from views.page_journal import PageJournal
from views.page_parametres import PageParametres
from views.page_recap import PageRecap
from views.page_synthese import PageSynthese
from views.widgets import FondApplication, Logo, bouton

PAGES = ["Synthèse", "Récap", "Journal", "Paramètres"]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("OdinFinance")
        self.resize(1320, 820)
        self.setMinimumSize(1080, 680)

        fond = FondApplication()
        self.setCentralWidget(fond)
        layout = QVBoxLayout(fond)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._creer_entete())
        layout.addWidget(self._creer_bandeau_mise_a_jour())

        self.pages = QStackedWidget()
        self.page_synthese = PageSynthese()
        self.page_recap = PageRecap()
        self.page_journal = PageJournal()
        self.page_parametres = PageParametres()
        for page in (self.page_synthese, self.page_recap, self.page_journal, self.page_parametres):
            self.pages.addWidget(page)
        layout.addWidget(self.pages, 1)
        self.navigation.currentChanged.connect(self.pages.setCurrentIndex)

        self.message_etat = QLabel()
        self.statusBar().addWidget(self.message_etat, 1)
        self.statusBar().setSizeGripEnabled(False)

        for i in range(len(PAGES)):
            QShortcut(QKeySequence(f"Ctrl+{i + 1}"), self, activated=lambda i=i: self.navigation.setCurrentIndex(i))

    def _creer_entete(self) -> QWidget:
        entete = QWidget()
        entete.setObjectName("entete")
        entete.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        ligne = QHBoxLayout(entete)
        ligne.setContentsMargins(24, 0, 16, 0)
        ligne.setSpacing(12)

        ligne.addWidget(Logo())
        ligne.addSpacing(8)
        self.navigation = QTabBar()
        self.navigation.setObjectName("navigation")
        self.navigation.setDrawBase(False)
        self.navigation.setExpanding(False)
        self.navigation.setUsesScrollButtons(False)
        for i, nom in enumerate(PAGES):
            self.navigation.addTab(nom)
            self.navigation.setTabToolTip(i, f"{nom} (Ctrl+{i + 1})")
        ligne.addWidget(self.navigation, 0, Qt.AlignmentFlag.AlignBottom)
        ligne.addStretch()

        # Choix de l'année comptable affichée : synthèse, journal, récap et export suivent ce choix.
        self.choix_exercice = QComboBox()
        self.choix_exercice.setToolTip("Exercice affiché (du début à la clôture). "
                                       "Une nouvelle année démarre avec les soldes de clôture de la précédente.")
        self.choix_exercice.setAccessibleName("Exercice affiché")
        self.choix_exercice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        ligne.addWidget(self.choix_exercice)
        # Icône seule : avec quatre onglets et le choix d'exercice, le libellé ne tient plus dans l'en-tête.
        self.btn_theme = bouton("", "icone", "theme")
        self.btn_exporter = bouton("Exporter", "primaire", "exporter",
                                   "Exporter le bilan financier de l'exercice au format Excel (Ctrl+E)")
        ligne.addWidget(self.btn_theme)
        ligne.addWidget(self.btn_exporter)
        return entete

    def _creer_bandeau_mise_a_jour(self) -> QWidget:
        """Affiché seulement quand une nouvelle version existe. Sous l'en-tête, où il ne reste plus de place."""
        self.bandeau_mise_a_jour = QWidget()
        ligne = QHBoxLayout(self.bandeau_mise_a_jour)
        ligne.setContentsMargins(28, 12, 16, 0)
        self.label_mise_a_jour = QLabel()
        self.btn_mise_a_jour = bouton("Mettre à jour", "primaire")
        ligne.addWidget(self.label_mise_a_jour)
        ligne.addStretch()
        ligne.addWidget(self.btn_mise_a_jour)
        self.bandeau_mise_a_jour.hide()
        return self.bandeau_mise_a_jour

    def afficher_message(self, texte: str):
        self.message_etat.setText(texte)

    def afficher_page(self, index: int):
        self.navigation.setCurrentIndex(index)
