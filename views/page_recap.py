from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QScrollArea, QTableWidget, QTableWidgetItem,
    QToolTip, QVBoxLayout, QWidget,
)

from services.bilan import ResumeExercice
from services.montants import MOIS, formater_montant
from views.page_synthese import DROITE, TableResultat
from views.theme import rafraichir_style, theme_actuel
from views.widgets import Panneau, TitreSection, bouton, etiquette

# Abréviations usuelles : « jui. » confondrait juin et juillet
MOIS_COURTS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


class GraphiqueMois(QWidget):
    """Recettes et dépenses de chaque mois, en barres groupées. Le survol d'un mois affiche ses montants."""

    MARGE_BAS, MARGE_HAUT, MARGE_GAUCHE = 26, 12, 8

    def __init__(self):
        super().__init__()
        self.mois: list[tuple[int, int, int, int]] = []
        self.setMinimumHeight(230)
        self.setMouseTracking(True)

    def afficher(self, mois: list[tuple[int, int, int, int]]):
        self.mois = mois
        self.setAccessibleDescription("; ".join(
            f"{MOIS[m - 1]} {a} : recettes {formater_montant(r)}, dépenses {formater_montant(d)}" for a, m, r, d in mois))
        self.update()

    def _zone(self) -> QRectF:
        return QRectF(self.MARGE_GAUCHE, self.MARGE_HAUT, self.width() - 2 * self.MARGE_GAUCHE,
                      self.height() - self.MARGE_HAUT - self.MARGE_BAS)

    def _colonne(self, x: float) -> int | None:
        zone = self._zone()
        if not self.mois or not zone.left() <= x < zone.right():
            return None
        return int((x - zone.left()) / (zone.width() / len(self.mois)))

    def paintEvent(self, _):
        theme = theme_actuel()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        zone = self._zone()
        maximum = max((max(r, d) for _, _, r, d in self.mois), default=0)

        p.setPen(QPen(theme.couleur("trait"), 1))
        for fraction in (0.25, 0.5, 0.75):  # repères horizontaux discrets
            y = zone.bottom() - zone.height() * fraction
            p.drawLine(QPointF(zone.left(), y), QPointF(zone.right(), y))
        p.setPen(QPen(theme.couleur("trait_fort"), 1))
        p.drawLine(zone.bottomLeft(), zone.bottomRight())
        if not self.mois:
            return

        largeur = zone.width() / len(self.mois)
        barre = max(3.0, min(18.0, largeur * 0.3))
        metriques = QFontMetrics(self.font())
        for i, (annee, mois, recettes, depenses) in enumerate(self.mois):
            centre = zone.left() + largeur * (i + 0.5)
            for montant, decalage, couleur in ((recettes, -barre - 1, "positif"), (depenses, 1, "danger")):
                if montant and maximum:
                    hauteur = max(1.0, zone.height() * montant / maximum)
                    p.fillRect(QRectF(centre + decalage, zone.bottom() - hauteur, barre, hauteur), theme.couleur(couleur))
            p.setPen(theme.couleur("texte_doux"))
            texte = MOIS_COURTS[mois - 1]
            p.drawText(QRectF(centre - largeur / 2, zone.bottom() + 4, largeur, metriques.height()),
                       Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, texte)

    def mouseMoveEvent(self, evenement):
        i = self._colonne(evenement.position().x())
        if i is None:
            QToolTip.hideText()
            return
        annee, mois, recettes, depenses = self.mois[i]
        QToolTip.showText(evenement.globalPosition().toPoint(),
                          f"{MOIS[mois - 1].capitalize()} {annee}\nRecettes : {formater_montant(recettes)}\n"
                          f"Dépenses : {formater_montant(depenses)}\nSolde du mois : {formater_montant(recettes - depenses, signe=True)}",
                          self)


def _legende(texte: str, couleur: str) -> QWidget:
    """Pastille carrée + libellé, pour la légende du graphique."""
    ligne = QWidget()
    disposition = QHBoxLayout(ligne)
    disposition.setContentsMargins(0, 0, 0, 0)
    disposition.setSpacing(6)
    pastille = QFrame()
    pastille.setFixedSize(10, 10)
    pastille.setProperty("pastille", couleur)
    disposition.addWidget(pastille)
    disposition.addWidget(etiquette(texte, "aide"))
    return ligne


class PageRecap(QScrollArea):
    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        contenu = QWidget()
        contenu.setObjectName("page")
        self.setWidget(contenu)
        grille = QGridLayout(contenu)
        grille.setContentsMargins(28, 24, 28, 24)
        grille.setSpacing(20)
        grille.addWidget(etiquette("Récap", "titre-page"), 0, 0, 1, 2)
        grille.addWidget(self._panneau_comparatif(), 1, 0, 1, 2)
        grille.addWidget(self._panneau_mois(), 2, 0)
        grille.addWidget(self._panneau_postes(), 2, 1)
        grille.addWidget(self._panneau_sauvegardes(), 3, 0, 1, 2)
        grille.setColumnStretch(0, 3)
        grille.setColumnStretch(1, 2)
        grille.setRowStretch(4, 1)

    def _panneau_comparatif(self) -> Panneau:
        p = Panneau()
        p.contenu.addWidget(TitreSection("Comparatif des exercices"))
        self.table_exercices = QTableWidget(0, 6)
        self.table_exercices.setHorizontalHeaderLabels(
            ["Exercice", "Recettes", "Dépenses", "Résultat", "Trésorerie", "Opérations"])
        entete = self.table_exercices.horizontalHeader()
        entete.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        entete.setDefaultAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        entete.setHighlightSections(False)
        self.table_exercices.verticalHeader().setVisible(False)
        self.table_exercices.verticalHeader().setDefaultSectionSize(34)
        self.table_exercices.setShowGrid(False)
        self.table_exercices.setAlternatingRowColors(True)
        self.table_exercices.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table_exercices.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_exercices.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        p.contenu.addWidget(self.table_exercices)
        aide = etiquette("Trésorerie : total des comptes à la clôture de l'exercice (à la date du jour pour l'exercice en cours).", "aide")
        p.contenu.addWidget(aide)
        return p

    def _panneau_mois(self) -> Panneau:
        p = Panneau()
        self.titre_mois = TitreSection("Mois par mois")
        p.contenu.addWidget(self.titre_mois)
        legende = QHBoxLayout()
        legende.setSpacing(18)
        legende.addWidget(_legende("Recettes", "positif"))
        legende.addWidget(_legende("Dépenses", "danger"))
        legende.addStretch()
        p.contenu.addLayout(legende)
        self.graphique = GraphiqueMois()
        p.contenu.addWidget(self.graphique, 1)
        return p

    def _panneau_postes(self) -> Panneau:
        p = Panneau()
        p.contenu.addWidget(TitreSection("Principaux postes"))
        self.top_depenses = TableResultat("Aucune dépense sur cet exercice.")
        self.top_recettes = TableResultat("Aucune recette sur cet exercice.")
        self.top_tiers = TableResultat("Aucun tiers renseigné sur cet exercice.")
        for titre, table in (("Dépenses", self.top_depenses), ("Recettes", self.top_recettes),
                             ("Tiers (recettes et dépenses)", self.top_tiers)):
            table.setHorizontalHeaderLabels([titre, "Montant"])
            table.setMinimumHeight(120)
            p.contenu.addWidget(table)
        return p

    def _panneau_sauvegardes(self) -> Panneau:
        p = Panneau()
        p.contenu.addWidget(TitreSection("Sauvegardes"))
        ligne = QHBoxLayout()
        ligne.setSpacing(20)
        bloc = QVBoxLayout()
        bloc.setSpacing(4)
        self.label_sauvegarde = etiquette("", None)
        self.label_sauvegarde.setWordWrap(True)
        self.label_sauvegarde.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label_base = etiquette("", "aide")
        self.label_base.setWordWrap(True)
        bloc.addWidget(self.label_sauvegarde)
        bloc.addWidget(self.label_base)
        ligne.addLayout(bloc, 1)
        self.btn_choisir_dossier = bouton("Choisir le dossier…", None, "dossier",
                                          "Choisir un dossier synchronisé (OneDrive, Google Drive, Dropbox…)")
        self.btn_sauvegarder = bouton("Sauvegarder maintenant", "primaire", None,
                                      "Copier la base dans le dossier de sauvegarde")
        ligne.addWidget(self.btn_choisir_dossier, 0, Qt.AlignmentFlag.AlignVCenter)
        ligne.addWidget(self.btn_sauvegarder, 0, Qt.AlignmentFlag.AlignVCenter)
        p.contenu.addLayout(ligne)
        return p

    # --- Affichage ---
    def afficher_exercices(self, resumes: list[ResumeExercice], courant):
        theme = theme_actuel()
        self.table_exercices.setRowCount(len(resumes))
        for i, r in enumerate(reversed(resumes)):  # le plus récent en haut
            valeurs = [f"{r.exercice.libelle}{' (affiché)' if r.exercice == courant else ''}",
                       formater_montant(r.recettes), formater_montant(r.depenses),
                       formater_montant(r.resultat, signe=True), formater_montant(r.tresorerie_cloture),
                       str(r.nb_operations)]
            for col, valeur in enumerate(valeurs):
                item = QTableWidgetItem(valeur)
                item.setTextAlignment(DROITE if col else Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                if col == 3 and r.resultat:
                    item.setForeground(theme.couleur("positif" if r.resultat > 0 else "danger"))
                if r.exercice == courant:
                    police = item.font()
                    police.setBold(True)
                    item.setFont(police)
                self.table_exercices.setItem(i, col, item)
        # Hauteur ajustée aux lignes : pas de vide sous un tableau de deux ou trois exercices
        self.table_exercices.setFixedHeight(self.table_exercices.horizontalHeader().sizeHint().height()
                                            + 34 * len(resumes) + 2 * self.table_exercices.frameWidth())
        self.table_exercices.horizontalHeaderItem(0).setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

    def afficher_postes(self, depenses: list[tuple[str, int]], recettes: list[tuple[str, int]], tiers: list[tuple[str, int]]):
        for table, lignes in ((self.top_depenses, depenses), (self.top_recettes, recettes), (self.top_tiers, tiers)):
            table.afficher_paires(lignes)

    def afficher_sauvegarde(self, texte: str, alerte: bool, detail_base: str):
        self.label_sauvegarde.setText(texte)
        self.label_sauvegarde.setProperty("role", "erreur" if alerte else None)
        rafraichir_style(self.label_sauvegarde)
        self.label_base.setText(detail_base)
