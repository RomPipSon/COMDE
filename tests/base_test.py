import os
import shutil
import tempfile
import unittest

import core.bdd as bdd
import core.bdd_security as bdd_security
import core.cloud_backup as cloud_backup
import core.parametres as parametres
import core.session as session
import modules.comptabilite.balance_data as balance_data
import modules.comptabilite.grand_livre_data as grand_livre_data
import modules.exercices.exercice_data as exercice_data
import modules.plan_comptable.comptes_data as comptes_data


class BaseComptaTestCase(unittest.TestCase):
    """Classe parente isolant totalement la BDD, les sauvegardes et la session pour chaque test."""

    def setUp(self):
        # Sauvegarde des chemins et états originaux
        self._orig_data_dir = bdd.DATA_DIR
        self._orig_db_name = bdd.DB_NAME
        self._orig_sav_plan_dir = bdd.SAV_PLAN_DIR
        self._orig_mapping_amort_xml = bdd.MAPPING_AMORTISSEMENTS_XML
        self._orig_sec_db = bdd_security.DB_NAME
        self._orig_sec_sav = bdd_security.DIR_SAV
        self._orig_sec_hash = bdd_security.HASH_FILE
        self._orig_cloud_xml = cloud_backup.CONFIG_CLOUD_XML
        self._orig_parametres_xml = parametres.CONFIG_PARAMETRES_XML
        self._orig_exercice = session.obtenir_exercice_actif()

        # Création d'un répertoire temporaire dédié au test
        self.temp_dir = tempfile.mkdtemp(prefix="compta_test_")
        self.test_data_dir = os.path.join(self.temp_dir, "data")
        self.test_db_path = os.path.join(self.test_data_dir, "test_compta.db")
        self.test_sav_dir = os.path.join(self.test_data_dir, "SAVBDD")
        self.test_plan_dir = os.path.join(self.test_data_dir, "SAV_PlanCompte")
        self.test_hash_file = os.path.join(self.temp_dir, ".bdd_hash")
        self.test_cloud_xml = os.path.join(self.temp_dir, "sauvegarde_cloud.xml")
        self.test_parametres_xml = os.path.join(self.temp_dir, "parametres_locaux.xml")
        self.test_mapping_amort_xml = os.path.join(
            self.temp_dir, "mapping_amortissements.xml"
        )
        if os.path.exists(self._orig_mapping_amort_xml):
            shutil.copy2(self._orig_mapping_amort_xml, self.test_mapping_amort_xml)

        # Redirection de tous les chemins vers l'environnement temporaire
        bdd.DATA_DIR = self.test_data_dir
        bdd.DB_NAME = self.test_db_path
        bdd.SAV_PLAN_DIR = self.test_plan_dir
        bdd.MAPPING_AMORTISSEMENTS_XML = self.test_mapping_amort_xml
        bdd_security.DB_NAME = self.test_db_path
        bdd_security.DIR_SAV = self.test_sav_dir
        bdd_security.HASH_FILE = self.test_hash_file
        cloud_backup.CONFIG_CLOUD_XML = self.test_cloud_xml
        parametres.CONFIG_PARAMETRES_XML = self.test_parametres_xml

        # Redirection des imports directs de DB_NAME dans les modules métier
        balance_data.DB_NAME = self.test_db_path
        grand_livre_data.DB_NAME = self.test_db_path
        exercice_data.DB_NAME = self.test_db_path
        comptes_data.DB_NAME = self.test_db_path

        # Initialisation sur un exercice de test fixe (2026)
        session.définir_exercice_actif(2026)
        bdd.init_database()

        # Pour les tests de cloture
        self._orig_sav_cloture_dir = bdd.SAV_CLOTURE_DIR
        self.test_cloture_dir = os.path.join(self.test_data_dir, "SAV_Cloture")
        bdd.SAV_CLOTURE_DIR = self.test_cloture_dir

    def tearDown(self):
        # Restauration des chemins et états originaux
        bdd.DATA_DIR = self._orig_data_dir
        bdd.DB_NAME = self._orig_db_name
        bdd.SAV_PLAN_DIR = self._orig_sav_plan_dir
        bdd.MAPPING_AMORTISSEMENTS_XML = self._orig_mapping_amort_xml
        bdd_security.DB_NAME = self._orig_sec_db
        bdd_security.DIR_SAV = self._orig_sec_sav
        bdd_security.HASH_FILE = self._orig_sec_hash
        cloud_backup.CONFIG_CLOUD_XML = self._orig_cloud_xml
        parametres.CONFIG_PARAMETRES_XML = self._orig_parametres_xml

        balance_data.DB_NAME = self._orig_db_name
        grand_livre_data.DB_NAME = self._orig_db_name
        exercice_data.DB_NAME = self._orig_db_name
        comptes_data.DB_NAME = self._orig_db_name
        bdd.SAV_CLOTURE_DIR = self._orig_sav_cloture_dir

        session.définir_exercice_actif(self._orig_exercice)

        # Suppression propre du dossier temporaire
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def inserer_compte_test(
        self,
        id_compte: str,
        libelle: str,
        annee: int = 2026,
        ancien_compte: str = None,
        sens_naturel: str = "D",
        est_budgetaire: int = 0,
    ):
        """Helper rapide pour créer un compte (racine ou mouvement) dans la base de test."""
        conn = bdd.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (?, 0);",
            (annee,),
        )
        classe_pcg = int(id_compte[0])
        est_racine = len(id_compte) if len(id_compte) < 5 else 0
        cursor.execute(
            """
            INSERT INTO plan_de_comptes
            (id_compte, annee, ancien_compte, libelle, classe_pcg, est_racine, sens_naturel, est_budgetaire)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                id_compte,
                annee,
                ancien_compte,
                libelle,
                classe_pcg,
                est_racine,
                sens_naturel,
                est_budgetaire,
            ),
        )
        conn.commit()
        conn.close()

    def inserer_operation_test(
        self,
        date_op: str,
        libelle: str,
        mouvements: list[tuple[str, float, float]],
        annee: int = 2026,
        num_piece: int = 1,
    ) -> int:
        """Helper rapide pour insérer une pièce complète équilibrée."""
        conn = bdd.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (?, ?, ?, ?);",
            (annee, num_piece, date_op, libelle),
        )
        id_op = cursor.lastrowid
        for cpt, db, cr in mouvements:
            cursor.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, ?, 0);",
                (id_op, cpt, db, cr),
            )
        conn.commit()
        conn.close()
        return id_op
