import unittest
from unittest.mock import patch

import core.version as version_mod
import ui.aide_ui as aide_ui
from tests.base_test import BaseComptaTestCase


class TestAideUI(BaseComptaTestCase):
    """Tests unitaires pour le guide utilisateur intégré et la structure d'aide [F1]."""

    def test_structure_et_chapitres_guide(self):
        """Vérifie que les chapitres du guide utilisateur (dont À propos) sont complets et non vides."""
        chapitres = aide_ui.GUIDE_CHAPITRES
        self.assertGreaterEqual(len(chapitres), 8)

        ids_attendus = {"A_PROPOS", "ARCHI", "JOURNAL", "ETATS", "TIERS", "BANQUE", "CLOTURE", "RACCOURCIS"}
        ids_presents = {c["id"] for c in chapitres}
        self.assertTrue(ids_attendus.issubset(ids_presents))

        for chap in chapitres:
            self.assertTrue(len(chap["titre"]) > 0)
            self.assertTrue(len(chap["lignes"]) >= 5)

    def test_couverture_fonctionnalites_cles(self):
        """Vérifie que les fonctionnalités clés (OFX, concordance, lettrage, F1) sont mentionnées."""
        texte_global = "\n".join("\n".join(c["lignes"]) for c in aide_ui.GUIDE_CHAPITRES)
        self.assertIn("F1", texte_global)
        self.assertIn("SHA-256", texte_global)
        self.assertIn("Rapprochement", texte_global)
        self.assertIn("Concordance", texte_global)
        self.assertIn("Lettrage", texte_global)
        self.assertIn("À-nouveau", texte_global)

    def test_chapitre_a_propos_et_version_git(self):
        """Vérifie le chapitre '0. À propos (COMDE)' et la détection de version Git (et hors Git)."""
        infos = version_mod.obtenir_infos_version()
        self.assertEqual(infos["nom"], "COMDE")
        self.assertEqual(infos["auteur"], "Romain Pipart-Sonneck")
        self.assertTrue(infos["version"].startswith("v1."))
        self.assertTrue(len(infos["python_version"]) > 0)
        self.assertTrue(len(infos["sqlite_version"]) > 0)

        lignes = aide_ui.construire_lignes_a_propos()
        texte = "\n".join(lignes)
        self.assertIn("COMDE", texte)
        self.assertIn("Romain Pipart-Sonneck", texte)
        self.assertIn("MEDOC", texte)
        self.assertIn("HELIOS", texte)
        self.assertIn(infos["version"], texte)

        # Vérifie le parseur ANSI du logo COMDE (3 couleurs 24, 71, 214)
        self.assertEqual(len(aide_ui.LOGO_COMDE_ANSI), 16)
        couleurs_trouvees = {
            code
            for ligne in aide_ui.LOGO_COMDE_ANSI
            for _, code in aide_ui._parser_segments_ansi(ligne)
            if code is not None
        }
        self.assertEqual(couleurs_trouvees, {24, 71, 214})

        # Fallback propre hors dépôt Git (ex. archive ZIP sans .git)
        with patch.object(version_mod, "_executer_git", return_value=None):
            infos_hors_git = version_mod.obtenir_infos_version()
            self.assertFalse(infos_hors_git["git_disponible"])
            self.assertIn("hors dépôt Git", infos_hors_git["version_affichee"])


if __name__ == "__main__":
    unittest.main()
