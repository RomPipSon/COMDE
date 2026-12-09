import os
import unittest
from datetime import date

import modules.banque.banques_auto_data as banques_auto
import modules.banque.banques_data as banques_data
import modules.comptabilite.abonnements_data as abo_data
import modules.comptabilite.journal_data as journal_data
import modules.ouverture_auto as ouverture_auto
import modules.tiers.tiers_data as tiers_data
from tests.base_test import BaseComptaTestCase

IBAN_TEST = "FR7630006000011234567890189"


class TestAbonnementsEtOuvertureAuto(BaseComptaTestCase):
    """Tests complets des abonnements mensuels, traitements d'ouverture et Passe 4 Banque."""

    def setUp(self):
        super().setUp()
        self.inserer_compte_test("51201", "Banque Principale")
        self.inserer_compte_test("61300", "Loyers versés")
        self.inserer_compte_test("60610", "Électricité")
        self.inserer_compte_test("16400", "Emprunt bancaire")
        self.inserer_compte_test("66100", "Intérêts d'emprunt")
        self.inserer_compte_test("61600", "Assurance emprunteur")
        self.inserer_compte_test("40160", "Fournisseur Loyer", sens_naturel="C")
        tiers_data.creer_ou_maj_tiers("40160", "FOURNISSEUR", "Bailleur Immo")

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
            "<LEDGERBAL><BALAMT>1000.00</BALAMT>"
            "</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"
        )
        chemin = os.path.join(self.temp_dir, nom)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(contenu)
        ok, msg, _ = banques_data.importer_releve_ofx(self.id_cb, chemin)
        self.assertTrue(ok, msg)

    def test_creation_trame_fin_de_mois_et_neutralisation_a_zero(self):
        """Vérifie la génération des 12 mois (avec jour 31 -> 28/02) et la mise à 0.00 € d'un mois."""
        ok, msg, id_abo = abo_data.creer_abonnement(
            libelle="Loyer Mensuel",
            date_debut="01/01/2026",
            date_fin=None,
            jour_prelevement=31,
            montant=650.0,
            compte_debit="61300",
            compte_credit="51201",
            moyen_paiement="Prélèvement",
            annee=2026,
        )
        self.assertTrue(ok, msg)
        echeances = abo_data.lister_echeances_abonnement(id_abo, 2026)
        self.assertEqual(len(echeances), 12)
        # Février 2026 a 28 jours, avril a 30 jours
        self.assertEqual(echeances[1]["date_echeance"], "28/02/2026")
        self.assertEqual(echeances[3]["date_echeance"], "30/04/2026")

        # Mise à 0.00 € du mois de février (cas d'usage métier : mois offert / neutralisé)
        ech_fev = echeances[1]
        ok_m, msg_m = abo_data.modifier_echeance(
            ech_fev["id_echeance"],
            ech_fev["date_echeance"],
            ech_fev["libelle"],
            0.0,
            ech_fev["compte_debit"],
            ech_fev["compte_credit"],
        )
        self.assertTrue(ok_m, msg_m)

        # À la date du 05/03/2026, seul janvier doit être échu (février est à 0.00 €)
        echues = abo_data.lister_echeances_echues(2026, date_reference=date(2026, 3, 5))
        self.assertEqual(len(echues), 1)
        self.assertEqual(echues[0]["mois"], 1)

    def test_arret_en_cours_dannee_et_coherence_suppression_journal(self):
        """Vérifie l'arrêt d'un abonnement (préserve le passé) et le retour en A_VENIR si pièce supprimée."""
        ok, _, id_abo = abo_data.creer_abonnement(
            libelle="EDF Mensuel",
            date_debut="01/01/2026",
            date_fin=None,
            jour_prelevement=10,
            montant=85.0,
            compte_debit="60610",
            compte_credit="51201",
            annee=2026,
        )
        self.assertTrue(ok)
        echs = abo_data.lister_echeances_abonnement(id_abo, 2026)

        # Comptabilisation de janvier
        ok_c, msg_c, id_op_jan = abo_data.comptabiliser_echeance(echs[0]["id_echeance"])
        self.assertTrue(ok_c, msg_c)
        self.assertIsNotNone(id_op_jan)

        # Suppression directe de l'abonnement refusée car janvier est comptabilisé
        ok_sup_ko, _ = abo_data.supprimer_abonnement(id_abo)
        self.assertFalse(ok_sup_ko)

        # Arrêt au 15/03/2026 -> garde janvier (COMPTABILISEE), février & mars (<= 15/03), supprime avril..déc
        ok_arr, msg_arr = abo_data.arreter_abonnement(id_abo, "15/03/2026", annee=2026)
        self.assertTrue(ok_arr, msg_arr)
        echs_apres = abo_data.lister_echeances_abonnement(id_abo, 2026)
        self.assertEqual([e["mois"] for e in echs_apres], [1, 2, 3])
        self.assertEqual(echs_apres[0]["statut"], "COMPTABILISEE")

        # Suppression de la pièce de janvier au journal -> l'échéance 1 repasse en A_VENIR
        ok_del, _ = journal_data.supprimer_operation_et_mouvements(id_op_jan)
        self.assertTrue(ok_del)
        ech_jan_maj = abo_data.lister_echeances_abonnement(id_abo, 2026)[0]
        self.assertEqual(ech_jan_maj["statut"], "A_VENIR")
        self.assertIsNone(ech_jan_maj["id_op"])

    def test_module_ouverture_auto_et_synergie_tiers(self):
        """Vérifie le module d'ouverture automatique et l'injection de date_echeance pour les comptes tiers."""
        ok, _, id_abo = abo_data.creer_abonnement(
            libelle="Loyer Tiers",
            date_debut="01/01/2026",
            date_fin="31/03/2026",
            jour_prelevement=5,
            montant=650.0,
            compte_debit="61300",
            compte_credit="40160",
            annee=2026,
        )
        self.assertTrue(ok)

        taches = ouverture_auto.analyser_taches_ouverture(
            2026, date_reference=date(2026, 2, 10)
        )
        self.assertEqual(len(taches), 1)
        self.assertEqual(taches[0]["code"], "ABONNEMENTS_ECHUS")
        self.assertEqual(taches[0]["nb_elements"], 2)  # Janvier et Février

        ok_exec, msg_exec, nb = taches[0]["executer"]()
        self.assertTrue(ok_exec, msg_exec)
        self.assertEqual(nb, 2)

        # Un second appel à la même date ne renvoie plus aucune tâche
        self.assertEqual(
            ouverture_auto.analyser_taches_ouverture(
                2026, date_reference=date(2026, 2, 10)
            ),
            [],
        )

        # Les 2 dettes générées doivent être dans l'échéancier tiers avec leur date d'échéance
        ech_tiers = tiers_data.lister_echeancier_global(2026)
        self.assertEqual(len(ech_tiers), 2)
        self.assertEqual(ech_tiers[0]["date_echeance"], "05/01/2026")
        self.assertEqual(ech_tiers[1]["date_echeance"], "05/02/2026")

    def test_passe4_rapprochement_anticipe_echeance_abonnement(self):
        """Vérifie que la Passe 4 détecte une échéance A_VENIR, la comptabilise et la rapproche."""
        ok, _, id_abo = abo_data.creer_abonnement(
            libelle="Loyer Appartement",
            date_debut="01/04/2026",
            date_fin="30/04/2026",
            jour_prelevement=5,
            montant=650.0,
            compte_debit="61300",
            compte_credit="51201",
            moyen_paiement="Prélèvement",
            annee=2026,
        )
        self.assertTrue(ok)

        # Le prélèvement arrive en banque en avance le 02/04/2026 (échéance prévue le 05/04/2026)
        self._importer_ofx(
            "loyer_avril.ofx",
            "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260402<TRNAMT>-650.00"
            "<FITID>TX_LOYER_04<NAME>PRLV SEPA LOYER APPARTEMENT</STMTTRN>",
        )

        # Passes 1, 2, 3 : rien trouvé
        self.assertEqual(banques_auto.suggerer_rapprochements_1_pour_1(self.id_cb, 2026), [])
        self.assertEqual(banques_auto.suggerer_rapprochements_1_pour_n(self.id_cb, 2026), [])
        self.assertEqual(banques_auto.suggerer_rapprochements_tiers(self.id_cb, 2026), [])

        # Passe 4 : détecte l'échéance d'avril
        sugs_p4 = banques_auto.suggerer_rapprochements_abonnements(self.id_cb, 2026)
        self.assertEqual(len(sugs_p4), 1)
        self.assertEqual(sugs_p4[0]["mode"], "ABO")
        self.assertEqual(sugs_p4[0]["montant"], -650.0)
        self.assertEqual(sugs_p4[0]["ecart_jours"], 3)

        # Validation : comptabilise au 02/04/2026 + passe COMPTABILISEE + rapproche en banque
        ok_val, msg_val, nb = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sugs_p4)
        self.assertTrue(ok_val, msg_val)
        self.assertEqual(nb, 1)

        # Plus de ligne relevé à rapprocher
        self.assertEqual(
            banques_data.lister_lignes_releve_exercice(
                self.id_cb, 2026, uniquement_non_rapprochees=True
            ),
            [],
        )
        # L'échéance est COMPTABILISEE et liée à l'opération créée
        ech_avril = abo_data.lister_echeances_abonnement(id_abo, 2026)[0]
        self.assertEqual(ech_avril["statut"], "COMPTABILISEE")
        self.assertIsNotNone(ech_avril["id_op"])

        # Vérification de la date réelle du relevé et du moyen de paiement
        entete = journal_data.obtenir_entete_operation(ech_avril["id_op"])
        self.assertEqual(entete["date_op"], "02/04/2026")
        mp_map = journal_data.obtenir_moyens_paiement_operation(ech_avril["id_op"])
        self.assertIn("Prélèvement", mp_map.values())

    def test_debug_reset_echeances_et_purge_totale_abonnements(self):
        """Vérifie la réinitialisation des échéances (avec nettoyage journal/banque) et la purge totale."""
        import modules.debug_data as debug_data

        ok, _, id_abo = abo_data.creer_abonnement(
            libelle="Internet Fibre",
            date_debut="01/01/2026",
            date_fin="31/02/2026" if False else "28/02/2026",
            jour_prelevement=5,
            montant=39.99,
            compte_debit="60610",
            compte_credit="51201",
            annee=2026,
        )
        self.assertTrue(ok)
        self._importer_ofx(
            "fibre.ofx",
            "<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260105<TRNAMT>-39.99"
            "<FITID>TX_FIBRE_1<NAME>PRLV INTERNET FIBRE</STMTTRN>",
        )
        sugs = banques_auto.suggerer_rapprochements_abonnements(self.id_cb, 2026)
        self.assertEqual(len(sugs), 1)
        ok_v, _, _ = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sugs)
        self.assertTrue(ok_v)

        # 1. Reset des échéances de 2026 -> remet en A_VENIR, supprime la pièce et dé-rapproche le relevé
        ok_res, msg_res = debug_data.reinitialiser_echeances_abonnements_exercice(2026)
        self.assertTrue(ok_res, msg_res)
        echs = abo_data.lister_echeances_abonnement(id_abo, 2026)
        self.assertTrue(all(e["statut"] == "A_VENIR" and e["id_op"] is None for e in echs))
        self.assertEqual(len(journal_data.obtenir_operations_condensees()), 0)
        self.assertEqual(
            len(
                banques_data.lister_lignes_releve_exercice(
                    self.id_cb, 2026, uniquement_non_rapprochees=True
                )
            ),
            1,
        )

        # 2. Purge totale des abonnements & échéanciers (reset IDs à 1)
        ok_p, msg_p = debug_data.purger_tous_les_abonnements()
        self.assertTrue(ok_p, msg_p)
        self.assertEqual(abo_data.lister_abonnements(2026), [])
        ok_new, _, new_id = abo_data.creer_abonnement(
            libelle="Nouveau",
            date_debut="01/01/2026",
            date_fin="31/01/2026",
            jour_prelevement=5,
            montant=10.0,
            compte_debit="60610",
            compte_credit="51201",
            annee=2026,
        )
        self.assertTrue(ok_new)
        self.assertEqual(new_id, 1)

    def test_abonnement_emprunt_multi_lignes_et_preservation_ventilation(self):
        """Vérifie la création multi-lignes (emprunt), la retouche par mois et propager_a_venir=False."""
        lignes_emprunt = [
            {"id_compte": "16400", "debit": 700.00, "credit": 0.0},
            {"id_compte": "66100", "debit": 120.00, "credit": 0.0},
            {"id_compte": "61600", "debit": 30.00, "credit": 0.0},
            {"id_compte": "51201", "debit": 0.0, "credit": 850.00},
        ]
        ok, msg, id_abo = abo_data.creer_abonnement(
            libelle="Emprunt Immobilier",
            date_debut="01/01/2026",
            date_fin="31/03/2026",
            jour_prelevement=10,
            montant=0.0,
            compte_debit="",
            compte_credit="",
            moyen_paiement="Prélèvement",
            annee=2026,
            lignes=lignes_emprunt,
        )
        self.assertTrue(ok, msg)

        abos = abo_data.lister_abonnements(2026)
        self.assertEqual(len(abos), 1)
        self.assertEqual(abos[0]["montant"], 850.0)
        self.assertEqual(abos[0]["debit_affiche"], "MULTI")
        self.assertEqual(abos[0]["credit_affiche"], "51201")
        self.assertTrue(abos[0]["est_multi"])
        self.assertEqual(abos[0]["nb_lignes"], 4)

        echs = abo_data.lister_echeances_abonnement(id_abo, 2026)
        self.assertEqual(len(echs), 3)
        self.assertTrue(all(e["est_multi"] and e["debit_affiche"] == "MULTI" for e in echs))

        # Ajustement de la répartition capital/intérêts sur février (même mensualité 850.00 €)
        lignes_fev = [
            {"id_compte": "16400", "debit": 705.00, "credit": 0.0},
            {"id_compte": "66100", "debit": 115.00, "credit": 0.0},
            {"id_compte": "61600", "debit": 30.00, "credit": 0.0},
            {"id_compte": "51201", "debit": 0.0, "credit": 850.00},
        ]
        ok_m, msg_m = abo_data.modifier_echeance(
            echs[1]["id_echeance"],
            echs[1]["date_echeance"],
            echs[1]["libelle"],
            0.0,
            "16400",
            "51201",
            lignes=lignes_fev,
        )
        self.assertTrue(ok_m, msg_m)

        # Refus d'une écriture déséquilibrée
        ok_ko, _ = abo_data.modifier_echeance(
            echs[1]["id_echeance"],
            echs[1]["date_echeance"],
            echs[1]["libelle"],
            0.0,
            "16400",
            "51201",
            lignes=[
                {"id_compte": "16400", "debit": 700.00, "credit": 0.0},
                {"id_compte": "51201", "debit": 0.0, "credit": 850.00},
            ],
        )
        self.assertFalse(ok_ko)

        # Modification du modèle avec propager_a_venir=False : février conserve 705 / 115
        ok_upd, msg_upd = abo_data.modifier_abonnement(
            id_abonnement=id_abo,
            libelle="Emprunt Immo BNP",
            date_debut="01/01/2026",
            date_fin="31/03/2026",
            jour_prelevement=10,
            montant=850.0,
            compte_debit="16400",
            compte_credit="51201",
            annee=2026,
            lignes=lignes_emprunt,
            propager_a_venir=False,
        )
        self.assertTrue(ok_upd, msg_upd)
        lignes_fev_relues = abo_data.obtenir_lignes_echeance(echs[1]["id_echeance"])
        self.assertEqual(lignes_fev_relues[0]["debit"], 705.0)
        self.assertEqual(lignes_fev_relues[1]["debit"], 115.0)

        # Comptabilisation de février -> 4 mouvements équilibrés + moyen de paiement sur 51201
        ok_cpt, msg_cpt, id_op_fev = abo_data.comptabiliser_echeance(echs[1]["id_echeance"])
        self.assertTrue(ok_cpt, msg_cpt)
        mvts = journal_data.obtenir_mouvements_operation(id_op_fev)
        self.assertEqual(len(mvts), 4)
        self.assertEqual(sum(m[1] for m in mvts), 850.0)
        self.assertEqual(sum(m[2] for m in mvts), 850.0)
        mp_map = journal_data.obtenir_moyens_paiement_operation(id_op_fev)
        self.assertIn("Prélèvement", mp_map.values())

        # Neutralisation de mars à 0.00 €
        ok_z, _ = abo_data.modifier_echeance(
            echs[2]["id_echeance"],
            echs[2]["date_echeance"],
            echs[2]["libelle"],
            0.0,
            echs[2]["compte_debit"],
            echs[2]["compte_credit"],
        )
        self.assertTrue(ok_z)
        ech_mars = abo_data.lister_echeances_abonnement(id_abo, 2026)[2]
        self.assertEqual(ech_mars["montant"], 0.0)

    def test_passe4_banque_sur_echeance_emprunt_multi_lignes(self):
        """Vérifie que la Passe 4 Banque reconnaît, comptabilise (4 lignes) et rapproche un emprunt."""
        lignes_emprunt = [
            {"id_compte": "16400", "debit": 710.00, "credit": 0.0},
            {"id_compte": "66100", "debit": 110.00, "credit": 0.0},
            {"id_compte": "61600", "debit": 30.00, "credit": 0.0},
            {"id_compte": "51201", "debit": 0.0, "credit": 850.00},
        ]
        ok, msg, id_abo = abo_data.creer_abonnement(
            libelle="Echeance Pret BNP",
            date_debut="01/05/2026",
            date_fin="31/05/2026",
            jour_prelevement=10,
            montant=0.0,
            compte_debit="",
            compte_credit="",
            moyen_paiement="Prélèvement",
            annee=2026,
            lignes=lignes_emprunt,
        )
        self.assertTrue(ok, msg)

        self._importer_ofx(
            "emprunt_mai.ofx",
            "<STMTTRN><TRNTYPE>DIRECTDEBIT<DTPOSTED>20260508<TRNAMT>-850.00"
            "<FITID>TX_PRET_05<NAME>ECHEANCE PRET BNP</STMTTRN>",
        )

        sugs = banques_auto.suggerer_rapprochements_abonnements(self.id_cb, 2026)
        self.assertEqual(len(sugs), 1)
        self.assertEqual(sugs[0]["mode"], "ABO")
        self.assertEqual(sugs[0]["montant"], -850.0)
        self.assertEqual(sugs[0]["compte_banque_compta"], "51201")
        self.assertIn("MULTI", sugs[0]["comptas"][0]["id_compte"])

        ok_v, msg_v, nb = banques_auto.valider_suggestions_auto(self.id_cb, 2026, sugs)
        self.assertTrue(ok_v, msg_v)
        self.assertEqual(nb, 1)

        ech_mai = abo_data.lister_echeances_abonnement(id_abo, 2026)[0]
        self.assertEqual(ech_mai["statut"], "COMPTABILISEE")
        mvts = journal_data.obtenir_mouvements_operation(ech_mai["id_op"])
        self.assertEqual(len(mvts), 4)
        self.assertEqual(
            banques_data.lister_lignes_releve_exercice(
                self.id_cb, 2026, uniquement_non_rapprochees=True
            ),
            [],
        )

    def test_commentaire_abonnement_enregistrement_effacement_et_pack_xml(self):
        """Vérifie l'enregistrement, l'effacement et la persistance XML du commentaire d'abonnement."""
        from modules.referentiels.referentiels_data import (
            exporter_pack_referentiels,
            importer_pack_referentiels,
        )

        ok, msg, id_abo = abo_data.creer_abonnement(
            libelle="ALPAF Test",
            date_debut="01/01/2026",
            date_fin="30/04/2036",
            jour_prelevement=1,
            montant=108.21,
            compte_debit="16400",
            compte_credit="51201",
            annee=2026,
        )
        self.assertTrue(ok, msg)

        note_txt = "Dernière échéance 01/04/2036 : 107,54 € capital + 1,27 € intérêts = 108,81 €"
        ok_n, msg_n = abo_data.enregistrer_commentaire_abonnement(id_abo, note_txt)
        self.assertTrue(ok_n, msg_n)

        abos = abo_data.lister_abonnements(2026)
        self.assertEqual(abos[0]["commentaire"], note_txt)

        # Export / réimport Pack XML des référentiels conserve la note
        chemin_xml = os.path.join(self.temp_dir, "pack_abos_note.xml")
        ok_exp, msg_exp, _ = exporter_pack_referentiels(
            chemin_xml, blocs=["abonnements"]
        )
        self.assertTrue(ok_exp, msg_exp)

        # Effacement puis réimport en mode mise à jour -> note restaurée
        ok_eff, _ = abo_data.enregistrer_commentaire_abonnement(id_abo, "   ")
        self.assertTrue(ok_eff)
        self.assertEqual(abo_data.lister_abonnements(2026)[0]["commentaire"], "")

        ok_imp, msg_imp, _ = importer_pack_referentiels(
            chemin_xml, blocs=["abonnements"], mode_mise_a_jour=True
        )
        self.assertTrue(ok_imp, msg_imp)
        self.assertEqual(abo_data.lister_abonnements(2026)[0]["commentaire"], note_txt)


if __name__ == "__main__":
    unittest.main()
