"""Objets métier renvoyés par TresoQueries (à la place des tuples indexés par position)."""
from dataclasses import dataclass
from datetime import date, timedelta

RECETTE = "RECETTE"
DEPENSE = "DEPENSE"
VIREMENT = "VIREMENT"  # pas une catégorie : type d'opération entre deux comptes

LIBELLES_FLUX = {RECETTE: "Recette", DEPENSE: "Dépense", VIREMENT: "Virement interne"}
LIBELLES_TIERS = {"PHYSIQUE": "Personne physique", "MORAL": "Personne morale"}


class ErreurMetier(Exception):
    """Erreur prévue, affichable telle quelle à l'utilisateur."""


@dataclass(frozen=True)
class Compte:
    id: int
    code: str
    nom: str
    solde_initial: int  # centimes, avant toute opération enregistrée
    ordre: int = 0

    @property
    def libelle(self) -> str:
        return f"{self.code} · {self.nom}" if self.code else self.nom


@dataclass(frozen=True)
class Categorie:
    id: int
    nom: str
    type_flux: str
    parent_id: int | None = None


@dataclass(frozen=True)
class Tiers:
    id: int
    nom: str
    type_tier: str


@dataclass(frozen=True)
class Operation:
    id: int
    date: date
    libelle: str
    montant: int  # centimes, toujours positif : le sens vient du type
    reference: str | None
    compte_id: int
    compte_nom: str
    categorie_id: int | None = None
    categorie_nom: str | None = None
    type_flux: str | None = None  # RECETTE / DEPENSE, None pour un virement
    compte_destination_id: int | None = None
    compte_destination_nom: str | None = None
    tier_id: int | None = None
    tier_nom: str | None = None

    @property
    def est_virement(self) -> bool:
        return self.compte_destination_id is not None

    @property
    def type_operation(self) -> str:
        return VIREMENT if self.est_virement else self.type_flux

    def mouvement(self, compte_id: int) -> int:
        """Effet de l'opération sur le solde d'un compte, en centimes (positif = entrée d'argent)."""
        if self.est_virement:
            if compte_id == self.compte_destination_id:
                return self.montant
            if compte_id == self.compte_id:
                return -self.montant
            return 0
        if compte_id != self.compte_id:
            return 0
        return self.montant if self.type_flux == RECETTE else -self.montant


@dataclass(frozen=True)
class Exercice:
    debut: date
    fin: date

    @property
    def annee(self) -> int:
        """Année affichée dans le titre : celle de la clôture (« Bilan financier 2026 » pour avril 2025 → mars 2026)."""
        return self.fin.year

    def contient(self, jour: date) -> bool:
        return self.debut <= jour <= self.fin

    def mois(self) -> list[tuple[int, int]]:
        """Liste des (année, mois) couverts, dans l'ordre."""
        resultat, annee, mois = [], self.debut.year, self.debut.month
        while (annee, mois) <= (self.fin.year, self.fin.month):
            resultat.append((annee, mois))
            annee, mois = (annee + 1, 1) if mois == 12 else (annee, mois + 1)
        return resultat

    @staticmethod
    def par_defaut(aujourd_hui: date) -> "Exercice":
        """Exercice d'avril à mars, comme le bilan du BDE, contenant la date du jour."""
        annee = aujourd_hui.year if aujourd_hui.month >= 4 else aujourd_hui.year - 1
        return Exercice(date(annee, 4, 1), date(annee + 1, 3, 31))

    @property
    def libelle(self) -> str:
        """« 2025-2026 », ou « 2026 » pour un exercice calé sur l'année civile."""
        return str(self.fin.year) if self.debut.year == self.fin.year else f"{self.debut.year}-{self.fin.year}"

    def suivant(self) -> "Exercice":
        """Exercice d'un an qui commence le lendemain de la clôture."""
        debut = self.fin + timedelta(days=1)
        return Exercice(debut, _decaler_annee(debut, 1) - timedelta(days=1))

    def precedent(self) -> "Exercice":
        """Exercice d'un an qui se termine la veille de l'ouverture."""
        return Exercice(_decaler_annee(self.debut, -1), self.debut - timedelta(days=1))


def _decaler_annee(jour: date, annees: int) -> date:
    try:
        return jour.replace(year=jour.year + annees)
    except ValueError:  # 29 février -> 28 février
        return jour.replace(year=jour.year + annees, day=28)


@dataclass(frozen=True)
class OperationImportee:
    """Ligne relue dans un bilan Excel. Les noms (compte, catégorie, tiers) sont rapprochés de la base à l'import."""
    date: date
    libelle: str
    montant: int  # centimes, positif
    compte: str
    type_operation: str  # RECETTE, DEPENSE ou VIREMENT
    categorie: str | None = None
    categorie_parente: str | None = None
    compte_destination: str | None = None
    tiers: str | None = None
    type_tier: str = "MORAL"
    reference: str | None = None


@dataclass(frozen=True)
class ExerciceImporte:
    exercice: Exercice
    comptes: list[tuple[str, str, int]]  # (code, nom, solde d'ouverture en centimes)
    operations: list[OperationImportee]
    categories_a_classer: bool  # vrai si le fichier ne donnait pas les catégories des opérations
