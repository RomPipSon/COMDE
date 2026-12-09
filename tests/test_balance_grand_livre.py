import unittest

import modules.comptabilite.balance_data as balance_data
import modules.comptabilite.grand_livre_data as grand_livre_data
from tests.base_test import BaseComptaTestCase


class TestBalanceEtGrandLivre(BaseComptaTestCase):
    """Tests de non-régression pour la Balance Générale et le Grand Livre."""

    def setUp(self):
        super().setUp()
        # Création d'une hiérarchie complète
        self.inserer_compte_test("5", "Comptes financiers")
        self.inserer_compte_test("51", "Banques")
        self.inserer_compte_test("51200", "Compte courant", sens_naturel="D")
        self.inserer_compte_test("60700", "Achats marchandises", sens_naturel="D")
        self.inserer_compte_test("70700", "Ventes marchandises", sens_naturel="C")
        self.inserer_compte_test("41100", "Clients", sens_naturel="D")
        self.inserer_compte_test("89999", "Compte jamais utilisé", sens_naturel="D")

        # Pièce 1 : Vente client 1000.00
        self.id_op1 = self.inserer_operation_test(
            "10/01/2026",
            "Facture client A",
            [("41100", 1000.0, 0.0), ("70700", 0.0, 1000.0)],
            num_piece=1,
        )
        # Pièce 2 : Encaissement banque 1000.00
        self.id_op2 = self.inserer_operation_test(
            "15/01/2026",
            "Virement client A",
            [("51200", 1000.0, 0.0), ("41100", 0.0, 1000.0)],
            num_piece=2,
        )
        # Pièce 3 : Achat payé par banque 1200.00 (met la banque en découvert = solde anormal !)
        self.id_op3 = self.inserer_operation_test(
            "20/01/2026",
            "Achat matériel",
            [("60700", 1200.0, 0.0), ("51200", 0.0, 1200.0)],
            num_piece=3,
        )

    def test_balance_generale_totaux_et_agregation_racines(self):
        lignes, totaux = balance_data.obtenir_donnees_balance()
        tot_deb, tot_cred, tot_s_deb, tot_s_cred = totaux

        # Égalité stricte Débit = Crédit et Solde Débiteur = Solde Créditeur
        self.assertAlmostEqual(tot_deb, 3200.00)
        self.assertAlmostEqual(tot_cred, 3200.00)
        self.assertAlmostEqual(tot_s_deb, tot_s_cred)
        self.assertAlmostEqual(tot_s_deb, 1200.00)

        par_compte = {row[0]: row for row in lignes}

        # Le compte jamais utilisé ne doit pas apparaître dans la balance
        self.assertNotIn("89999", par_compte)

        # Vérification agrégation des racines '5' et '51'
        self.assertAlmostEqual(par_compte["5"][2], 1000.00)
        self.assertAlmostEqual(par_compte["5"][3], 1200.00)
        self.assertAlmostEqual(par_compte["51"][5], 200.00)

        # Compte 51200 (sens D) avec solde créditeur de 200 -> solde anormal = True
        self.assertTrue(par_compte["51200"][6])
        self.assertAlmostEqual(par_compte["51200"][5], 200.00)

        # Compte 70700 (sens C) avec solde créditeur de 1000 -> solde normal (est_anormal = False)
        self.assertFalse(par_compte["70700"][6])
        self.assertAlmostEqual(par_compte["70700"][5], 1000.00)

    def test_grand_livre_solde_progressif_et_filtres(self):
        # Test sur compte débiteur (51200) : +1000 puis -1200 => -200
        lignes_bq, totaux_bq = grand_livre_data.obtenir_mouvements_grand_livre(
            "51200", "D"
        )
        self.assertEqual(len(lignes_bq), 2)
        self.assertAlmostEqual(lignes_bq[0]["solde_progressif"], 1000.00)
        self.assertAlmostEqual(lignes_bq[1]["solde_progressif"], -200.00)
        self.assertAlmostEqual(totaux_bq["solde_final"], -200.00)

        # Test sur compte créditeur (70700) : crédit 1000 => +1000
        lignes_vte, totaux_vte = grand_livre_data.obtenir_mouvements_grand_livre(
            "70700", "C"
        )
        self.assertEqual(len(lignes_vte), 1)
        self.assertAlmostEqual(lignes_vte[0]["solde_progressif"], 1000.00)
        self.assertAlmostEqual(totaux_vte["solde_final"], 1000.00)

        # Test filtre par numéro de pièce (num_piece = 3)
        lignes_filtrees, _ = grand_livre_data.obtenir_mouvements_grand_livre(
            "51200", "D", filtre_texte="3"
        )
        self.assertEqual(len(lignes_filtrees), 1)
        self.assertEqual(lignes_filtrees[0]["num_piece"], 3)

    def test_grand_livre_compte_racine_enfants(self):
        """Vérifie la consultation d'un compte racine dans le Grand Livre (mouvements enfants agrégés)."""
        self.inserer_compte_test("606", "Achats non stockés", sens_naturel="D")
        self.inserer_compte_test("60610", "Eau et énergie", sens_naturel="D")
        self.inserer_compte_test("60641", "Courses alimentaires", sens_naturel="D")

        self.inserer_operation_test(
            "05/02/2026",
            "Facture EDF",
            [("60610", 80.0, 0.0), ("51200", 0.0, 80.0)],
            num_piece=10,
        )
        self.inserer_operation_test(
            "12/02/2026",
            "Courses Carrefour",
            [("60641", 120.50, 0.0), ("51200", 0.0, 120.50)],
            num_piece=11,
        )

        # Sélection de la racine "606" -> agrège 60610 et 60641 (mais pas 60700)
        lignes_rac, tot_rac = grand_livre_data.obtenir_mouvements_grand_livre("606", "D")
        self.assertEqual(len(lignes_rac), 2)
        self.assertEqual([l["id_compte"] for l in lignes_rac], ["60610", "60641"])
        self.assertAlmostEqual(lignes_rac[0]["solde_progressif"], 80.00)
        self.assertAlmostEqual(lignes_rac[1]["solde_progressif"], 200.50)
        self.assertAlmostEqual(tot_rac["total_debit"], 200.50)
        self.assertAlmostEqual(tot_rac["solde_final"], 200.50)

        # Filtre texte sur un compte enfant précis ("60641")
        lignes_enf, _ = grand_livre_data.obtenir_mouvements_grand_livre(
            "606", "D", filtre_texte="60641"
        )
        self.assertEqual(len(lignes_enf), 1)
        self.assertEqual(lignes_enf[0]["id_compte"], "60641")

        # Sélection de la classe "6" -> inclut 60700 (1200 €) + 60610 (80 €) + 60641 (120.50 €)
        lignes_cl6, tot_cl6 = grand_livre_data.obtenir_mouvements_grand_livre("6", "D")
        self.assertEqual(len(lignes_cl6), 3)
        self.assertAlmostEqual(tot_cl6["total_debit"], 1400.50)

    def test_grand_livre_lister_comptes_et_detail_operation(self):
        cpts_mvt = grand_livre_data.lister_comptes_grand_livre(
            uniquement_mouvementes=True
        )
        ids_mvt = {c[0] for c in cpts_mvt}
        self.assertEqual(ids_mvt, {"41100", "51200", "60700", "70700"})

        cpts_tous = grand_livre_data.lister_comptes_grand_livre(
            uniquement_mouvementes=False
        )
        ids_tous = {c[0] for c in cpts_tous}
        self.assertIn("89999", ids_tous)

        op, lignes = grand_livre_data.obtenir_detail_operation(self.id_op3)
        self.assertEqual(op[1], 3)  # num_piece = 3
        self.assertEqual(len(lignes), 2)

    def test_balance_filtrage_periode_et_avant_resultat(self):
        """Vérifie le filtrage par période et l'option exclure_cloture (balance avant résultat)."""
        from datetime import date
        import core.bdd as bdd
        from utils.periodes import obtenir_bornes_periode

        # 1. Filtrage sur une sous-période (10/01 au 15/01 -> inclut op1 et op2 = 2000.00, exclut op3 du 20/01)
        lignes_sub, tot_sub = balance_data.obtenir_donnees_balance(
            date_debut="10/01/2026", date_fin="15/01/2026"
        )
        self.assertAlmostEqual(tot_sub[0], tot_sub[1])
        self.assertAlmostEqual(tot_sub[0], 2000.00)

        # 2. Ajout d'une écriture de clôture (CLOTURE) qui solde 60700 (1200) et 70700 (1000) -> perte 200 en 12900
        self.inserer_compte_test("12900", "Résultat perte", sens_naturel="D")
        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle, type_op) VALUES (2026, 99, '31/12/2026', 'Détermination du résultat de l''exercice 2026', 'CLOTURE');"
        )
        id_clot = cur.lastrowid
        cur.execute(
            "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, '70700', 1000.0, 0.0, 0);",
            (id_clot,),
        )
        cur.execute(
            "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, '60700', 0.0, 1200.0, 0);",
            (id_clot,),
        )
        cur.execute(
            "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, '12900', 200.0, 0.0, 0);",
            (id_clot,),
        )
        conn.commit()
        conn.close()

        # Après clôture : 70700 et 60700 ont un solde nul, 12900 a un solde débiteur de 200
        lignes_apres, _ = balance_data.obtenir_donnees_balance(exclure_cloture=False)
        map_apres = {l[0]: l for l in lignes_apres}
        self.assertAlmostEqual(map_apres["70700"][5], 0.0)
        self.assertAlmostEqual(map_apres["60700"][4], 0.0)
        self.assertAlmostEqual(map_apres["12900"][4], 200.0)

        # Avant détermination du résultat (exclure_cloture=True) : 70700 = 1000, 60700 = 1200, pas de 12900
        lignes_avant, tot_avant = balance_data.obtenir_donnees_balance(exclure_cloture=True)
        map_avant = {l[0]: l for l in lignes_avant}
        self.assertAlmostEqual(map_avant["70700"][5], 1000.0)
        self.assertAlmostEqual(map_avant["60700"][4], 1200.0)
        self.assertNotIn("12900", map_avant)
        self.assertAlmostEqual(tot_avant[0], tot_avant[1])

        # 3. Modes de période unifiés (A_CE_JOUR, exercice passé/futur, LIBRE)
        self.assertEqual(
            obtenir_bornes_periode(2026, "A_CE_JOUR", date_reference=date(2026, 6, 15))[:2],
            ("01/01/2026", "15/06/2026"),
        )
        self.assertEqual(
            obtenir_bornes_periode(2025, "A_CE_JOUR", date_reference=date(2026, 6, 15))[:2],
            ("01/01/2025", "31/12/2025"),
        )
        self.assertEqual(
            obtenir_bornes_periode(2027, "A_CE_JOUR", date_reference=date(2026, 6, 15))[:2],
            ("01/01/2027", "31/12/2027"),
        )
        self.assertEqual(
            obtenir_bornes_periode(
                2026, "LIBRE", date_debut_libre="10/01/2026", date_fin_libre="20/03/2026"
            )[:2],
            ("10/01/2026", "20/03/2026"),
        )
        with self.assertRaises(ValueError):
            obtenir_bornes_periode(
                2026, "LIBRE", date_debut_libre="20/03/2026", date_fin_libre="10/01/2026"
            )

    def test_grand_livre_selection_compte_touche_c_et_compte_initial(self):
        """Vérifie que [C], compte_initial et [V] positionnent bien sur le compte ciblé."""
        from unittest.mock import MagicMock, patch

        import ui.comptabilite_ui.grand_livre as gl_ui

        comptes_mvt = grand_livre_data.lister_comptes_grand_livre(True)
        self.assertEqual(
            gl_ui._trouver_index_compte(comptes_mvt, "51200"),
            [c[0] for c in comptes_mvt].index("51200"),
        )
        self.assertEqual(
            gl_ui._trouver_index_compte(comptes_mvt, " 70700 "),
            [c[0] for c in comptes_mvt].index("70700"),
        )
        self.assertIsNone(gl_ui._trouver_index_compte(comptes_mvt, "89999"))

        # Simulation de l'écran : ouverture sur 60700, touche C -> 70700, touche C -> 89999 (vide), touche V, puis Q
        bandeaux = []

        class FakeStdscr:
            def __init__(self, touches):
                self._touches = list(touches)

            def clear(self):
                pass

            def getmaxyx(self):
                return (30, 120)

            def addstr(self, y, x, text, *args):
                if y == 4 and "COMPTE [" in text:
                    bandeaux.append(text)

            def refresh(self):
                pass

            def getch(self):
                return self._touches.pop(0) if self._touches else ord("q")

        fake_scr = FakeStdscr([ord("c"), ord("c"), ord("v"), ord("q")])
        with (
            patch("ui.comptabilite_ui.grand_livre.curses.curs_set"),
            patch("ui.comptabilite_ui.grand_livre.curses.color_pair", return_value=0),
            patch(
                "ui.comptabilite_ui.grand_livre.selectionner_compte_depuis_plan",
                side_effect=["70700", "89999"],
            ),
        ):
            gl_ui.afficher_grand_livre(
                fake_scr, MagicMock(), compte_initial="60700"
            )

        # 1er affichage : compte_initial = 60700
        self.assertIn("60700", bandeaux[0])
        # 2e affichage : après [C] -> 70700 (mouvementé)
        self.assertIn("70700", bandeaux[1])
        # 3e affichage : après [C] -> 89999 (non mouvementé -> bascule auto sur tous les comptes)
        self.assertIn("89999", bandeaux[2])
        # 4e affichage : après [V] -> retour aux comptes mouvementés (89999 absent -> index 0 = 41100)
        self.assertIn("41100", bandeaux[3])


if __name__ == "__main__":
    unittest.main()
