import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import core.bdd as bdd
import core.bdd_bank as bdd_bank
import core.session as session
import modules.banque.banques_data as banques_data
import modules.comptabilite.journal_data as journal_data
from tests.base_test import BaseComptaTestCase


class TestMoyensPaiementJournal(BaseComptaTestCase):
    def setUp(self):
        super().setUp()
        bdd_bank.initialiser_tables_banque()
        session.définir_exercice_actif(2026)

        conn = bdd.get_connection()
        conn.execute(
            "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (2026, 0);"
        )
        conn.execute("UPDATE exercices SET est_cloture = 0 WHERE annee = 2026;")
        conn.commit()
        conn.close()

        self.inserer_compte_test("51200", "Banque BNP")
        self.inserer_compte_test("51210", "Banque Crédit Coop")
        self.inserer_compte_test("40100", "Fournisseurs")
        self.inserer_compte_test("60640", "Fournitures administratives")
        self.inserer_compte_test("61320", "Locations immobilières")

    def _recuperer_id_mvt(self, id_op: int, id_compte: str) -> int:
        mvts = journal_data.obtenir_mouvements_operation(id_op)
        for m in mvts:
            cpt, _, _, _, id_mvt = m
            if cpt == id_compte:
                return int(id_mvt)
        self.fail(f"Mouvement introuvable pour le compte {id_compte}")

    def test_liste_choix_et_defaut(self):
        """Vérifie que Carte bancaire est le premier choix (défaut) et que la liste est exacte."""
        attendu = [
            "Carte bancaire",
            "Virement",
            "Prélèvement",
            "Chèque",
            "Autres",
            "Non renseigné",
        ]
        self.assertEqual(journal_data.MOYENS_PAIEMENT_BANQUE, attendu)
        self.assertEqual(
            next(iter(journal_data.MOYENS_PAIEMENT_BANQUE)), "Carte bancaire"
        )

    def test_detection_compte_bancaire_recense(self):
        """Seuls les comptes rattachés à une banque active doivent déclencher la détection."""
        self.assertFalse(journal_data.compte_est_bancaire_recense("51200"))
        self.assertFalse(journal_data.compte_est_bancaire_recense(""))

        ok, msg, id_cb = banques_data.creer_ou_maj_compte_bancaire(
            nom_banque="BNP Paribas",
            libelle="Compte Principal",
            iban="FR7630006000011234567890189",
            comptes_lies=["51200"],
        )
        self.assertTrue(ok, msg)
        self.assertTrue(journal_data.compte_est_bancaire_recense("51200"))
        self.assertFalse(journal_data.compte_est_bancaire_recense("51210"))
        self.assertFalse(journal_data.compte_est_bancaire_recense("40100"))

        banques_data.creer_ou_maj_compte_bancaire(
            nom_banque="BNP Paribas",
            libelle="Compte Principal",
            iban="FR7630006000011234567890189",
            comptes_lies=["51200"],
            actif=0,
            id_compte_banque=id_cb,
        )
        self.assertFalse(journal_data.compte_est_bancaire_recense("51200"))

    def test_enregistrement_mise_a_jour_et_non_renseigne(self):
        """Vérifie l'enregistrement, la modification et l'effacement via 'Non renseigné'."""
        id_op = self.inserer_operation_test(
            "10/03/2026",
            "Achat fournitures bureau",
            [("60640", 45.00, 0.0), ("51200", 0.0, 45.00)],
            num_piece=1,
        )
        id_mvt_512 = self._recuperer_id_mvt(id_op, "51200")

        self.assertEqual(journal_data.obtenir_moyens_paiement_operation(id_op), {})

        journal_data.definir_moyen_paiement_mouvement(id_mvt_512, "Carte bancaire")
        self.assertEqual(
            journal_data.obtenir_moyens_paiement_operation(id_op),
            {id_mvt_512: "Carte bancaire"},
        )

        journal_data.definir_moyen_paiement_mouvement(id_mvt_512, "Prélèvement")
        self.assertEqual(
            journal_data.obtenir_moyens_paiement_operation(id_op),
            {id_mvt_512: "Prélèvement"},
        )

        journal_data.definir_moyen_paiement_mouvement(id_mvt_512, "Non renseigné")
        self.assertEqual(journal_data.obtenir_moyens_paiement_operation(id_op), {})

    def test_suppression_operation_nettoie_en_cascade(self):
        """La suppression d'une opération doit supprimer le moyen de paiement associé."""
        id_op = self.inserer_operation_test(
            "12/03/2026",
            "Virement fournisseur",
            [("40100", 300.00, 0.0), ("51200", 0.0, 300.00)],
            num_piece=1,
        )
        id_mvt_512 = self._recuperer_id_mvt(id_op, "51200")
        journal_data.definir_moyen_paiement_mouvement(id_mvt_512, "Virement")

        journal_data.supprimer_operation_et_mouvements(id_op)

        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) AS nb FROM mouvements_moyens_paiement WHERE id_mouvement = ?;",
            (id_mvt_512,),
        )
        nb = cur.fetchone()["nb"]
        conn.close()
        self.assertEqual(nb, 0)

    def test_conservation_lors_modification_ecriture(self):
        """Simule la réécriture des mouvements en modification et la réattribution du moyen."""
        id_op = self.inserer_operation_test(
            "15/03/2026",
            "Règlement loyer",
            [("61320", 800.00, 0.0), ("51200", 0.0, 800.00)],
            num_piece=1,
        )
        id_mvt_init = self._recuperer_id_mvt(id_op, "51200")
        journal_data.definir_moyen_paiement_mouvement(id_mvt_init, "Virement")

        anciens_mvts = journal_data.obtenir_mouvements_operation(id_op)
        anciens_mp = journal_data.obtenir_moyens_paiement_operation(id_op)
        memo = {}
        for am in anciens_mvts:
            cpt, _, _, _, id_mvt = am
            if id_mvt in anciens_mp:
                memo.setdefault(cpt, []).append(anciens_mp[id_mvt])

        journal_data.enregistrer_mouvements_operation(
            id_op,
            [
                ("61320", 850.00, 0.0),
                ("51200", 0.0, 850.00),
            ],
        )
        nouv_id_mvt = self._recuperer_id_mvt(id_op, "51200")

        moyen_recupere = memo.get("51200", []).pop(0)
        journal_data.definir_moyen_paiement_mouvement(nouv_id_mvt, moyen_recupere)

        self.assertEqual(
            journal_data.obtenir_moyens_paiement_operation(id_op),
            {nouv_id_mvt: "Virement"},
        )


if __name__ == "__main__":
    unittest.main()
