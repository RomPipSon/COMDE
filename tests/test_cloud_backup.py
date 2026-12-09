"""Tests unitaires et de non-régression pour la sauvegarde cloud via rclone (core/cloud_backup.py)."""

import json
import os
import subprocess
import unittest
from unittest.mock import MagicMock, patch

import core.bdd_security as bdd_security
import core.cloud_backup as cloud_backup
import ui.menu as menu_ui
from modules.utilisateurs.utilisateurs_data import lister_journal_audit
from tests.base_test import BaseComptaTestCase


class TestCloudBackupRclone(BaseComptaTestCase):
    """Couvre la configuration XML, les commandes rclone, le menu 7.1 et l'audit lettre S."""

    def test_config_xml_defaut_enregistrement_et_validation(self):
        """Vérifie le chargement par défaut, la validation stricte et la persistance XML."""
        cfg = cloud_backup.charger_config_cloud()
        self.assertFalse(cfg["actif"])
        self.assertTrue(cfg["auto_fermeture"])
        self.assertEqual(cfg["perimetre"], "SAVBDD")
        self.assertEqual(cfg["mode"], "sync")
        self.assertEqual(cfg["timeout_secondes"], 30)

        # Activer sans remote doit être rejeté
        cfg["actif"] = True
        ok, msg = cloud_backup.enregistrer_config_cloud(cfg)
        self.assertFalse(ok)
        self.assertIn("remote", msg.lower())

        # Remote avec caractères dangereux rejeté
        cfg["remote"] = "gdrive;rm -rf /"
        ok, _ = cloud_backup.enregistrer_config_cloud(cfg)
        self.assertFalse(ok)

        # Timeout hors bornes rejeté
        cfg["remote"] = "gdrive"
        cfg["timeout_secondes"] = 9999
        ok, _ = cloud_backup.enregistrer_config_cloud(cfg)
        self.assertFalse(ok)

        # Configuration valide enregistrée puis relue à l'identique
        cfg["timeout_secondes"] = 45
        cfg["dossier_distant"] = "/Compta/Backups/"
        cfg["perimetre"] = "TOUT_DATA"
        cfg["mode"] = "sync"
        ok, _ = cloud_backup.enregistrer_config_cloud(cfg)
        self.assertTrue(ok)
        self.assertTrue(os.path.exists(self.test_cloud_xml))

        relue = cloud_backup.charger_config_cloud()
        self.assertTrue(relue["actif"])
        self.assertEqual(relue["remote"], "gdrive")
        self.assertEqual(relue["dossier_distant"], "Compta/Backups")
        self.assertEqual(relue["perimetre"], "TOUT_DATA")
        self.assertEqual(relue["mode"], "sync")
        self.assertEqual(relue["timeout_secondes"], 45)

        # Vérifie que l'audit lettre S a bien tracé la modification
        audits = lister_journal_audit(annee=2026)
        codes_s = [a["code_op"] for a in audits if a["code_op"].startswith("S")]
        self.assertTrue(len(codes_s) >= 1)

    def test_construire_cible_distante_et_format_taille(self):
        self.assertEqual(
            cloud_backup.construire_cible_distante("gdrive:", "/Compta/SAVBDD/"),
            "gdrive:Compta/SAVBDD",
        )
        self.assertEqual(cloud_backup.construire_cible_distante("nextcloud", ""), "nextcloud:")
        self.assertEqual(cloud_backup.construire_cible_distante("", "test"), "")
        self.assertEqual(cloud_backup.formater_taille_octets(512), "512 o")
        self.assertEqual(cloud_backup.formater_taille_octets(2048), "2.0 Ko")

    def test_rclone_absent_et_test_connexion(self):
        """Vérifie le comportement propre quand rclone n'est pas installé."""
        with patch("core.cloud_backup.shutil.which", return_value=None):
            ok, msg = cloud_backup.rclone_est_installe()
            self.assertFalse(ok)
            self.assertIn("dnf install rclone", msg)

            ok_t, msg_t = cloud_backup.tester_connexion_cloud({"remote": "gdrive", "timeout_secondes": 10})
            self.assertFalse(ok_t)
            self.assertIn("rclone", msg_t.lower())

    def test_lister_remotes_et_tester_connexion_succes_et_echec(self):
        """Vérifie listremotes et tester_connexion_cloud avec mocks subprocess."""
        proc_version = MagicMock(returncode=0, stdout="rclone v1.68.0\n", stderr="")
        proc_remotes = MagicMock(returncode=0, stdout="gdrive:\nnextcloud:\n", stderr="")
        proc_lsd_ok = MagicMock(returncode=0, stdout="          -1 2026-11-25 10:00:00        -1 Compta\n", stderr="")

        with patch("core.cloud_backup.shutil.which", return_value="/usr/bin/rclone"), patch(
            "core.cloud_backup.subprocess.run",
            side_effect=[proc_version, proc_remotes, proc_lsd_ok],
        ):
            ok, msg = cloud_backup.tester_connexion_cloud(
                {"remote": "gdrive", "dossier_distant": "Compta/SAVBDD", "timeout_secondes": 15}
            )
            self.assertTrue(ok, msg)
            self.assertIn("gdrive:Compta/SAVBDD", msg)

        # Remote inexistant dans listremotes
        with patch("core.cloud_backup.shutil.which", return_value="/usr/bin/rclone"), patch(
            "core.cloud_backup.subprocess.run",
            side_effect=[proc_version, proc_remotes],
        ):
            ok_abs, msg_abs = cloud_backup.tester_connexion_cloud(
                {"remote": "onedrive", "timeout_secondes": 15}
            )
            self.assertFalse(ok_abs)
            self.assertIn("n'existe pas", msg_abs)

    def test_executer_sauvegarde_cloud_trois_perimetres_et_garde_fou_copy(self):
        """Vérifie les commandes rclone générées pour SAVBDD, DERNIER_FICHIER et TOUT_DATA."""
        # Création d'une sauvegarde locale réelle
        ok_loc, _ = bdd_security.sauvegarder_et_figer_hash()
        self.assertTrue(ok_loc)
        os.makedirs(self.test_cloture_dir, exist_ok=True)
        os.makedirs(self.test_plan_dir, exist_ok=True)

        proc_ok = MagicMock(returncode=0, stdout="rclone v1.68.0\n", stderr="")

        # 1. SAVBDD en mode sync
        with patch("core.cloud_backup.shutil.which", return_value="/usr/bin/rclone"), patch(
            "core.cloud_backup.subprocess.run", return_value=proc_ok
        ) as mock_run:
            cfg = {
                "actif": True,
                "auto_fermeture": True,
                "remote": "gdrive",
                "dossier_distant": "Compta/SAVBDD",
                "perimetre": "SAVBDD",
                "mode": "sync",
                "timeout_secondes": 20,
            }
            ok, msg = cloud_backup.executer_sauvegarde_cloud(config=cfg)
            self.assertTrue(ok, msg)
            cmd_transfert = mock_run.call_args_list[-1][0][0]
            self.assertEqual(
                cmd_transfert,
                ["rclone", "sync", self.test_sav_dir, "gdrive:Compta/SAVBDD"],
            )

        # 2. DERNIER_FICHIER : même si mode='sync', garde-fou force 'copy'
        with patch("core.cloud_backup.shutil.which", return_value="/usr/bin/rclone"), patch(
            "core.cloud_backup.subprocess.run", return_value=proc_ok
        ) as mock_run:
            cfg["perimetre"] = "DERNIER_FICHIER"
            cfg["mode"] = "sync"
            ok, msg = cloud_backup.executer_sauvegarde_cloud(config=cfg)
            self.assertTrue(ok, msg)
            cmd_transfert = mock_run.call_args_list[-1][0][0]
            self.assertEqual(cmd_transfert[0:2], ["rclone", "copy"])
            self.assertTrue(cmd_transfert[2].endswith(".db"))
            self.assertEqual(cmd_transfert[3], "gdrive:Compta/SAVBDD")

        # 3. TOUT_DATA : transfère SAVBDD, SAV_Cloture et SAV_PlanCompte
        with patch("core.cloud_backup.shutil.which", return_value="/usr/bin/rclone"), patch(
            "core.cloud_backup.subprocess.run", return_value=proc_ok
        ) as mock_run:
            cfg["perimetre"] = "TOUT_DATA"
            cfg["mode"] = "copy"
            ok, msg = cloud_backup.executer_sauvegarde_cloud(config=cfg)
            self.assertTrue(ok, msg)
            cmds = [c[0][0] for c in mock_run.call_args_list if c[0][0][1] == "copy"]
            self.assertEqual(len(cmds), 3)
            cibles = {c[3] for c in cmds}
            self.assertEqual(
                cibles,
                {
                    "gdrive:Compta/SAVBDD/SAVBDD",
                    "gdrive:Compta/SAVBDD/SAV_Cloture",
                    "gdrive:Compta/SAVBDD/SAV_PlanCompte",
                },
            )

        # L'historique XML a bien été mis à jour avec statut OK
        relue = cloud_backup.charger_config_cloud()
        self.assertEqual(relue["dernier_statut"], "OK")
        self.assertTrue(len(relue["derniere_synchro"]) > 0)

    def test_sauvegarder_local_et_cloud_echec_non_bloquant(self):
        """En cas de timeout rclone, la sauvegarde locale reste OK et l'erreur est journalisée."""
        cfg = cloud_backup.config_cloud_par_defaut()
        cfg["actif"] = True
        cfg["auto_fermeture"] = True
        cfg["remote"] = "gdrive"
        cloud_backup.enregistrer_config_cloud(cfg)

        proc_ver = MagicMock(returncode=0, stdout="rclone v1.68.0\n", stderr="")

        def _fake_run(cmd, **kwargs):
            if cmd[1] == "version":
                return proc_ver
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=30)

        with patch("core.cloud_backup.shutil.which", return_value="/usr/bin/rclone"), patch(
            "core.cloud_backup.subprocess.run", side_effect=_fake_run
        ):
            res = cloud_backup.sauvegarder_local_et_cloud()

        self.assertTrue(res["local_ok"])
        self.assertTrue(res["cloud_execute"])
        self.assertFalse(res["cloud_ok"])
        self.assertIn("Délai dépassé", res["cloud_msg"])

        relue = cloud_backup.charger_config_cloud()
        self.assertEqual(relue["dernier_statut"], "ERREUR")

    def test_lister_sauvegardes_distantes_lsjson(self):
        """Vérifie le parsing JSON et le tri décroissant de rclone lsjson."""
        payload = [
            {
                "Path": "secours_compta_aaaa1111_20261124_100000.db",
                "Name": "secours_compta_aaaa1111_20261124_100000.db",
                "Size": 65536,
                "ModTime": "2026-11-24T10:00:00.123456789Z",
                "IsDir": False,
            },
            {
                "Path": "secours_compta_bbbb2222_20261125_153000.db",
                "Name": "secours_compta_bbbb2222_20261125_153000.db",
                "Size": 131072,
                "ModTime": "2026-11-25T15:30:00Z",
                "IsDir": False,
            },
        ]
        proc_ver = MagicMock(returncode=0, stdout="rclone v1.68.0\n", stderr="")
        proc_ls = MagicMock(returncode=0, stdout=json.dumps(payload), stderr="")

        with patch("core.cloud_backup.shutil.which", return_value="/usr/bin/rclone"), patch(
            "core.cloud_backup.subprocess.run", side_effect=[proc_ver, proc_ls]
        ):
            ok, fichiers, _ = cloud_backup.lister_sauvegardes_distantes(
                {"remote": "gdrive", "dossier_distant": "Compta/SAVBDD", "timeout_secondes": 15}
            )
            self.assertTrue(ok)
            self.assertEqual(len(fichiers), 2)
            # Tri décroissant : 25/11 avant 24/11
            self.assertEqual(fichiers[0]["nom"], "secours_compta_bbbb2222_20261125_153000.db")
            self.assertEqual(fichiers[0]["date_str"], "25/11/2026 15:30:00")
            self.assertEqual(fichiers[1]["date_str"], "24/11/2026 10:00:00")

    def test_menu_configuration_code_7_accessible_non_admin(self):
        """Vérifie que le Menu 8 CONFIGURATION est visible pour tous et Debug est en 9."""
        arbre = menu_ui.charger_arbre_menus_xml()
        menu_conf = next((m for m in arbre if m["code"] == "8"), None)
        menu_dbg = next((m for m in arbre if m["code"] == "9"), None)
        self.assertIsNotNone(menu_conf)
        self.assertEqual(menu_conf["libelle"], "CONFIGURATION")
        self.assertEqual(menu_conf["enfants"][0]["action"], "CONFIG_SAUVEGARDE")
        self.assertIsNotNone(menu_dbg)
        self.assertEqual(menu_dbg["libelle"], "DEBUG & SIMULATION")

        # Un utilisateur non-admin voit le Menu CONFIGURATION (8) mais pas le Menu DEBUG (9)
        arbre_non_admin = menu_ui.filtrer_arbre_menus_pour_utilisateur(arbre, est_admin=False)
        codes_non_admin = {m["code"] for m in arbre_non_admin}
        self.assertIn("8", codes_non_admin)
        self.assertNotIn("9", codes_non_admin)

    def test_reset_usine_declenche_sauvegarde_cloud_si_active(self):
        """Vérifie que le Reset Usine envoie la sauvegarde de secours sur le cloud si actif."""
        from modules.debug_data import reinitialiser_usine_complete

        cfg = cloud_backup.config_cloud_par_defaut()
        cfg["actif"] = True
        cfg["remote"] = "gdrive"
        cfg["perimetre"] = "SAVBDD"
        cfg["mode"] = "sync"
        cloud_backup.enregistrer_config_cloud(cfg)

        proc_ok = MagicMock(returncode=0, stdout="rclone v1.75.2\n", stderr="")
        with patch("core.cloud_backup.shutil.which", return_value="/usr/bin/rclone"), patch(
            "core.cloud_backup.subprocess.run", return_value=proc_ok
        ) as mock_run:
            ok, msg = reinitialiser_usine_complete()

        self.assertTrue(ok, msg)
        self.assertIn("SAV_SECOURS_AVANT_RESET_USINE.db", msg)
        self.assertIn("Cloud OK", msg)
        cmds_sync = [c[0][0] for c in mock_run.call_args_list if c[0][0][1] == "sync"]
        self.assertEqual(len(cmds_sync), 1)
        self.assertEqual(cmds_sync[0][2], self.test_sav_dir)


if __name__ == "__main__":
    unittest.main()
