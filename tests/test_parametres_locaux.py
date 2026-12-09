"""Tests unitaires des paramètres locaux, dossiers personnalisés, rétention et double sauvegarde USB."""

from datetime import datetime, timedelta
import os
import unittest

import core.bdd as bdd
import core.bdd_security as bdd_security
import core.parametres as parametres
from modules.analyse.moteur_etats import exporter_etat_financier_csv
from tests.base_test import BaseComptaTestCase


class TestParametresLocauxEtUSB(BaseComptaTestCase):
    """Vérifie la configuration locale XML, la résolution de chemins, la rétention et la clé USB."""

    def test_valeurs_par_defaut_et_persistence_xml(self):
        """Vérifie le chargement par défaut, l'enregistrement atomique et le rechargement XML."""
        cfg = parametres.charger_parametres_locaux()
        self.assertEqual(cfg["dossier_savbdd"], "SAVBDD")
        self.assertEqual(cfg["retention_nb_fichiers"], 10)
        self.assertEqual(cfg["retention_jours"], 15)
        self.assertTrue(cfg["sauvegarde_auto_fermeture"])
        self.assertFalse(cfg["usb_actif"])

        cfg["dossier_savbdd"] = "MesSauvegardesBDD"
        cfg["dossier_sav_plan"] = "ExportsPlan"
        cfg["retention_nb_fichiers"] = 5
        cfg["retention_jours"] = 30
        cfg["sauvegarde_auto_fermeture"] = False

        ok, msg = parametres.enregistrer_parametres_locaux(cfg, tracer_audit=False)
        self.assertTrue(ok, msg)
        self.assertTrue(os.path.exists(self.test_parametres_xml))

        relue = parametres.charger_parametres_locaux()
        self.assertEqual(relue["dossier_savbdd"], "MesSauvegardesBDD")
        self.assertEqual(relue["dossier_sav_plan"], "ExportsPlan")
        self.assertEqual(relue["retention_nb_fichiers"], 5)
        self.assertEqual(relue["retention_jours"], 30)
        self.assertFalse(relue["sauvegarde_auto_fermeture"])

    def test_validation_securite_chemins_et_bornes(self):
        """Vérifie le rejet des chemins dangereux ('..'), bornes invalides et USB sans UUID."""
        cfg = parametres.parametres_locaux_par_defaut()
        cfg["dossier_savbdd"] = "../echappement"
        ok, _ = parametres.valider_parametres_locaux(cfg)
        self.assertFalse(ok)

        cfg = parametres.parametres_locaux_par_defaut()
        cfg["retention_nb_fichiers"] = 0
        ok, _ = parametres.valider_parametres_locaux(cfg)
        self.assertFalse(ok)

        cfg = parametres.parametres_locaux_par_defaut()
        cfg["retention_jours"] = 9999
        ok, _ = parametres.valider_parametres_locaux(cfg)
        self.assertFalse(ok)

        cfg = parametres.parametres_locaux_par_defaut()
        cfg["usb_actif"] = True
        ok, _ = parametres.valider_parametres_locaux(cfg)
        self.assertFalse(ok)

        cfg = parametres.parametres_locaux_par_defaut()
        cfg["usb_sous_dossier"] = "/absolu_interdit"
        ok, _ = parametres.valider_parametres_locaux(cfg)
        self.assertFalse(ok)

    def test_dossiers_personnalises_sauvegarde_et_exports(self):
        """Vérifie que SAVBDD, SAV_PlanCompte, Exports_Analyse et imports suivent la config."""
        dossier_imports = os.path.join(self.temp_dir, "mes_imports")
        os.makedirs(dossier_imports, exist_ok=True)
        dossier_abs_sav = os.path.join(self.temp_dir, "sauvegardes_externes")

        cfg = parametres.parametres_locaux_par_defaut()
        cfg["dossier_savbdd"] = dossier_abs_sav
        cfg["dossier_sav_plan"] = "PlanCustom"
        cfg["dossier_exports_analyse"] = "AnalyseCustom"
        cfg["dossier_imports_defaut"] = dossier_imports
        ok, msg = parametres.enregistrer_parametres_locaux(cfg, tracer_audit=False)
        self.assertTrue(ok, msg)

        # 1. Sauvegarde BDD dans le dossier absolu configuré
        ok_sav, _ = bdd_security.sauvegarder_et_figer_hash()
        self.assertTrue(ok_sav)
        fichiers_sav = [f for f in os.listdir(dossier_abs_sav) if f.endswith(".db")]
        self.assertEqual(len(fichiers_sav), 1)

        # 2. Export plan de comptes dans data/PlanCustom
        self.inserer_compte_test("51210", "Banque")
        ok_plan, _ = bdd.exporter_plan_de_comptes_csv("plan_test.csv")
        self.assertTrue(ok_plan)
        self.assertTrue(
            os.path.isfile(os.path.join(self.test_data_dir, "PlanCustom", "plan_test.csv"))
        )

        # 3. Export d'analyse dans data/AnalyseCustom
        ok_exp, chemin_exp = exporter_etat_financier_csv(
            {"id": "bilan", "annee": 2026, "titre": "BILAN TEST", "lignes": []}
        )
        self.assertTrue(ok_exp, chemin_exp)
        self.assertIn("AnalyseCustom", chemin_exp)

        # 4. Dossier d'imports par défaut
        self.assertEqual(parametres.obtenir_dossier_imports_defaut(), dossier_imports)

    def test_retention_personnalisee_locale(self):
        """Vérifie qu'une rétention configurée (2 fichiers / 5 jours) purge au-delà du garde-fou."""
        cfg = parametres.parametres_locaux_par_defaut()
        cfg["retention_nb_fichiers"] = 2
        cfg["retention_jours"] = 5
        ok, _ = parametres.enregistrer_parametres_locaux(cfg, tracer_audit=False)
        self.assertTrue(ok)

        os.makedirs(self.test_sav_dir, exist_ok=True)
        maintenant = datetime.now()
        # Créer 4 fichiers : 2 récents (<5j) et 2 anciens (>10j)
        ages_jours = [1, 2, 12, 20]
        for idx, age in enumerate(ages_jours):
            dt = maintenant - timedelta(days=age)
            nom = f"secours_compta_abcd123{idx}_{dt.strftime('%Y%m%d_%H%M%S')}.db"
            with open(os.path.join(self.test_sav_dir, nom), "wb") as f:
                f.write(b"fake")

        bdd_security.nettoyer_anciennes_sauvegardes()
        restants = sorted(os.listdir(self.test_sav_dir))
        self.assertEqual(len(restants), 2)

    def test_usb_double_authentification_copie_et_securite(self):
        """Vérifie l'association USB, la reconnaissance UUID+marqueur, la copie TOUT_DATA et les rejets."""
        fausse_cle = os.path.join(self.temp_dir, "cle_usb_montee")
        autre_cle = os.path.join(self.temp_dir, "autre_cle_sans_marqueur")
        os.makedirs(fausse_cle, exist_ok=True)
        os.makedirs(autre_cle, exist_ok=True)

        # Préparer des sauvegardes locales (SAVBDD + Plan)
        ok_sav, _ = bdd_security.sauvegarder_et_figer_hash()
        self.assertTrue(ok_sav)
        self.inserer_compte_test("51210", "Banque")
        bdd.exporter_plan_de_comptes_csv("plan_usb.csv")

        # 1. Association de la clé USB
        uuid_cle = "USB-TEST-1234-ABCD"
        ok_ass, token, msg_ass = parametres.associer_cle_usb(
            fausse_cle, uuid_cle, "MA_CLE_COMDE", sous_dossier="COMDE_SAV"
        )
        self.assertTrue(ok_ass, msg_ass)
        self.assertTrue(len(token) >= 16)
        self.assertTrue(
            os.path.isfile(
                os.path.join(fausse_cle, "COMDE_SAV", parametres.FICHIER_MARQUEUR_USB)
            )
        )

        cfg = parametres.parametres_locaux_par_defaut()
        cfg["usb_actif"] = True
        cfg["usb_uuid"] = uuid_cle
        cfg["usb_label"] = "MA_CLE_COMDE"
        cfg["usb_token"] = token
        cfg["usb_sous_dossier"] = "COMDE_SAV"
        cfg["usb_perimetre"] = "TOUT_DATA"
        ok_enr, msg_enr = parametres.enregistrer_parametres_locaux(cfg, tracer_audit=False)
        self.assertTrue(ok_enr, msg_enr)

        # 2. Clé absente -> non bloquant, statut ABSENTE
        ok_abs, stat_abs, _ = parametres.executer_sauvegarde_usb(
            cfg=cfg, resolver_montage_fn=lambda u: None
        )
        self.assertTrue(ok_abs)
        self.assertEqual(stat_abs, "ABSENTE")

        # 3. Mauvaise clé (même UUID simulé mais sans fichier marqueur) -> refus sécurisé
        ok_bad, stat_bad, msg_bad = parametres.executer_sauvegarde_usb(
            cfg=cfg, resolver_montage_fn=lambda u: autre_cle
        )
        self.assertFalse(ok_bad)
        self.assertEqual(stat_bad, "ERREUR")
        self.assertIn("marqueur", msg_bad.lower())

        # 4. Bonne clé connectée -> copie SAVBDD + SAV_PlanCompte réussie
        ok_usb, stat_usb, msg_usb = parametres.executer_sauvegarde_usb(
            cfg=cfg, resolver_montage_fn=lambda u: fausse_cle
        )
        self.assertTrue(ok_usb, msg_usb)
        self.assertEqual(stat_usb, "OK")
        self.assertTrue(
            len(os.listdir(os.path.join(fausse_cle, "COMDE_SAV", "SAVBDD"))) >= 1
        )
        self.assertTrue(
            os.path.isfile(
                os.path.join(fausse_cle, "COMDE_SAV", "SAV_PlanCompte", "plan_usb.csv")
            )
        )

    def test_etiquette_environnement_et_bandeau_header(self):
        """Vérifie la persistance, la validation et l'affichage du badge [TEST] dans draw_header."""
        from unittest.mock import MagicMock, patch
        from ui.composants_ui import draw_header

        # Défaut sécurisé = PROD et rejet des valeurs hors PROD/TEST/DEV
        self.assertEqual(parametres.obtenir_nom_environnement(), "PROD")
        cfg = parametres.parametres_locaux_par_defaut()
        self.assertEqual(cfg["nom_environnement"], "PROD")
        cfg["nom_environnement"] = "INVALIDE"
        ok, _ = parametres.valider_parametres_locaux(cfg)
        self.assertFalse(ok)

        # Persistance et lecture via cache
        cfg["nom_environnement"] = "TEST"
        ok, msg = parametres.enregistrer_parametres_locaux(cfg, tracer_audit=False)
        self.assertTrue(ok, msg)
        self.assertEqual(parametres.obtenir_nom_environnement(), "TEST")

        # Rendu dans draw_header
        fake_scr = MagicMock()
        fake_scr.getmaxyx.return_value = (24, 120)
        with patch("curses.has_colors", return_value=False):
            draw_header(fake_scr, "MTR", "MENU")
        appels_texte = [c.args[2] for c in fake_scr.addstr.call_args_list]
        self.assertTrue(
            any("[TEST]" in t or "[TEST |" in t for t in appels_texte),
            f"Badge [TEST] introuvable dans {appels_texte}",
        )

    def test_connexion_auto_admin_garde_fous_dev_test(self):
        """Vérifie le refus hors DEV/TEST et la connexion auto admin + audit en DEV/TEST."""
        import core.session as session
        from modules.utilisateurs.utilisateurs_data import (
            creer_utilisateur,
            lister_journal_audit,
            tenter_connexion_auto_admin,
        )

        creer_utilisateur("admin", "secret123")
        session.definir_utilisateur_actif("invite")

        # 1. Interdit sans étiquette DEV/TEST ou en PROD
        for env_interdit in ("", "PROD"):
            cfg = parametres.parametres_locaux_par_defaut()
            cfg["nom_environnement"] = env_interdit
            cfg["auto_login_admin"] = True
            ok_v, _ = parametres.valider_parametres_locaux(cfg)
            self.assertFalse(ok_v, f"Devrait refuser auto_login_admin pour '{env_interdit}'")

        ok_auto, _ = tenter_connexion_auto_admin()
        self.assertFalse(ok_auto)

        # 2. Autorisé sur DEV ou TEST
        cfg = parametres.parametres_locaux_par_defaut()
        cfg["nom_environnement"] = "DEV"
        cfg["auto_login_admin"] = True
        ok_enr, msg_enr = parametres.enregistrer_parametres_locaux(cfg, tracer_audit=False)
        self.assertTrue(ok_enr, msg_enr)
        self.assertTrue(parametres.auto_login_admin_est_actif())

        ok_auto, login = tenter_connexion_auto_admin()
        self.assertTrue(ok_auto)
        self.assertEqual(login, "admin")
        self.assertEqual(session.obtenir_utilisateur_actif(), "admin")

        audits = lister_journal_audit(annee=2026)
        self.assertTrue(any(a["action"] == "CONNEXION_AUTO_ADMIN" for a in audits))

    def test_date_simulee_persistee_uniquement_en_mode_test(self):
        """Vérifie la persistance de date_simulee en mode TEST et son blocage en DEV/PROD."""
        from datetime import date

        from modules.debug_data import compter_operations_apres_date

        # 1. En PROD ou DEV : est_mode_test() est False et la date persistée est ignorée
        for env in ("PROD", "DEV"):
            cfg = parametres.parametres_locaux_par_defaut()
            cfg["nom_environnement"] = env
            cfg["date_simulee"] = "31/01/2027"
            ok_e, msg_e = parametres.enregistrer_parametres_locaux(cfg, tracer_audit=False)
            self.assertTrue(ok_e, msg_e)
            self.assertFalse(parametres.est_mode_test())
            self.assertIsNone(parametres.obtenir_date_simulee_persistee())

        # 2. En TEST : est_mode_test() est True et la date est sauvegardée / relue
        cfg = parametres.parametres_locaux_par_defaut()
        cfg["nom_environnement"] = "TEST"
        ok_e, msg_e = parametres.enregistrer_parametres_locaux(cfg, tracer_audit=False)
        self.assertTrue(ok_e, msg_e)
        self.assertTrue(parametres.est_mode_test())

        ok_s, msg_s = parametres.sauvegarder_date_simulee_persistee(date(2027, 1, 31))
        self.assertTrue(ok_s, msg_s)
        self.assertEqual(parametres.obtenir_date_simulee_persistee(), date(2027, 1, 31))

        # 3. Comptage d'écritures postérieures à une date donnée
        self.inserer_compte_test("51210", "Banque")
        self.inserer_compte_test("60610", "Charges")
        self.inserer_operation_test(
            "10/01/2026",
            "Op 1",
            [("60610", 10.0, 0.0), ("51210", 0.0, 10.0)],
            num_piece=1,
        )
        self.inserer_operation_test(
            "25/01/2026",
            "Op 2",
            [("60610", 20.0, 0.0), ("51210", 0.0, 20.0)],
            num_piece=2,
        )
        self.assertEqual(compter_operations_apres_date(2026, date(2026, 1, 15)), 1)
        self.assertEqual(compter_operations_apres_date(2026, date(2026, 1, 31)), 0)


if __name__ == "__main__":
    unittest.main()
