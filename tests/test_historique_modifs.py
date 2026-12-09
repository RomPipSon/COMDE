import os
import unittest

import modules.comptabilite.journal_data as journal_data
from modules.utilisateurs.utilisateurs_data import lister_journal_audit
from tests.base_test import BaseComptaTestCase


class TestHistoriqueModifications(BaseComptaTestCase):
    """Tests de non-régression pour l'historique Avant/Après des écritures modifiées (Menu 7.3)."""

    def setUp(self):
        super().setUp()
        self.exercice = 2026
        self.inserer_compte_test("51200", "Banque principale")
        self.inserer_compte_test("60700", "Achats fournitures")
        self.inserer_compte_test("61500", "Entretien")

    def test_creation_et_enregistrement_identique_sans_bruit(self):
        ok_op, msg_op, id_op = journal_data.creer_operation_vide(
            self.exercice, "10/01/2026", "Achat initial"
        )
        self.assertTrue(ok_op, msg_op)

        ok_m, msg_m = journal_data.enregistrer_mouvements_operation(
            id_op, [("60700", 50.0, 0.0), ("51200", 0.0, 50.0)]
        )
        self.assertTrue(ok_m, msg_m)

        # Création initiale -> 0 modification tracée
        self.assertEqual(
            journal_data.lister_modifications_operations(annee=self.exercice), []
        )

        # Ré-enregistrement strictement identique -> 0 modification tracée (anti-bruit)
        ok_m2, _ = journal_data.enregistrer_mouvements_operation(
            id_op, [("60700", 50.0, 0.0), ("51200", 0.0, 50.0)]
        )
        self.assertTrue(ok_m2)
        ok_e, _ = journal_data.mettre_a_jour_entete_operation(
            id_op, "10/01/2026", "Achat initial"
        )
        self.assertTrue(ok_e)
        self.assertEqual(
            journal_data.lister_modifications_operations(annee=self.exercice), []
        )

    def test_historique_modif_entete_mouvements_filtres_et_export_csv(self):
        ok_op, _, id_op = journal_data.creer_operation_vide(
            self.exercice, "15/02/2026", "Facture papier"
        )
        self.assertTrue(ok_op)
        journal_data.enregistrer_mouvements_operation(
            id_op, [("60700", 80.0, 0.0), ("51200", 0.0, 80.0)]
        )

        # 1. Modification d'en-tête
        ok_e, msg_e = journal_data.mettre_a_jour_entete_operation(
            id_op, "18/02/2026", "Facture papeterie"
        )
        self.assertTrue(ok_e, msg_e)

        # 2. Modification des mouvements (montant + compte)
        ok_m, msg_m = journal_data.enregistrer_mouvements_operation(
            id_op, [("61500", 95.50, 0.0), ("51200", 0.0, 95.50)]
        )
        self.assertTrue(ok_m, msg_m)

        toutes = journal_data.lister_modifications_operations(annee=self.exercice)
        self.assertEqual(len(toutes), 2)

        # La plus récente en premier : MOUVEMENTS
        mod_mvts = toutes[0]
        self.assertEqual(mod_mvts["type_modif"], "MOUVEMENTS")
        self.assertAlmostEqual(mod_mvts["avant"]["montant_total"], 80.0)
        self.assertAlmostEqual(mod_mvts["apres"]["montant_total"], 95.50)
        self.assertIn("80.00", mod_mvts["resume_diff"])
        self.assertIn("95.50", mod_mvts["resume_diff"])

        # La précédente : ENTETE
        mod_ent = toutes[1]
        self.assertEqual(mod_ent["type_modif"], "ENTETE")
        self.assertEqual(mod_ent["avant"]["date_op"], "15/02/2026")
        self.assertEqual(mod_ent["apres"]["date_op"], "18/02/2026")
        self.assertEqual(mod_ent["avant"]["libelle"], "Facture papier")
        self.assertEqual(mod_ent["apres"]["libelle"], "Facture papeterie")

        # Filtres par type et recherche
        self.assertEqual(
            len(
                journal_data.lister_modifications_operations(
                    annee=self.exercice, type_modif="ENTETE"
                )
            ),
            1,
        )
        self.assertEqual(
            len(
                journal_data.lister_modifications_operations(
                    annee=self.exercice, recherche="61500"
                )
            ),
            1,
        )

        # Audit journal_audit contient MODIF_PIECE et MODIF_MVTS
        actions = [a["action"] for a in lister_journal_audit(annee=self.exercice)]
        self.assertIn("MODIF_PIECE", actions)
        self.assertIn("MODIF_MVTS", actions)

        # Export CSV
        chemin_csv = os.path.join(self.temp_dir, "modifs.csv")
        ok_exp, msg_exp = journal_data.exporter_modifications_operations_csv(
            self.exercice, chemin_csv
        )
        self.assertTrue(ok_exp, msg_exp)
        self.assertTrue(os.path.exists(chemin_csv))
        with open(chemin_csv, "r", encoding="utf-8-sig") as f:
            contenu = f.read()
        self.assertIn("Facture papeterie", contenu)
        self.assertIn("95.50", contenu)


if __name__ == "__main__":
    unittest.main()
