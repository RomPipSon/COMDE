import curses
import unittest
from unittest.mock import MagicMock, patch

import ui.composants_ui as composants_ui
from tests.base_test import BaseComptaTestCase


class TestComposantsUI(BaseComptaTestCase):
    """Tests unitaires pour les primitives Curses transversales (ui/composants_ui.py)."""

    def test_safe_addstr_troncature_et_bornes(self):
        win = MagicMock()
        win.getmaxyx.return_value = (10, 20)

        # Troncature propre sur largeur disponible (20 - 5 - 1 = 14)
        composants_ui.safe_addstr(win, 2, 5, "ABCDEFGHIJKLMNOPQRST", 0)
        win.addstr.assert_called_once_with(2, 5, "ABCDEFGHIJKLMN", 0)

        # Coordonnées hors limites -> aucun appel, aucune exception
        win.reset_mock()
        composants_ui.safe_addstr(win, 12, 0, "Hors hauteur")
        composants_ui.safe_addstr(win, -1, 0, "Y négatif")
        composants_ui.safe_addstr(win, 0, 19, "X au bord")
        win.addstr.assert_not_called()

    @patch("ui.composants_ui.curses.has_colors", return_value=True)
    @patch("ui.composants_ui.curses.color_pair", return_value=12)
    def test_draw_header_affiche_code_exercice_et_titre(self, _mock_cp, _mock_hc):
        stdscr = MagicMock()
        stdscr.getmaxyx.return_value = (30, 100)

        composants_ui.draw_header(stdscr, "BNQ", "rapprochement bancaire")

        self.assertEqual(stdscr.addstr.call_count, 3)
        ligne0 = stdscr.addstr.call_args_list[0][0][2]
        badge = stdscr.addstr.call_args_list[1][0][2]
        ligne2 = stdscr.addstr.call_args_list[2][0][2]
        self.assertIn("BNQ", ligne0)
        self.assertIn("2026", ligne0)
        self.assertIn("PROD", badge)
        self.assertIn("RAPPROCHEMENT BANCAIRE", ligne2)

    @patch("ui.composants_ui.curses.has_colors", return_value=True)
    @patch("ui.composants_ui.curses.color_pair", return_value=12)
    @patch("core.parametres.obtenir_nom_environnement", return_value="DEV")
    @patch("core.version.obtenir_branche_git_active", return_value="petitemodifs")
    def test_draw_header_affiche_badge_environnement_et_branche_git(
        self, _mock_br, _mock_env, _mock_cp, _mock_hc
    ):
        stdscr = MagicMock()
        stdscr.getmaxyx.return_value = (30, 120)

        composants_ui.draw_header(stdscr, "MTR", "menu general")

        self.assertEqual(stdscr.addstr.call_count, 3)
        badge_affiche = stdscr.addstr.call_args_list[1][0][2]
        self.assertEqual(badge_affiche, " [DEV | petitemodifs] ")

    @patch("ui.composants_ui.curses.has_colors", return_value=True)
    @patch("ui.composants_ui.curses.color_pair", side_effect=lambda n: n * 10)
    def test_draw_header_badge_test_et_alerte_prod_hors_master(self, _mock_cp, _mock_hc):
        stdscr = MagicMock()
        stdscr.getmaxyx.return_value = (30, 140)

        # TEST affiche la branche en jaune (paire 4)
        with patch("core.parametres.obtenir_nom_environnement", return_value="TEST"), patch(
            "core.version.obtenir_branche_git_active", return_value="petitemodifs"
        ):
            composants_ui.draw_header(stdscr, "MTR", "menu general")
        self.assertEqual(stdscr.addstr.call_args_list[1][0][2], " [TEST | petitemodifs] ")
        self.assertEqual(stdscr.addstr.call_args_list[1][0][3], 40 | curses.A_BOLD)

        # PROD hors master affiche une alerte rouge (paire 5)
        stdscr.reset_mock()
        with patch("core.parametres.obtenir_nom_environnement", return_value="PROD"), patch(
            "core.version.obtenir_branche_git_active", return_value="petitemodifs"
        ):
            composants_ui.draw_header(stdscr, "MTR", "menu general")
        self.assertEqual(
            stdscr.addstr.call_args_list[1][0][2], " [PROD ! petitemodifs != master] "
        )
        self.assertEqual(stdscr.addstr.call_args_list[1][0][3], 50 | curses.A_BOLD)

    @patch("ui.composants_ui.curses.color_pair", return_value=8)
    def test_afficher_message_bas_trois_signatures(self, _mock_cp):
        stdscr = MagicMock()
        stdscr.getmaxyx.return_value = (25, 80)
        stdscr.getch.return_value = 10

        composants_ui.afficher_message_bas(stdscr, 25, "Standard", est_erreur=True)
        self.assertTrue(stdscr.addstr.called)

        stdscr.reset_mock()
        composants_ui.afficher_message_bas(stdscr, 25, "Alias erreur", erreur=True)
        self.assertTrue(stdscr.addstr.called)

        stdscr.reset_mock()
        composants_ui.afficher_message_bas(stdscr, "Direct sans h", erreur=True)
        self.assertTrue(stdscr.addstr.called)

    @patch("ui.composants_ui.curses.noecho")
    @patch("ui.composants_ui.curses.curs_set")
    def test_saisir_texte_utf8_accents_backspace_et_echap(self, _mock_cs, _mock_ne):
        win = MagicMock()
        win.getmaxyx.return_value = (25, 80)

        # Saisie avec accents, Backspace puis Entrée
        win.get_wch.side_effect = list("ÉDF - Prélèvement €X") + [
            curses.KEY_BACKSPACE,
            "\n",
        ]
        res = composants_ui.saisir_texte_utf8(win, 4, 10, 30, valeur_init="")
        self.assertEqual(res, "ÉDF - Prélèvement €")

        # Échap avec retourner_none_si_echap=True -> None
        win.get_wch.side_effect = [27]
        self.assertIsNone(
            composants_ui.saisir_texte_utf8(
                win, 4, 10, 30, valeur_init="Init", retourner_none_si_echap=True
            )
        )

        # Échap avec retourner_none_si_echap=False -> valeur initiale conservée
        win.get_wch.side_effect = ["\x1b"]
        self.assertEqual(
            composants_ui.saisir_texte_utf8(
                win, 4, 10, 30, valeur_init="Init", retourner_none_si_echap=False
            ),
            "Init",
        )

    @patch("ui.composants_ui.curses.newwin")
    @patch("ui.composants_ui.curses.color_pair", return_value=4)
    def test_confirmer_action_popup(self, _mock_cp, mock_newwin):
        win = MagicMock()
        win.getmaxyx.return_value = (6, 50)
        mock_newwin.return_value = win

        stdscr = MagicMock()
        stdscr.getmaxyx.return_value = (30, 100)

        stdscr.getch.return_value = ord("o")
        self.assertTrue(composants_ui.confirmer_action_popup(stdscr, "Confirmer ?"))

        stdscr.getch.return_value = ord("n")
        self.assertFalse(composants_ui.confirmer_action_popup(stdscr, "Confirmer ?"))

        stdscr.getch.return_value = 27
        self.assertFalse(composants_ui.confirmer_action_popup(stdscr, "Confirmer ?"))

    @patch("ui.composants_ui.curses.curs_set")
    @patch("ui.composants_ui.curses.color_pair", return_value=0)
    def test_selectionner_compte_filtrage_direct_et_echap_option_b(
        self, _mock_cp, _mock_cs
    ):
        """Vérifie le filtrage direct à la frappe (dont 'q' et accents), le focus auto et Échap en 2 temps."""
        self.inserer_compte_test("5", "Comptes financiers")
        self.inserer_compte_test("51", "Banques")
        self.inserer_compte_test("51210", "Banque principale", sens_naturel="D")
        self.inserer_compte_test("51220", "Banque épargne", sens_naturel="D")
        self.inserer_compte_test("60610", "Électricité", sens_naturel="D")

        stdscr = MagicMock()
        stdscr.getmaxyx.return_value = (30, 100)

        # 1. Frappe directe "banque" (contient 'q' !) -> focus auto sur 51210, puis ↓ -> 51220, puis Entrée
        stdscr.get_wch.side_effect = list("banque") + [curses.KEY_DOWN, "\n"]
        choix = composants_ui.selectionner_compte_depuis_plan(stdscr, MagicMock())
        self.assertEqual(choix, "51220")

        # 2. Frappe directe avec accent "élec" -> focus auto sur 60610 -> Entrée immédiate
        stdscr.get_wch.side_effect = list("élec") + ["\n"]
        choix_accent = composants_ui.selectionner_compte_depuis_plan(
            stdscr, MagicMock()
        )
        self.assertEqual(choix_accent, "60610")

        # 3. Option B : frappe "512", 1er Échap efface le filtre, puis frappe "60610" + Entrée
        stdscr.get_wch.side_effect = (
            list("512") + [27] + list("60610") + ["\n"]
        )
        choix_apres_reset = composants_ui.selectionner_compte_depuis_plan(
            stdscr, MagicMock()
        )
        self.assertEqual(choix_apres_reset, "60610")

        # 4. Option B : frappe "512", 1er Échap efface le filtre, 2e Échap ferme et renvoie None
        stdscr.get_wch.side_effect = list("512") + ["\x1b", "\x1b"]
        choix_annule = composants_ui.selectionner_compte_depuis_plan(
            stdscr, MagicMock()
        )
        self.assertIsNone(choix_annule)

    @patch("ui.composants_ui.curses.curs_set")
    @patch("ui.composants_ui.curses.color_pair", return_value=0)
    def test_saisir_date_intelligente_completion_et_autoriser_vide(
        self, _mock_cp, _mock_cs
    ):
        """Vérifie l'auto-slash, la complétion d'année active et autoriser_vide=True."""
        win = MagicMock()
        win.getmaxyx.return_value = (7, 58)

        # Frappe "3112" + Entrée -> "31/12/2026" (exercice actif = 2026)
        win.getch.side_effect = [ord("3"), ord("1"), ord("1"), ord("2"), 10]
        self.assertEqual(
            composants_ui.saisir_date_intelligente(win, 3, 2, autoriser_vide=True),
            "31/12/2026",
        )

        # Entrée à vide avec autoriser_vide=True -> ""
        win.getch.side_effect = [10]
        self.assertEqual(
            composants_ui.saisir_date_intelligente(win, 3, 2, autoriser_vide=True),
            "",
        )

        # Échap -> None
        win.getch.side_effect = [27]
        self.assertIsNone(
            composants_ui.saisir_date_intelligente(win, 3, 2, autoriser_vide=True)
        )

    @patch("ui.composants_ui.curses.curs_set")
    def test_ecran_raccourci_global_tableau_bord_carre_et_f2(self, _mock_cs):
        """Vérifie l'interception de ² (UTF-8 0xC2 0xB2 et get_wch) et F2 + toggle + suspension en saisie."""
        appels_tdb = []

        def fake_tdb(scr):
            appels_tdb.append(True)
            # Pendant que le TDB est ouvert, un second appui sur ² / F2 renvoie 27 (fermeture)
            self.assertEqual(scr.getch(), 27)

        raw = MagicMock()
        raw.getch.side_effect = [
            0xC2,
            0xB2,  # 1er appui sur '²' -> ouvre TDB
            curses.KEY_F2,  # 2e appui (F2) à l'intérieur du TDB -> renvoie 27
            ord("a"),  # touche normale
        ]
        scr_global = composants_ui.EcranRaccourciGlobal(raw, fake_tdb)

        self.assertEqual(scr_global.getch(), curses.KEY_RESIZE)
        self.assertEqual(len(appels_tdb), 1)
        self.assertEqual(scr_global.getch(), ord("a"))

        # Via get_wch() : '²' ouvre également le TDB
        raw2 = MagicMock()
        raw2.get_wch.side_effect = ["²"]
        raw2.getch.side_effect = [0xC2, 0xB2]
        scr_global2 = composants_ui.EcranRaccourciGlobal(raw2, fake_tdb)
        self.assertEqual(scr_global2.get_wch(), curses.KEY_RESIZE)
        self.assertEqual(len(appels_tdb), 2)

        # Pendant une saisie texte (_SAISIE_TEXTE_DEPTH > 0), '²' passe sans ouvrir le TDB
        raw3 = MagicMock()
        raw3.get_wch.side_effect = ["²"]
        scr_global3 = composants_ui.EcranRaccourciGlobal(raw3, fake_tdb)
        composants_ui._SAISIE_TEXTE_DEPTH += 1
        try:
            self.assertEqual(scr_global3.get_wch(), "²")
            self.assertEqual(len(appels_tdb), 2)
        finally:
            composants_ui._SAISIE_TEXTE_DEPTH -= 1

        # Raccourci global [F1] : ouvre le guide d'aide partout et le referme sur un 2e [F1]
        appels_aide = []

        def fake_aide(scr):
            appels_aide.append(True)
            self.assertEqual(scr.getch(), 27)  # 2e F1 -> referme l'aide (Échap)

        raw4 = MagicMock()
        raw4.getch.side_effect = [curses.KEY_F1, curses.KEY_F1]
        scr_global4 = composants_ui.EcranRaccourciGlobal(raw4, fake_tdb, ouvrir_aide_fn=fake_aide)
        self.assertEqual(scr_global4.getch(), curses.KEY_RESIZE)
        self.assertEqual(len(appels_aide), 1)


if __name__ == "__main__":
    unittest.main()
