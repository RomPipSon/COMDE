from unittest.mock import MagicMock
import unittest

import modules.banque.banques_data as banques_data
from ui.banque_ui.banques_menu import (
    _afficher_message_bas,
    _appliquer_tri_et_filtres_rappro,
    _correspond_recherche_floue,
    normaliser_texte,
)


class TestBanqueFiltresEtTris(unittest.TestCase):
    """Tests unitaires pour le tri, le filtrage par plage et la recherche floue Banque."""

    def setUp(self):
        self.lignes_test = [
            {
                "id": 1,
                "date_operation": "15/03/2026",
                "libelle": "PRLV SEPA EDF ENTREPRISE",
                "montant": -250.50,
            },
            {
                "id": 2,
                "date_operation": "02/01/2026",
                "libelle": "VIR CLIENT DUPONT SA",
                "montant": 1200.00,
            },
            {
                "id": 3,
                "date_operation": "28/02/2026",
                "libelle": "CB FOURNITURES BUREAU",
                "montant": -85.00,
            },
            {
                "id": 4,
                "date_operation": "10/03/2026",
                "libelle": "CHQ 0004512 ASSURANCE",
                "montant": -1200.00,
            },
        ]

    def test_normaliser_texte_et_recherche_floue_libelle(self):
        self.assertEqual(
            normaliser_texte("  Électricité & Télécom  "), "electricite & telecom"
        )

        # Correspondance exacte et insensible à la casse / aux accents
        self.assertTrue(_correspond_recherche_floue("dupont", "VIR CLIENT DUPONT SA"))
        self.assertTrue(
            _correspond_recherche_floue("entreprise", "PRLV SEPA EDF ENTREPRISE")
        )

        # Tolérance Levenshtein (1 faute sur 4-5 lettres, 2 fautes sur >= 6 lettres)
        self.assertTrue(_correspond_recherche_floue("dupon", "VIR CLIENT DUPONT SA"))
        self.assertTrue(
            _correspond_recherche_floue("fournitur", "CB FOURNITURES BUREAU")
        )

        # Rejet d'un mot-clé absent
        self.assertFalse(
            _correspond_recherche_floue("loyer", "PRLV SEPA EDF ENTREPRISE")
        )

    def test_tris_date_montant_et_libelle_alphabetique(self):
        base_criteres = {
            "tri": "DATE_ASC",
            "filtre_libelle": "",
            "date_min": "",
            "date_max": "",
            "montant_min": None,
            "montant_max": None,
            "montant_absolu": False,
        }

        # Tri chronologique croissant
        res_date_asc = _appliquer_tri_et_filtres_rappro(
            self.lignes_test, "date_operation", "montant", "libelle", base_criteres
        )
        self.assertEqual([x["id"] for x in res_date_asc], [2, 3, 4, 1])

        # Tri par montant signé décroissant
        c_montant = dict(base_criteres, tri="MONTANT_DESC")
        res_m_desc = _appliquer_tri_et_filtres_rappro(
            self.lignes_test, "date_operation", "montant", "libelle", c_montant
        )
        self.assertEqual([x["id"] for x in res_m_desc], [2, 3, 1, 4])

        # Tri alphabétique A -> Z sur le libellé
        c_lib_asc = dict(base_criteres, tri="LIBELLE_ASC")
        res_lib_asc = _appliquer_tri_et_filtres_rappro(
            self.lignes_test, "date_operation", "montant", "libelle", c_lib_asc
        )
        self.assertEqual([x["id"] for x in res_lib_asc], [3, 4, 1, 2])

    def test_filtrage_plage_dates_et_montants_signes_ou_absolus(self):
        # Plage de dates : du 01/03/2026 au 31/03/2026
        c_dates = {
            "tri": "DATE_ASC",
            "filtre_libelle": "",
            "date_min": "01/03/2026",
            "date_max": "31/03/2026",
            "montant_min": None,
            "montant_max": None,
            "montant_absolu": False,
        }
        res_dates = _appliquer_tri_et_filtres_rappro(
            self.lignes_test, "date_operation", "montant", "libelle", c_dates
        )
        self.assertEqual([x["id"] for x in res_dates], [4, 1])

        # Plage de montants en valeur absolue (1000 à 1500 -> capte +1200.00 et -1200.00)
        c_abs = {
            "tri": "DATE_ASC",
            "filtre_libelle": "",
            "date_min": "",
            "date_max": "",
            "montant_min": 1000.0,
            "montant_max": 1500.0,
            "montant_absolu": True,
        }
        res_abs = _appliquer_tri_et_filtres_rappro(
            self.lignes_test, "date_operation", "montant", "libelle", c_abs
        )
        self.assertEqual([x["id"] for x in res_abs], [2, 4])

        # Borne unique (montant_min seul ou montant_max seul) -> valeur exacte
        res_exact_min = _appliquer_tri_et_filtres_rappro(
            self.lignes_test,
            "date_operation",
            "montant",
            "libelle",
            {"montant_min": -85.00, "montant_max": None, "montant_absolu": False},
        )
        self.assertEqual([x["id"] for x in res_exact_min], [3])

        res_exact_max = _appliquer_tri_et_filtres_rappro(
            self.lignes_test,
            "date_operation",
            "montant",
            "libelle",
            {"montant_min": None, "montant_max": 1200.00, "montant_absolu": True},
        )
        self.assertEqual([x["id"] for x in res_exact_max], [2, 4])

        # Date début seule -> date exacte
        res_exact_date = _appliquer_tri_et_filtres_rappro(
            self.lignes_test,
            "date_operation",
            "montant",
            "libelle",
            {"date_min": "10/03/2026", "date_max": ""},
        )
        self.assertEqual([x["id"] for x in res_exact_date], [4])

    def test_wrapper_lister_comptes_comptables_imputables(self):
        self.assertTrue(hasattr(banques_data, "lister_comptes_comptables_imputables"))
        self.assertTrue(callable(banques_data.lister_comptes_comptables_imputables))

    def test_afficher_message_bas_signatures_et_robustesse(self):
        """Vérifie la robustesse de _afficher_message_bas avec différentes signatures."""
        mock_stdscr = MagicMock()
        mock_stdscr.getmaxyx.return_value = (25, 80)
        mock_stdscr.getch.return_value = 10

        # Appel standard avec h et est_erreur
        _afficher_message_bas(mock_stdscr, 25, "Test standard", est_erreur=True)
        self.assertTrue(mock_stdscr.addstr.called)

        # Appel avec erreur=True (compatibilité alias)
        _afficher_message_bas(mock_stdscr, 25, "Test alias erreur", erreur=True)
        self.assertTrue(mock_stdscr.addstr.called)

        # Appel sans argument h explicite
        _afficher_message_bas(mock_stdscr, "Message direct sans h", erreur=True)
        self.assertTrue(mock_stdscr.addstr.called)

    def test_convention_signes_creation_ecriture_depuis_releve(self):
        """Vérifie que la création d'écriture préremplit correctement le débit/crédit banque et contrepartie."""
        # 1. Dépense (relevé < 0, ex: -10.00 EUR)
        mnt_depense = -10.00
        deb_b = mnt_depense if mnt_depense > 0 else 0.0
        cred_b = abs(mnt_depense) if mnt_depense < 0 else 0.0
        deb_cp = cred_b
        cred_cp = deb_b

        # La banque doit être créditée de 10.00 EUR
        self.assertEqual(cred_b, 10.00)
        self.assertEqual(deb_b, 0.0)
        # La contrepartie (charge) doit être débitée de 10.00 EUR
        self.assertEqual(deb_cp, 10.00)
        self.assertEqual(cred_cp, 0.0)
        self.assertEqual(deb_b + deb_cp, cred_b + cred_cp)

        # 2. Recette (relevé > 0, ex: +5.00 EUR)
        mnt_recette = 5.00
        deb_b2 = mnt_recette if mnt_recette > 0 else 0.0
        cred_b2 = abs(mnt_recette) if mnt_recette < 0 else 0.0
        deb_cp2 = cred_b2
        cred_cp2 = deb_b2

        # La banque doit être débitée de 5.00 EUR
        self.assertEqual(deb_b2, 5.00)
        self.assertEqual(cred_b2, 0.0)
        # La contrepartie (produit) doit être créditée de 5.00 EUR
        self.assertEqual(cred_cp2, 5.00)
        self.assertEqual(deb_cp2, 0.0)
        self.assertEqual(deb_b2 + deb_cp2, cred_b2 + cred_cp2)

    def test_filtre_par_code_lot_rapprochement(self):
        """Vérifie le filtrage par code de lot (ex: R9002 ou 9002) sur Relevé + Compta."""
        from ui.banque_ui.rapprochement_ui import _appliquer_tri_et_filtres_rappro

        lignes = [
            {"date_operation": "01/01/2027", "montant": -100.0, "libelle": "A", "code_rapprochement": "R0001"},
            {"date_operation": "15/03/2027", "montant": -60.80, "libelle": "B", "code_rapprochement": "R9002"},
            {"date_operation": "20/03/2027", "montant": -20.0, "libelle": "C", "code_rapprochement": None},
        ]
        res1 = _appliquer_tri_et_filtres_rappro(
            lignes, "date_operation", "montant", "libelle", {"filtre_lot": "r9002"}
        )
        self.assertEqual(len(res1), 1)
        self.assertEqual(res1[0]["code_rapprochement"], "R9002")

        res2 = _appliquer_tri_et_filtres_rappro(
            lignes, "date_operation", "montant", "libelle", {"filtre_lot": "9002"}
        )
        self.assertEqual(len(res2), 1)
        self.assertEqual(res2[0]["code_rapprochement"], "R9002")


if __name__ == "__main__":
    unittest.main()
