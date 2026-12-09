import os
import unittest
from datetime import date

import core.bdd as bdd
import core.bdd_security as bdd_security
import modules.analyse.budget_data as budget_data
import modules.analyse.controles_compta_data as controles
import modules.comptabilite.abonnements_data as abo_data
import modules.comptabilite.journal_data as journal_data
from tests.base_test import BaseComptaTestCase


class TestSecuriteEtControlesAvances(BaseComptaTestCase):
    """Tests unitaires pour PRAGMA integrity_check avant sauvegarde et les 2 nouveaux contrôles TDB."""

    def setUp(self):
        super().setUp()
        self.exercice = 2026
        self.inserer_compte_test("10100", "Capital", sens_naturel="C")
        self.inserer_compte_test("16412", "Emprunt immobilier", sens_naturel="C")
        self.inserer_compte_test("51210", "Banque courante")
        self.inserer_compte_test("60610", "Alimentation")
        self.inserer_compte_test("66110", "Intérêts emprunts")

    def test_pragma_integrity_check_avant_sauvegarde(self):
        # Base saine -> OK
        ok_sante, msg_sante = bdd_security.verifier_sante_sqlite(bdd_security.DB_NAME)
        self.assertTrue(ok_sante, msg_sante)

        # Création d'une base corrompue temporaire
        bad_db = os.path.join(self.temp_dir, "corrompue.db")
        with open(bad_db, "wb") as f:
            f.write(b"NOT A VALID SQLITE DATABASE HEADER" * 100)

        ok_bad, msg_bad = bdd_security.verifier_sante_sqlite(bad_db)
        self.assertFalse(ok_bad)
        self.assertIn("corrompue", msg_bad.lower())

        # Sauvegarde avortée si DB_NAME pointe sur une base corrompue
        orig_db = bdd_security.DB_NAME
        try:
            bdd_security.DB_NAME = bad_db
            ok_sav, msg_sav = bdd_security.sauvegarder_et_figer_hash()
            self.assertFalse(ok_sav)
            self.assertIn("avortée", msg_sav.lower())
        finally:
            bdd_security.DB_NAME = orig_db

    def test_controle_emprunts_plan_pluriannuel(self):
        # Créer un abonnement avec plan pluriannuel sur 16412 (capital total 2026..2027 = 1000.00 €)
        ok_abo, msg_abo, id_abo = abo_data.creer_abonnement(
            libelle="Prêt Test",
            date_debut="01/01/2026",
            date_fin="31/12/2027",
            jour_prelevement=5,
            montant=550.0,
            compte_debit="16412",
            compte_credit="51210",
            annee=2026,
        )
        self.assertTrue(ok_abo, msg_abo)

        conn = bdd.get_connection()
        try:
            conn.execute(
                """
                INSERT INTO abonnements_plan_pluriannuel
                (id_abonnement, annee, mois, date_echeance, libelle, ordre, id_compte, debit, credit)
                VALUES
                    (?, 2026, 6, '05/06/2026', 'Ech 1', 0, '16412', 400.00, 0.0),
                    (?, 2027, 6, '05/06/2027', 'Ech 2', 0, '16412', 600.00, 0.0);
                """,
                (id_abo, id_abo),
            )
            conn.commit()
        finally:
            conn.close()

        # Sans pièce [AN], pas d'alerte
        alertes0 = controles.controle_emprunts_plan_pluriannuel(
            2026, date(2026, 2, 1), {}
        )
        self.assertEqual(alertes0, [])

        # Pièce [AN] avec écart de +150.00 € (1150 vs 1000) -> CRITIQUE
        ok_op, _, id_op = journal_data.creer_operation_vide(
            2026, "01/01/2026", "Bilan ouverture"
        )
        self.assertTrue(ok_op)
        journal_data.enregistrer_mouvements_operation(
            id_op, [("10100", 1150.00, 0.0), ("16412", 0.0, 1150.00)]
        )
        journal_data.basculer_type_operation_ouverture(id_op)

        alertes_crit = controles.controle_emprunts_plan_pluriannuel(
            2026, date(2026, 2, 1), {}
        )
        self.assertEqual(len(alertes_crit), 1)
        self.assertEqual(alertes_crit[0]["severite"], "ERREUR")
        self.assertIn("16412", alertes_crit[0]["titre"])

        # Correction de l'à-nouveau à 1000.00 € exact -> 0 alerte
        journal_data.enregistrer_mouvements_operation(
            id_op, [("10100", 1000.00, 0.0), ("16412", 0.0, 1000.00)]
        )
        alertes_ok = controles.controle_emprunts_plan_pluriannuel(
            2026, date(2026, 2, 1), {}
        )
        self.assertEqual(alertes_ok, [])

    def test_controle_tresorerie_courante_previsionnelle(self):
        # Trésorerie initiale [AN] = 500.00 €
        ok_op, _, id_op = journal_data.creer_operation_vide(
            2026, "01/01/2026", "Bilan ouverture"
        )
        self.assertTrue(ok_op)
        journal_data.enregistrer_mouvements_operation(
            id_op, [("51210", 500.00, 0.0), ("10100", 0.0, 500.00)]
        )
        journal_data.basculer_type_operation_ouverture(id_op)

        # Budget raisonnable de 100 € en janvier -> tréso finale = 400 € -> 0 alerte
        budget_data.definir_montant_budget(
            2026, 1, "charges_decaissables", "60610", 100.00
        )
        alertes_ok = controles.controle_tresorerie_courante_previsionnelle(
            2026, date(2026, 1, 15), {"seuil_euros": 0}
        )
        self.assertEqual(alertes_ok, [])

        # Reliquat budgétaire excessif de 700 € en janvier -> tréso finale = -300 € -> ERREUR
        budget_data.definir_report_budget_initial(
            2026, "charges_decaissables", "60610", 700.00
        )
        alertes_ko = controles.controle_tresorerie_courante_previsionnelle(
            2026, date(2026, 1, 15), {"seuil_euros": 0}
        )
        self.assertEqual(len(alertes_ko), 1)
        self.assertEqual(alertes_ko[0]["severite"], "ERREUR")
        self.assertIn("négative", alertes_ko[0]["titre"].lower())


if __name__ == "__main__":
    unittest.main()
