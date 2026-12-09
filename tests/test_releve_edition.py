import unittest

import core.bdd as bdd
import core.bdd_bank as bdd_bank
import core.session as session
import modules.banque.banques_data as banques_data
from tests.base_test import BaseComptaTestCase


class TestReleveEdition(BaseComptaTestCase):
    """Tests unitaires pour la modification, l'écartement et la création de lignes de relevé."""

    def setUp(self):
        super().setUp()
        bdd_bank.initialiser_tables_banque()
        session.définir_exercice_actif(2026)

        conn = bdd.get_connection()
        cur = conn.cursor()
        self.id_cb = bdd_bank.sql_inserer_compte_bancaire(
            cursor=cur,
            nom_banque="BNP Paribas",
            libelle="Compte Test Édition",
            iban="FR7630004000010001234567830",
            bic="BNPAFRPP",
            code_banque_ofx="30004",
            numero_compte_ofx="00012345678",
            solde_initial=0.0,
            actif=1,
        )
        bdd_bank.sql_remplacer_liaisons_compte(cur, self.id_cb, ["51210"])

        # Création d'un import de relevé
        cur.execute(
            """
            INSERT INTO releves_imports (
                id_compte_banque, nom_fichier, date_import, date_debut_releve, date_fin_releve, nb_lignes_importees
            ) VALUES (?, 'releve_edit.ofx', '20/11/2026 10:00', '01/01/2026', '15/01/2026', 1);
            """,
            (self.id_cb,),
        )
        self.id_imp = cur.lastrowid

        # Création d'une ligne importée officielle
        cur.execute(
            """
            INSERT INTO releves_lignes (
                id_import, id_compte_banque, fitid, hash_unique, date_operation, annee, montant, type_op, libelle, est_rapproche, est_ecarte, est_manuel
            ) VALUES (?, ?, 'FIT_OFFICIEL_01', 'HASH_OFFICIEL_01', '10/01/2026', 2026, -50.0, 'DEBIT', 'Achat CB Carrefour', 0, 0, 0);
            """,
            (self.id_imp, self.id_cb),
        )
        self.id_ligne_off = cur.lastrowid
        conn.commit()
        conn.close()

    def test_creer_ligne_manuelle_et_recalcul_import(self):
        """Vérifie la création manuelle d'une ligne et le recalcul automatique des métadonnées."""
        ok, msg, id_ligne = banques_data.creer_ligne_releve_manuelle(
            id_import=self.id_imp,
            date_operation="01/01/2026",
            montant=1500.00,
            libelle="À-nouveau bancaire 2026",
            type_op="A_NOUVEAU",
        )
        self.assertTrue(ok)
        self.assertGreater(id_ligne, 0)

        # Vérification en base
        ligne = bdd_bank.sql_obtenir_ligne_releve(id_ligne)
        self.assertIsNotNone(ligne)
        self.assertEqual(ligne["montant"], 1500.00)
        self.assertEqual(ligne["est_manuel"], 1)
        self.assertEqual(ligne["est_ecarte"], 0)
        self.assertTrue(ligne["fitid"].startswith("MANUEL_"))

        # Vérification du recalcul de l'import (nb_actives = 2)
        imports = banques_data.lister_imports_releves(self.id_cb)
        self.assertEqual(imports[0]["nb_lignes_importees"], 2)

    def test_modifier_ligne_releve_avec_et_sans_synchro(self):
        """Vérifie la modification de date, montant, libellé d'une ligne de relevé."""
        ok, msg = banques_data.modifier_ligne_releve(
            id_releve_ligne=self.id_ligne_off,
            date_operation="12/01/2026",
            montant=-60.00,
            libelle="Achat CB Carrefour Market",
        )
        self.assertTrue(ok)
        ligne_maj = bdd_bank.sql_obtenir_ligne_releve(self.id_ligne_off)
        self.assertEqual(ligne_maj["date_operation"], "12/01/2026")
        self.assertEqual(ligne_maj["montant"], -60.00)
        self.assertEqual(ligne_maj["libelle"], "Achat CB Carrefour Market")

    def test_basculer_ecartement_ligne_releve(self):
        """Vérifie l'écartement d'une ligne (retirée du rapprochement mais hash préservé)."""
        # 1. Écartement
        ok, msg = banques_data.basculer_ecartement_ligne_releve(self.id_ligne_off)
        self.assertTrue(ok)
        ligne = bdd_bank.sql_obtenir_ligne_releve(self.id_ligne_off)
        self.assertEqual(ligne["est_ecarte"], 1)

        # Ne doit plus apparaître dans les lignes pour le rapprochement
        lignes_rappro = banques_data.lister_lignes_releve_exercice(self.id_cb, 2026)
        self.assertEqual(len(lignes_rappro), 0)

        # 2. Rétablissement
        ok2, msg2 = banques_data.basculer_ecartement_ligne_releve(self.id_ligne_off)
        self.assertTrue(ok2)
        ligne2 = bdd_bank.sql_obtenir_ligne_releve(self.id_ligne_off)
        self.assertEqual(ligne2["est_ecarte"], 0)

        lignes_rappro2 = banques_data.lister_lignes_releve_exercice(self.id_cb, 2026)
        self.assertEqual(len(lignes_rappro2), 1)

    def test_interdiction_suppression_ligne_officielle_vs_manuelle(self):
        """Vérifie que les lignes officielles ne peuvent pas être supprimées (seules les manuelles le peuvent)."""
        # Tentative sur ligne officielle -> rejet
        ok, msg = banques_data.supprimer_ligne_releve_manuelle(self.id_ligne_off)
        self.assertFalse(ok)
        self.assertIn("écartées", msg)

        # Création d'une ligne manuelle
        ok_cr, _, id_man = banques_data.creer_ligne_releve_manuelle(
            id_import=self.id_imp,
            date_operation="05/01/2026",
            montant=20.00,
            libelle="Ajustement test",
        )
        self.assertTrue(ok_cr)

        # Suppression de la ligne manuelle -> autorisée
        ok_sup, msg_sup = banques_data.supprimer_ligne_releve_manuelle(id_man)
        self.assertTrue(ok_sup)
        self.assertIsNone(bdd_bank.sql_obtenir_ligne_releve(id_man))


if __name__ == "__main__":
    unittest.main()
