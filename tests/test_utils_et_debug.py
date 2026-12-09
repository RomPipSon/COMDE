# === MORCEAU 1/2 : IMPORTS, SETUP & TESTS UTILS ===
import io
import os
import unittest
from contextlib import redirect_stdout

import core.bdd as bdd
import core.bdd_bank as bdd_bank
import modules.banque.banques_data as banques_data
import modules.comptabilite.journal_data as journal_data
import modules.debug_data as debug_data
import modules.exercices.cloture_data as cloture_data
import utils.filtre_moteur as filtre_moteur
import utils.validateur_import as validateur_import
from tests.base_test import BaseComptaTestCase


class TestUtilsEtDebug(BaseComptaTestCase):
    """Tests de non-régression pour les outils transverses (utils/) et le module debug."""

    def setUp(self):
        super().setUp()
        self._orig_val_db = validateur_import.DB_NAME
        self._orig_val_csv = validateur_import.FICHIER_PIVOT
        self._orig_val_ex = validateur_import.EXERCICE_TEST

        validateur_import.DB_NAME = self.test_db_path
        validateur_import.EXERCICE_TEST = 2026

        # Comptes nécessaires pour debug_data et validateur_import
        self.inserer_compte_test("51200", "Banque principale", ancien_compte="BQ1")
        self.inserer_compte_test(
            "40100", "Fournisseurs", ancien_compte="FRN1", sens_naturel="C"
        )
        self.inserer_compte_test("41100", "Clients", ancien_compte="CLI1")
        self.inserer_compte_test("60700", "Achats", ancien_compte="ACH1")
        self.inserer_compte_test(
            "70700", "Ventes", ancien_compte="VTE1", sens_naturel="C"
        )

    def tearDown(self):
        validateur_import.DB_NAME = self._orig_val_db
        validateur_import.FICHIER_PIVOT = self._orig_val_csv
        validateur_import.EXERCICE_TEST = self._orig_val_ex
        super().tearDown()

    # --- Tests utils/filtre_moteur.py ---

    def test_distance_levenshtein_et_match_flou(self):
        self.assertEqual(filtre_moteur.distance_levenshtein("facture", "facture"), 0)
        self.assertEqual(filtre_moteur.distance_levenshtein("facture", "factre"), 1)

        # Recherche exacte, sous-chaîne et tolérance aux fautes de frappe
        self.assertTrue(filtre_moteur.match_flou("", "N'importe quel libellé"))
        self.assertTrue(filtre_moteur.match_flou("edf", "Facture EDF Janvier"))
        self.assertTrue(filtre_moteur.match_flou("factur", "facture"))
        self.assertFalse(filtre_moteur.match_flou("loyer", "Achat fournitures bureau"))

    def test_evaluer_plage_numerique(self):
        # Intervalle min..max
        self.assertTrue(filtre_moteur.evaluer_plage_numerique(150.0, "100", "200"))
        self.assertTrue(filtre_moteur.evaluer_plage_numerique(150.0, "200", "100"))
        self.assertFalse(filtre_moteur.evaluer_plage_numerique(99.99, "100", "200"))
        self.assertFalse(filtre_moteur.evaluer_plage_numerique(200.01, "100", "200"))
        # Borne unique -> montant exact au centime
        self.assertTrue(filtre_moteur.evaluer_plage_numerique(150.0, "150,00", ""))
        self.assertFalse(filtre_moteur.evaluer_plage_numerique(150.01, "150,00", ""))
        self.assertTrue(filtre_moteur.evaluer_plage_numerique(60.80, "", "60.8"))
        self.assertFalse(filtre_moteur.evaluer_plage_numerique(60.00, "", "60.8"))
        # Aucune borne -> True ; valeur invalide -> False
        self.assertTrue(filtre_moteur.evaluer_plage_numerique(42.0, "", ""))
        self.assertFalse(filtre_moteur.evaluer_plage_numerique("invalide", "10", "50"))

    def test_evaluer_plage_date(self):
        # Plage inclusive JJ/MM/AAAA et raccourci JJ/MM
        self.assertTrue(filtre_moteur.evaluer_plage_date("15/03/2027", "01/03/2027", "31/03/2027", annee_defaut=2027))
        self.assertTrue(filtre_moteur.evaluer_plage_date("15/03/2027", "01/03", "31/03", annee_defaut=2027))
        self.assertFalse(filtre_moteur.evaluer_plage_date("01/04/2027", "01/03/2027", "31/03/2027", annee_defaut=2027))
        # Borne unique (Du seul ou Au seul) -> date exacte
        self.assertTrue(filtre_moteur.evaluer_plage_date("15/03/2027", "15/03/2027", "", annee_defaut=2027))
        self.assertFalse(filtre_moteur.evaluer_plage_date("16/03/2027", "15/03/2027", "", annee_defaut=2027))
        self.assertTrue(filtre_moteur.evaluer_plage_date("15/03/2027", "", "15/03", annee_defaut=2027))
        self.assertFalse(filtre_moteur.evaluer_plage_date("14/03/2027", "", "15/03", annee_defaut=2027))
        # Aucune borne -> True
        self.assertTrue(filtre_moteur.evaluer_plage_date("15/03/2027", "", "", annee_defaut=2027))

    # --- Tests utils/validateur_import.py ---

    def test_validateur_import_succes_et_echec(self):
        csv_valide = os.path.join(self.temp_dir, "pivot_valide.csv")
        with open(csv_valide, "w", encoding="utf-8") as f:
            f.write("CODE_PIECE;DATE_JJMMAAAA;LIBELLE_OP;COMPTE_ANCIEN;DEBIT;CREDIT\n")
            f.write("P1;10012026;Test OK;ACH1;100.00;0\n")
            f.write("P1;10012026;Test OK;BQ1;0;100.00\n")

        validateur_import.FICHIER_PIVOT = csv_valide
        buf_ok = io.StringIO()
        with redirect_stdout(buf_ok):
            validateur_import.tester_integration()
        self.assertIn("VALIDÉ", buf_ok.getvalue())

        # Fichier avec un compte ancien inexistant -> doit signaler l'échec
        csv_ko = os.path.join(self.temp_dir, "pivot_ko.csv")
        with open(csv_ko, "w", encoding="utf-8") as f:
            f.write("CODE_PIECE;DATE_JJMMAAAA;LIBELLE_OP;COMPTE_ANCIEN;DEBIT;CREDIT\n")
            f.write("P1;10012026;Test KO;INCONNU_99;50.00;0\n")

        validateur_import.FICHIER_PIVOT = csv_ko
        buf_ko = io.StringIO()
        with redirect_stdout(buf_ko):
            validateur_import.tester_integration()
        self.assertIn("ÉCHEC", buf_ko.getvalue())
        self.assertIn("INCONNU_99", buf_ko.getvalue())

    # === MORCEAU 2/2 : TESTS DEBUG_DATA ===

    def test_debug_generation_multi_lignes_et_equilibre(self):
        ok, msg = debug_data.generer_operations_aleatoires_exercice(15)
        self.assertTrue(ok, msg)

        conn = bdd.get_connection()
        cursor = conn.cursor()

        # Vérifie que 15 opérations numérotées 1..15 ont été créées
        cursor.execute(
            "SELECT id_op, num_piece FROM operations WHERE annee = 2026 ORDER BY num_piece ASC;"
        )
        ops = cursor.fetchall()
        self.assertEqual(len(ops), 15)
        self.assertEqual([r["num_piece"] for r in ops], list(range(1, 16)))

        # Vérifie que chaque opération comporte entre 2 et 7 lignes et est strictement équilibrée
        for op in ops:
            cursor.execute(
                "SELECT COUNT(*) AS nb, SUM(debit) AS tot_d, SUM(credit) AS tot_c FROM mouvements WHERE id_op = ?;",
                (op["id_op"],),
            )
            stats = cursor.fetchone()
            self.assertGreaterEqual(stats["nb"], 2)
            self.assertLessEqual(stats["nb"], 7)
            self.assertAlmostEqual(stats["tot_d"], stats["tot_c"], places=2)

        conn.close()

    def test_debug_purge_etanche_par_exercice(self):
        # Ajout d'une écriture sur 2025 pour vérifier qu'elle n'est pas touchée par la purge de 2026
        self.inserer_compte_test("51200", "Banque 2025", annee=2025)
        self.inserer_operation_test(
            "10/05/2025", "Op 2025", [("51200", 500.0, 0.0)], annee=2025, num_piece=1
        )

        debug_data.generer_operations_aleatoires_exercice(5)
        ok, _ = debug_data.supprimer_toutes_les_ecritures_contexte()
        self.assertTrue(ok)

        conn = bdd.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) AS nb FROM operations WHERE annee = 2026;")
        self.assertEqual(cursor.fetchone()["nb"], 0)

        cursor.execute("SELECT COUNT(*) AS nb FROM operations WHERE annee = 2025;")
        self.assertEqual(cursor.fetchone()["nb"], 1)
        conn.close()

    def test_debug_annulation_cloture_complete(self):
        # Préparation de 2026 (comptes de résultat) et 2027
        self.inserer_compte_test("12000", "Bénéfice", annee=2026, sens_naturel="C")
        self.inserer_compte_test("12900", "Perte", annee=2026, sens_naturel="D")
        for cpt, lib, sns, budg in [
            ("12000", "Bénéfice", "C", 0),
            ("12900", "Perte", "D", 0),
            ("51200", "Banque", "D", 0),
            ("70700", "Ventes", "C", 1),
        ]:
            self.inserer_compte_test(
                cpt, lib, annee=2027, sens_naturel=sns, est_budgetaire=budg
            )

        self.inserer_operation_test(
            "10/06/2026",
            "Vente test",
            [("51200", 500.0, 0.0), ("70700", 0.0, 500.0)],
            annee=2026,
            num_piece=1,
        )

        # 1. Clôture de 2026
        ok_clo, _ = cloture_data.executer_cloture_definitive(2026, reporter_budget=True)
        self.assertTrue(ok_clo)
        self.assertTrue(bdd.exercice_est_cloture(2026))

        # 2. Annulation en mode debug
        ok_annul, msg = debug_data.annuler_cloture_exercice_contexte()
        self.assertTrue(ok_annul, msg)
        self.assertFalse(bdd.exercice_est_cloture(2026))

        # 3. Vérifie que 2026 n'a plus que l'opération d'origine et que 2027, archives et reports sont vidés
        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) AS nb FROM operations WHERE annee = 2026;")
        self.assertEqual(cur.fetchone()["nb"], 1)
        cur.execute("SELECT COUNT(*) AS nb FROM operations WHERE annee = 2027;")
        self.assertEqual(cur.fetchone()["nb"], 0)
        cur.execute("SELECT COUNT(*) AS nb FROM archives_cloture WHERE annee = 2026;")
        self.assertEqual(cur.fetchone()["nb"], 0)
        cur.execute(
            "SELECT COUNT(*) AS nb FROM reports_budget WHERE annee_origine = 2026;"
        )
        self.assertEqual(cur.fetchone()["nb"], 0)
        conn.close()

    # --- Tests Debug Banque (modules/debug_data.py) ---

    def _preparer_contexte_banque_debug(self):
        """Crée un compte bancaire lié à 51200, un import OFX, 3 lignes et 2 opérations."""
        bdd_bank.initialiser_tables_banque()
        ok, msg, id_cb = banques_data.creer_ou_maj_compte_bancaire(
            nom_banque="BNP Debug",
            libelle="Compte Debug",
            iban="FR7630006000011234567890189",
            bic="BNPAFRPP",
            comptes_lies=["51200"],
        )
        self.assertTrue(ok, msg)

        # Opérations comptables sur 2026 (dates non triées lexicographiquement : 15/01 et 01/12)
        self.inserer_operation_test(
            "15/01/2026",
            "Achat Janvier",
            [("60700", 120.0, 0.0), ("51200", 0.0, 120.0)],
            annee=2026,
            num_piece=1,
        )
        self.inserer_operation_test(
            "01/12/2026",
            "Vente Décembre",
            [("51200", 500.0, 0.0), ("70700", 0.0, 500.0)],
            annee=2026,
            num_piece=2,
        )

        # Import OFX minimal
        ofx_path = os.path.join(self.temp_dir, "debug_test.ofx")
        with open(ofx_path, "w", encoding="utf-8") as f:
            f.write(
                """OFXHEADER:100
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS>
<BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260115<TRNAMT>-120.00<FITID>DBG1<NAME>ACHAT JANVIER</STMTTRN>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261201<TRNAMT>500.00<FITID>DBG2<NAME>VENTE DECEMBRE</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260610<TRNAMT>-45.00<FITID>DBG3<NAME>PERSO A ECARTER</STMTTRN>
</BANKTRANLIST>
</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""
            )
        ok_imp, msg_imp, _ = banques_data.importer_releve_ofx(id_cb, ofx_path)
        self.assertTrue(ok_imp, msg_imp)
        return id_cb

    def test_debug_banque_etat_perimetre_et_diagnostic(self):
        """Vérifie etat_tables_banque, comparer_perimetre_ofx_compta et diagnostiquer_reste_releve."""
        id_cb = self._preparer_contexte_banque_debug()

        # Écarte la 3e ligne OFX (-45.00)
        imports = banques_data.lister_imports_releves(id_cb)
        lignes_imp = banques_data.lister_lignes_import(imports[0]["id_import"])
        ligne_ecarter = next(l for l in lignes_imp if l["fitid"] == "DBG3")
        ok_ec, _ = banques_data.basculer_ecartement_ligne_releve(ligne_ecarter["id_releve_ligne"])
        self.assertTrue(ok_ec)

        # 1. État des tables
        stats = debug_data.etat_tables_banque()
        self.assertEqual(stats["comptes_bancaires"], 1)
        self.assertEqual(stats["releves_imports"], 1)
        self.assertEqual(stats["releves_lignes"], 3)
        self.assertEqual(stats["lignes_releve_ecartees"], 1)

        # 2. Comparaison périmètre (ordre chronologique exact : 15/01/2026 -> 01/12/2026)
        perim = debug_data.comparer_perimetre_ofx_compta(2026)
        self.assertEqual(perim["ofx_nb"], 2)
        self.assertEqual(perim["ofx_ecartes"], 1)
        self.assertEqual(perim["ofx_debut"], "15/01/2026")
        self.assertEqual(perim["ofx_fin"], "01/12/2026")
        self.assertEqual(perim["compta_nb"], 2)
        self.assertEqual(perim["compta_debut"], "15/01/2026")
        self.assertEqual(perim["compta_fin"], "01/12/2026")

        # 3. Diagnostic reste à rapprocher (exclut la ligne écartée)
        diag = debug_data.diagnostiquer_reste_releve(limite_lignes=10)
        self.assertEqual(diag["nb_ecartes"], 1)
        self.assertEqual(len(diag["par_annee"]), 1)
        self.assertEqual(diag["par_annee"][0]["nb_lignes"], 2)
        self.assertAlmostEqual(diag["par_annee"][0]["total_net"], 380.0, places=2)
        self.assertEqual(len(diag["top_lignes"]), 2)
        self.assertAlmostEqual(diag["top_lignes"][0]["montant"], 500.0, places=2)

    def test_debug_banque_vider_rapprochements_et_purge_totale(self):
        """Vérifie la réinitialisation partielle (OFX conservés) puis totale (IDs remis à 1)."""
        id_cb = self._preparer_contexte_banque_debug()

        # Rapprochement manuel de la première ligne (-120.00)
        lignes_rel = banques_data.lister_lignes_releve_exercice(id_cb, 2026)
        mvt_compta = banques_data.lister_mouvements_comptables_banque(id_cb, 2026)
        l_120 = next(l for l in lignes_rel if l["montant"] == -120.0)
        m_120 = next(m for m in mvt_compta if m["montant_signe"] == -120.0)

        ok_r, msg_r, _ = banques_data.valider_rapprochement(
            id_cb, [l_120["id_releve_ligne"]], [m_120["id_mouvement"]], type_rapprochement="MANUEL", annee=2026
        )
        self.assertTrue(ok_r, msg_r)
        self.assertEqual(debug_data.etat_tables_banque()["mouvements_rapproches"], 1)

        # 1. Annulation rapprochements uniquement (supprimer_releves=False)
        ok_soft, _ = debug_data.vider_rapprochements_bancaires(supprimer_releves=False)
        self.assertTrue(ok_soft)
        stats_soft = debug_data.etat_tables_banque()
        self.assertEqual(stats_soft["rapprochements_banque"], 0)
        self.assertEqual(stats_soft["mouvements_rapproches"], 0)
        self.assertEqual(stats_soft["releves_lignes"], 3)
        self.assertEqual(stats_soft["comptes_bancaires"], 1)

        # 2. Purge totale (supprimer_releves=True)
        ok_hard, _ = debug_data.vider_rapprochements_bancaires(supprimer_releves=True)
        self.assertTrue(ok_hard)
        stats_hard = debug_data.etat_tables_banque()
        self.assertEqual(stats_hard["releves_imports"], 0)
        self.assertEqual(stats_hard["releves_lignes"], 0)
        self.assertEqual(stats_hard["controles_bancaires"], 0)
        # Les comptes IBAN sont préservés
        self.assertEqual(stats_hard["comptes_bancaires"], 1)

    def test_debug_banque_vider_moyens_paiement(self):
        """Vérifie la purge dédiée de mouvements_moyens_paiement."""
        self._preparer_contexte_banque_debug()
        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT id_mouvement FROM mouvements WHERE id_compte = '51200' LIMIT 1;")
        id_mvt = cur.fetchone()["id_mouvement"]
        conn.close()

        journal_data.definir_moyen_paiement_mouvement(id_mvt, "Virement")
        self.assertEqual(debug_data.etat_tables_banque()["mouvements_moyens_paiement"], 1)

        ok, msg = debug_data.vider_moyens_paiement()
        self.assertTrue(ok, msg)
        self.assertEqual(debug_data.etat_tables_banque()["mouvements_moyens_paiement"], 0)

    def test_debug_reinitialiser_base_pour_tests(self):
        """Vérifie que reinitialiser_base_pour_tests vide tout sauf plan_de_comptes et comptes bancaires."""
        id_cb = self._preparer_contexte_banque_debug()

        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO tiers (id_tiers, type_tiers, nom) VALUES ('40100', 'FOURNISSEUR', 'Fournisseur Test');"
        )
        cur.execute(
            """
            INSERT INTO abonnements (libelle, date_debut, jour_prelevement, montant, compte_debit, compte_credit)
            VALUES ('Loyer', '01/01/2026', 5, 800.0, '60700', '51200');
            """
        )
        cur.execute(
            """
            INSERT INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant)
            VALUES (2026, 0, 'charges_decaissables', '60700', 500.0);
            """
        )
        cur.execute("SELECT id_mouvement FROM mouvements WHERE id_compte = '51200' LIMIT 1;")
        id_mvt = cur.fetchone()["id_mouvement"]
        conn.commit()
        conn.close()
        journal_data.definir_moyen_paiement_mouvement(id_mvt, "Virement")

        ok, msg = debug_data.reinitialiser_base_pour_tests()
        self.assertTrue(ok, msg)

        conn = bdd.get_connection()
        for table_vide in (
            "operations",
            "mouvements",
            "mouvements_moyens_paiement",
            "mouvements_gestion",
            "mouvements_tiers",
            "lettrages_partiels",
            "tiers",
            "abonnements",
            "abonnements_echeances",
            "releves_imports",
            "releves_lignes",
            "rapprochements_banque",
            "controles_bancaires",
            "archives_cloture",
            "reports_budget",
            "budget_lignes",
        ):
            nb = conn.execute(f"SELECT COUNT(*) FROM {table_vide};").fetchone()[0]
            self.assertEqual(nb, 0, f"La table {table_vide} devrait être vide.")

        nb_plan = conn.execute("SELECT COUNT(*) FROM plan_de_comptes;").fetchone()[0]
        nb_cb = conn.execute(
            "SELECT COUNT(*) FROM comptes_bancaires WHERE id_compte_banque = ?;", (id_cb,)
        ).fetchone()[0]
        nb_liaisons = conn.execute(
            "SELECT COUNT(*) FROM comptes_bancaires_liaisons WHERE id_compte_banque = ?;", (id_cb,)
        ).fetchone()[0]
        conn.close()

        self.assertGreater(nb_plan, 0)
        self.assertEqual(nb_cb, 1)
        self.assertEqual(nb_liaisons, 1)

    def test_debug_budget_generation_purge_et_verification_xml(self):
        """Vérifie generer_budget_test_exercice, purger_budget_exercice et verifier_configs_xml_analyse."""
        self.inserer_compte_test("70100", "Salaires")
        self.inserer_compte_test("60610", "Alimentaire")
        self.inserer_compte_test("16411", "Emprunt ALPAF")
        self.inserer_compte_test("27110", "Epargne")

        ok_gen, msg_gen = debug_data.generer_budget_test_exercice(2026)
        self.assertTrue(ok_gen, msg_gen)

        conn = bdd.get_connection()
        nb_gen = conn.execute("SELECT COUNT(*) FROM budget_lignes WHERE annee = 2026;").fetchone()[0]
        conn.close()
        self.assertGreater(nb_gen, 12)

        ok_purge, msg_purge = debug_data.purger_budget_exercice(2026)
        self.assertTrue(ok_purge, msg_purge)
        conn = bdd.get_connection()
        nb_apres = conn.execute("SELECT COUNT(*) FROM budget_lignes WHERE annee = 2026;").fetchone()[0]
        conn.close()
        self.assertEqual(nb_apres, 0)

        verifs = debug_data.verifier_configs_xml_analyse()
        self.assertEqual(len(verifs), 3)
        self.assertTrue(all(v["ok"] for v in verifs))

    def test_debug_injecter_comptes_bancaires_reference_idempotent(self):
        """Vérifie l'injection du compte bancaire depuis config/comptes_bancaires_debug.json et son idempotence."""
        self.inserer_compte_test("51210", "CCJ BNP")

        ok1, msg1 = debug_data.injecter_comptes_bancaires_debug()
        self.assertTrue(ok1, msg1)

        with bdd.connexion_bdd() as conn:
            cb = conn.execute("SELECT * FROM comptes_bancaires;").fetchall()
            liaisons = conn.execute("SELECT * FROM comptes_bancaires_liaisons;").fetchall()
        self.assertEqual(len(cb), 1)
        self.assertEqual(cb[0]["iban"], "FR7630004000010001234567830")
        self.assertEqual(cb[0]["code_banque_ofx"], "30004")
        self.assertEqual(len(liaisons), 1)
        self.assertEqual(liaisons[0]["id_compte"], "51210")

        # Second appel : aucun doublon créé
        ok2, msg2 = debug_data.injecter_comptes_bancaires_debug()
        self.assertTrue(ok2, msg2)
        with bdd.connexion_bdd() as conn:
            nb_cb = conn.execute("SELECT COUNT(*) FROM comptes_bancaires;").fetchone()[0]
            nb_l = conn.execute("SELECT COUNT(*) FROM comptes_bancaires_liaisons;").fetchone()[0]
        self.assertEqual(nb_cb, 1)
        self.assertEqual(nb_l, 1)

    def test_debug_reset_usine_sauvegarde_obligatoire_et_effacement(self):
        """Vérifie que le reset usine crée une sauvegarde de secours intègre puis efface BDD et hash."""
        import sqlite3
        import core.bdd_security as bdd_security

        self.inserer_compte_test("51210", "CCJ BNP")
        ok_h, _ = bdd_security.sauvegarder_et_figer_hash()
        self.assertTrue(ok_h)
        self.assertTrue(os.path.exists(self.test_hash_file))

        ok, msg = debug_data.reinitialiser_usine_complete()
        self.assertTrue(ok, msg)
        self.assertIn("SAV_SECOURS_AVANT_RESET_USINE.db", msg)

        # La BDD principale et le hash doivent être supprimés
        self.assertFalse(os.path.exists(self.test_db_path))
        self.assertFalse(os.path.exists(self.test_hash_file))

        # La sauvegarde de secours obligatoire doit exister et être intègre
        sav_usine = [
            f
            for f in os.listdir(self.test_sav_dir)
            if f.endswith("_SAV_SECOURS_AVANT_RESET_USINE.db")
        ]
        self.assertEqual(len(sav_usine), 1)
        conn_sav = sqlite3.connect(os.path.join(self.test_sav_dir, sav_usine[0]))
        try:
            self.assertEqual(
                conn_sav.execute("PRAGMA integrity_check;").fetchone()[0], "ok"
            )
            nb_c = conn_sav.execute(
                "SELECT COUNT(*) FROM plan_de_comptes WHERE id_compte = '51210';"
            ).fetchone()[0]
            self.assertEqual(nb_c, 1)
        finally:
            conn_sav.close()


if __name__ == "__main__":
    unittest.main()
