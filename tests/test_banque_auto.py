import os
import unittest

import modules.banque.banques_auto_data as banques_auto
import modules.banque.banques_data as banques_data
import modules.comptabilite.journal_data as journal_data
import modules.tiers.tiers_data as tiers_data
from tests.base_test import BaseComptaTestCase

IBAN_TEST = "FR7630006000011234567890189"


class TestBanqueAutoPasseTiers(BaseComptaTestCase):
    """Tests du moteur de rapprochement automatique Passe 3 (Créances & Dettes Tiers)."""

    def setUp(self):
        super().setUp()
        self.inserer_compte_test("51201", "Banque Principale")
        self.inserer_compte_test("41101", "Client Dupont", sens_naturel="D")
        self.inserer_compte_test("40101", "Fournisseur EDF Pro", sens_naturel="C")
        self.inserer_compte_test("70700", "Ventes prestations", sens_naturel="C")
        self.inserer_compte_test("60610", "Électricité", sens_naturel="D")

        tiers_data.creer_ou_maj_tiers("41101", "CLIENT", "Client Dupont")
        tiers_data.creer_ou_maj_tiers("40101", "FOURNISSEUR", "EDF Pro")

        ok_cb, _, self.id_cb = banques_data.creer_ou_maj_compte_bancaire(
            nom_banque="BNP",
            libelle="Compte Courant",
            iban=IBAN_TEST,
            comptes_lies=["51201"],
        )
        self.assertTrue(ok_cb)

    def _importer_ofx(self, nom: str, transactions_sgml: str):
        contenu = (
            "OFXHEADER:100\nDATA:OFXSGML\n\n"
            "<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS>"
            "<BANKACCTFROM><BANKID>30006<ACCTID>12345678901</BANKACCTFROM>"
            "<BANKTRANLIST><DTSTART>20260101<DTEND>20261231"
            f"{transactions_sgml}"
            "</BANKTRANLIST>"
            "<LEDGERBAL><BALAMT>1000.00</LEDGERBAL>"
            "</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"
        )
        chemin = os.path.join(self.temp_dir, nom)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(contenu)
        ok, msg, _ = banques_data.importer_releve_ofx(self.id_cb, chemin)
        self.assertTrue(ok, msg)

    def test_passe3_creance_client_echeance_reglement_lettrage_rapprochement(self):
        """Vérifie la détection d'une créance par échéance + montant et l'enchaînement règlement/lettrage/banque."""
        id_op_fact = self.inserer_operation_test(
            "01/03/2026",
            "Facture 2026-01",
            [("41101", 150.0, 0.0), ("70700", 0.0, 150.0)],
            annee=2026,
            num_piece=1,
        )
        mvts_fact = journal_data.obtenir_mouvements_operation(id_op_fact)
        id_mvt_client = next(m[4] for m in mvts_fact if m[0] == "41101")
        ok_ech, _ = tiers_data.definir_echeance_mouvement(id_mvt_client, "25/03/2026")
        self.assertTrue(ok_ech)

        self._importer_ofx(
            "encaissement.ofx",
            "<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260328<TRNAMT>150.00"
            "<FITID>TX_CLI_01<NAME>VIR SEPA CLIENT DUPONT</STMTTRN>",
        )

        # Passes 1 & 2 : rien en 51201
        self.assertEqual(banques_auto.suggerer_rapprochements_1_pour_1(self.id_cb, 2026), [])
        self.assertEqual(banques_auto.suggerer_rapprochements_1_pour_n(self.id_cb, 2026), [])

        # Passe 3 : détecte la créance 41101
        sugs = banques_auto.suggerer_rapprochements_tiers(self.id_cb, 2026)
        self.assertEqual(len(sugs), 1)
        self.assertEqual(sugs[0]["mode"], "TIERS")
        self.assertEqual(sugs[0]["nature_tiers"], "CREANCE")
        self.assertEqual(sugs[0]["source_date"], "ECHEANCE")
        self.assertEqual(sugs[0]["ecart_jours"], 3)
        self.assertGreaterEqual(sugs[0]["score"], 80)

        # Validation : crée l'écriture de règlement, lettre 41101 et rapproche la ligne OFX
        ok_val, msg_val, nb = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sugs)
        self.assertTrue(ok_val, msg_val)
        self.assertEqual(nb, 1)

        # 1. Ligne relevé rapprochée
        restantes_rel = banques_data.lister_lignes_releve_exercice(
            self.id_cb, 2026, uniquement_non_rapprochees=True
        )
        self.assertEqual(len(restantes_rel), 0)

        # 2. Créance soldée / lettrée (échéancier vide)
        self.assertEqual(len(tiers_data.lister_echeancier_global(2026)), 0)

        # 3. Nouvelle opération de règlement créée au journal avec moyen de paiement Virement
        ops = journal_data.obtenir_operations_condensees()
        self.assertEqual(len(ops), 2)
        id_op_regl = next(o[0] for o in ops if o[0] != id_op_fact)
        mp_map = journal_data.obtenir_moyens_paiement_operation(id_op_regl)
        self.assertIn("Virement", mp_map.values())

    def test_passe3_dette_fournisseur_fallback_date_op_et_hors_fenetre(self):
        """Vérifie le fallback sur date_op pour une dette sans échéance et le rejet hors fenêtre 30j."""
        # Dette 1 sans échéance (date_op = 10/04/2026) -> dans la fenêtre de 30 jours
        self.inserer_operation_test(
            "10/04/2026",
            "Facture électricité avril",
            [("60610", 85.50, 0.0), ("40101", 0.0, 85.50)],
            annee=2026,
            num_piece=1,
        )
        # Dette 2 trop ancienne (date_op = 01/01/2026, écart > 30 jours)
        self.inserer_operation_test(
            "01/01/2026",
            "Ancienne facture",
            [("60610", 42.00, 0.0), ("40101", 0.0, 42.00)],
            annee=2026,
            num_piece=2,
        )

        self._importer_ofx(
            "paiements.ofx",
            "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260420<TRNAMT>-85.50"
            "<FITID>TX_FRN_01<NAME>PRLV SEPA EDF PRO</STMTTRN>"
            "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260420<TRNAMT>-42.00"
            "<FITID>TX_FRN_02<NAME>PRLV SEPA EDF PRO</STMTTRN>",
        )

        sugs = banques_auto.suggerer_rapprochements_tiers(
            self.id_cb, 2026, tolerance_jours=30
        )
        # Seule la dette de 85.50 € doit être proposée (celle de 42.00 € est à > 30 jours)
        self.assertEqual(len(sugs), 1)
        self.assertEqual(sugs[0]["nature_tiers"], "DETTE")
        self.assertEqual(sugs[0]["source_date"], "DATE_OP")
        self.assertEqual(sugs[0]["montant"], -85.50)

        ok_val, msg_val, nb = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sugs)
        self.assertTrue(ok_val, msg_val)
        self.assertEqual(nb, 1)

        # Il ne reste plus que la dette de 42.00 € dans l'échéancier
        ech_rest = tiers_data.lister_echeancier_global(2026)
        self.assertEqual(len(ech_rest), 1)
        self.assertAlmostEqual(ech_rest[0]["credit"], 42.00)

    def test_passes_1_et_2_unitaire_et_lot_multi_lignes(self):
        """Vérifie la Passe 1 (1-1) et la Passe 2 (1-N) avec validation AUTO."""
        # Écriture 1-1 exacte
        self.inserer_operation_test(
            "05/05/2026",
            "Facture EDF mai",
            [("60610", 60.0, 0.0), ("51201", 0.0, 60.0)],
            annee=2026,
            num_piece=1,
        )
        # Deux écritures dont la somme (30 + 20 = 50) correspond à 1 ligne relevé
        self.inserer_operation_test(
            "10/05/2026",
            "Vente A",
            [("51201", 30.0, 0.0), ("70700", 0.0, 30.0)],
            annee=2026,
            num_piece=2,
        )
        self.inserer_operation_test(
            "11/05/2026",
            "Vente B",
            [("51201", 20.0, 0.0), ("70700", 0.0, 20.0)],
            annee=2026,
            num_piece=3,
        )

        self._importer_ofx(
            "passes_1_2.ofx",
            "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260506<TRNAMT>-60.00"
            "<FITID>TX_P1<NAME>PRLV EDF MAI</STMTTRN>"
            "<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260512<TRNAMT>50.00"
            "<FITID>TX_P2<NAME>REMISE VENTES</STMTTRN>",
        )

        # Passe 1 : trouve le -60.00
        sug_p1 = banques_auto.suggerer_rapprochements_1_pour_1(self.id_cb, 2026)
        self.assertEqual(len(sug_p1), 1)
        self.assertEqual(sug_p1[0]["mode"], "1-1")
        self.assertEqual(sug_p1[0]["montant"], -60.0)
        ok1, msg1, nb1 = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sug_p1)
        self.assertTrue(ok1, msg1)
        self.assertEqual(nb1, 1)

        # Passe 2 : trouve le regroupement 30 + 20 = 50
        sug_p2 = banques_auto.suggerer_rapprochements_1_pour_n(self.id_cb, 2026)
        self.assertEqual(len(sug_p2), 1)
        self.assertEqual(sug_p2[0]["mode"], "1-2")
        self.assertEqual(sug_p2[0]["montant"], 50.0)
        ok2, msg2, nb2 = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sug_p2)
        self.assertTrue(ok2, msg2)
        self.assertEqual(nb2, 1)

        restantes = banques_data.lister_lignes_releve_exercice(
            self.id_cb, 2026, uniquement_non_rapprochees=True
        )
        self.assertEqual(len(restantes), 0)

    def test_passe3_lettrage_partiel_prealable_match_reste_a_lettrer(self):
        """Vérifie que la Passe 3 matche le reste à lettrer après un acompte partiel."""
        id_op_fact = self.inserer_operation_test(
            "01/06/2026",
            "Facture acompte",
            [("41101", 200.0, 0.0), ("70700", 0.0, 200.0)],
            annee=2026,
            num_piece=1,
        )
        id_op_acpt = self.inserer_operation_test(
            "05/06/2026",
            "Acompte reçu",
            [("51201", 50.0, 0.0), ("41101", 0.0, 50.0)],
            annee=2026,
            num_piece=2,
        )
        id_mvt_fact = next(
            m[4] for m in journal_data.obtenir_mouvements_operation(id_op_fact) if m[0] == "41101"
        )
        id_mvt_acpt = next(
            m[4] for m in journal_data.obtenir_mouvements_operation(id_op_acpt) if m[0] == "41101"
        )
        tiers_data.definir_echeance_mouvement(id_mvt_fact, "20/06/2026")
        ok_let, msg_let = tiers_data.lettrer_mouvements_manuellement(
            "41101", [id_mvt_fact, id_mvt_acpt]
        )
        self.assertTrue(ok_let, msg_let)

        # Le relevé reçoit le solde restant de 150.00 €
        self._importer_ofx(
            "solde_partiel.ofx",
            "<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260622<TRNAMT>150.00"
            "<FITID>TX_SOLDE_01<NAME>VIR CLIENT DUPONT</STMTTRN>",
        )

        sugs = banques_auto.suggerer_rapprochements_tiers(self.id_cb, 2026)
        self.assertEqual(len(sugs), 1)
        self.assertEqual(sugs[0]["montant"], 150.0)
        self.assertEqual(sugs[0]["id_mouvement_tiers"], id_mvt_fact)

        ok_val, msg_val, nb = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sugs)
        self.assertTrue(ok_val, msg_val)
        self.assertEqual(nb, 1)
        self.assertEqual(len(tiers_data.lister_echeancier_global(2026)), 0)

    def test_passe3_departage_ambiguite_par_nom_tiers_et_rejet_sens_oppose(self):
        """Vérifie le départage entre deux créances de même montant via le nom du tiers et le rejet de sens opposé."""
        self.inserer_compte_test("41102", "Client Martin", sens_naturel="D")
        tiers_data.creer_ou_maj_tiers("41102", "CLIENT", "Client Martin")

        self.inserer_operation_test(
            "10/07/2026",
            "Prestation",
            [("41101", 100.0, 0.0), ("70700", 0.0, 100.0)],
            annee=2026,
            num_piece=1,
        )
        self.inserer_operation_test(
            "10/07/2026",
            "Prestation",
            [("41102", 100.0, 0.0), ("70700", 0.0, 100.0)],
            annee=2026,
            num_piece=2,
        )

        self._importer_ofx(
            "ambiguite.ofx",
            "<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260712<TRNAMT>100.00"
            "<FITID>TX_AMB_1<NAME>VIR SEPA MARTIN</STMTTRN>"
            "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260712<TRNAMT>-100.00"
            "<FITID>TX_SENS_KO<NAME>PRLV MARTIN</STMTTRN>",
        )

        sugs = banques_auto.suggerer_rapprochements_tiers(self.id_cb, 2026)
        # Seul l'encaissement +100.00 matche (pas le -100.00) et doit choisir Client Martin (41102)
        self.assertEqual(len(sugs), 1)
        self.assertEqual(sugs[0]["tiers_mvt"]["id_tiers"], "41102")
        self.assertEqual(sugs[0]["montant"], 100.0)

    def test_passe3_blocage_si_exercice_cloture(self):
        """Vérifie que valider_suggestions_auto refuse toute création si l'exercice est clôturé."""
        import core.bdd as bdd

        self.inserer_operation_test(
            "01/08/2026",
            "Facture août",
            [("41101", 75.0, 0.0), ("70700", 0.0, 75.0)],
            annee=2026,
            num_piece=1,
        )
        self._importer_ofx(
            "cloture.ofx",
            "<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260805<TRNAMT>75.00"
            "<FITID>TX_CLO_1<NAME>VIR CLIENT DUPONT</STMTTRN>",
        )

        sugs = banques_auto.suggerer_rapprochements_tiers(self.id_cb, 2026)
        self.assertEqual(len(sugs), 1)

        with bdd.connexion_bdd() as conn:
            conn.execute("UPDATE exercices SET est_cloture = 1 WHERE annee = 2026;")
            conn.commit()

        ok_val, msg_val, nb = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sugs)
        self.assertFalse(ok_val)
        self.assertEqual(nb, 0)
        self.assertIn("clôturé", msg_val.lower())
        # Aucune écriture de règlement ne doit avoir été créée
        self.assertEqual(len(journal_data.obtenir_operations_condensees()), 1)


if __name__ == "__main__":
    unittest.main()
