import math
import unittest

import modules.comptabilite.balance_data as balance_data
import modules.comptabilite.journal_data as journal_data
from tests.base_test import BaseComptaTestCase
from utils.montants import (
    arrondir_decimal,
    arrondir_montant,
    ecart_montants,
    sommer_montants,
    sont_equilibres,
)


class TestMontantsExacts(BaseComptaTestCase):
    """Tests de non-régression sur les calculs monétaires Decimal et l'absence de dérive float."""

    def setUp(self):
        super().setUp()
        self.inserer_compte_test("5", "Comptes financiers")
        self.inserer_compte_test("51200", "Banque principale")
        self.inserer_compte_test("6", "Comptes de charges")
        self.inserer_compte_test("60700", "Achats fournitures")

    def test_arithmetique_decimale_classique_et_zero_negatif(self):
        # Cas classique IEEE 754 : 0.1 + 0.2 == 0.30000000000000004 en float
        self.assertEqual(sommer_montants([0.1, 0.2]), 0.3)
        self.assertTrue(sont_equilibres(0.3, sommer_montants([0.1, 0.2])))
        self.assertEqual(ecart_montants(0.3, 0.1 + 0.2), 0.0)

        # Arrondi comptable ROUND_HALF_UP
        self.assertEqual(str(arrondir_decimal("0.005")), "0.01")
        self.assertEqual(str(arrondir_decimal("1.005")), "1.01")

        # Élimination du zéro négatif (-0.00)
        z = arrondir_montant(-0.001)
        self.assertEqual(z, 0.0)
        self.assertEqual(math.copysign(1.0, z), 1.0)

        # Accumulation de 1 000 centimes
        self.assertEqual(sommer_montants([0.01] * 1000), 10.0)

    def test_conversions_formats_entree_et_erreurs(self):
        from decimal import Decimal
        from utils.montants import vers_decimal

        self.assertEqual(vers_decimal(None), Decimal("0.00"))
        self.assertEqual(vers_decimal(""), Decimal("0.00"))
        self.assertEqual(vers_decimal("   "), Decimal("0.00"))
        self.assertEqual(arrondir_montant("1 234,56"), 1234.56)
        self.assertEqual(arrondir_montant("12,5"), 12.5)
        self.assertEqual(arrondir_montant(Decimal("10.005")), 10.01)

        self.assertFalse(sont_equilibres(100.00, 100.01))
        self.assertEqual(ecart_montants(100.00, 100.01), -0.01)

        with self.assertRaises(ValueError):
            vers_decimal("montant_invalide")

    def test_journal_et_balance_sans_derive_flottante(self):
        ok, _, id_op = journal_data.creer_operation_vide(
            2026, "15/03/2026", "Test arrondis centimes"
        )
        self.assertTrue(ok)

        # 30 lignes à 0.10 + 0.20 = 0.30 au débit face à 9.00 au crédit
        lignes = []
        for _ in range(30):
            lignes.append(["60700", 0.10, 0.0, "", None])
            lignes.append(["60700", 0.20, 0.0, "", None])
        lignes.append(["51200", 0.0, 9.00, "", None])

        ok_save, msg_save = journal_data.enregistrer_mouvements_operation(id_op, lignes)
        self.assertTrue(ok_save, msg_save)

        _, (tot_d, tot_c, solde_d, solde_c) = balance_data.obtenir_donnees_balance()
        self.assertEqual(tot_d, 9.0)
        self.assertEqual(tot_c, 9.0)
        self.assertEqual(solde_d, 9.0)
        self.assertEqual(solde_c, 9.0)


if __name__ == "__main__":
    unittest.main()
