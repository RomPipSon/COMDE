# === DÉBUT MORCEAU 1/4 : IMPORTS, SETUP & RATTACHEMENT TIERS ===
import unittest

import core.bdd as bdd
import modules.tiers.tiers_data as tiers_data
from tests.base_test import BaseComptaTestCase


class TestTiersData(BaseComptaTestCase):
    """Tests de non-régression pour le référentiel des tiers, l'échéancier et le lettrage."""

    def setUp(self):
        super().setUp()
        self.inserer_compte_test("4", "Comptes de tiers", annee=2026)
        self.inserer_compte_test("401", "Fournisseurs", annee=2026, sens_naturel="C")
        self.inserer_compte_test("411", "Clients", annee=2026, sens_naturel="D")
        self.inserer_compte_test(
            "40101", "Fournisseur Bêta", annee=2026, sens_naturel="C"
        )
        self.inserer_compte_test("41101", "Client Alpha", annee=2026, sens_naturel="D")
        self.inserer_compte_test("51200", "Banque principale", annee=2026)
        self.inserer_compte_test(
            "70700", "Ventes de marchandises", annee=2026, sens_naturel="C"
        )
        self.inserer_compte_test("60700", "Achats fournitures", annee=2026)

    def test_rattachement_tiers_et_protection_plan_comptes(self):
        dispos = tiers_data.lister_comptes_classe_4_disponibles(annee=2026)
        codes_dispos = {c["id_compte"] for c in dispos}
        self.assertEqual(codes_dispos, {"40101", "41101"})

        ok, msg = tiers_data.creer_ou_maj_tiers(
            "41101",
            "CLIENT",
            "  Entreprise   Dupont  ",
            telephone="0102030405",
            delai_paiement_jours=45,
            annee=2026,
        )
        self.assertTrue(ok, msg)

        fiche = tiers_data.obtenir_details_tiers("41101")
        self.assertIsNotNone(fiche)
        self.assertEqual(fiche["nom"], "Entreprise Dupont")
        self.assertEqual(fiche["delai_paiement_jours"], 45)

        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT libelle FROM plan_de_comptes WHERE id_compte = '41101' AND annee = 2026;"
        )
        cpt = cur.fetchone()
        self.assertEqual(cpt["libelle"], "Client Alpha")

        ok_inex, msg_inex = tiers_data.creer_ou_maj_tiers(
            "41199", "CLIENT", "Compte inexistant", annee=2026
        )
        self.assertFalse(ok_inex)
        self.assertIn("n'existe pas", msg_inex)

        cur.execute(
            "SELECT 1 FROM plan_de_comptes WHERE id_compte = '41199' AND annee = 2026;"
        )
        self.assertIsNone(cur.fetchone())
        conn.close()

        ok_ko1, _ = tiers_data.creer_ou_maj_tiers("51200", "CLIENT", "Mauvaise classe")
        self.assertFalse(ok_ko1)

        ok_ko2, _ = tiers_data.creer_ou_maj_tiers("411", "CLIENT", "Compte racine")
        self.assertFalse(ok_ko2)

    def test_synchronisation_automatique_depuis_plan(self):
        nb, msg = tiers_data.synchroniser_tiers_depuis_plan(annee=2026)
        self.assertEqual(nb, 2, msg)

        f_40101 = tiers_data.obtenir_details_tiers("40101")
        f_41101 = tiers_data.obtenir_details_tiers("41101")
        self.assertEqual(f_40101["type_tiers"], "FOURNISSEUR")
        self.assertEqual(f_41101["type_tiers"], "CLIENT")

        nb_bis, _ = tiers_data.synchroniser_tiers_depuis_plan(annee=2026)
        self.assertEqual(nb_bis, 0)

    # === FIN MORCEAU 1/4 : IMPORTS, SETUP & RATTACHEMENT TIERS ===

    # === DÉBUT MORCEAU 2/4 : MISE À JOUR & STATUT INACTIF ===
    def test_mise_a_jour_et_statut_inactif_tiers(self):
        ok1, _ = tiers_data.creer_ou_maj_tiers(
            "41101",
            "CLIENT",
            "Client Initial",
            telephone="0100000000",
            actif=1,
            annee=2026,
        )
        self.assertTrue(ok1)

        dispos = tiers_data.lister_comptes_classe_4_disponibles(annee=2026)
        cpt_41101 = next(c for c in dispos if c["id_compte"] == "41101")
        self.assertTrue(cpt_41101["deja_tiers"])
        self.assertEqual(cpt_41101["nom_tiers"], "Client Initial")

        ok2, msg2 = tiers_data.creer_ou_maj_tiers(
            "41101",
            "AUTRE",
            "Client Renommé",
            telephone="0699887766",
            email="contact@client.fr",
            delai_paiement_jours=60,
            actif=0,
            annee=2026,
        )
        self.assertTrue(ok2, msg2)

        fiche_maj = tiers_data.obtenir_details_tiers("41101")
        self.assertEqual(fiche_maj["type_tiers"], "AUTRE")
        self.assertEqual(fiche_maj["nom"], "Client Renommé")
        self.assertEqual(fiche_maj["email"], "contact@client.fr")
        self.assertEqual(fiche_maj["actif"], 0)

        actifs_seuls = tiers_data.lister_tiers_avec_soldes(
            annee=2026, inclure_inactifs=False
        )
        self.assertEqual(len(actifs_seuls), 0)

        tous_tiers = tiers_data.lister_tiers_avec_soldes(
            annee=2026, inclure_inactifs=True
        )
        self.assertEqual(len(tous_tiers), 1)
        self.assertEqual(tous_tiers[0]["id_tiers"], "41101")

    # === FIN MORCEAU 2/4 : MISE À JOUR & STATUT INACTIF ===
    # === DÉBUT MORCEAU 3/4 : LETTRAGE MANUEL, PARTIEL & SÉQUENCE CODES ===
    def test_lettrage_partiel_progressif_et_delettrage(self):
        tiers_data.creer_ou_maj_tiers("41101", "CLIENT", "Client Alpha", annee=2026)

        self.inserer_operation_test(
            "10/03/2026",
            "Facture F001",
            [("41101", 240.0, 0.0), ("70700", 0.0, 240.0)],
            annee=2026,
            num_piece=1,
        )
        self.inserer_operation_test(
            "20/03/2026",
            "Acompte F001",
            [("51200", 100.0, 0.0), ("41101", 0.0, 100.0)],
            annee=2026,
            num_piece=2,
        )

        mvts_init = tiers_data.lister_mouvements_tiers("41101", annee=2026)
        self.assertEqual(len(mvts_init), 2)
        ids_init = [m["id_mouvement"] for m in mvts_init]

        ok_part, msg_part = tiers_data.lettrer_mouvements_manuellement(
            "41101", [ids_init[0], ids_init[1]], annee=2026
        )
        self.assertTrue(ok_part, msg_part)
        self.assertIn("aa", msg_part)

        mvts_mi = tiers_data.lister_mouvements_tiers("41101", annee=2026)
        self.assertEqual(mvts_mi[0]["code_lettrage"], "aa")
        self.assertAlmostEqual(mvts_mi[0]["reste_a_lettrer"], 140.0)
        self.assertEqual(mvts_mi[1]["code_lettrage"], "aa")
        self.assertAlmostEqual(mvts_mi[1]["reste_a_lettrer"], 0.0)

        ech = tiers_data.lister_echeancier_global(annee=2026)
        fac_ech = next(e for e in ech if e["id_mouvement"] == ids_init[0])
        self.assertAlmostEqual(fac_ech["debit"], 140.0)

        synthese_mi = tiers_data.lister_tiers_avec_soldes(annee=2026)
        self.assertAlmostEqual(synthese_mi[0]["solde_global"], 140.0)

        self.inserer_operation_test(
            "30/03/2026",
            "Solde F001",
            [("51200", 140.0, 0.0), ("41101", 0.0, 140.0)],
            annee=2026,
            num_piece=3,
        )
        mvts = tiers_data.lister_mouvements_tiers("41101", annee=2026)
        ids = [m["id_mouvement"] for m in mvts]

        ok_let, msg_let = tiers_data.lettrer_mouvements_manuellement(
            "41101", [ids[0], ids[2]], annee=2026
        )
        self.assertTrue(ok_let, msg_let)
        self.assertIn("AA", msg_let)

        synthese = tiers_data.lister_tiers_avec_soldes(annee=2026)
        self.assertEqual(len(synthese), 1)
        self.assertAlmostEqual(synthese[0]["solde_global"], 0.0)
        self.assertAlmostEqual(synthese[0]["solde_non_lettre"], 0.0)

        ok_dup, _ = tiers_data.lettrer_mouvements_manuellement(
            "41101", [ids[0], ids[1]], annee=2026
        )
        self.assertFalse(ok_dup)

        ok_del, msg_del = tiers_data.delettrer_code("41101", "AA", annee=2026)
        self.assertTrue(ok_del, msg_del)
        mvts_apres = tiers_data.lister_mouvements_tiers(
            "41101", annee=2026, uniquement_non_lettres=True
        )
        self.assertEqual(len(mvts_apres), 3)
        self.assertAlmostEqual(mvts_apres[0]["reste_a_lettrer"], 240.0)

    def test_sequence_codes_lettrage_multiples(self):
        tiers_data.creer_ou_maj_tiers("41101", "CLIENT", "Client Alpha", annee=2026)

        self.inserer_operation_test(
            "01/04/2026",
            "Fac 1",
            [("41101", 50.0, 0.0), ("70700", 0.0, 50.0)],
            annee=2026,
            num_piece=1,
        )
        self.inserer_operation_test(
            "02/04/2026",
            "Reg 1",
            [("51200", 50.0, 0.0), ("41101", 0.0, 50.0)],
            annee=2026,
            num_piece=2,
        )
        self.inserer_operation_test(
            "03/04/2026",
            "Fac 2",
            [("41101", 80.0, 0.0), ("70700", 0.0, 80.0)],
            annee=2026,
            num_piece=3,
        )
        self.inserer_operation_test(
            "04/04/2026",
            "Reg 2",
            [("51200", 80.0, 0.0), ("41101", 0.0, 80.0)],
            annee=2026,
            num_piece=4,
        )

        mvts = tiers_data.lister_mouvements_tiers("41101", annee=2026)
        ok1, msg1 = tiers_data.lettrer_mouvements_manuellement(
            "41101", [mvts[0]["id_mouvement"], mvts[1]["id_mouvement"]], annee=2026
        )
        ok2, msg2 = tiers_data.lettrer_mouvements_manuellement(
            "41101", [mvts[2]["id_mouvement"], mvts[3]["id_mouvement"]], annee=2026
        )
        self.assertTrue(ok1)
        self.assertTrue(ok2)
        self.assertIn("AA", msg1)
        self.assertIn("AB", msg2)

        def test_simulation_et_application_lettrage_masse_avec_regroupement(self):
            tiers_data.creer_ou_maj_tiers("41101", "CLIENT", "Client Alpha", annee=2026)

            # Paire exacte 1 pour 1 (100.00 EUR)
            self.inserer_operation_test(
                "01/05/2026",
                "Facture 1",
                [("41101", 100.0, 0.0), ("70700", 0.0, 100.0)],
                annee=2026,
                num_piece=10,
            )
            self.inserer_operation_test(
                "05/05/2026",
                "Virement 1",
                [("51200", 100.0, 0.0), ("41101", 0.0, 100.0)],
                annee=2026,
                num_piece=11,
            )

            # Regroupement 2 Débits (40 + 60) = 1 Crédit (100.00 EUR)
            self.inserer_operation_test(
                "10/05/2026",
                "Facture 2A",
                [("41101", 40.0, 0.0), ("70700", 0.0, 40.0)],
                annee=2026,
                num_piece=12,
            )
            self.inserer_operation_test(
                "12/05/2026",
                "Facture 2B",
                [("41101", 60.0, 0.0), ("70700", 0.0, 60.0)],
                annee=2026,
                num_piece=13,
            )
            self.inserer_operation_test(
                "15/05/2026",
                "Virement groupé 2A+2B",
                [("51200", 100.0, 0.0), ("41101", 0.0, 100.0)],
                annee=2026,
                num_piece=14,
            )

            # Facture isolée sans règlement (ne doit pas être lettrée)
            self.inserer_operation_test(
                "20/05/2026",
                "Facture en attente",
                [("41101", 75.0, 0.0), ("70700", 0.0, 75.0)],
                annee=2026,
                num_piece=15,
            )

            # 1. Simulation : doit trouver 2 lots sans rien modifier en base
            lots = tiers_data.simuler_lettrage_masse("41101", annee=2026)
            self.assertEqual(len(lots), 2)
            self.assertEqual(lots[0]["type"], "Paire 1-1")
            self.assertEqual(lots[1]["type"], "Groupe 2D-1C")

            non_lettres_avant = tiers_data.lister_mouvements_tiers(
                "41101", annee=2026, uniquement_non_lettres=True
            )
            self.assertEqual(len(non_lettres_avant), 6)

            # 2. Validation sélective : on n'applique que le 2ème lot (le regroupement)
            ok, msg = tiers_data.appliquer_lots_simules("41101", [lots[1]], annee=2026)
            self.assertTrue(ok, msg)

            # Il doit rester 3 écritures non lettrées (la paire 1-1 non validée + la facture de 75 EUR)
            non_lettres_apres = tiers_data.lister_mouvements_tiers(
                "41101", annee=2026, uniquement_non_lettres=True
            )
            self.assertEqual(len(non_lettres_apres), 3)

        def test_lettrage_masse_ignore_lettrages_partiels_et_exercice_cloture(self):
            tiers_data.creer_ou_maj_tiers("41101", "CLIENT", "Client Alpha", annee=2026)

            self.inserer_operation_test(
                "01/06/2026",
                "Facture A",
                [("41101", 200.0, 0.0), ("70700", 0.0, 200.0)],
                annee=2026,
                num_piece=20,
            )
            self.inserer_operation_test(
                "02/06/2026",
                "Acompte A",
                [("51200", 50.0, 0.0), ("41101", 0.0, 50.0)],
                annee=2026,
                num_piece=21,
            )
            self.inserer_operation_test(
                "03/06/2026",
                "Règlement 150",
                [("51200", 150.0, 0.0), ("41101", 0.0, 150.0)],
                annee=2026,
                num_piece=22,
            )

            # Lettrage partiel manuel sur les 2 premières écritures (code minuscule 'aa')
            mvts = tiers_data.lister_mouvements_tiers("41101", annee=2026)
            tiers_data.lettrer_mouvements_manuellement(
                "41101", [mvts[0]["id_mouvement"], mvts[1]["id_mouvement"]], annee=2026
            )

            # La simulation ne doit pas toucher aux lignes déjà engagées dans un partiel
            lots = tiers_data.simuler_lettrage_masse("41101", annee=2026)
            self.assertEqual(lots, [])

            # Test verrouillage clôture sur lettrer_automatiquement_masse
            conn = bdd.get_connection()
            conn.execute("UPDATE exercices SET est_cloture = 1 WHERE annee = 2026;")
            conn.commit()
            conn.close()

            ok_clos, msg_clos = tiers_data.lettrer_automatiquement_masse(
                "41101", annee=2026
            )
            self.assertFalse(ok_clos)
            self.assertIn("clôturé", msg_clos)

    # === FIN MORCEAU 3/4 : LETTRAGE MANUEL, PARTIEL & SÉQUENCE CODES ===
    # === DÉBUT MORCEAU 4/4 : ÉCHÉANCIER, VALIDATION DATES & VERROUILLAGE CLÔTURE ===
    def test_echeancier_global_et_detection_retards(self):
        tiers_data.creer_ou_maj_tiers(
            "40101", "FOURNISSEUR", "Fournisseur Bêta", annee=2026
        )

        self.inserer_operation_test(
            "05/01/2026",
            "Facture échue",
            [("60700", 300.0, 0.0), ("40101", 0.0, 300.0)],
            annee=2026,
            num_piece=1,
        )
        self.inserer_operation_test(
            "10/11/2026",
            "Facture future",
            [("60700", 150.0, 0.0), ("40101", 0.0, 150.0)],
            annee=2026,
            num_piece=2,
        )

        mvts = tiers_data.lister_mouvements_tiers("40101", annee=2026)
        ok_e1, _ = tiers_data.definir_echeance_mouvement(
            mvts[0]["id_mouvement"], "05/02/2026"
        )
        ok_e2, _ = tiers_data.definir_echeance_mouvement(
            mvts[1]["id_mouvement"], "31/12/2099"
        )
        self.assertTrue(ok_e1)
        self.assertTrue(ok_e2)

        echeancier = tiers_data.lister_echeancier_global(annee=2026)
        self.assertEqual(len(echeancier), 2)
        self.assertEqual(echeancier[0]["date_echeance"], "05/02/2026")
        self.assertTrue(echeancier[0]["est_en_retard"])
        self.assertEqual(echeancier[1]["date_echeance"], "31/12/2099")
        self.assertFalse(echeancier[1]["est_en_retard"])

    def test_validation_et_suppression_echeance(self):
        tiers_data.creer_ou_maj_tiers("41101", "CLIENT", "Client Alpha", annee=2026)
        self.inserer_operation_test(
            "12/05/2026",
            "Facture test échéance",
            [("41101", 120.0, 0.0), ("70700", 0.0, 120.0)],
            annee=2026,
            num_piece=1,
        )
        id_mvt = tiers_data.lister_mouvements_tiers("41101", annee=2026)[0][
            "id_mouvement"
        ]

        ok_bad, _ = tiers_data.definir_echeance_mouvement(id_mvt, "2026-06-15")
        self.assertFalse(ok_bad)

        ok_set, _ = tiers_data.definir_echeance_mouvement(id_mvt, "15/06/2026")
        self.assertTrue(ok_set)
        mvt_maj = tiers_data.lister_mouvements_tiers("41101", annee=2026)[0]
        self.assertEqual(mvt_maj["date_echeance"], "15/06/2026")

        ok_clear, _ = tiers_data.definir_echeance_mouvement(id_mvt, "")
        self.assertTrue(ok_clear)
        mvt_vide = tiers_data.lister_mouvements_tiers("41101", annee=2026)[0]
        self.assertIsNone(mvt_vide["date_echeance"])

    def test_creation_operation_et_echeance_tiers_optionnelle(self):
        import modules.comptabilite.journal_data as journal_data

        nb_crees, _ = tiers_data.synchroniser_tiers_depuis_plan(annee=2026)
        self.assertEqual(nb_crees, 2)

        ok1, _, id_op1 = journal_data.creer_operation_vide(
            2026, "15/05/2026", "Achat avec échéance"
        )
        self.assertTrue(ok1)
        ok_m1, _ = journal_data.enregistrer_mouvements_operation(
            id_op1,
            [
                ["60700", 200.0, 0.0, "", None],
                ["40101", 0.0, 200.0, "", None],
            ],
        )
        self.assertTrue(ok_m1)

        mvts_op1 = journal_data.obtenir_mouvements_operation(id_op1)
        mvt_tiers_1 = next(m for m in mvts_op1 if m[0] == "40101")
        ok_ech1, _ = tiers_data.definir_echeance_mouvement(mvt_tiers_1[4], "30/06/2026")
        self.assertTrue(ok_ech1)

        ok2, _, id_op2 = journal_data.creer_operation_vide(
            2026, "16/05/2026", "Achat sans échéance"
        )
        self.assertTrue(ok2)
        ok_m2, _ = journal_data.enregistrer_mouvements_operation(
            id_op2,
            [
                ["60700", 50.0, 0.0, "", None],
                ["40101", 0.0, 50.0, "", None],
            ],
        )
        self.assertTrue(ok_m2)

        mvts_40101 = tiers_data.lister_mouvements_tiers("40101", annee=2026)
        self.assertEqual(len(mvts_40101), 2)
        self.assertEqual(mvts_40101[0]["date_echeance"], "30/06/2026")
        self.assertIsNone(mvts_40101[1]["date_echeance"])

    def test_blocage_operations_tiers_si_exercice_cloture(self):
        tiers_data.creer_ou_maj_tiers("41101", "CLIENT", "Client Clos", annee=2026)
        self.inserer_operation_test(
            "15/06/2026",
            "Facture 2026",
            [("41101", 100.0, 0.0), ("70700", 0.0, 100.0)],
            annee=2026,
            num_piece=1,
        )
        mvts = tiers_data.lister_mouvements_tiers("41101", annee=2026)
        id_mvt = mvts[0]["id_mouvement"]

        conn = bdd.get_connection()
        conn.execute("UPDATE exercices SET est_cloture = 1 WHERE annee = 2026;")
        conn.commit()
        conn.close()

        ok_ech, _ = tiers_data.definir_echeance_mouvement(id_mvt, "15/07/2026")
        self.assertFalse(ok_ech)

        ok_let, _ = tiers_data.lettrer_mouvements_manuellement(
            "41101", [id_mvt, id_mvt], annee=2026
        )
        self.assertFalse(ok_let)

    def test_obtenir_echeances_operation_en_modification(self):
        """Vérifie obtenir_echeances_operation pour préserver/saisir les échéances lors de la modification au Journal."""
        tiers_data.creer_ou_maj_tiers("40101", "FOURNISSEUR", "Fournisseur A", annee=2026)
        id_op = self.inserer_operation_test(
            "10/03/2026",
            "Facture matériel",
            [("60610", 120.0, 0.0), ("40101", 0.0, 120.0)],
            annee=2026,
            num_piece=10,
        )
        mvts = tiers_data.lister_mouvements_tiers("40101", annee=2026)
        id_mvt = mvts[0]["id_mouvement"]
        self.assertEqual(tiers_data.obtenir_echeances_operation(id_op), {})

        ok_e, _ = tiers_data.definir_echeance_mouvement(id_mvt, "25/03/2026")
        self.assertTrue(ok_e)
        self.assertEqual(
            tiers_data.obtenir_echeances_operation(id_op), {id_mvt: "25/03/2026"}
        )


if __name__ == "__main__":
    unittest.main()


# === FIN MORCEAU 4/4 : ÉCHÉANCIER, VALIDATION DATES & VERROUILLAGE CLÔTURE ===
