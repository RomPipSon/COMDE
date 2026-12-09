import unittest
from datetime import datetime

import core.bdd as bdd
import core.bdd_bank as bdd_bank
import core.session as session
import modules.banque.banques_data as banques_data
import ui.menu as menu_ui
from tests.base_test import BaseComptaTestCase


class TestControleBancaire(BaseComptaTestCase):
    """Tests unitaires et de non-régression pour l'état de rapprochement et le contrôle bancaire."""

    def setUp(self):
        super().setUp()
        bdd_bank.initialiser_tables_banque()
        session.définir_exercice_actif(2026)

        # Création d'un compte bancaire de test (IBAN valide modulo 97)
        self.iban = "FR7630004000010001234567830"
        conn = bdd.get_connection()
        cur = conn.cursor()
        self.id_cb = bdd_bank.sql_inserer_compte_bancaire(
            cursor=cur,
            nom_banque="BNP Paribas",
            libelle="Compte Courant Test",
            iban=self.iban,
            bic="BNPAFRPP",
            code_banque_ofx="30004",
            numero_compte_ofx="00012345678",
            solde_initial=0.0,
            actif=1,
        )
        bdd_bank.sql_remplacer_liaisons_compte(cur, self.id_cb, ["51210"])
        conn.commit()
        conn.close()

    def test_contrat_action_banque_controle_xml(self):
        """Vérifie que BANQUE_CONTROLE est déclarée dans menus.xml et implémentée dans ui/menu.py."""
        arbre = menu_ui.charger_arbre_menus_xml()

        def collecter_actions(noeuds):
            actions = set()
            for n in noeuds:
                if n.get("action"):
                    actions.add(n["action"])
                if n.get("enfants"):
                    actions.update(collecter_actions(n["enfants"]))
            return actions

        actions_xml = collecter_actions(arbre)
        self.assertIn("BANQUE_CONTROLE", actions_xml)
        self.assertIn("BANQUE_CONTROLE", menu_ui.ACTIONS_IMPLEMENTEES)

    def test_calcul_concordance_etat_rapprochement_parfait(self):
        """Vérifie la formule de concordance bilatérale quand tout concorde."""
        conn = bdd.get_connection()
        cur = conn.cursor()

        # 1. Import d'un relevé bancaire avec solde_releve_fin = 1000.00 €
        cur.execute(
            """
            INSERT INTO releves_imports (
                id_compte_banque, nom_fichier, date_import, date_debut_releve, date_fin_releve, solde_releve_fin
            ) VALUES (?, 'releve_test.ofx', '20/11/2026', '01/01/2026', '31/01/2026', 1000.00);
            """,
            (self.id_cb,),
        )
        id_import = cur.lastrowid

        # Ligne de relevé non rapprochée : Virement reçu +200.00 € (crédit banque, pas encore en compta)
        cur.execute(
            """
            INSERT INTO releves_lignes (
                id_import, id_compte_banque, fitid, hash_unique, date_operation, annee, montant, libelle, est_rapproche
            ) VALUES (?, ?, 'FIT01', 'HASH01', '15/01/2026', 2026, 200.00, 'Virement client', 0);
            """,
            (id_import, self.id_cb),
        )

        # 2. Comptabilité : Opération au journal
        # Chèque émis de 50.00 € comptabilisé (crédit 51210), non encore débité par la banque
        cur.execute(
            """
            INSERT INTO operations (annee, num_piece, date_op, libelle)
            VALUES (2026, 1, '10/01/2026', 'Paiement fournisseur');
            """
        )
        id_op = cur.lastrowid
        cur.execute(
            """
            INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche)
            VALUES (?, '51210', 850.00, 0.0, 1);
            """,
            (id_op,),
        )
        cur.execute(
            """
            INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche)
            VALUES (?, '51210', 0.0, 50.0, 0);
            """,
            (id_op,),
        )
        conn.commit()
        conn.close()

        # Solde comptable = 850.00 - 50.00 = 800.00 €
        # Côté compta rectifié = 800.00 + 200.00 (crédit relevé NR) = 1000.00 € - 50.00 ?
        # Côté relevé : solde 1000.00 € - 50.00 € (crédit compta NR) = 950.00 € ?
        # Ici : solde compta = 800.00, relevé = 1000.00.
        # Ajustons les montants pour un état rigoureusement équilibré :
        # Solde relevé : 1000.00 €
        # Débits compta NR : 0.00 €
        # Crédits compta NR : 50.00 € (chèque émis)
        # => Solde relevé rectifié = 1000.00 - 50.00 = 950.00 €
        # Solde compta : 750.00 €
        # Crédits relevé NR : 200.00 € (virement reçu)
        # => Solde compta rectifié = 750.00 + 200.00 = 950.00 €
        # => Écart = 950.00 - 950.00 = 0.00 € !
        conn = bdd.get_connection()
        conn.execute("UPDATE mouvements SET debit = 800.00 WHERE debit = 850.00;")
        conn.commit()
        conn.close()

        etat = banques_data.calculer_etat_concordance_bancaire(self.id_cb, 2026)
        self.assertEqual(etat["solde_releve"], 1000.00)
        self.assertEqual(etat["solde_compta"], 750.00)  # 800 - 50
        self.assertEqual(etat["credits_releve_nr"], 200.00)
        self.assertEqual(etat["credits_compta_nr"], 50.00)
        self.assertEqual(etat["solde_compta_rectifie"], 950.00)
        self.assertEqual(etat["solde_releve_rectifie"], 950.00)
        self.assertEqual(etat["ecart"], 0.0)
        self.assertTrue(etat["est_conforme"])

    def test_enregistrement_et_historique_controle_bancaire(self):
        """Vérifie l'enregistrement dans la table controles_bancaires avec horodatage automatique et suppression."""
        # 1. Enregistrement avec horodatage automatique (date_controle=None)
        ok, msg, id_ctrl = banques_data.enregistrer_controle_bancaire(
            id_compte_banque=self.id_cb,
            solde_releve=1500.00,
            commentaire="Contrôle mensuel de test",
            annee=2026,
        )
        self.assertTrue(ok)
        self.assertGreater(id_ctrl, 0)

        historique = banques_data.lister_historique_controles_bancaires(self.id_cb, 2026)
        self.assertEqual(len(historique), 1)
        ctrl = historique[0]
        self.assertEqual(ctrl["id_controle"], id_ctrl)
        # Vérifie que l'horodatage contient bien la date et l'heure (JJ/MM/AAAA HH:MM:SS)
        self.assertRegex(ctrl["date_controle"], r"^\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}$")
        self.assertEqual(ctrl["solde_releve"], 1500.00)
        self.assertEqual(ctrl["commentaire"], "Contrôle mensuel de test")

        # 2. Enregistrement avec horodatage explicite
        ok2, msg2, id_ctrl2 = banques_data.enregistrer_controle_bancaire(
            id_compte_banque=self.id_cb,
            solde_releve=1600.00,
            commentaire="Deuxième contrôle",
            date_controle="20/11/2026 14:30:15",
            annee=2026,
        )
        self.assertTrue(ok2)
        ctrl2 = banques_data.lister_historique_controles_bancaires(self.id_cb, 2026)[0]
        self.assertEqual(ctrl2["date_controle"], "20/11/2026 14:30:15")

        # Suppression
        ok_suppr, msg_suppr = banques_data.supprimer_controle_bancaire(id_ctrl)
        self.assertTrue(ok_suppr)
        self.assertEqual(len(banques_data.lister_historique_controles_bancaires(self.id_cb, 2026)), 1)

    def test_enregistrer_controle_respecte_date_simulee_session(self):
        """Vérifie que l'horodatage par défaut utilise session.obtenir_date_du_jour() (cohérent en mode TEST simulé)."""
        from datetime import date

        session.definir_date_simulee(date(2027, 3, 31))
        try:
            ok, msg, _ = banques_data.enregistrer_controle_bancaire(
                id_compte_banque=self.id_cb,
                solde_releve=0.0,
                commentaire="Contrôle date simulée",
                annee=2026,
            )
            self.assertTrue(ok, msg)
            hist = banques_data.lister_historique_controles_bancaires(self.id_cb, 2026)
            self.assertTrue(hist[0]["date_controle"].startswith("31/03/2027 "))
        finally:
            session.definir_date_simulee(None)

    def test_diagnostiquer_ecart_concordance_causes_principales(self):
        """Vérifie le diagnostic automatique des causes d'un écart de concordance (lignes écartées, décalage OFX)."""
        import core.bdd as bdd

        # Sans écart -> liste vide
        self.assertEqual(
            banques_data.diagnostiquer_ecart_concordance(self.id_cb, annee=2026, solde_releve_manuel=0.0),
            [],
        )

        # Créer un import + une ligne écartée (-60.80 €) -> diagnostic explicite
        conn = bdd.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO releves_imports
                (id_compte_banque, nom_fichier, date_import, date_debut_releve, date_fin_releve,
                 solde_releve_fin, nb_lignes_total, nb_lignes_importees, nb_doublons_ignores)
                VALUES (?, 'test.ofx', '01/03/2026 10:00:00', '01/01/2026', '01/03/2026', -60.80, 1, 1, 0);
                """,
                (self.id_cb,),
            )
            id_imp = cur.lastrowid
            cur.execute(
                """
                INSERT INTO releves_lignes
                (id_import, id_compte_banque, fitid, hash_unique, date_operation, annee,
                 montant, type_op, libelle, est_rapproche, est_ecarte, est_manuel)
                VALUES (?, ?, 'F1', 'H1', '10/02/2026', 2026, -60.80, 'DEBIT', 'Test écartée', 0, 1, 0);
                """,
                (id_imp, self.id_cb),
            )
            conn.commit()
        finally:
            conn.close()

        pistes = banques_data.diagnostiquer_ecart_concordance(self.id_cb, annee=2026)
        self.assertTrue(pistes)
        texte = " | ".join(pistes)
        self.assertIn("écartée", texte)
        self.assertIn("-60.80", texte)

    def test_modification_ou_suppression_piece_rapprochee_et_lot_orphelin(self):
        """Vérifie la protection stricte des pièces rapprochées (Option 1), la préservation hors banque et le nettoyage d'un lot orphelin."""
        import core.bdd as bdd
        from modules.comptabilite.journal_data import (
            enregistrer_mouvements_operation,
            obtenir_rapprochements_operation,
            supprimer_operation_et_mouvements,
        )

        # 1) Créer une pièce rapprochée (51210 / 60610)
        self.inserer_compte_test("51210", "Banque")
        self.inserer_compte_test("60610", "Achats")
        self.inserer_compte_test("60640", "Courses alimentaires")
        self.inserer_compte_test("40100", "Fournisseurs")
        id_op = self.inserer_operation_test(
            "15/03/2026",
            "CB Carrefour",
            [("60610", 60.80, 0.0), ("51210", 0.0, 60.80)],
            annee=2026,
            num_piece=10,
        )
        conn = bdd.get_connection()
        try:
            cur = conn.cursor()
            id_mvt_bnq = cur.execute(
                "SELECT id_mouvement FROM mouvements WHERE id_op = ? AND id_compte = '51210';",
                (id_op,),
            ).fetchone()["id_mouvement"]
            cur.execute(
                """
                INSERT INTO releves_imports
                (id_compte_banque, nom_fichier, date_import, date_debut_releve, date_fin_releve,
                 solde_releve_fin, nb_lignes_total, nb_lignes_importees, nb_doublons_ignores)
                VALUES (?, 't2.ofx', '15/03/2026 10:00:00', '01/01/2026', '15/03/2026', -60.80, 1, 1, 0);
                """,
                (self.id_cb,),
            )
            id_imp = cur.lastrowid
            cur.execute(
                """
                INSERT INTO releves_lignes
                (id_import, id_compte_banque, fitid, hash_unique, date_operation, annee,
                 montant, type_op, libelle, est_rapproche, code_rapprochement, est_ecarte, est_manuel)
                VALUES (?, ?, 'F_CAR', 'H_CAR', '15/03/2026', 2026, -60.80, 'DEBIT', 'CB CARREFOUR', 1, 'R9001', 0, 0);
                """,
                (id_imp, self.id_cb),
            )
            id_rl = cur.lastrowid
            cur.execute("UPDATE mouvements SET est_rapproche = 1 WHERE id_mouvement = ?;", (id_mvt_bnq,))
            cur.execute(
                """
                INSERT INTO rapprochements_banque
                (code_rapprochement, id_releve_ligne, id_mouvement, type_rapprochement, ecart_force, date_rapprochement)
                VALUES ('R9001', ?, ?, 'AUTO', 0.0, '15/03/2026 10:00:00');
                """,
                (id_rl, id_mvt_bnq),
            )
            conn.commit()
        finally:
            conn.close()

        # 1a) Badge lot visible sur la pièce rapprochée
        rappr_op = obtenir_rapprochements_operation(id_op)
        self.assertEqual(rappr_op.get(id_mvt_bnq), "R9001")

        # 1b) Modifier uniquement la ligne de charge (60610 -> 60640) en gardant 51210 identique :
        # autorisé ET le rapprochement bancaire R9001 reste intact (même id_mouvement) !
        ok_chg, msg_chg = enregistrer_mouvements_operation(
            id_op, [("60640", 60.80, 0.0), ("51210", 0.0, 60.80)]
        )
        self.assertTrue(ok_chg, msg_chg)
        self.assertEqual(obtenir_rapprochements_operation(id_op).get(id_mvt_bnq), "R9001")

        # 1c) Modifier la ligne bancaire rapprochée (51210 -> 40100) ou son montant -> REFUS strict
        ok_refus_cpt, msg_refus_cpt = enregistrer_mouvements_operation(
            id_op, [("60640", 60.80, 0.0), ("40100", 0.0, 60.80)]
        )
        self.assertFalse(ok_refus_cpt)
        self.assertIn("R9001", msg_refus_cpt)

        ok_refus_mnt, msg_refus_mnt = enregistrer_mouvements_operation(
            id_op, [("60640", 70.00, 0.0), ("51210", 0.0, 70.00)]
        )
        self.assertFalse(ok_refus_mnt)
        self.assertIn("R9001", msg_refus_mnt)

        # 1d) Supprimer une pièce rapprochée -> REFUS strict
        ok_refus_sup, msg_refus_sup = supprimer_operation_et_mouvements(id_op)
        self.assertFalse(ok_refus_sup)
        self.assertIn("R9001", msg_refus_sup)

        # 1e) Après dé-rapprochement explicite du lot R9001 -> modification et suppression autorisées
        ok_der1, msg_der1 = banques_data.derapprocher_lot(self.id_cb, "R9001", annee=2026)
        self.assertTrue(ok_der1, msg_der1)
        ok_mod, msg_mod = enregistrer_mouvements_operation(
            id_op, [("60640", 60.80, 0.0), ("40100", 0.0, 60.80)]
        )
        self.assertTrue(ok_mod, msg_mod)
        ok_sup_apres, msg_sup_apres = supprimer_operation_et_mouvements(id_op)
        self.assertTrue(ok_sup_apres, msg_sup_apres)

        conn2 = bdd.get_connection()
        try:
            rl = conn2.execute(
                "SELECT est_rapproche, code_rapprochement FROM releves_lignes WHERE id_releve_ligne = ?;",
                (id_rl,),
            ).fetchone()
            self.assertEqual(rl["est_rapproche"], 0)
            self.assertIsNone(rl["code_rapprochement"])

            # 2) Simuler un lot déjà orphelin ('R9002' dans releves_lignes sans ligne dans rapprochements_banque)
            conn2.execute(
                "UPDATE releves_lignes SET est_rapproche = 1, code_rapprochement = 'R9002' WHERE id_releve_ligne = ?;",
                (id_rl,),
            )
            conn2.commit()
        finally:
            conn2.close()

        diag_orp = " | ".join(banques_data.diagnostiquer_ecart_concordance(self.id_cb, annee=2026))
        self.assertIn("Lot R9002", diag_orp)
        self.assertIn("15/03/2026", diag_orp)

        ok_der, msg_der = banques_data.derapprocher_lot(self.id_cb, "R9002", annee=2026)
        self.assertTrue(ok_der, msg_der)
        conn3 = bdd.get_connection()
        try:
            rl2 = conn3.execute(
                "SELECT est_rapproche, code_rapprochement FROM releves_lignes WHERE id_releve_ligne = ?;",
                (id_rl,),
            ).fetchone()
            self.assertEqual(rl2["est_rapproche"], 0)
            self.assertIsNone(rl2["code_rapprochement"])
        finally:
            conn3.close()


if __name__ == "__main__":
    unittest.main()
