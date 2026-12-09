import unittest

import core.bdd as bdd
import modules.exercices.exercice_data as exercice_data
import modules.plan_comptable.comptes_data as comptes_data
from tests.base_test import BaseComptaTestCase


class TestExercicesEtPlanComptable(BaseComptaTestCase):
    """Tests de non-régression pour les exercices et le plan comptable hiérarchique."""

    def setUp(self):
        super().setUp()
        self.inserer_compte_test("4", "Comptes de tiers")
        self.inserer_compte_test("45", "Groupe et associés")
        self.inserer_compte_test("457", "Associés - Dividendes à payer")
        self.inserer_compte_test("60700", "Achats", est_budgetaire=1)

    def test_clonage_et_desinitialisation_exercice(self):
        # Clonage 2026 -> 2027
        ok, _ = exercice_data.initialiser_nouvel_exercice_contexte(2027, 2026)
        self.assertTrue(ok)

        # Tentative de doublon -> échec attendu
        ok_dup, _ = exercice_data.initialiser_nouvel_exercice_contexte(2027, 2026)
        self.assertFalse(ok_dup)

        liste = exercice_data.obtenir_liste_exercices_enregistres()
        annees = [row[0] for row in liste]
        self.assertIn(2027, annees)

        # Dés-initialisation 2027 (vide) -> succès
        ok_del, _ = exercice_data.des_initialiser_exercice_contexte(2027)
        self.assertTrue(ok_del)

        # Ajout d'une opération sur 2026 -> dés-initialisation 2026 refusée
        self.inserer_operation_test(
            "05/01/2026", "Test blocage", [("60700", 10.0, 0.0)], num_piece=1
        )
        ok_refus, msg_refus = exercice_data.des_initialiser_exercice_contexte(2026)
        self.assertFalse(ok_refus)
        self.assertIn("REFUS", msg_refus)

    def test_creation_compte_rattachement_parent_plus_proche(self):
        # 45710 n'a pas de parent 4571, il doit remonter jusqu'à 457
        ok, _ = comptes_data.inserer_nouveau_compte(
            "45710", "DIV1", "Dividendes Monsieur X"
        )
        self.assertTrue(ok)

        plan = comptes_data.obtenir_plan_comptes_hierarchique()
        par_id = {row[0]: row for row in plan}
        self.assertIn("45710", par_id)
        # Index 5 = compte_parent
        self.assertEqual(par_id["45710"][5], "457")

    def test_bascules_sens_et_budget(self):
        # 60700 est initialisé en sens 'D' et est_budgetaire = 1
        comptes_data.inverser_sens_naturel_compte("60700")
        comptes_data.basculer_indicateur_budgetaire("60700")

        sns, budg = comptes_data.obtenir_budg_compte("60700", "D", 1)
        self.assertEqual(sns, "C")
        self.assertEqual(budg, "[ ]")

    def test_modification_et_suppression_compte_avec_detachement(self):
        comptes_data.inserer_nouveau_compte("45710", None, "Sous-compte test")
        comptes_data.mass_lier_enfants("457", ["45710"])

        # Suppression du parent 457 -> 45710 doit être détaché (compte_parent = None) sans erreur FK
        comptes_data.supprimer_compte_et_detacher("457")

        plan = comptes_data.obtenir_plan_comptes_hierarchique()
        par_id = {row[0]: row for row in plan}
        self.assertNotIn("457", par_id)
        self.assertIsNone(par_id["45710"][5])

    def test_est_ancetre_de_anti_cycle(self):
        # Cas limites et identité directe
        self.assertTrue(comptes_data.est_ancetre_de("45", "45"))
        self.assertFalse(comptes_data.est_ancetre_de("", "45"))

        # Chaîne hiérarchique 4 -> 45 -> 457
        comptes_data.mettre_a_jour_parent_lien("4", "45")
        comptes_data.mettre_a_jour_parent_lien("45", "457")

        # 457 dépend de 4, donc 457 ne peut pas devenir parent de 4
        self.assertTrue(comptes_data.est_ancetre_de("457", "4"))
        # L'inverse est autorisé : 4 est bien un parent légitime pour 457
        self.assertFalse(comptes_data.est_ancetre_de("4", "457"))

    def test_heritage_sens_racines_et_contradiction_A(self):
        """Vérifie la remontée automatique D / C / A sur les comptes racines."""
        self.inserer_compte_test("2", "IMMOBILISATIONS", sens_naturel="D")
        self.inserer_compte_test("21", "IMMO CORPORELLES", sens_naturel="D")
        self.inserer_compte_test("28", "AMORTISSEMENTS", sens_naturel="D")

        comptes_data.mettre_a_jour_parent_lien("2", "21")
        comptes_data.mettre_a_jour_parent_lien("2", "28")

        # Création d'un 21xxx (D) -> crée auto 28xxx (C) -> 21=D, 28=C, 2=A !
        ok, msg = comptes_data.inserer_nouveau_compte("21860", "", "Matériel jardin")
        self.assertTrue(ok, msg)

        conn = bdd.get_connection()
        try:
            sens_map = {
                r["id_compte"]: r["sens_naturel"]
                for r in conn.execute(
                    "SELECT id_compte, sens_naturel FROM plan_de_comptes WHERE annee = 2026;"
                ).fetchall()
            }
        finally:
            conn.close()

        self.assertEqual(sens_map["21860"], "D")
        self.assertEqual(sens_map["28186"], "C")
        self.assertEqual(sens_map["21"], "D")
        self.assertEqual(sens_map["28"], "C")
        self.assertEqual(sens_map["2"], "A")

        # Inversion du sens de 28186 (C -> D) : 28 passe en D et 2 passe en D (plus de contradiction)
        comptes_data.inverser_sens_naturel_compte("28186")
        sns_2, _ = comptes_data.obtenir_budg_compte("2", "A", 0)
        sns_28, _ = comptes_data.obtenir_budg_compte("28", "C", 0)
        self.assertEqual(sns_28, "D")
        self.assertEqual(sns_2, "D")

        # Forçage manuel d'une racine (cycle D -> C -> A -> D) et protection contre l'écrasement
        comptes_data.inverser_sens_naturel_compte("2")  # D -> C (forcé)
        sns_2_c, _ = comptes_data.obtenir_budg_compte("2", "D", 0)
        self.assertEqual(sns_2_c, "C")
        comptes_data.inverser_sens_naturel_compte("2")  # C -> A (forcé)
        sns_2_a, _ = comptes_data.obtenir_budg_compte("2", "C", 0)
        self.assertEqual(sns_2_a, "A")
        comptes_data.inverser_sens_naturel_compte("2")  # A -> D (forcé)
        sns_2_d, _ = comptes_data.obtenir_budg_compte("2", "A", 0)
        self.assertEqual(sns_2_d, "D")

        # Même en créant un compte 21xxx (D) + 28xxx (C), la racine 2 forcée en D ne passe pas en A
        ok2, msg2 = comptes_data.inserer_nouveau_compte("21870", "", "Outillage")
        self.assertTrue(ok2, msg2)
        sns_2_apres, _ = comptes_data.obtenir_budg_compte("2", "A", 0)
        self.assertEqual(sns_2_apres, "D")

    def test_plan_defaut_csv_racines_coherentes(self):
        """Vérifie que l'import du plan par défaut préserve 1=C, 2=D (forcés) et calcule 21=D, 28=C, 4=A."""
        ok, msg = bdd.reinitialiser_et_importer_csv(bdd.DEFAULT_PLAN_COMPTES_CSV, 2026)
        self.assertTrue(ok, msg)

        conn = bdd.get_connection()
        try:
            rows = conn.execute(
                "SELECT id_compte, sens_naturel, sens_force FROM plan_de_comptes WHERE annee = 2026;"
            ).fetchall()
            sens_map = {r["id_compte"]: r["sens_naturel"] for r in rows}
            force_map = {r["id_compte"]: r["sens_force"] for r in rows}
        finally:
            conn.close()

        self.assertEqual(sens_map["1"], "C")
        self.assertEqual(force_map["1"], 1)
        self.assertEqual(sens_map["2"], "D")
        self.assertEqual(force_map["2"], 1)
        self.assertEqual(sens_map["21"], "D")
        self.assertEqual(sens_map["28"], "C")
        self.assertEqual(sens_map["11"], "A")
        self.assertEqual(sens_map["12"], "A")
        self.assertEqual(sens_map["4"], "A")
        self.assertEqual(sens_map["40"], "C")
        self.assertEqual(sens_map["6"], "D")
        self.assertEqual(sens_map["7"], "C")


if __name__ == "__main__":
    unittest.main()
