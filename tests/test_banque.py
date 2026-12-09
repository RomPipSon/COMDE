import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import core.bdd as bdd
import core.bdd_bank as bdd_bank
import core.session as session
import modules.banque.banques_auto_data as banques_auto_data
import modules.banque.banques_data as banques_data
from tests.base_test import BaseComptaTestCase

OFX_SGML_BNP = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<SIGNONMSGSRSV1>
<SONRS>
<STATUS><CODE>0<SEVERITY>INFO</STATUS>
<DTSERVER>20260120120000
<LANGUAGE>FRA
</SONRS>
</SIGNONMSGSRSV1>
<BANKMSGSRSV1>
<STMTTRNRS>
<TRNUID>1
<STATUS><CODE>0<SEVERITY>INFO</STATUS>
<STMTRS>
<CURDEF>EUR
<BANKACCTFROM>
<BANKID>30006
<BRANCHID>00001
<ACCTID>12345678901
<ACCTTYPE>CHECKING
</BANKACCTFROM>
<BANKTRANLIST>
<DTSTART>20260101
<DTEND>20260131
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20260102010000.000
<TRNAMT>+1000.00
<FITID>BNP-2026-0001
<NAME>VIREMENT CLIENT DUPONT
<MEMO>FACTURE 2026-01
</STMTTRN>
<STMTTRN>
<TRNTYPE>DIRECTDEBIT
<DTPOSTED>20260115010000.000
<TRNAMT>-250,50
<FITID>BNP-2026-0002
<NAME>PRELEVEMENT EDF PRO
</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL>
<BALAMT>5749.50
<DTASOF>20260131
</LEDGERBAL>
</STMTRS>
</STMTTRNRS>
</BANKMSGSRSV1>
</OFX>
"""


OFX_XML_CREDIT_COOP = """<?xml version="1.0" encoding="UTF-8"?>
<OFX>
  <BANKMSGSRSV1>
    <STMTTRNRS>
      <STMTRS>
        <CURDEF>EUR</CURDEF>
        <BANKACCTFROM>
          <BANKID>42559</BANKID>
          <BRANCHID>00001</BRANCHID>
          <ACCTID>08001234567</ACCTID>
          <ACCTTYPE>CHECKING</ACCTTYPE>
        </BANKACCTFROM>
        <BANKTRANLIST>
          <DTSTART>20260801</DTSTART>
          <DTEND>20260831</DTEND>
          <STMTTRN>
            <TRNTYPE>OTHER</TRNTYPE>
            <DTPOSTED>20260827</DTPOSTED>
            <TRNAMT>-160.20</TRNAMT>
            <FITID>CC-2026-0001</FITID>
            <NAME>PREL. FNAIM</NAME>
            <MEMO>COTISATION ANNUELLE</MEMO>
          </STMTTRN>
          <STMTTRN>
            <TRNTYPE>CHECK</TRNTYPE>
            <DTPOSTED>20260828</DTPOSTED>
            <TRNAMT>-450.00</TRNAMT>
            <FITID>CC-2026-0002</FITID>
            <CHECKNUM>0004512</CHECKNUM>
            <NAME>CHEQUE FOURNISSEUR</NAME>
          </STMTTRN>
        </BANKTRANLIST>
        <LEDGERBAL>
          <BALAMT>12400.80</BALAMT>
          <DTASOF>20260831</DTASOF>
        </LEDGERBAL>
      </STMTRS>
    </STMTTRNRS>
  </BANKMSGSRSV1>
</OFX>
"""


class TestBanqueRapprochement(BaseComptaTestCase):
    def setUp(self):
        super().setUp()
        self.temp_ofx_dir = tempfile.TemporaryDirectory()
        bdd_bank.initialiser_tables_banque()
        session.definir_exercice_actif(2026)

        conn = bdd.get_connection()
        conn.execute(
            "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (2026, 0);"
        )
        conn.execute("UPDATE exercices SET est_cloture = 0 WHERE annee = 2026;")
        conn.commit()
        conn.close()

    def tearDown(self):
        self.temp_ofx_dir.cleanup()
        super().tearDown()

    def _ecrire_ofx_temp(self, contenu: str, encodage: str = "cp1252") -> str:
        fichier = Path(self.temp_ofx_dir.name) / f"releve_{os.urandom(4).hex()}.ofx"
        fichier.write_text(contenu, encoding=encodage)
        return str(fichier)

    def _recuperer_id_mvt_banque(self, num_piece: int, compte: str = "51200") -> int:
        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT m.id_mouvement
            FROM mouvements m
            JOIN operations o ON o.id_op = m.id_op
            WHERE o.num_piece = ? AND m.id_compte = ?;
            """,
            (num_piece, compte),
        )
        row = cur.fetchone()
        conn.close()
        self.assertIsNotNone(row)
        return int(row["id_mouvement"])

        def test_referentiel_comptes_bancaires_validation_et_unicite(self):
            ok, msg, id_cb = banques_data.creer_ou_maj_compte_bancaire(
                nom_banque="BNP Paribas",
                libelle="Compte Courant Pro",
                iban="fr76 3000 6000 0112 3456 7890 189",
                bic="bnpafrpp",
                comptes_lies=["51200"],
            )
            self.assertTrue(ok, msg)
            self.assertIsNotNone(id_cb)

            compte = banques_data.obtenir_compte_bancaire(id_cb)
            self.assertEqual(compte["iban"], "FR7630006000011234567890189")
            self.assertEqual(compte["bic"], "BNPAFRPP")
            self.assertEqual(compte["comptes_rattaches"], ["51200"])

            # Doublon IBAN interdit
            ok_dup, msg_dup, _ = banques_data.creer_ou_maj_compte_bancaire(
                nom_banque="Autre Banque",
                libelle="Doublon",
                iban="FR7630006000011234567890189",
                comptes_lies=["51210"],
            )
            self.assertFalse(ok_dup)
            self.assertIn("IBAN", msg_dup)

            # IBAN invalide
            ok_inv, _, _ = banques_data.creer_ou_maj_compte_bancaire(
                nom_banque="Test",
                libelle="Test",
                iban="FR00123",
                comptes_lies=["51200"],
            )
            self.assertFalse(ok_inv)

            # Compte comptable hors classe 512 interdit
            ok_512, msg_512, _ = banques_data.creer_ou_maj_compte_bancaire(
                nom_banque="Test",
                libelle="Test",
                iban="FR7630004000031234567890143",
                comptes_lies=["40100"],
            )
            self.assertFalse(ok_512)
            self.assertIn("512", msg_512)

        def test_import_ofx_sgml_et_xml_et_dedoublonnage(self):
            _, _, id_cb = banques_data.creer_ou_maj_compte_bancaire(
                nom_banque="BNP",
                libelle="Compte BNP",
                iban="FR7630006000011234567890189",
                comptes_lies=["51200"],
            )
            chemin_sgml = self._ecrire_ofx_temp(OFX_SGML_BNP, encodage="cp1252")

            ok1, msg1, stats1 = banques_data.importer_releve_ofx(id_cb, chemin_sgml)
            self.assertTrue(ok1, msg1)
            self.assertEqual(stats1["nb_inserees"], 2)
            self.assertEqual(stats1["nb_doublons"], 0)
            self.assertEqual(stats1["solde_final"], 5749.50)

            # Réimport identique -> 100 % dédoublonné via FITID
            ok2, msg2, stats2 = banques_data.importer_releve_ofx(id_cb, chemin_sgml)
            self.assertTrue(ok2, msg2)
            self.assertEqual(stats2["nb_inserees"], 0)
            self.assertEqual(stats2["nb_doublons"], 2)

            imports_bnp = banques_data.lister_imports_releves(id_cb)
            self.assertEqual(len(imports_bnp), 1)
            self.assertEqual(imports_bnp[0]["date_debut"], "01/01/2026")
            self.assertEqual(imports_bnp[0]["date_fin"], "31/01/2026")
            self.assertEqual(imports_bnp[0]["date_debut_releve"], "01/01/2026")
            self.assertEqual(imports_bnp[0]["date_fin_releve"], "31/01/2026")

            # Format XML moderne (Crédit Coopératif)
            _, _, id_cb2 = banques_data.creer_ou_maj_compte_bancaire(
                nom_banque="Crédit Coopératif",
                libelle="Compte CC",
                iban="FR7642559000010800123456712",
                comptes_lies=["51210"],
            )
            chemin_xml = self._ecrire_ofx_temp(OFX_XML_CREDIT_COOP, encodage="utf-8")
            ok3, msg3, stats3 = banques_data.importer_releve_ofx(id_cb2, chemin_xml)
            self.assertTrue(ok3, msg3)
            self.assertEqual(stats3["nb_inserees"], 2)

            lignes_cc = banques_data.lister_lignes_releve_exercice(id_cb2, 2026)
            self.assertEqual(len(lignes_cc), 2)
            self.assertEqual(lignes_cc[0]["montant"], -160.20)
            self.assertEqual(lignes_cc[1]["checknum"], "0004512")

        def test_rapprochement_manuel_1_pour_1_et_derapprochement(self):
            _, _, id_cb = banques_data.creer_ou_maj_compte_bancaire(
                nom_banque="BNP",
                libelle="Compte Principal",
                iban="FR7630006000011234567890189",
                comptes_lies=["51200"],
            )
            chemin = self._ecrire_ofx_temp(OFX_SGML_BNP)
            banques_data.importer_releve_ofx(id_cb, chemin)

            # Écriture comptable : encaissement client +1000.00 sur 51200 (Débit)
            self.inserer_operation_test(
                "03/01/2026",
                "Virement reçu client Dupont",
                [("51200", 1000.00, 0.0), ("41100", 0.0, 1000.00)],
                num_piece=1,
            )
            id_mvt = self._recuperer_id_mvt_banque(1, "51200")
            lignes_rel = banques_data.lister_lignes_releve_exercice(id_cb, 2026)
            ligne_1000 = next(r for r in lignes_rel if r["montant"] == 1000.00)

            # Blocage si écart en mode MANUEL
            ligne_250 = next(r for r in lignes_rel if r["montant"] == -250.50)
            ok_err, msg_err, _ = banques_data.valider_rapprochement(
                id_compte_banque=id_cb,
                ids_releve=[ligne_250["id"]],
                ids_mouvements=[id_mvt],
                type_rapprochement="MANUEL",
                annee=2026,
            )
            self.assertFalse(ok_err)
            self.assertIn("Écart", msg_err)

            # Validation MANUEL équilibrée
            ok, msg, code_lot = banques_data.valider_rapprochement(
                id_compte_banque=id_cb,
                ids_releve=[ligne_1000["id"]],
                ids_mouvements=[id_mvt],
                type_rapprochement="MANUEL",
                annee=2026,
            )
            self.assertTrue(ok, msg)
            self.assertEqual(code_lot, "R0001")

            # Vérification des totaux et du statut rapproché en compta
            etat = banques_data.calculer_etat_rapprochement(id_cb, 2026)
            self.assertEqual(etat["releve_rapproche"], 1000.00)
            self.assertEqual(etat["compta_rapproche"], 1000.00)
            self.assertEqual(etat["ecart_rapproche"], 0.00)
            self.assertEqual(etat["nb_rel_non_rapproches"], 1)
            self.assertEqual(etat["nb_mvt_non_rapproches"], 0)

            # Dé-rapprochement intégral du lot R0001
            ok_del, msg_del = banques_data.derapprocher_lot(id_cb, "R0001", annee=2026)
            self.assertTrue(ok_del, msg_del)

            etat_apres = banques_data.calculer_etat_rapprochement(id_cb, 2026)
            self.assertEqual(etat_apres["releve_rapproche"], 0.00)
            self.assertEqual(etat_apres["compta_rapproche"], 0.00)
            self.assertEqual(etat_apres["nb_rel_non_rapproches"], 2)
            self.assertEqual(etat_apres["nb_mvt_non_rapproches"], 1)

        def test_rapprochement_1_pour_n_et_rapprochement_force(self):
            _, _, id_cb = banques_data.creer_ou_maj_compte_bancaire(
                nom_banque="BNP",
                libelle="Compte Principal",
                iban="FR7630006000011234567890189",
                comptes_lies=["51200"],
            )
            chemin = self._ecrire_ofx_temp(OFX_SGML_BNP)
            banques_data.importer_releve_ofx(id_cb, chemin)

            # 2 écritures comptables (600 + 400 = 1000) pour une remise globale de +1000 sur le relevé
            self.inserer_operation_test(
                "02/01/2026",
                "Chèque client A",
                [("51200", 600.00, 0.0), ("41100", 0.0, 600.00)],
                num_piece=10,
            )
            self.inserer_operation_test(
                "02/01/2026",
                "Chèque client B",
                [("51200", 400.00, 0.0), ("41100", 0.0, 400.00)],
                num_piece=11,
            )
            mvt_a = self._recuperer_id_mvt_banque(10, "51200")
            mvt_b = self._recuperer_id_mvt_banque(11, "51200")

            lignes_rel = banques_data.lister_lignes_releve_exercice(id_cb, 2026)
            ligne_1000 = next(r for r in lignes_rel if r["montant"] == 1000.00)

            ok_1n, msg_1n, code_1n = banques_data.valider_rapprochement(
                id_compte_banque=id_cb,
                ids_releve=[ligne_1000["id"]],
                ids_mouvements=[mvt_a, mvt_b],
                type_rapprochement="MANUEL",
                annee=2026,
            )
            self.assertTrue(ok_1n, msg_1n)
            self.assertEqual(code_1n, "R0001")

            # Rapprochement FORCÉ (250.50 € relevé vs 250.00 € compta -> écart -0.50 €)
            self.inserer_operation_test(
                "15/01/2026",
                "Facture EDF",
                [("60600", 250.00, 0.0), ("51200", 0.0, 250.00)],
                num_piece=12,
            )
            mvt_edf = self._recuperer_id_mvt_banque(12, "51200")
            ligne_250 = next(r for r in lignes_rel if r["montant"] == -250.50)

            ok_f, msg_f, code_f = banques_data.valider_rapprochement(
                id_compte_banque=id_cb,
                ids_releve=[ligne_250["id"]],
                ids_mouvements=[mvt_edf],
                type_rapprochement="FORCE",
                commentaire="Frais rejet / centimes",
                annee=2026,
            )
            self.assertTrue(ok_f, msg_f)
            self.assertEqual(code_f, "F0001")

            def test_moteur_rapprochement_automatique_passe_1_et_passe_2(self):
                _, _, id_cb = banques_data.creer_ou_maj_compte_bancaire(
                    nom_banque="Crédit Coopératif",
                    libelle="Compte Principal",
                    iban="FR7642559000010800123456712",
                    comptes_lies=["51200"],
                )
                chemin_xml = self._ecrire_ofx_temp(
                    OFX_XML_CREDIT_COOP, encodage="utf-8"
                )
                banques_data.importer_releve_ofx(id_cb, chemin_xml)

                # Passe 1 : correspondance exacte 1-pour-1 (-160.20, date proche, libellé FNAIM)
                self.inserer_operation_test(
                    "26/08/2026",
                    "Cotisation annuelle FNAIM",
                    [("62800", 160.20, 0.0), ("51200", 0.0, 160.20)],
                    num_piece=1,
                )

                # Passe 2 : combinaison 1-pour-N (-200.00 + -250.00 = -450.00 le 28/08/2026)
                self.inserer_operation_test(
                    "28/08/2026",
                    "Règlement fournisseur lot 1",
                    [("40100", 200.00, 0.0), ("51200", 0.0, 200.00)],
                    num_piece=2,
                )
                self.inserer_operation_test(
                    "28/08/2026",
                    "Règlement fournisseur lot 2",
                    [("40100", 250.00, 0.0), ("51200", 0.0, 250.00)],
                    num_piece=3,
                )

                suggestions = banques_auto_data.suggerer_rapprochements_auto(
                    id_compte_banque=id_cb,
                    annee=2026,
                    seuil_score=50,
                    activer_passe_1_pour_n=True,
                )
                self.assertEqual(len(suggestions), 2)

                sug_1_1 = next(s for s in suggestions if s["passe"] == 1)
                self.assertEqual(sug_1_1["montant"], -160.20)
                self.assertGreaterEqual(sug_1_1["score"], 85)

                sug_1_n = next(s for s in suggestions if s["passe"] == 2)
                self.assertEqual(sug_1_n["montant"], -450.00)
                self.assertEqual(len(sug_1_n["ids_mouvements"]), 2)

                # Application en lot des suggestions auto
                ok_app, msg_app, nb_lots = banques_auto_data.appliquer_suggestions_auto(
                    id_compte_banque=id_cb,
                    suggestions=suggestions,
                    annee=2026,
                )
                self.assertTrue(ok_app, msg_app)
                self.assertEqual(nb_lots, 2)

                etat = banques_data.calculer_etat_rapprochement(id_cb, 2026)
                self.assertEqual(etat["nb_rel_non_rapproches"], 0)
                self.assertEqual(etat["nb_mvt_non_rapproches"], 0)

            def test_blocage_exercice_cloture_et_suspens_anterieurs(self):
                _, _, id_cb = banques_data.creer_ou_maj_compte_bancaire(
                    nom_banque="BNP",
                    libelle="Compte Principal",
                    iban="FR7630006000011234567890189",
                    comptes_lies=["51200"],
                )
                # Ligne du 30/12/2025 (suspens antérieur) + ligne du 15/01/2026 (exercice N)
                ofx_mixte = OFX_SGML_BNP.replace(
                    "20260102010000.000", "20251230010000.000"
                )
                chemin = self._ecrire_ofx_temp(ofx_mixte)
                banques_data.importer_releve_ofx(id_cb, chemin)

                # Ajout d'une ligne future en 2027 qui doit rester masquée en 2026
                ofx_2027 = OFX_XML_CREDIT_COOP.replace("20260827", "20270105").replace(
                    "20260828", "20270106"
                )
                chemin_2027 = self._ecrire_ofx_temp(ofx_2027, encodage="utf-8")
                banques_data.importer_releve_ofx(id_cb, chemin_2027)

                # Sur 2026 : doivent ressortir le suspens du 30/12/2025 + la ligne du 15/01/2026 (2 lignes, pas 2027)
                lignes_2026 = banques_data.lister_lignes_releve_exercice(id_cb, 2026)
                self.assertEqual(len(lignes_2026), 2)
                self.assertEqual(lignes_2026[0]["date_operation"], "30/12/2025")
                self.assertEqual(lignes_2026[1]["date_operation"], "15/01/2026")

                # Clôture de 2025 -> ne doit PAS bloquer le rapprochement d'une écriture 2026 avec le suspens 2025
                conn = bdd.get_connection()
                conn.execute(
                    "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (2025, 1);"
                )
                conn.execute("UPDATE exercices SET est_cloture = 1 WHERE annee = 2025;")
                conn.commit()
                conn.close()

                self.inserer_operation_test(
                    "03/01/2026",
                    "Virement client encaissé fin 2025",
                    [("51200", 1000.0, 0.0), ("41100", 0.0, 1000.0)],
                    num_piece=9,
                )
                mvt_1000 = self._recuperer_id_mvt_banque(9, "51200")

                ok_chev, msg_chev, code_chev = banques_data.valider_rapprochement(
                    id_compte_banque=id_cb,
                    ids_releve=[lignes_2026[0]["id"]],
                    ids_mouvements=[mvt_1000],
                    type_rapprochement="MANUEL",
                    annee=2026,
                )
                self.assertTrue(ok_chev, msg_chev)

                # Le dé-rapprochement en 2026 doit aussi fonctionner malgré 2025 clôturé
                ok_derap, msg_derap = banques_data.derapprocher_lot(
                    id_cb, code_chev, annee=2026
                )
                self.assertTrue(ok_derap, msg_derap)

                # En revanche, la clôture de l'exercice courant 2026 bloque toute validation
                self.inserer_operation_test(
                    "15/01/2026",
                    "Prélèvement EDF",
                    [("60600", 250.50, 0.0), ("51200", 0.0, 250.50)],
                    num_piece=10,
                )
                mvt_250 = self._recuperer_id_mvt_banque(10, "51200")

                conn = bdd.get_connection()
                conn.execute("UPDATE exercices SET est_cloture = 1 WHERE annee = 2026;")
                conn.commit()
                conn.close()

                ok_clo, msg_clo, _ = banques_data.valider_rapprochement(
                    id_compte_banque=id_cb,
                    ids_releve=[lignes_2026[1]["id"]],
                    ids_mouvements=[mvt_250],
                    type_rapprochement="MANUEL",
                    annee=2026,
                )
                self.assertFalse(ok_clo)
                self.assertIn("clôturé", msg_clo.lower())

    def test_passe5_virement_interne_intra_banque_zero_euro(self):
        """Vérifie la Passe 5 (virements internes 51240 <-> 51210 à 0,00 € hors OFX) en auto et manuel."""
        from modules.banque.banques_auto_data import (
            suggerer_rapprochements_virements_internes,
            valider_suggestions_auto,
        )

        self.inserer_compte_test("51210", "CCJ BNP", sens_naturel="D")
        self.inserer_compte_test("51240", "Excédent de trésorerie", sens_naturel="D")

        ok_cb, msg_cb, id_cb = banques_data.creer_ou_maj_compte_bancaire(
            "BNP", "Compte joint", "FR7630004000010001234567830", ["51210", "51240"]
        )
        self.assertTrue(ok_cb, msg_cb)

        # Pièce de dotation interne 51240 (+150 €) / 51210 (-150 €) — aucune ligne OFX
        self.inserer_operation_test(
            "15/02/2026",
            "Dotation excédent trésorerie",
            [("51240", 150.0, 0.0), ("51210", 0.0, 150.0)],
            num_piece=1,
        )

        sugs = suggerer_rapprochements_virements_internes(id_cb, 2026)
        self.assertEqual(len(sugs), 1)
        self.assertEqual(sugs[0]["mode"], "INT")
        self.assertEqual(sugs[0]["ids_releve"], [])
        self.assertEqual(len(sugs[0]["ids_mouvements"]), 2)

        ok_v, msg_v, nb_v = valider_suggestions_auto(id_cb, 2026, sugs)
        self.assertTrue(ok_v, msg_v)
        self.assertEqual(nb_v, 1)

        # Plus aucun mouvement non rapproché
        restants = banques_data.lister_mouvements_comptables_banque(
            id_cb, 2026, uniquement_non_rapproches=True
        )
        self.assertEqual(restants, [])

        if __name__ == "__main__":
            unittest.main()
