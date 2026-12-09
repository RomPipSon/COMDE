import os
import unittest

import core.bdd as bdd
import modules.comptabilite.journal_data as journal_data
from tests.base_test import BaseComptaTestCase


class TestJournalData(BaseComptaTestCase):
    """Tests de non-régression pour les opérations, mouvements, imports pivot et commentaires."""

    def setUp(self):
        super().setUp()
        self.inserer_compte_test("51200", "Banque principale", ancien_compte="BQ1")
        self.inserer_compte_test("60700", "Achats fournitures", ancien_compte="ACH1")
        self.inserer_compte_test(
            "40100", "Fournisseur Divers", ancien_compte="FRN1", sens_naturel="C"
        )

    def _ecrire_csv_pivot(self, nom_fichier: str, lignes_csv: list[str]) -> str:
        chemin = os.path.join(self.temp_dir, nom_fichier)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write("CODE_PIECE;DATE_JJMMAAAA;LIBELLE_OP;COMPTE_ANCIEN;DEBIT;CREDIT\n")
            for ln in lignes_csv:
                f.write(ln + "\n")
        return chemin

    def test_import_pivot_valide_numerotation_et_anti_doublon(self):
        csv_path = self._ecrire_csv_pivot(
            "pivot_ok.csv",
            [
                "P01;15012026;Achat ramettes papier;ACH1;45,50;0",
                "P01;15012026;Achat ramettes papier;FRN1;0;45.50",
                "P02;16012026;Règlement fournisseur;FRN1;45.50;0",
                "P02;16012026;Règlement fournisseur;BQ1;0;45.50",
            ],
        )

        # 1er import : 2 opérations créées avec num_piece = 1 et 2
        ok, msg = journal_data.integrer_fichier_pivot_csv(csv_path)
        self.assertTrue(ok, msg)

        ops = journal_data.obtenir_operations_condensees()
        self.assertEqual(len(ops), 2)
        # Trié par num_piece DESC : la plus récente (num_piece=2) en premier
        self.assertEqual(ops[0][4], 2)
        self.assertEqual(ops[1][4], 1)
        self.assertAlmostEqual(ops[1][3], 45.50)

        # 2ème import identique : les 2 doublons SHA-256 doivent être ignorés
        ok_dup, msg_dup = journal_data.integrer_fichier_pivot_csv(csv_path)
        self.assertTrue(ok_dup)
        self.assertIn("doublon", msg_dup.lower())
        self.assertEqual(len(journal_data.obtenir_operations_condensees()), 2)

    def test_import_pivot_rejet_piece_desequilibree(self):
        csv_path = self._ecrire_csv_pivot(
            "pivot_desequilibre.csv",
            [
                "P01;15012026;Achat erreur;ACH1;100.00;0",
                "P01;15012026;Achat erreur;FRN1;0;90.00",
            ],
        )
        ok, msg = journal_data.integrer_fichier_pivot_csv(csv_path)
        self.assertFalse(ok)
        self.assertIn("déséquilibrée", msg)
        self.assertEqual(len(journal_data.obtenir_operations_condensees()), 0)

    def test_import_pivot_rejet_hors_exercice(self):
        csv_path = self._ecrire_csv_pivot(
            "pivot_hors_ex.csv",
            [
                "P01;15012025;Achat 2025;ACH1;50.00;0",
                "P01;15012025;Achat 2025;FRN1;0;50.00",
            ],
        )
        ok, msg = journal_data.integrer_fichier_pivot_csv(csv_path)
        self.assertFalse(ok)
        self.assertIn("hors exercice", msg)

    def test_import_pivot_rejet_exercice_cloture(self):
        conn = bdd.get_connection()
        conn.execute("UPDATE exercices SET est_cloture = 1 WHERE annee = 2026;")
        conn.commit()
        conn.close()

        csv_path = self._ecrire_csv_pivot(
            "pivot_cloture.csv",
            [
                "P01;15012026;Achat;ACH1;10.00;0",
                "P01;15012026;Achat;FRN1;0;10.00",
            ],
        )
        ok, msg = journal_data.integrer_fichier_pivot_csv(csv_path)
        self.assertFalse(ok)
        self.assertIn("clôturé", msg)

    def test_commentaires_et_suppression_operation(self):
        csv_path = self._ecrire_csv_pivot(
            "pivot_comm.csv",
            [
                "P01;20012026;Opération annotée;ACH1;80.00;0",
                "P01;20012026;Opération annotée;BQ1;0;80.00",
            ],
        )
        journal_data.integrer_fichier_pivot_csv(csv_path)
        id_op = journal_data.obtenir_operations_condensees()[0][0]

        # Ajout commentaire important
        ok_c, _ = journal_data.enregistrer_commentaire_operation(
            id_op, "Facture à vérifier", True
        )
        self.assertTrue(ok_c)
        comm = journal_data.obtenir_commentaire_operation(id_op)
        self.assertEqual(comm["commentaire"], "Facture à vérifier")
        self.assertTrue(comm["est_important"])

        # Lecture des mouvements
        mvts = journal_data.obtenir_mouvements_operation(id_op)
        self.assertEqual(len(mvts), 2)

        # Suppression
        ok_s, _ = journal_data.supprimer_operation_et_mouvements(id_op)
        self.assertTrue(ok_s)
        self.assertEqual(len(journal_data.obtenir_operations_condensees()), 0)
        self.assertEqual(len(journal_data.obtenir_mouvements_operation(id_op)), 0)

    def test_chercher_libelle_compte(self):
        self.assertEqual(
            journal_data.chercher_libelle_compte("51200"), "Banque principale"
        )
        # Test avec 2ème argument explicite annee
        self.assertEqual(
            journal_data.chercher_libelle_compte("51200", 2026), "Banque principale"
        )
        self.assertEqual(
            journal_data.chercher_libelle_compte("51200", annee=2026), "Banque principale"
        )
        self.assertIsNone(journal_data.chercher_libelle_compte("512"))
        self.assertIsNone(journal_data.chercher_libelle_compte("99999"))

    def test_creer_operation_vide_valide_et_rejets(self):
        # 1. Création nominale sur l'exercice actif (2026)
        ok, msg, id_op = journal_data.creer_operation_vide(
            2026, "15/03/2026", "  Achat   fournitures  "
        )
        self.assertTrue(ok, msg)
        self.assertIsNotNone(id_op)

        # 2. Rejet si date hors exercice
        ok_hors, msg_hors, id_hors = journal_data.creer_operation_vide(
            2026, "15/03/2025", "Erreur année"
        )
        self.assertFalse(ok_hors)
        self.assertIsNone(id_hors)
        self.assertIn("exercice 2026", msg_hors.lower())

        # 3. Rejet si exercice clôturé
        conn = bdd.get_connection()
        conn.execute("UPDATE exercices SET est_cloture = 1 WHERE annee = 2026;")
        conn.commit()
        conn.close()

        ok_clos, msg_clos, id_clos = journal_data.creer_operation_vide(
            2026, "20/03/2026", "Tentative sur clos"
        )
        self.assertFalse(ok_clos)
        self.assertIsNone(id_clos)
        self.assertIn("clôturé", msg_clos.lower())

    def test_enregistrer_mouvements_operation_valide(self):
        # Les comptes 60700 et 51200 sont déjà créés dans setUp()
        ok, _, id_op = journal_data.creer_operation_vide(
            2026, "10/04/2026", "Règlement fournisseur"
        )
        self.assertTrue(ok)

        lignes = [
            ["60700", 150.50, 0.0, "Achats", None],
            ["51200", 0.0, 150.50, "Banque", None],
            ["", 0.0, 0.0, "", None],  # Ligne vide ignorée
        ]
        ok_mvt, msg_mvt = journal_data.enregistrer_mouvements_operation(id_op, lignes)
        self.assertTrue(ok_mvt, msg_mvt)

        mvts_en_base = journal_data.obtenir_mouvements_operation(id_op)
        self.assertEqual(len(mvts_en_base), 2)
        self.assertEqual(mvts_en_base[0][0], "60700")
        self.assertAlmostEqual(mvts_en_base[0][1], 150.50)

    def test_enregistrer_mouvements_rejet_desequilibre_et_compte_invalide(self):
        # Les comptes 60700 et 51200 sont déjà créés dans setUp()
        # Compte racine (4 chiffres) non imputable (est_racine est calculé automatiquement)
        self.inserer_compte_test("6070", "Racine Achats", annee=2026)

        _, _, id_op = journal_data.creer_operation_vide(
            2026, "12/04/2026", "Test contrôles"
        )

        # 1. Rejet pièce déséquilibrée
        lignes_deseq = [
            ["60700", 100.0, 0.0, "", None],
            ["51200", 0.0, 90.0, "", None],
        ]
        ok_deseq, msg_deseq = journal_data.enregistrer_mouvements_operation(
            id_op, lignes_deseq
        )
        self.assertFalse(ok_deseq)
        self.assertIn("déséquilibrée", msg_deseq.lower())

        # 2a. Rejet compte inexistant
        lignes_cpt_ko = [
            ["99999", 100.0, 0.0, "", None],
            ["51200", 0.0, 100.0, "", None],
        ]
        ok_cpt, msg_cpt = journal_data.enregistrer_mouvements_operation(
            id_op, lignes_cpt_ko
        )
        self.assertFalse(ok_cpt)
        self.assertIn("99999", msg_cpt)

        # 2b. Rejet compte racine (4 chiffres)
        lignes_racine_ko = [
            ["6070", 100.0, 0.0, "", None],
            ["51200", 0.0, 100.0, "", None],
        ]
        ok_rac, msg_rac = journal_data.enregistrer_mouvements_operation(
            id_op, lignes_racine_ko
        )
        self.assertFalse(ok_rac)
        self.assertIn("6070", msg_rac)

        # 3. Rejet montant négatif
        lignes_neg = [
            ["60700", -50.0, 0.0, "", None],
            ["51200", 0.0, -50.0, "", None],
        ]
        ok_neg, msg_neg = journal_data.enregistrer_mouvements_operation(
            id_op, lignes_neg
        )
        self.assertFalse(ok_neg)
        self.assertIn("négatifs", msg_neg.lower())

    def test_obtenir_et_mettre_a_jour_entete_operation(self):
        """Vérifie la lecture et la mise à jour validée (accents, exercice) de l'en-tête d'une pièce."""
        ok, _, id_op = journal_data.creer_operation_vide(
            2026, "10/01/2026", "Libellé initial"
        )
        self.assertTrue(ok)

        entete = journal_data.obtenir_entete_operation(id_op)
        self.assertIsNotNone(entete)
        self.assertEqual(entete["date_op"], "10/01/2026")
        self.assertEqual(entete["libelle"], "Libellé initial")

        # Mise à jour valide avec accents
        ok_maj, msg_maj = journal_data.mettre_a_jour_entete_operation(
            id_op, "20/01/2026", "EDF - Prélèvement électricité"
        )
        self.assertTrue(ok_maj, msg_maj)
        entete_maj = journal_data.obtenir_entete_operation(id_op)
        self.assertEqual(entete_maj["date_op"], "20/01/2026")
        self.assertEqual(entete_maj["libelle"], "EDF - Prélèvement électricité")

        # Rejets : date hors exercice & libellé vide
        ok_ko1, _ = journal_data.mettre_a_jour_entete_operation(
            id_op, "20/01/2025", "Hors exercice"
        )
        self.assertFalse(ok_ko1)
        ok_ko2, _ = journal_data.mettre_a_jour_entete_operation(
            id_op, "20/01/2026", "   "
        )
        self.assertFalse(ok_ko2)

    def test_saisie_grille_creation_auto_ligne_et_equilibrage(self):
        """Vérifie l'ajout auto de ligne si déséquilibré, le ciblage colonne et la suggestion d'équilibre."""
        from ui.comptabilite_ui.journal_ecritures import (
            appliquer_saisie_montant_et_avancer,
            calculer_equilibre_grille,
            calculer_suggestion_montant,
            determiner_colonne_apres_compte,
            supprimer_ligne_grille,
        )

        # 1. Débit == 0 -> passe en colonne Crédit sans créer de ligne
        grille = [["60700", 0.0, 0.0, "Achats fournitures", None]]
        fl, fc, creee = appliquer_saisie_montant_et_avancer(grille, 0, 1, 0.0)
        self.assertEqual((fl, fc, creee), (0, 2, False))
        self.assertEqual(len(grille), 1)

        # 2. Débit > 0 sur la dernière ligne (déséquilibré) -> crée auto la ligne 2 et saute le Crédit
        fl, fc, creee = appliquer_saisie_montant_et_avancer(grille, 0, 1, 100.0)
        self.assertEqual((fl, fc, creee), (1, 0, True))
        self.assertEqual(len(grille), 2)
        self.assertEqual(grille[0][1], 100.0)
        self.assertEqual(grille[0][2], 0.0)

        # 3. Après choix du compte sur ligne 2 : oriente vers Crédit (2) et suggère 100.00
        grille[1][0] = "51200"
        self.assertEqual(determiner_colonne_apres_compte(grille, 1), 2)
        self.assertEqual(calculer_suggestion_montant(grille, 1, 2), "100.00")
        self.assertEqual(calculer_suggestion_montant(grille, 1, 1), "")

        # 4. Saisie partielle (60.00 au Crédit) -> toujours déséquilibré (+40.00) -> crée auto ligne 3
        fl, fc, creee = appliquer_saisie_montant_et_avancer(grille, 1, 2, 60.0)
        self.assertEqual((fl, fc, creee), (2, 0, True))
        self.assertEqual(len(grille), 3)
        grille[2][0] = "40100"
        self.assertEqual(determiner_colonne_apres_compte(grille, 2), 2)
        self.assertEqual(calculer_suggestion_montant(grille, 2, 2), "40.00")

        # 5. Saisie du solde (40.00 au Crédit) -> équilibré -> aucune nouvelle ligne créée
        fl, fc, creee = appliquer_saisie_montant_et_avancer(grille, 2, 2, 40.0)
        self.assertEqual((fl, fc, creee), (2, 0, False))
        self.assertEqual(len(grille), 3)
        tot_d, tot_c, solde, est_eq = calculer_equilibre_grille(grille)
        self.assertTrue(est_eq)
        self.assertAlmostEqual(tot_d, 100.0)
        self.assertAlmostEqual(tot_c, 100.0)
        self.assertAlmostEqual(solde, 0.0)

        # 6. Modification d'une ligne intermédiaire : descend sans créer de ligne vide en trop
        self.assertEqual(calculer_suggestion_montant(grille, 0, 1), "100.00")
        fl, fc, creee = appliquer_saisie_montant_et_avancer(grille, 0, 1, 120.0)
        self.assertEqual((fl, fc, creee), (1, 0, False))
        self.assertEqual(len(grille), 3)

        # 7. Suppression de ligne et réinitialisation de la dernière ligne
        fl, fc, suppr = supprimer_ligne_grille(grille, 2)
        self.assertEqual((fl, fc, suppr), (1, 0, True))
        self.assertEqual(len(grille), 2)
        supprimer_ligne_grille(grille, 1)
        self.assertEqual(len(grille), 1)
        fl, fc, suppr = supprimer_ligne_grille(grille, 0)
        self.assertEqual((fl, fc, suppr), (0, 0, True))
        self.assertEqual(grille, [["", 0.0, 0.0, "", None]])

    def test_saisie_grille_depart_credit_et_gardes_suppression(self):
        """Vérifie le départ par le Crédit (ciblage Débit ligne 2) et la garde sur l'en-tête."""
        from ui.comptabilite_ui.journal_ecritures import (
            appliquer_saisie_montant_et_avancer,
            calculer_suggestion_montant,
            determiner_colonne_apres_compte,
            supprimer_ligne_grille,
        )

        grille = [["40100", 0.0, 0.0, "Fournisseur Divers", None]]
        # 1. Débit == 0 -> passe en Crédit, puis Crédit == 80 -> crée auto ligne 2
        fl, fc, creee = appliquer_saisie_montant_et_avancer(grille, 0, 1, 0.0)
        self.assertEqual((fl, fc, creee), (0, 2, False))
        fl, fc, creee = appliquer_saisie_montant_et_avancer(grille, 0, 2, 80.0)
        self.assertEqual((fl, fc, creee), (1, 0, True))
        self.assertEqual(len(grille), 2)

        # 2. Sur la ligne 2, oriente vers Débit (1) et suggère 80.00
        grille[1][0] = "60700"
        self.assertEqual(determiner_colonne_apres_compte(grille, 1), 1)
        self.assertEqual(calculer_suggestion_montant(grille, 1, 1), "80.00")
        self.assertEqual(calculer_suggestion_montant(grille, 1, 2), "")

        # 3. En modification de ligne 0 (qui a déjà un crédit), conserve le focus sur Crédit (2)
        self.assertEqual(determiner_colonne_apres_compte(grille, 0), 2)

        # 4. Suppression sur l'en-tête (focus_ligne == -1) : ne touche pas à la grille
        fl, fc, suppr = supprimer_ligne_grille(grille, -1)
        self.assertEqual((fl, fc, suppr), (-1, 0, False))
        self.assertEqual(len(grille), 2)


if __name__ == "__main__":
    unittest.main()
