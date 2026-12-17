"""Calculs du bilan, sans dépendance à Qt ni à la base : utilisés par l'écran Synthèse et l'export Excel."""
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta

from database.modeles import DEPENSE, RECETTE, Categorie, Compte, Exercice, Operation  # Exercice : réexporté


def fin_de_mois(annee: int, mois: int) -> date:
    return date(annee, mois, monthrange(annee, mois)[1])


# --- Soldes ---
def solde_compte(compte: Compte, operations: list[Operation], jusqu_au: date | None = None, avant: date | None = None) -> int:
    """Solde en centimes : jusqu_au (inclus) ou avant (exclu) une date ; sans borne = solde actuel."""
    total = compte.solde_initial
    for op in operations:
        if (jusqu_au and op.date > jusqu_au) or (avant and op.date >= avant):
            continue
        total += op.mouvement(compte.id)
    return total


def soldes_par_compte(comptes: list[Compte], operations: list[Operation], jusqu_au: date | None = None) -> list[tuple[Compte, int]]:
    return [(c, solde_compte(c, operations, jusqu_au=jusqu_au)) for c in comptes]


# --- Compte de résultat ---
@dataclass
class LigneResultat:
    categorie: Categorie
    total: int  # inclut les sous-catégories
    sous_lignes: list[tuple[Categorie, int]] = field(default_factory=list)  # lignes « dont … »


@dataclass
class CompteResultat:
    produits: list[LigneResultat]
    charges: list[LigneResultat]

    @property
    def total_produits(self) -> int:
        return sum(l.total for l in self.produits)

    @property
    def total_charges(self) -> int:
        return sum(l.total for l in self.charges)

    @property
    def resultat(self) -> int:
        return self.total_produits - self.total_charges


def compte_resultat(categories: list[Categorie], operations: list[Operation], garder_vides: bool = True) -> CompteResultat:
    """Totaux par catégorie racine, avec le détail « dont » des sous-catégories. Les virements sont ignorés."""
    par_categorie: dict[int, int] = {}
    for op in operations:
        if op.categorie_id is not None:
            par_categorie[op.categorie_id] = par_categorie.get(op.categorie_id, 0) + op.montant

    racines = [c for c in categories if c.parent_id is None]
    enfants: dict[int, list[Categorie]] = {}
    for c in categories:
        if c.parent_id is not None:
            enfants.setdefault(c.parent_id, []).append(c)

    def lignes(type_flux: str) -> list[LigneResultat]:
        resultat = []
        for racine in (c for c in racines if c.type_flux == type_flux):
            sous = [(e, par_categorie.get(e.id, 0)) for e in sorted(enfants.get(racine.id, []), key=lambda c: c.nom)]
            total = par_categorie.get(racine.id, 0) + sum(m for _, m in sous)
            if garder_vides or total:
                resultat.append(LigneResultat(racine, total, [(e, m) for e, m in sous if garder_vides or m]))
        return resultat

    return CompteResultat(lignes(RECETTE), lignes(DEPENSE))


# --- Journal d'un compte (feuille 1 de l'export) ---
@dataclass(frozen=True)
class LigneJournal:
    date: date
    libelle: str
    montant: int
    debit: bool  # True = entrée d'argent sur le compte (colonne Débit du bilan)


@dataclass
class MoisJournal:
    annee: int
    mois: int
    lignes: list[LigneJournal]
    solde_fin: int

    @property
    def total_debit(self) -> int:
        return sum(l.montant for l in self.lignes if l.debit)

    @property
    def total_credit(self) -> int:
        return sum(l.montant for l in self.lignes if not l.debit)


@dataclass
class JournalCompte:
    compte: Compte
    date_ouverture: date
    solde_ouverture: int
    mois: list[MoisJournal]


def journal_compte(compte: Compte, operations: list[Operation], exercice: Exercice) -> JournalCompte:
    """Mouvements d'un compte sur l'exercice, regroupés par mois (seuls les mois avec mouvements sont gardés)."""
    ouverture = solde_compte(compte, operations, avant=exercice.debut)
    mouvements = sorted(
        (op for op in operations if exercice.contient(op.date) and op.mouvement(compte.id)),
        key=lambda op: (op.date, op.id),
    )
    mois_journal, solde = [], ouverture
    for annee, mois in exercice.mois():
        lignes = [
            LigneJournal(op.date, op.libelle, op.montant, op.mouvement(compte.id) > 0)
            for op in mouvements if (op.date.year, op.date.month) == (annee, mois)
        ]
        if lignes:
            solde += sum(l.montant if l.debit else -l.montant for l in lignes)
            mois_journal.append(MoisJournal(annee, mois, lignes, solde))
    return JournalCompte(compte, exercice.debut - timedelta(days=1), ouverture, mois_journal)


# --- Récap (écran multi-exercices) ---
@dataclass(frozen=True)
class ResumeExercice:
    exercice: Exercice
    recettes: int
    depenses: int
    tresorerie_cloture: int  # total des comptes à la clôture (ou à la date du jour si l'exercice est en cours)
    nb_operations: int

    @property
    def resultat(self) -> int:
        return self.recettes - self.depenses


def _total(operations: list[Operation], type_flux: str) -> int:
    return sum(op.montant for op in operations if op.type_flux == type_flux)


def resume_exercice(exercice: Exercice, comptes: list[Compte], operations: list[Operation], aujourd_hui: date) -> ResumeExercice:
    dans = [op for op in operations if exercice.contient(op.date)]
    cloture = min(exercice.fin, max(aujourd_hui, exercice.debut))
    tresorerie = sum(s for _, s in soldes_par_compte(comptes, operations, jusqu_au=cloture))
    return ResumeExercice(exercice, _total(dans, RECETTE), _total(dans, DEPENSE), tresorerie, len(dans))


def totaux_par_mois(exercice: Exercice, operations: list[Operation]) -> list[tuple[int, int, int, int]]:
    """(année, mois, recettes, dépenses) pour chaque mois de l'exercice, mois vides compris."""
    resultat = []
    for annee, mois in exercice.mois():
        du_mois = [op for op in operations if (op.date.year, op.date.month) == (annee, mois)]
        resultat.append((annee, mois, _total(du_mois, RECETTE), _total(du_mois, DEPENSE)))
    return resultat


def tiers_principaux(operations: list[Operation], nombre: int = 5) -> list[tuple[str, int]]:
    """Tiers qui pèsent le plus (recettes et dépenses confondues), du plus gros au plus petit."""
    volumes: dict[str, int] = {}
    for op in operations:
        if op.tier_nom and not op.est_virement:
            volumes[op.tier_nom] = volumes.get(op.tier_nom, 0) + op.montant
    return sorted(volumes.items(), key=lambda v: (-v[1], v[0]))[:nombre]
