"""Relecture d'un bilan financier Excel (celui qu'exporte OdinFinance, ou le classeur d'origine de l'association,
qui a la même mise en page) pour recréer les opérations d'un exercice.

Deux sources, de la plus fidèle à la moins fidèle :
1. la feuille masquée « Données OdinFinance » des exports récents : catégories, tiers et virements exacts ;
2. sinon les journaux de la feuille « Bilan financier » : Débit = recette, Crédit = dépense, rangées dans des
   catégories « à classer » ; une sortie et une entrée de même date, montant et libellé sur deux comptes
   différents redeviennent un virement interne.
"""
import os
import re
from datetime import date, datetime
from decimal import Decimal

import openpyxl

from database.modeles import (
    DEPENSE, RECETTE, VIREMENT, ErreurMetier, Exercice, ExerciceImporte, OperationImportee,
)
from services.export_excel import COLONNES_DONNEES, FEUILLE_DONNEES

TAILLE_MAX = 20 * 1024 * 1024  # un bilan pèse quelques dizaines de Ko : au-delà, fichier suspect (archive piégée)
A_CLASSER = {RECETTE: "Recettes à classer", DEPENSE: "Dépenses à classer"}
LIGNES_CALCULEES = ("sous-total", "variation du mois", "total de l'exercice", "solde de")
PERIODE = re.compile(r"du (\d{2}/\d{2}/\d{4}) au (\d{2}/\d{2}/\d{4})")


def _jour(valeur) -> date | None:
    if isinstance(valeur, datetime):
        return valeur.date()
    return valeur if isinstance(valeur, date) else None


def _centimes(valeur) -> int | None:
    """Montant d'une cellule en centimes ; None si la cellule ne contient pas un nombre (formule non calculée…)."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return None
    return int((Decimal(str(valeur)) * 100).quantize(Decimal(1)))


def _texte(valeur) -> str:
    return str(valeur).strip() if valeur is not None else ""


def lire_bilan(chemin: str) -> ExerciceImporte:
    if os.path.getsize(chemin) > TAILLE_MAX:
        raise ErreurMetier("Ce fichier est trop volumineux pour être un bilan financier.")
    try:
        # data_only : valeurs calculées par Excel au dernier enregistrement, pas le texte des formules
        classeur = openpyxl.load_workbook(chemin, read_only=True, data_only=True)
    except Exception as e:  # zip invalide, XML refusé, format inconnu…
        raise ErreurMetier("Ce fichier n'est pas un classeur Excel lisible (.xlsx).") from e
    try:
        journaux = classeur["Bilan financier"] if "Bilan financier" in classeur.sheetnames else classeur.worksheets[0]
        lignes = [list(l) for l in journaux.iter_rows(values_only=True)]
        donnees = ([list(l) for l in classeur[FEUILLE_DONNEES].iter_rows(values_only=True)]
                   if FEUILLE_DONNEES in classeur.sheetnames else None)
    finally:
        classeur.close()

    comptes, operations = _lire_journaux(lignes)
    if not comptes:
        raise ErreurMetier("Aucun journal de compte trouvé : ce classeur n'a pas la mise en page du bilan financier "
                           "(colonnes Date, Libellé, Somme en Débit et en Crédit).")
    a_classer = donnees is None
    if donnees is not None:
        operations = _lire_donnees(donnees)
    exercice = _exercice(lignes, operations)
    return ExerciceImporte(exercice, comptes, operations, a_classer)


def _exercice(lignes: list[list], operations: list[OperationImportee]) -> Exercice:
    """Période écrite sous le titre (« Exercice du 01/04/2025 au 31/03/2026 »), sinon déduite des opérations."""
    for ligne in lignes[:6]:
        for valeur in ligne:
            trouve = PERIODE.search(_texte(valeur))
            if trouve:
                debut, fin = (datetime.strptime(d, "%d/%m/%Y").date() for d in trouve.groups())
                if fin > debut:
                    return Exercice(debut, fin)
    if not operations:
        raise ErreurMetier("Impossible de trouver la période de l'exercice dans ce fichier.")
    return Exercice.par_defaut(min(op.date for op in operations))


def _lire_journaux(lignes: list[list]) -> tuple[list[tuple[str, str, int]], list[OperationImportee]]:
    """Blocs « Date | Libellé | Somme » côté Débit puis côté Crédit, un bloc par compte, côte à côte."""
    entete = next((i for i, l in enumerate(lignes) if any(_texte(v).lower() == "date" for v in l)), None)
    if entete is None:
        return [], []
    ligne_entete = lignes[entete]
    colonnes = [c for c, v in enumerate(ligne_entete) if _texte(v).lower() == "date"]
    blocs = [c for c in colonnes if c + 3 in colonnes and c - 3 not in colonnes]  # colonne Date côté Débit

    comptes, mouvements = [], []  # mouvements : (date, libellé, montant, compte, entrée ?)
    for col in blocs:
        titre = next((_texte(lignes[i][col]) for i in range(entete - 1, max(-1, entete - 4), -1)
                      if col < len(lignes[i]) and _texte(lignes[i][col])
                      and "débit" not in _texte(lignes[i][col]).lower()), "")
        code, _, nom = titre.partition(" - ")
        code, nom = (code.strip(), nom.strip()) if nom else ("", titre)
        if not nom:
            continue
        ouverture = None
        for ligne in lignes[entete + 1:]:
            for cote, entree in ((col, True), (col + 3, False)):
                jour, libelle, montant = (ligne[cote + k] if cote + k < len(ligne) else None for k in range(3))
                jour, libelle, montant = _jour(jour), _texte(libelle), _centimes(montant)
                if jour is None or montant is None or not libelle:
                    continue
                if libelle.lower().startswith(LIGNES_CALCULEES):
                    if ouverture is None and entree and libelle.lower().startswith("solde de"):
                        ouverture = montant  # première ligne : solde reporté
                    continue
                ouverture = ouverture if ouverture is not None else 0
                if montant > 0:
                    mouvements.append((jour, libelle, montant, nom, entree))
        comptes.append((code, nom, ouverture or 0))
    return comptes, _rapprocher_virements(mouvements)


def _rapprocher_virements(mouvements: list[tuple]) -> list[OperationImportee]:
    sorties = [m for m in mouvements if not m[4]]
    operations = []
    for jour, libelle, montant, compte, entree in mouvements:
        if not entree:
            continue
        jumelle = next((s for s in sorties if s[:3] == (jour, libelle, montant) and s[3] != compte), None)
        if jumelle:
            sorties.remove(jumelle)
            operations.append(OperationImportee(jour, libelle, montant, jumelle[3], VIREMENT, compte_destination=compte))
        else:
            operations.append(OperationImportee(jour, libelle, montant, compte, RECETTE, A_CLASSER[RECETTE]))
    operations += [OperationImportee(j, l, m, c, DEPENSE, A_CLASSER[DEPENSE]) for j, l, m, c, _ in sorties]
    return sorted(operations, key=lambda op: op.date)


def _lire_donnees(lignes: list[list]) -> list[OperationImportee]:
    if not lignes or [_texte(v) for v in lignes[0][:len(COLONNES_DONNEES)]] != COLONNES_DONNEES:
        raise ErreurMetier("La feuille « Données OdinFinance » a été modifiée : elle ne peut pas être relue.")
    operations = []
    for numero, ligne in enumerate(lignes[1:], 2):
        ligne = (ligne + [None] * len(COLONNES_DONNEES))[:len(COLONNES_DONNEES)]
        jour, libelle, montant, type_op, compte, categorie, parent, destination, tiers, type_tier, reference = ligne
        if all(v is None for v in ligne):
            continue
        jour, type_op = _jour(jour), _texte(type_op)
        valide = (jour and _texte(libelle) and isinstance(montant, int) and montant > 0 and _texte(compte)
                  and (type_op == VIREMENT and _texte(destination) and _texte(destination) != _texte(compte)
                       or type_op in (RECETTE, DEPENSE) and _texte(categorie)))
        if not valide:
            raise ErreurMetier(f"Ligne {numero} de la feuille « Données OdinFinance » incomplète ou invalide.")
        operations.append(OperationImportee(
            jour, _texte(libelle)[:200], montant, _texte(compte), type_op,
            categorie=_texte(categorie) or None, categorie_parente=_texte(parent) or None,
            compte_destination=_texte(destination) or None, tiers=_texte(tiers) or None,
            type_tier=_texte(type_tier) if _texte(type_tier) in ("PHYSIQUE", "MORAL") else "MORAL",
            reference=_texte(reference) or None,
        ))
    return operations
