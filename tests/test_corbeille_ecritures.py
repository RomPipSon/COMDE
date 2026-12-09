import os
import unittest

import core.bdd as bdd
import modules.comptabilite.journal_data as journal_data
from modules.utilisateurs.utilisateurs_data import lister_journal_audit
from tests.base_test import BaseComptaTestCase


class TestCorbeilleEcritures(BaseComptaTestCase):
    """Tests de non-régression pour l'historisation et la restauration des écritures supprimées."""

    def setUp(self):
        super().setUp()
        self.exercice = 2026
        self.inserer_compte_test("51200", "Banque principale")
        self.inserer_compte_test("60700", "Achats fournitures")
        self.inserer_compte_test("40100", "Fournisseur Divers", sens_naturel="C")

    def _creer_piece_complete(
        self,
        date_op: str = "15/02/2026",
        libelle: str = "Achat bureau",
        montant: float = 120.00,
        avec_meta: bool = True,
    ) -> tuple[int, int]:
        """Crée une pièce équilibrée avec métadonnées satellites (MP, partenaire, échéance, commentaire)."""
        ok_op, msg_op, id_op = journal_data.creer_operation_vide(
            self.exercice, date_op, libelle
        )
        self.assertTrue(ok_op, msg_op)
        ok_m, msg_m = journal_data.enregistrer_mouvements_operation(
            id_op,
            [
                ("60700", montant, 0.0),
                ("51200", 0.0, montant),
            ],
        )
        self.assertTrue(ok_m, msg_m)

        entete = journal_data.obtenir_entete_operation(id_op)
        num_piece = int(entete["num_piece"])

        if avec_meta:
            journal_data.enregistrer_commentaire_operation(
                id_op, "Facture papier rangée", est_important=True
            )
            mvts = journal_data.obtenir_mouvements_operation(id_op)
            id_mvt_charge = next(int(m[4]) for m in mvts if m[0] == "60700")
            id_mvt_banque = next(int(m[4]) for m in mvts if m[0] == "51200")

            conn = bdd.get_connection()
            try:
                conn.execute(
                    "INSERT INTO mouvements_moyens_paiement (id_mouvement, moyen_paiement) VALUES (?, ?);",
                    (id_mvt_banque, "Carte bancaire"),
                )
                conn.execute(
                    "INSERT INTO mouvements_tiers (id_mouvement, date_echeance) VALUES (?, ?);",
                    (id_mvt_charge, "28/02/2026"),
                )
                cur = conn.execute(
                    "INSERT INTO repertoire_tiers (nom, est_divers, actif) VALUES (?, 0, 1);",
                    ("Papeterie Centrale",),
                )
                id_part = int(cur.lastrowid)
                conn.execute(
                    "INSERT INTO mouvements_partenaires (id_mouvement, id_partenaire) VALUES (?, ?);",
                    (id_mvt_charge, id_part),
                )
                conn.commit()
            finally:
                conn.close()

        return id_op, num_piece

    def test_motif_obligatoire_et_non_reutilisation_num_piece(self):
        id_op1, num1 = self._creer_piece_complete(libelle="Pièce 1", avec_meta=False)
        self.assertEqual(num1, 1)

        # Motif vide refusé si exiger_motif=True
        ok_refus, msg_refus = journal_data.supprimer_operation_et_mouvements(
            id_op1, motif="   ", historiser=True, exiger_motif=True
        )
        self.assertFalse(ok_refus)
        self.assertIn("motif", msg_refus.lower())

        # Suppression avec motif valide
        ok_sup, msg_sup = journal_data.supprimer_operation_et_mouvements(
            id_op1, motif="Doublon de saisie", historiser=True, exiger_motif=True
        )
        self.assertTrue(ok_sup, msg_sup)

        # La pièce suivante ne doit PAS réutiliser le N°1 (interdiction absolue)
        _id_op2, num2 = self._creer_piece_complete(libelle="Pièce 2", avec_meta=False)
        self.assertEqual(num2, 2)

    def test_annulation_brouillon_sans_historisation(self):
        ok_op, _msg, id_op = journal_data.creer_operation_vide(
            self.exercice, "10/03/2026", "Brouillon annulé"
        )
        self.assertTrue(ok_op)
        ok_sup, _ = journal_data.supprimer_operation_et_mouvements(
            id_op, historiser=False
        )
        self.assertTrue(ok_sup)
        self.assertEqual(
            len(journal_data.lister_operations_supprimees(annee=self.exercice)), 0
        )

    def test_archivage_complet_et_restauration_option_a(self):
        id_op1, num1 = self._creer_piece_complete(
            date_op="18/02/2026",
            libelle="Achat fournitures",
            montant=89.90,
            avec_meta=True,
        )
        ok_sup, msg_sup = journal_data.supprimer_operation_et_mouvements(
            id_op1, motif="Erreur de compte", historiser=True, exiger_motif=True
        )
        self.assertTrue(ok_sup, msg_sup)

        archives = journal_data.lister_operations_supprimees(annee=self.exercice)
        self.assertEqual(len(archives), 1)
        arch = archives[0]
        self.assertEqual(arch["num_piece_origine"], num1)
        self.assertEqual(arch["motif_suppression"], "Erreur de compte")
        self.assertEqual(arch["statut"], "SUPPRIMEE")
        self.assertEqual(arch["commentaire"], "Facture papier rangée")
        self.assertEqual(arch["commentaire_important"], 1)
        self.assertEqual(len(arch["mouvements"]), 2)

        # Restauration (Option A : reçoit un nouveau numéro de pièce = 2)
        ok_r, msg_r, res_r = journal_data.restaurer_operation_supprimee(
            arch["id_suppr"]
        )
        self.assertTrue(ok_r, msg_r)
        self.assertIsNotNone(res_r)
        self.assertEqual(res_r["num_piece"], 2)
        self.assertEqual(res_r["num_piece_origine"], 1)

        # Vérification des métadonnées restaurées sur la nouvelle pièce
        new_id = res_r["id_op"]
        infos_comm = journal_data.obtenir_commentaire_operation(new_id)
        self.assertEqual(infos_comm["commentaire"], "Facture papier rangée")
        self.assertTrue(infos_comm["est_important"])

        conn = bdd.get_connection()
        try:
            row_mp = conn.execute(
                """
                SELECT mmp.moyen_paiement
                FROM mouvements m
                JOIN mouvements_moyens_paiement mmp ON m.id_mouvement = mmp.id_mouvement
                WHERE m.id_op = ?;
                """,
                (new_id,),
            ).fetchone()
            self.assertIsNotNone(row_mp)
            self.assertEqual(row_mp["moyen_paiement"], "Carte bancaire")

            row_ech = conn.execute(
                """
                SELECT mt.date_echeance
                FROM mouvements m
                JOIN mouvements_tiers mt ON m.id_mouvement = mt.id_mouvement
                WHERE m.id_op = ?;
                """,
                (new_id,),
            ).fetchone()
            self.assertIsNotNone(row_ech)
            self.assertEqual(row_ech["date_echeance"], "28/02/2026")

            row_part = conn.execute(
                """
                SELECT rt.nom
                FROM mouvements m
                JOIN mouvements_partenaires mp ON m.id_mouvement = mp.id_mouvement
                JOIN repertoire_tiers rt ON mp.id_partenaire = rt.id_partenaire
                WHERE m.id_op = ?;
                """,
                (new_id,),
            ).fetchone()
            self.assertIsNotNone(row_part)
            self.assertEqual(row_part["nom"], "Papeterie Centrale")
        finally:
            conn.close()

        # L'archive passe en statut RESTAUREE et interdit la double restauration
        arch_maj = journal_data.obtenir_operation_supprimee(arch["id_suppr"])
        self.assertEqual(arch_maj["statut"], "RESTAUREE")
        self.assertEqual(arch_maj["num_piece_restauree"], 2)

        ok_r2, msg_r2, _ = journal_data.restaurer_operation_supprimee(arch["id_suppr"])
        self.assertFalse(ok_r2)
        self.assertIn("déjà été restaurée", msg_r2)

        # Trace présente dans journal_audit
        audits = lister_journal_audit(annee=self.exercice)
        actions = [a["action"] for a in audits]
        self.assertIn("SUPPR_PIECE", actions)
        self.assertIn("RESTAURE_PIECE", actions)

    def test_restauration_repli_partenaire_divers_et_blocages(self):
        id_op, _num = self._creer_piece_complete(libelle="Test repli", avec_meta=True)
        ok_sup, _ = journal_data.supprimer_operation_et_mouvements(
            id_op, motif="Test repli", historiser=True, exiger_motif=True
        )
        self.assertTrue(ok_sup)
        arch = journal_data.lister_operations_supprimees(annee=self.exercice)[0]

        # Suppression du partenaire d'origine avant restauration
        conn = bdd.get_connection()
        try:
            conn.execute(
                "DELETE FROM repertoire_tiers WHERE nom = 'Papeterie Centrale';"
            )
            conn.commit()
        finally:
            conn.close()

        ok_r, msg_r, res_r = journal_data.restaurer_operation_supprimee(
            arch["id_suppr"]
        )
        self.assertTrue(ok_r, msg_r)
        self.assertEqual(res_r["partenaires_repli"], 1)

        # Test blocage si un compte a été supprimé entre-temps
        id_op2, _ = self._creer_piece_complete(
            libelle="Compte supprimé", avec_meta=False
        )
        journal_data.supprimer_operation_et_mouvements(
            id_op2, motif="Suppression test compte", historiser=True, exiger_motif=True
        )
        arch2 = journal_data.lister_operations_supprimees(
            annee=self.exercice, statut="SUPPRIMEE"
        )[0]

        conn = bdd.get_connection()
        try:
            conn.execute("PRAGMA foreign_keys = OFF;")
            conn.execute(
                "DELETE FROM plan_de_comptes WHERE id_compte = '60700' AND annee = ?;",
                (self.exercice,),
            )
            conn.commit()
        finally:
            conn.close()

        ok_bloc, msg_bloc, _ = journal_data.restaurer_operation_supprimee(
            arch2["id_suppr"]
        )
        self.assertFalse(ok_bloc)
        self.assertIn("60700", msg_bloc)

    def test_restauration_refusee_exercice_cloture_et_export_csv(self):
        id_op, _ = self._creer_piece_complete(libelle="Avant clôture", avec_meta=False)
        journal_data.supprimer_operation_et_mouvements(
            id_op, motif="Archive avant clôture", historiser=True, exiger_motif=True
        )
        arch = journal_data.lister_operations_supprimees(annee=self.exercice)[0]

        # Export CSV
        chemin_csv = os.path.join(self.temp_dir, "corbeille.csv")
        ok_exp, msg_exp = journal_data.exporter_operations_supprimees_csv(
            self.exercice, chemin_csv
        )
        self.assertTrue(ok_exp, msg_exp)
        self.assertTrue(os.path.exists(chemin_csv))
        with open(chemin_csv, "r", encoding="utf-8-sig") as f:
            contenu = f.read()
        self.assertIn("Archive avant clôture", contenu)

        # Clôture manuelle de l'exercice → restauration interdite
        conn = bdd.get_connection()
        try:
            conn.execute(
                "UPDATE exercices SET est_cloture = 1 WHERE annee = ?;",
                (self.exercice,),
            )
            conn.commit()
        finally:
            conn.close()

        ok_r, msg_r, _ = journal_data.restaurer_operation_supprimee(arch["id_suppr"])
        self.assertFalse(ok_r)
        self.assertIn("clôturé", msg_r.lower())


if __name__ == "__main__":
    unittest.main()
