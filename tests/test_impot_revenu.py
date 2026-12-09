"""Tests unitaires et d'intégration du suivi de l'impôt sur le revenu (Menu 3.6 - IMP)."""

from decimal import Decimal

import core.bdd as bdd
from modules.analyse.impot_revenu_data import (
    ajouter_deduction_ir,
    alerte_bareme_obsolete,
    calculer_impot_bareme,
    calculer_pensions_alimentaires_exercice,
    calculer_synthese_impot_revenu,
    charger_config_ir_xml,
    enregistrer_ligne_paie_fiscale,
    rechercher_ecritures_pour_ir,
    supprimer_deduction_ir,
)
from tests.base_test import BaseComptaTestCase


class TestImpotRevenu(BaseComptaTestCase):
    """Tests du module de suivi de l'impôt sur le revenu (barème, 6511x, dons, synthèse)."""

    def _inserer_ecriture(
        self, annee: int, num_piece: int, date_op: str, libelle: str, compte_d: str, compte_c: str, montant: float
    ) -> int:
        with bdd.connexion_bdd() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO operations (annee, num_piece, date_op, libelle, type_op)
                VALUES (?, ?, ?, ?, 'COURANTE');
                """,
                (annee, num_piece, date_op, libelle),
            )
            id_op = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit) VALUES (?, ?, ?, 0.0);",
                (id_op, compte_d, montant),
            )
            cur.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit) VALUES (?, ?, 0.0, ?);",
                (id_op, compte_c, montant),
            )
            conn.commit()
            return id_op

    def test_config_xml_bareme_et_alerte_obsolescence(self):
        """Vérifie le chargement de config/impot_revenu.xml, le calcul par tranches et l'alerte d'obsolescence."""
        cfg = charger_config_ir_xml()
        self.assertEqual(cfg["parametres"]["prefixe_pensions"], "6511")
        self.assertEqual(cfg["parametres"]["plafond_pension_enfant"], Decimal("6855"))
        self.assertEqual(len(cfg["bareme"]), 5)

        # Alerte uniquement si l'exercice dépasse revenus_annee configuré (2027)
        self.assertIsNone(alerte_bareme_obsolete(2027, cfg))
        self.assertIsNotNone(alerte_bareme_obsolete(2028, cfg))

        # Vérifie le contrôle Tableau de bord bareme_ir_obsolete
        from datetime import date
        import modules.analyse.controles_compta_data as controles_data

        self.assertEqual(
            controles_data.controle_bareme_ir_obsolete(2027, date(2027, 6, 1), {}), []
        )
        alertes_2028 = controles_data.controle_bareme_ir_obsolete(
            2028, date(2028, 1, 15), {}
        )
        self.assertEqual(len(alertes_2028), 1)
        self.assertEqual(alertes_2028[0]["severite"], "ALERTE")

        # Test barème sur 60 000 € avec 2 parts (quotient = 30 000 €, dans tranche 11 %) :
        # (30000 - 11844) * 11% * 2 = 18156 * 0.11 * 2 = 3994.32 €
        res = calculer_impot_bareme(Decimal("60000"), Decimal("2.0"), cfg["bareme"])
        self.assertEqual(res["tmi_pct"], Decimal("11"))
        self.assertEqual(res["impot_brut"], Decimal("3994.32"))

    def test_pensions_6511x_uniquement_et_plafonnement(self):
        """Vérifie que seuls les comptes 6511x sont retenus (6512x exclus) et plafonnés par enfant."""
        self.inserer_compte_test("51210", "Banque", sens_naturel="D")
        self.inserer_compte_test("65111", "Pension alimentaire Mailys", sens_naturel="D")
        self.inserer_compte_test("65112", "Pension alimentaire Enora", sens_naturel="D")
        self.inserer_compte_test("65121", "Autres Dépenses Mailys", sens_naturel="D")

        # Mailys : 7 500 € versés (> plafond 6 855 € -> plafonné à 6 855 €)
        self._inserer_ecriture(2026, 1, "15/03/2026", "Pension Mailys", "65111", "51210", 7500.0)
        # Enora : 4 000 € versés (< plafond -> 4 000 € intégralement déductible)
        self._inserer_ecriture(2026, 2, "15/03/2026", "Pension Enora", "65112", "51210", 4000.0)
        # Autres dépenses Mailys (65121) : 1 200 € -> DOIT ÊTRE EXCLU !
        self._inserer_ecriture(2026, 3, "20/03/2026", "Frais divers Mailys", "65121", "51210", 1200.0)

        pensions = calculer_pensions_alimentaires_exercice(
            2026, prefixe="6511", plafond_par_enfant=Decimal("6855")
        )
        comptes = {d["id_compte"] for d in pensions["details"]}
        self.assertEqual(comptes, {"65111", "65112"})
        self.assertNotIn("65121", comptes)
        self.assertEqual(pensions["total_verse"], Decimal("11500.00"))
        self.assertEqual(pensions["total_deductible"], Decimal("10855.00"))

    def test_synthese_complete_paies_pensions_dons_et_pas(self):
        """Scénario complet : 2 déclarants + pensions 6511x + don 66 % + PER 100 % + PAS 63510."""
        self.inserer_compte_test("51210", "Banque", sens_naturel="D")
        self.inserer_compte_test("63510", "Impôt sur le revenu", sens_naturel="D")
        self.inserer_compte_test("65111", "Pension alimentaire Mailys", sens_naturel="D")
        self.inserer_compte_test("65121", "Autres Dépenses Mailys", sens_naturel="D")
        self.inserer_compte_test("69100", "Dons associations", sens_naturel="D")

        # 1. Revenus imposables foyer : Romain 40 000 € + Épouse 35 000 € = 75 000 €
        ok1, _ = enregistrer_ligne_paie_fiscale(2026, 12, "Romain", Decimal("40000"), Decimal("2500"))
        ok2, _ = enregistrer_ligne_paie_fiscale(2026, 12, "Épouse", Decimal("35000"), Decimal("2000"))
        self.assertTrue(ok1 and ok2)

        # 2. Pension 65111 : 5 000 € (et 65121 : 900 € ignoré)
        self._inserer_ecriture(2026, 1, "10/06/2026", "Pension Mailys", "65111", "51210", 5000.0)
        self._inserer_ecriture(2026, 2, "10/06/2026", "Autres frais Mailys", "65121", "51210", 900.0)

        # 3. PAS comptabilisé en 63510 : 4 500 €
        self._inserer_ecriture(2026, 3, "26/12/2026", "PAS annuel", "63510", "51210", 4500.0)

        # 4. Don 300 € rattaché à une écriture Journal (réduction d'impôt 66 % = 198 €)
        id_op_don = self._inserer_ecriture(
            2026, 4, "15/11/2026", "Don Croix-Rouge", "69100", "51210", 300.0
        )
        ecritures = rechercher_ecritures_pour_ir(2026, filtre="Croix-Rouge")
        self.assertEqual(len(ecritures), 1)
        self.assertEqual(ecritures[0]["id_op"], id_op_don)

        ok_d, _, id_ded = ajouter_deduction_ir(
            annee=2026,
            libelle="Don Croix-Rouge",
            type_avantage="REDUCTION_IMPOT",
            montant_base=Decimal("300"),
            taux_pct=Decimal("66"),
            id_op=id_op_don,
            id_compte="69100",
            date_op="15/11/2026",
        )
        self.assertTrue(ok_d)
        self.assertIsNotNone(id_ded)

        # 5. Synthèse complète :
        # Revenu imposable brut = 75 000 €
        # Abattement 10 % = 4 000 + 3 500 = 7 500 €
        # Pensions 6511x = 5 000 €
        # Revenu Net Imposable = 75 000 - 7 500 - 5 000 = 62 500 €
        synth = calculer_synthese_impot_revenu(2026)
        self.assertEqual(synth["revenu_imposable_brut"], Decimal("75000.00"))
        self.assertEqual(synth["abattement_frais"], Decimal("7500.00"))
        self.assertEqual(synth["pensions"]["total_deductible"], Decimal("5000.00"))
        self.assertEqual(synth["revenu_net_imposable"], Decimal("62500.00"))
        self.assertEqual(synth["reductions_impot"], Decimal("198.00"))
        self.assertEqual(synth["pas_retenu"], Decimal("4500.00"))
        self.assertEqual(synth["impot_net"], synth["impot_brut"] - Decimal("198.00"))
        self.assertEqual(synth["solde_estime"], synth["impot_net"] - Decimal("4500.00"))

        # Suppression de la déduction
        ok_s, _ = supprimer_deduction_ir(id_ded)
        self.assertTrue(ok_s)
        synth2 = calculer_synthese_impot_revenu(2026)
        self.assertEqual(synth2["reductions_impot"], Decimal("0.00"))
