# === MORCEAU 1/2 : PRÉPARATION & TESTS DES GARDE-FOUS ===
import os
import unittest

import core.bdd as bdd
import core.session as session
import modules.exercices.cloture_data as cloture_data
from tests.base_test import BaseComptaTestCase


class TestClotureExercice(BaseComptaTestCase):
    """Tests de non-régression pour la clôture définitive d'exercice."""

    def setUp(self):
        super().setUp()
        # Préparation du plan de comptes 2026 et 2027 (bilan, gestion, résultat)
        for annee in (2026, 2027):
            self.inserer_compte_test(
                "12000", "Résultat bénéfice", annee=annee, sens_naturel="C"
            )
            self.inserer_compte_test(
                "12900", "Résultat perte", annee=annee, sens_naturel="D"
            )
            self.inserer_compte_test("51200", "Banque", annee=annee, sens_naturel="D")
            self.inserer_compte_test("41100", "Clients", annee=annee, sens_naturel="D")
            self.inserer_compte_test(
                "60700", "Achats", annee=annee, sens_naturel="D", est_budgetaire=1
            )
            self.inserer_compte_test(
                "70700", "Ventes", annee=annee, sens_naturel="C", est_budgetaire=1
            )

    def test_prerequis_blocage_si_n_plus_1_absent(self):
        conn = bdd.get_connection()
        conn.execute("PRAGMA foreign_keys = OFF;")
        conn.execute("DELETE FROM plan_de_comptes WHERE annee = 2027;")
        conn.execute("DELETE FROM exercices WHERE annee = 2027;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.commit()
        conn.close()

        ok, erreurs = cloture_data.verifier_prerequis_cloture(2026)
        self.assertFalse(ok)
        self.assertTrue(any("2027" in e for e in erreurs))

    def test_prerequis_blocage_si_n_moins_1_non_cloture(self):
        self.inserer_compte_test("51200", "Banque 2025", annee=2025)
        ok, erreurs = cloture_data.verifier_prerequis_cloture(2026)
        self.assertFalse(ok)
        self.assertTrue(any("2025" in e for e in erreurs))

    def test_prerequis_blocage_compte_attente_non_solde(self):
        self.inserer_compte_test("47100", "Compte d'attente", annee=2026)
        self.inserer_operation_test(
            "15/06/2026",
            "Opération en attente",
            [("47100", 120.0, 0.0), ("51200", 0.0, 120.0)],
            annee=2026,
            num_piece=1,
        )

        ok, erreurs = cloture_data.verifier_prerequis_cloture(2026)
        self.assertFalse(ok)
        self.assertTrue(any("47100" in e for e in erreurs))

    def test_prerequis_blocage_comptes_resultat_non_soldes(self):
        annee_cible = session.obtenir_exercice_actif()

        for cpt_res, deb, cred in (("12000", 0.0, 500.0), ("12900", 300.0, 0.0)):
            with self.subTest(compte=cpt_res):
                self.inserer_operation_test(
                    f"15/01/{annee_cible}",
                    f"Solde résiduel sur {cpt_res}",
                    [("51200", cred, deb), (cpt_res, deb, cred)],
                    annee=annee_cible,
                    num_piece=1,
                )
                ok, erreurs = cloture_data.verifier_prerequis_cloture(annee_cible)
                self.assertFalse(ok)
                self.assertTrue(any(cpt_res in e for e in erreurs))

                conn = bdd.get_connection()
                conn.execute("DELETE FROM mouvements;")
                conn.execute("DELETE FROM operations;")
                conn.commit()
                conn.close()

    def test_cloture_etancheite_entre_exercices(self):
        # Charge de 100 EUR sur 2026
        self.inserer_operation_test(
            "15/06/2026",
            "Charge 2026",
            [("60700", 100.0, 0.0), ("51200", 0.0, 100.0)],
            annee=2026,
            num_piece=1,
        )
        # Produit de 200 EUR sur 2027 (ne doit pas impacter 2026)
        self.inserer_operation_test(
            "10/02/2027",
            "Produit 2027",
            [("51200", 200.0, 0.0), ("70700", 0.0, 200.0)],
            annee=2027,
            num_piece=1,
        )

        sim = cloture_data.simuler_cloture_exercice(2026)
        self.assertAlmostEqual(sim["total_charges"], 100.0)
        self.assertAlmostEqual(sim["total_produits"], 0.0)
        self.assertAlmostEqual(sim["resultat_net"], -100.0)
        self.assertEqual(sim["compte_resultat"], "12900")

    def test_cloture_rollback_atomique_si_echec_export_csv(self):
        """Vérifie qu'un échec d'écriture de l'archive CSV annule toute la clôture en BDD."""
        from unittest.mock import patch

        self.inserer_operation_test(
            "15/06/2026",
            "Charge 2026",
            [("60700", 50.0, 0.0), ("51200", 0.0, 50.0)],
            annee=2026,
            num_piece=1,
        )

        with patch(
            "modules.exercices.cloture_data._exporter_archive_balance_csv",
            side_effect=OSError("Disque plein simulé"),
        ):
            ok, msg = cloture_data.executer_cloture_definitive(2026)

        self.assertFalse(ok)
        self.assertIn("Disque plein", msg)
        # L'exercice 2026 doit être resté ouvert grâce au rollback
        self.assertFalse(bdd.exercice_est_cloture(2026))
