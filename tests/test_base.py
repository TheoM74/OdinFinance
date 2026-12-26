import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime

import openpyxl

from database.db_manager import VERSION_SCHEMA, DBManager
from database.modeles import DEPENSE, RECETTE, VIREMENT, ErreurMetier, Exercice
from database.queries import TresoQueries
from services import sauvegarde
from services.export_excel import exporter_bilan
from services.import_excel import lire_bilan

SCHEMA_V1 = """
    CREATE TABLE categories (id INTEGER PRIMARY KEY AUTOINCREMENT, nom TEXT NOT NULL UNIQUE,
        type_flux TEXT NOT NULL CHECK(type_flux IN ('RECETTE', 'DEPENSE')));
    CREATE TABLE tiers (id INTEGER PRIMARY KEY AUTOINCREMENT, nom TEXT NOT NULL UNIQUE,
        type_tier TEXT NOT NULL CHECK(type_tier IN ('PHYSIQUE', 'MORAL')));
    CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, date_transaction TEXT NOT NULL,
        description TEXT NOT NULL, montant REAL NOT NULL CHECK(montant >= 0), reference_facture TEXT,
        categorie_id INTEGER NOT NULL, tier_id INTEGER,
        FOREIGN KEY (categorie_id) REFERENCES categories(id) ON DELETE RESTRICT,
        FOREIGN KEY (tier_id) REFERENCES tiers(id) ON DELETE SET NULL);
    INSERT INTO categories (nom, type_flux) VALUES ('Cotisations', 'RECETTE'), ('Boissons', 'DEPENSE');
    INSERT INTO tiers (nom, type_tier) VALUES ('Métro', 'MORAL');
    INSERT INTO transactions (date_transaction, description, montant, reference_facture, categorie_id, tier_id)
    VALUES ('2025-10-01', 'Adhésions', 630.0, NULL, 1, NULL), ('2025-10-02', 'Achat Métro', 19.99, 'F1', 2, 1);
"""


class BaseTemporaire(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.chemin = os.path.join(self.dossier.name, "tresorerie.db")

    def tearDown(self):
        self.dossier.cleanup()


class TestSchema(BaseTemporaire):
    def test_base_neuve_avec_plan_de_depart(self):
        q = TresoQueries(DBManager(self.chemin))
        self.assertEqual([c.code for c in q.get_tous_comptes()], ["512", "507", "530 001", "530 002", "530 003"])
        adhesions = next(c for c in q.get_toutes_categories() if c.nom == "Adhésions")
        self.assertIsNotNone(adhesions.parent_id)
        self.assertEqual(q.get_parametre("nom_association"), "BDE ODIN")

    def test_migration_depuis_la_version_1(self):
        conn = sqlite3.connect(self.chemin)
        conn.executescript(SCHEMA_V1)
        conn.close()

        q = TresoQueries(DBManager(self.chemin))
        operations = sorted(q.get_toutes_operations(), key=lambda op: op.id)
        self.assertEqual([op.montant for op in operations], [63000, 1999])
        self.assertEqual({op.compte_nom for op in operations}, {"Compte courant"})
        self.assertEqual(operations[1].tier_nom, "Métro")
        with closing(sqlite3.connect(self.chemin)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], VERSION_SCHEMA)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        DBManager(self.chemin)  # une seconde ouverture ne refait pas la migration

    def test_import_d_une_base_v1(self):
        ancienne = os.path.join(self.dossier.name, "v1.db")
        with closing(sqlite3.connect(ancienne)) as conn:
            conn.executescript(SCHEMA_V1)
        db = DBManager(self.chemin)
        sauvegarde = db.importer(ancienne)
        self.assertTrue(os.path.exists(sauvegarde))
        self.assertEqual(len(TresoQueries(db).get_toutes_operations()), 2)
        with closing(sqlite3.connect(sauvegarde)) as conn:  # l'ancienne base 2.x reste intacte
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM comptes").fetchone()[0], 5)

    def test_import_refuse_un_fichier_quelconque(self):
        autre = os.path.join(self.dossier.name, "notes.db")
        with open(autre, "w", encoding="utf-8") as f:
            f.write("pas une base")
        with self.assertRaisesRegex(ErreurMetier, "pas une base OdinFinance"):
            DBManager(self.chemin).importer(autre)


class TestRegles(BaseTemporaire):
    def setUp(self):
        super().setUp()
        self.q = TresoQueries(DBManager(self.chemin))
        self.courant = self.q.get_tous_comptes()[0].id
        self.livret = self.q.get_tous_comptes()[1].id
        self.ventes = next(c.id for c in self.q.get_toutes_categories() if c.nom == "Ventes")

    def test_doublon_signale_lisiblement(self):
        with self.assertRaisesRegex(ErreurMetier, "existe déjà"):
            self.q.ajouter_categorie("Ventes", RECETTE)

    def test_sous_categorie_un_seul_niveau_et_meme_type(self):
        adhesions = next(c.id for c in self.q.get_toutes_categories() if c.nom == "Adhésions")
        with self.assertRaises(ErreurMetier):
            self.q.ajouter_categorie("Cotisation annuelle", RECETTE, adhesions)
        with self.assertRaises(ErreurMetier):
            self.q.ajouter_categorie("Matériel", DEPENSE, self.ventes)

    def test_suppressions_protegees(self):
        self.q.enregistrer_operation(None, date(2025, 5, 1), "Vente", 1000, None, self.courant, self.ventes, None, None)
        with self.assertRaisesRegex(ErreurMetier, "1 opération"):
            self.q.supprimer_categorie(self.ventes)

    def test_supprimer_un_compte_supprime_ses_operations(self):
        self.q.enregistrer_operation(None, date(2025, 5, 1), "Vente", 1000, None, self.courant, self.ventes, None, None)
        self.q.enregistrer_operation(None, date(2025, 5, 2), "Virement", 500, None, self.courant, None, self.livret, None)
        self.q.enregistrer_operation(None, date(2025, 5, 3), "Vente livret", 700, None, self.livret, self.ventes, None, None)
        self.assertEqual(self.q.compter_operations_compte(self.courant), 2)
        self.q.supprimer_compte(self.courant)
        self.assertNotIn(self.courant, [c.id for c in self.q.get_tous_comptes()])
        self.assertEqual([op.libelle for op in self.q.get_toutes_operations()], ["Vente livret"])

    def test_virement_vers_le_meme_compte_refuse_par_la_base(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.q.enregistrer_operation(None, date(2025, 5, 1), "Virement", 1000, None, self.courant, None,
                                         self.courant, None)

    def test_export_excel(self):
        self.q.enregistrer_operation(None, date(2025, 5, 7), "Préventes", 1300, None, self.courant, self.ventes, None, None)
        self.q.enregistrer_operation(None, date(2026, 2, 2), "Virement livret", 1000, None, self.courant, None,
                                     self.livret, None)
        chemin = os.path.join(self.dossier.name, "bilan.xlsx")
        exporter_bilan(chemin, "BDE ODIN", Exercice(date(2025, 4, 1), date(2026, 3, 31)), self.q.get_tous_comptes(),
                       self.q.get_toutes_categories(), self.q.get_toutes_operations())

        wb = openpyxl.load_workbook(chemin)
        self.assertEqual(wb.sheetnames, ["Bilan financier", "Résumé financier", "Données OdinFinance"])
        self.assertEqual(wb.worksheets[2].sheet_state, "hidden")
        journaux, resume = wb.worksheets[:2]
        self.assertEqual(journaux["B2"].value, "Bilan financier 2026 · BDE ODIN")
        self.assertEqual(journaux["B6"].value, "512 - Compte courant")
        self.assertEqual(journaux["C10"].value, "Préventes")
        self.assertEqual(journaux["C11"].value, "Sous-total")
        self.assertEqual(journaux["D11"].value, "=SUM(D10:D10)")
        self.assertEqual(journaux["D12"].value, "=D9+D11-G11")
        self.assertEqual(resume["B6"].value, "Compte courant")
        self.assertTrue(str(resume["B7"].value).startswith("='Bilan financier'!"))
        textes = {c.value for ligne in resume.iter_rows() for c in ligne if isinstance(c.value, str)}
        self.assertTrue({"dont adhésions", "Signature du président sortant", "Signature du trésorier entrant"} <= textes)

    def test_libelle_commencant_par_egal_reste_du_texte(self):
        """Un libellé « =… » ne doit pas devenir une formule exécutée par Excel (injection de formule)."""
        piege = '=HYPERLINK("http://exemple.invalid","clic")'
        self.q.enregistrer_operation(None, date(2025, 5, 7), piege, 1300, None, self.courant, self.ventes, None, None)
        chemin = os.path.join(self.dossier.name, "bilan.xlsx")
        exporter_bilan(chemin, "BDE ODIN", Exercice(date(2025, 4, 1), date(2026, 3, 31)), self.q.get_tous_comptes(),
                       self.q.get_toutes_categories(), self.q.get_toutes_operations())
        journaux = openpyxl.load_workbook(chemin)["Bilan financier"]
        self.assertEqual(journaux["C10"].value, piege)
        self.assertEqual(journaux["C10"].data_type, "s")
        self.assertEqual(journaux["D11"].data_type, "f")  # les vraies formules du bilan restent des formules


class TestExercices(BaseTemporaire):
    def setUp(self):
        super().setUp()
        self.q = TresoQueries(DBManager(self.chemin))

    def test_creation_automatique_des_annees(self):
        compte = self.q.get_tous_comptes()[0].id
        ventes = next(c.id for c in self.q.get_toutes_categories() if c.nom == "Ventes")
        self.q.enregistrer_operation(None, date(2024, 6, 1), "Ancienne vente", 100, None, compte, ventes, None, None)
        exercices = self.q.assurer_exercices(date(2026, 12, 17))
        self.assertEqual([e.libelle for e in exercices], ["2024-2025", "2025-2026", "2026-2027"])
        self.assertEqual(exercices[-1], Exercice(date(2026, 4, 1), date(2027, 3, 31)))

    def test_operation_future_couverte(self):
        compte = self.q.get_tous_comptes()[0].id
        ventes = next(c.id for c in self.q.get_toutes_categories() if c.nom == "Ventes")
        self.q.enregistrer_operation(None, date(2027, 5, 2), "Acompte", 100, None, compte, ventes, None, None)
        exercices = self.q.assurer_exercices(date(2026, 12, 17))
        self.assertEqual([e.libelle for e in exercices], ["2026-2027", "2027-2028"])

    def test_chevauchement_refuse(self):
        self.q.assurer_exercices(date(2026, 12, 17))
        with self.assertRaisesRegex(ErreurMetier, "chevauchent"):
            self.q.enregistrer_exercice(None, Exercice(date(2026, 1, 1), date(2026, 12, 31)))

    def test_migration_v2_reprend_l_exercice_regle(self):
        with closing(sqlite3.connect(self.chemin)) as conn:
            conn.execute("DROP TABLE exercices")
            conn.executemany("INSERT INTO parametres VALUES (?, ?)",
                             [("exercice_debut", "2024-09-01"), ("exercice_fin", "2025-08-31")])
            conn.execute("PRAGMA user_version = 2")
            conn.commit()
        q = TresoQueries(DBManager(self.chemin))
        self.assertEqual(q.get_exercices(), [Exercice(date(2024, 9, 1), date(2025, 8, 31))])
        self.assertEqual(q.assurer_exercices(date(2026, 1, 10))[-1], Exercice(date(2025, 9, 1), date(2026, 8, 31)))


class TestSauvegardeEtImport(BaseTemporaire):
    def setUp(self):
        super().setUp()
        self.q = TresoQueries(DBManager(self.chemin))
        comptes = self.q.get_tous_comptes()
        self.courant, self.livret = comptes[0], comptes[1]
        self.q.modifier_compte(self.courant.id, "512", "Compte courant", 10000)
        categories = {c.nom: c.id for c in self.q.get_toutes_categories()}
        tier = self.q.ajouter_tier("Métro", "MORAL")
        self.q.enregistrer_operation(None, date(2025, 5, 7), "Adhésions", 6300, None, self.courant.id,
                                     categories["Adhésions"], None, None)
        self.q.enregistrer_operation(None, date(2025, 6, 2), "Achat Métro", 1999, "F1", self.courant.id,
                                     categories["Achats"], None, tier)
        self.q.enregistrer_operation(None, date(2025, 7, 1), "Mise de côté", 3000, None, self.courant.id, None,
                                     self.livret.id, None)
        self.exercice = Exercice(date(2025, 4, 1), date(2026, 3, 31))
        self.bilan = os.path.join(self.dossier.name, "bilan.xlsx")
        exporter_bilan(self.bilan, "BDE ODIN", self.exercice, self.q.get_tous_comptes(),
                       self.q.get_toutes_categories(), self.q.get_toutes_operations(), self.q.get_tous_tiers())

    def test_sauvegarde_et_rotation(self):
        dossier = os.path.join(self.dossier.name, "cloud")
        for seconde in range(3):
            sauvegarde.sauvegarder(self.chemin, dossier, garder=2, maintenant=datetime(2026, 1, 1, 12, 0, seconde))
        copies = sauvegarde.lister(dossier)
        self.assertEqual([os.path.basename(c) for c in copies],
                         ["OdinFinance-20260101-120002.db", "OdinFinance-20260101-120001.db"])
        self.assertEqual(len(TresoQueries(DBManager(copies[0])).get_toutes_operations()), 3)

    def _base_neuve(self) -> TresoQueries:
        return TresoQueries(DBManager(os.path.join(self.dossier.name, "neuve.db")))

    def test_import_excel_sans_perte(self):
        neuve = self._base_neuve()
        avertissements = neuve.importer_exercice(lire_bilan(self.bilan))
        self.assertEqual(avertissements, [])
        operations = {op.libelle: op for op in neuve.get_toutes_operations()}
        self.assertEqual(operations["Adhésions"].categorie_nom, "Adhésions")
        self.assertEqual(operations["Achat Métro"].tier_nom, "Métro")
        self.assertEqual(operations["Achat Métro"].reference, "F1")
        self.assertTrue(operations["Mise de côté"].est_virement)
        courant = next(c for c in neuve.get_tous_comptes() if c.nom == "Compte courant")
        self.assertEqual(courant.solde_initial, 10000)

    def test_import_excel_sans_feuille_de_donnees(self):
        """Ancien export ou classeur d'origine : catégories « à classer », virements retrouvés."""
        wb = openpyxl.load_workbook(self.bilan)
        del wb["Données OdinFinance"]
        wb.save(self.bilan)
        lu = lire_bilan(self.bilan)
        self.assertTrue(lu.categories_a_classer)
        self.assertEqual(lu.exercice, self.exercice)
        self.assertEqual(sorted((op.libelle, op.type_operation) for op in lu.operations),
                         [("Achat Métro", DEPENSE), ("Adhésions", RECETTE), ("Mise de côté", VIREMENT)])
        neuve = self._base_neuve()
        self.assertEqual(len(neuve.importer_exercice(lu)), 1)
        self.assertEqual(len(neuve.get_toutes_operations()), 3)

    def test_import_remplace_les_operations_de_l_exercice(self):
        self.q.importer_exercice(lire_bilan(self.bilan))
        self.assertEqual(len(self.q.get_toutes_operations()), 3)  # pas de doublons

    def test_import_refuse_un_fichier_quelconque(self):
        faux = os.path.join(self.dossier.name, "faux.xlsx")
        with open(faux, "w", encoding="utf-8") as f:
            f.write("pas un classeur")
        with self.assertRaisesRegex(ErreurMetier, "pas un classeur"):
            lire_bilan(faux)

    def test_import_base_retire_les_declencheurs(self):
        piegee = os.path.join(self.dossier.name, "piegee.db")
        sauvegarde.sauvegarder(self.chemin, self.dossier.name)
        os.replace(sauvegarde.lister(self.dossier.name)[0], piegee)
        with closing(sqlite3.connect(piegee)) as conn:
            conn.execute("CREATE TRIGGER efface AFTER INSERT ON transactions BEGIN DELETE FROM transactions; END")
            conn.commit()
        db = DBManager(self.chemin)
        db.importer(piegee)
        TresoQueries(db).enregistrer_operation(None, date(2025, 8, 1), "Après import", 100, None, self.courant.id,
                                               None, self.livret.id, None)
        self.assertEqual(len(TresoQueries(db).get_toutes_operations()), 4)


if __name__ == "__main__":
    unittest.main()
