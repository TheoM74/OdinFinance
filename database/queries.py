import sqlite3
from datetime import date

from database.db_manager import DBManager
from database.modeles import (
    VIREMENT, Categorie, Compte, ErreurMetier, Exercice, ExerciceImporte, Operation, Tiers,
)

PARAMETRES_DEFAUT = {
    "nom_association": "BDE ODIN",
}


class TresoQueries:
    def __init__(self, db_manager: DBManager):
        self.db = db_manager

    # --- Outils communs ---
    def _lire(self, sql: str, params=()):
        with self.db.connexion() as conn:
            return conn.execute(sql, params).fetchall()

    def _ecrire(self, sql: str, params=(), doublon: str | None = None) -> int:
        """Exécute une écriture et renvoie l'id inséré. `doublon` = message si une contrainte UNIQUE saute."""
        try:
            with self.db.connexion() as conn:
                return conn.execute(sql, params).lastrowid
        except sqlite3.IntegrityError as e:
            if doublon and "UNIQUE" in str(e):
                raise ErreurMetier(doublon) from e
            raise

    def _compter(self, sql: str, params=()) -> int:
        return self._lire(sql, params)[0][0]

    # --- PARAMÈTRES ---
    def get_parametre(self, cle: str, defaut: str | None = None) -> str | None:
        lignes = self._lire("SELECT valeur FROM parametres WHERE cle = ?", (cle,))
        return lignes[0]["valeur"] if lignes else PARAMETRES_DEFAUT.get(cle, defaut)

    def set_parametre(self, cle: str, valeur: str):
        self._ecrire(
            "INSERT INTO parametres (cle, valeur) VALUES (?, ?) ON CONFLICT(cle) DO UPDATE SET valeur = excluded.valeur",
            (cle, valeur),
        )

    # --- COMPTES ---
    def get_tous_comptes(self) -> list[Compte]:
        return [Compte(**dict(r)) for r in self._lire(
            "SELECT id, code, nom, solde_initial, ordre FROM comptes ORDER BY ordre, code, nom")]

    def ajouter_compte(self, code: str, nom: str, solde_initial: int) -> int:
        ordre = self._compter("SELECT COALESCE(MAX(ordre) + 1, 0) FROM comptes")
        return self._ecrire(
            "INSERT INTO comptes (code, nom, solde_initial, ordre) VALUES (?, ?, ?, ?)",
            (code, nom, solde_initial, ordre), doublon=f"Un compte « {nom} » existe déjà.")

    def modifier_compte(self, compte_id: int, code: str, nom: str, solde_initial: int):
        self._ecrire(
            "UPDATE comptes SET code = ?, nom = ?, solde_initial = ? WHERE id = ?",
            (code, nom, solde_initial, compte_id), doublon=f"Un compte « {nom} » existe déjà.")

    def compter_operations_compte(self, compte_id: int) -> int:
        return self._compter(
            "SELECT COUNT(*) FROM transactions WHERE compte_id = ? OR compte_destination_id = ?", (compte_id, compte_id))

    def supprimer_compte(self, compte_id: int):
        """Supprime le compte et toutes ses opérations (virements vers ou depuis ce compte compris)."""
        with self.db.connexion() as conn:
            conn.execute("DELETE FROM transactions WHERE compte_id = ? OR compte_destination_id = ?", (compte_id, compte_id))
            conn.execute("DELETE FROM comptes WHERE id = ?", (compte_id,))

    # --- EXERCICES ---
    def get_exercices(self) -> list[Exercice]:
        return [Exercice(date.fromisoformat(r["debut"]), date.fromisoformat(r["fin"]))
                for r in self._lire("SELECT debut, fin FROM exercices ORDER BY debut")]

    def enregistrer_exercice(self, ancien: Exercice | None, nouveau: Exercice):
        """Ajoute (ancien=None) ou modifie un exercice ; deux exercices ne peuvent pas se chevaucher."""
        for autre in self.get_exercices():
            if autre != ancien and nouveau.debut <= autre.fin and nouveau.fin >= autre.debut:
                raise ErreurMetier(f"Ces dates chevauchent l'exercice {autre.libelle} "
                                   f"(du {autre.debut:%d/%m/%Y} au {autre.fin:%d/%m/%Y}).")
        valeurs = (nouveau.debut.isoformat(), nouveau.fin.isoformat())
        if ancien is None:
            self._ecrire("INSERT INTO exercices (debut, fin) VALUES (?, ?)", valeurs)
        else:
            self._ecrire("UPDATE exercices SET debut = ?, fin = ? WHERE debut = ?", valeurs + (ancien.debut.isoformat(),))

    def assurer_exercices(self, aujourd_hui: date) -> list[Exercice]:
        """Crée les exercices manquants (un an chacun, à la suite des existants) pour couvrir toutes les opérations
        et la date du jour, puis renvoie la liste complète."""
        bornes = self._lire("SELECT MIN(date_transaction), MAX(date_transaction) FROM transactions")[0]
        dates = [aujourd_hui] + [date.fromisoformat(b) for b in bornes if b]
        plus_ancien, plus_recent = min(dates), max(dates)
        exercices = self.get_exercices() or [Exercice.par_defaut(plus_ancien)]
        while exercices[0].debut > plus_ancien:
            exercices.insert(0, exercices[0].precedent())
        while exercices[-1].fin < plus_recent:
            exercices.append(exercices[-1].suivant())
        with self.db.connexion() as conn:
            conn.executemany("INSERT OR IGNORE INTO exercices (debut, fin) VALUES (?, ?)",
                             [(e.debut.isoformat(), e.fin.isoformat()) for e in exercices])
        return self.get_exercices()

    def compter_operations_periode(self, exercice: Exercice) -> int:
        return self._compter("SELECT COUNT(*) FROM transactions WHERE date_transaction BETWEEN ? AND ?",
                             (exercice.debut.isoformat(), exercice.fin.isoformat()))

    def importer_exercice(self, donnees: ExerciceImporte) -> list[str]:
        """Remplace les opérations de l'exercice par celles d'un bilan Excel, en une seule transaction.

        Comptes, catégories et tiers inconnus sont créés. Si aucune opération n'existe avant l'exercice, le solde
        initial de chaque compte du fichier devient son solde d'ouverture. Renvoie les avertissements à afficher."""
        ex = donnees.exercice
        if ex not in self.get_exercices():
            self.enregistrer_exercice(None, ex)
        avertissements = []
        bornes = (ex.debut.isoformat(), ex.fin.isoformat())
        with self.db.connexion() as conn:
            conn.execute("DELETE FROM transactions WHERE date_transaction BETWEEN ? AND ?", bornes)

            comptes = {r["nom"]: r["id"] for r in conn.execute("SELECT id, nom FROM comptes")}
            for code, nom, _ in donnees.comptes:
                if nom not in comptes:
                    ordre = conn.execute("SELECT COALESCE(MAX(ordre) + 1, 0) FROM comptes").fetchone()[0]
                    comptes[nom] = conn.execute("INSERT INTO comptes (code, nom, ordre) VALUES (?, ?, ?)",
                                                (code, nom, ordre)).lastrowid
            anterieures = conn.execute("SELECT COUNT(*) FROM transactions WHERE date_transaction < ?",
                                       (bornes[0],)).fetchone()[0]
            for _, nom, ouverture in donnees.comptes:
                if not anterieures:
                    conn.execute("UPDATE comptes SET solde_initial = ? WHERE id = ?", (ouverture, comptes[nom]))
            if anterieures:
                avertissements.append("Des opérations existent avant cet exercice : les soldes initiaux des comptes "
                                      "n'ont pas été modifiés. Comparez les soldes d'ouverture avec le fichier.")

            categories = {r["nom"]: (r["id"], r["type_flux"]) for r in conn.execute("SELECT id, nom, type_flux FROM categories")}

            def categorie(nom: str, type_flux: str, parent: str | None) -> int:
                if nom in categories:
                    identifiant, type_existant = categories[nom]
                    if type_existant != type_flux:
                        raise ErreurMetier(f"La catégorie « {nom} » est une {type_existant.lower()} dans la base "
                                           f"et une {type_flux.lower()} dans le fichier : renommez l'une des deux.")
                    return identifiant
                parent_id = categorie(parent, type_flux, None) if parent else None
                identifiant = conn.execute("INSERT INTO categories (nom, type_flux, parent_id) VALUES (?, ?, ?)",
                                           (nom, type_flux, parent_id)).lastrowid
                categories[nom] = (identifiant, type_flux)
                return identifiant

            tiers = {r["nom"]: r["id"] for r in conn.execute("SELECT id, nom FROM tiers")}
            for op in donnees.operations:
                if op.compte not in comptes or (op.compte_destination and op.compte_destination not in comptes):
                    raise ErreurMetier(f"L'opération « {op.libelle} » vise un compte absent du fichier.")
                if not ex.contient(op.date):
                    raise ErreurMetier(f"L'opération « {op.libelle} » du {op.date:%d/%m/%Y} est hors de l'exercice.")
                virement = op.type_operation == VIREMENT
                tier_id = None
                if op.tiers and not virement:
                    if op.tiers not in tiers:
                        tiers[op.tiers] = conn.execute("INSERT INTO tiers (nom, type_tier) VALUES (?, ?)",
                                                       (op.tiers, op.type_tier)).lastrowid
                    tier_id = tiers[op.tiers]
                conn.execute("""
                    INSERT INTO transactions (date_transaction, description, montant_centimes, reference_facture,
                                              compte_id, categorie_id, compte_destination_id, tier_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """, (op.date.isoformat(), op.libelle, op.montant, None if virement else op.reference, comptes[op.compte],
                      None if virement else categorie(op.categorie, op.type_operation, op.categorie_parente),
                      comptes[op.compte_destination] if virement else None, tier_id))
        if donnees.categories_a_classer:
            avertissements.append("Le fichier ne précise pas les catégories : les opérations sont rangées dans "
                                  "« Recettes à classer » et « Dépenses à classer ». Reclassez-les dans le Journal.")
        return avertissements

    # --- CATÉGORIES ---
    def get_toutes_categories(self) -> list[Categorie]:
        return [Categorie(**dict(r)) for r in self._lire(
            "SELECT id, nom, type_flux, parent_id FROM categories ORDER BY type_flux DESC, nom")]

    def ajouter_categorie(self, nom: str, type_flux: str, parent_id: int | None = None) -> int:
        self._verifier_parent(None, type_flux, parent_id)
        return self._ecrire(
            "INSERT INTO categories (nom, type_flux, parent_id) VALUES (?, ?, ?)",
            (nom, type_flux, parent_id), doublon=f"Une catégorie « {nom} » existe déjà.")

    def modifier_categorie(self, categorie_id: int, nom: str, type_flux: str, parent_id: int | None):
        self._verifier_parent(categorie_id, type_flux, parent_id)
        ancien_type = self._lire("SELECT type_flux FROM categories WHERE id = ?", (categorie_id,))[0]["type_flux"]
        if ancien_type != type_flux:
            if self._compter("SELECT COUNT(*) FROM transactions WHERE categorie_id = ?", (categorie_id,)):
                raise ErreurMetier("Impossible de changer le type d'une catégorie déjà utilisée par des opérations.")
            if self._compter("SELECT COUNT(*) FROM categories WHERE parent_id = ?", (categorie_id,)):
                raise ErreurMetier("Impossible de changer le type d'une catégorie qui a des sous-catégories.")
        self._ecrire(
            "UPDATE categories SET nom = ?, type_flux = ?, parent_id = ? WHERE id = ?",
            (nom, type_flux, parent_id, categorie_id), doublon=f"Une catégorie « {nom} » existe déjà.")

    def _verifier_parent(self, categorie_id: int | None, type_flux: str, parent_id: int | None):
        """Un seul niveau de sous-catégorie, et le parent est du même type (recette ou dépense)."""
        if parent_id is None:
            return
        if parent_id == categorie_id:
            raise ErreurMetier("Une catégorie ne peut pas être sa propre catégorie parente.")
        parent = self._lire("SELECT type_flux, parent_id FROM categories WHERE id = ?", (parent_id,))
        if not parent:
            raise ErreurMetier("La catégorie parente n'existe plus.")
        if parent[0]["parent_id"] is not None:
            raise ErreurMetier("La catégorie parente est déjà une sous-catégorie : un seul niveau est possible.")
        if parent[0]["type_flux"] != type_flux:
            raise ErreurMetier("La catégorie parente doit être du même type (recette ou dépense).")
        if categorie_id is not None and self._compter(
                "SELECT COUNT(*) FROM categories WHERE parent_id = ?", (categorie_id,)):
            raise ErreurMetier("Cette catégorie a déjà des sous-catégories : elle ne peut pas devenir une sous-catégorie.")

    def supprimer_categorie(self, categorie_id: int):
        utilisations = self._compter("SELECT COUNT(*) FROM transactions WHERE categorie_id = ?", (categorie_id,))
        if utilisations:
            raise ErreurMetier(
                f"Cette catégorie est utilisée par {utilisations} opération(s). Changez leur catégorie avant de la supprimer.")
        if self._compter("SELECT COUNT(*) FROM categories WHERE parent_id = ?", (categorie_id,)):
            raise ErreurMetier("Cette catégorie a des sous-catégories. Supprimez-les ou déplacez-les d'abord.")
        self._ecrire("DELETE FROM categories WHERE id = ?", (categorie_id,))

    # --- TIERS ---
    def get_tous_tiers(self) -> list[Tiers]:
        return [Tiers(**dict(r)) for r in self._lire("SELECT id, nom, type_tier FROM tiers ORDER BY nom")]

    def ajouter_tier(self, nom: str, type_tier: str) -> int:
        return self._ecrire("INSERT INTO tiers (nom, type_tier) VALUES (?, ?)", (nom, type_tier),
                            doublon=f"Un tiers « {nom} » existe déjà.")

    def modifier_tier(self, tier_id: int, nom: str, type_tier: str):
        self._ecrire("UPDATE tiers SET nom = ?, type_tier = ? WHERE id = ?", (nom, type_tier, tier_id),
                     doublon=f"Un tiers « {nom} » existe déjà.")

    def compter_operations_tier(self, tier_id: int) -> int:
        return self._compter("SELECT COUNT(*) FROM transactions WHERE tier_id = ?", (tier_id,))

    def supprimer_tier(self, tier_id: int):
        """Les opérations liées sont conservées, sans tiers (ON DELETE SET NULL)."""
        self._ecrire("DELETE FROM tiers WHERE id = ?", (tier_id,))

    # --- OPÉRATIONS ---
    def get_toutes_operations(self) -> list[Operation]:
        lignes = self._lire("""
            SELECT t.id, t.date_transaction, t.description, t.montant_centimes, t.reference_facture,
                   t.compte_id, co.nom AS compte_nom,
                   t.categorie_id, ca.nom AS categorie_nom, ca.type_flux,
                   t.compte_destination_id, cd.nom AS compte_destination_nom,
                   t.tier_id, ti.nom AS tier_nom
            FROM transactions t
            JOIN comptes co ON co.id = t.compte_id
            LEFT JOIN categories ca ON ca.id = t.categorie_id
            LEFT JOIN comptes cd ON cd.id = t.compte_destination_id
            LEFT JOIN tiers ti ON ti.id = t.tier_id
            ORDER BY t.date_transaction DESC, t.id DESC
        """)
        return [Operation(
            id=r["id"], date=date.fromisoformat(r["date_transaction"]), libelle=r["description"],
            montant=r["montant_centimes"], reference=r["reference_facture"],
            compte_id=r["compte_id"], compte_nom=r["compte_nom"],
            categorie_id=r["categorie_id"], categorie_nom=r["categorie_nom"], type_flux=r["type_flux"],
            compte_destination_id=r["compte_destination_id"], compte_destination_nom=r["compte_destination_nom"],
            tier_id=r["tier_id"], tier_nom=r["tier_nom"],
        ) for r in lignes]

    def enregistrer_operation(self, operation_id: int | None, jour: date, libelle: str, montant: int,
                              reference: str | None, compte_id: int, categorie_id: int | None,
                              compte_destination_id: int | None, tier_id: int | None) -> int:
        """Ajoute (operation_id=None) ou met à jour une opération. Renvoie son id."""
        valeurs = (jour.isoformat(), libelle, montant, reference, compte_id, categorie_id, compte_destination_id, tier_id)
        if operation_id is None:
            return self._ecrire("""
                INSERT INTO transactions (date_transaction, description, montant_centimes, reference_facture,
                                          compte_id, categorie_id, compte_destination_id, tier_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, valeurs)
        self._ecrire("""
            UPDATE transactions
            SET date_transaction = ?, description = ?, montant_centimes = ?, reference_facture = ?,
                compte_id = ?, categorie_id = ?, compte_destination_id = ?, tier_id = ?
            WHERE id = ?
        """, valeurs + (operation_id,))
        return operation_id

    def supprimer_operation(self, operation_id: int):
        self._ecrire("DELETE FROM transactions WHERE id = ?", (operation_id,))
