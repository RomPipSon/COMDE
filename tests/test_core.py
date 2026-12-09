import os
import sqlite3
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import core.bdd as bdd
import core.bdd_security as bdd_security
import core.session as session
from tests.base_test import BaseComptaTestCase


class TestCoreModules(BaseComptaTestCase):
    """Tests unitaires et de non-régression pour le noyau technique (core/)."""

    def test_session_changement_exercice(self):
        self.assertEqual(session.obtenir_exercice_actif(), 2026)
        session.définir_exercice_actif(2025)
        self.assertEqual(session.obtenir_exercice_actif(), 2025)
        session.definir_exercice_actif(2027)
        self.assertEqual(session.obtenir_exercice_actif(), 2027)
        session.definir_exercice_actif(2026)
        self.assertIsInstance(session.obtenir_annee_systeme(), int)

    def test_helpers_initialisation_bdd(self):
        self.assertFalse(bdd.plan_de_comptes_est_initialise())
        self.inserer_compte_test("51200", "Banque")
        self.assertTrue(bdd.plan_de_comptes_est_initialise())

        bdd.creer_exercice_si_absent(2030)
        self.assertFalse(bdd.exercice_est_cloture(2030))
        conn = bdd.get_connection()
        row = conn.execute("SELECT annee FROM exercices WHERE annee = 2030;").fetchone()
        conn.close()
        self.assertIsNotNone(row)

    def test_init_database_tables_et_cles_etrangeres(self):
        conn = bdd.get_connection()
        cursor = conn.cursor()

        # Vérification PRAGMA foreign_keys = ON
        cursor.execute("PRAGMA foreign_keys;")
        self.assertEqual(cursor.fetchone()[0], 1)

        # Vérification des tables attendues
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = {row["name"] for row in cursor.fetchall()}
        attendues = {
            "exercices",
            "plan_de_comptes",
            "operations",
            "mouvements",
            "mouvements_gestion",
        }
        self.assertTrue(attendues.issubset(tables))
        conn.close()

    def test_migration_automatique_num_piece(self):
        """Vérifie qu'une ancienne base sans colonne num_piece est migrée et renumérotée par année."""
        os.remove(self.test_db_path)
        conn = sqlite3.connect(self.test_db_path)
        cursor = conn.cursor()
        cursor.execute(
            "CREATE TABLE exercices (annee INTEGER PRIMARY KEY, est_cloture INTEGER DEFAULT 0);"
        )
        cursor.execute(
            """
            CREATE TABLE operations (
                id_op INTEGER PRIMARY KEY AUTOINCREMENT,
                annee INTEGER NOT NULL,
                date_op TEXT NOT NULL,
                libelle TEXT NOT NULL
            );
            """
        )
        cursor.execute("INSERT INTO exercices VALUES (2025, 0), (2026, 0);")
        cursor.execute(
            "INSERT INTO operations (id_op, annee, date_op, libelle) VALUES (100, 2025, '01/01/2025', 'Op A');"
        )
        cursor.execute(
            "INSERT INTO operations (id_op, annee, date_op, libelle) VALUES (105, 2025, '02/01/2025', 'Op B');"
        )
        cursor.execute(
            "INSERT INTO operations (id_op, annee, date_op, libelle) VALUES (200, 2026, '01/01/2026', 'Op C');"
        )
        conn.commit()
        conn.close()

        # Lancement de la migration
        bdd.init_database()

        conn = bdd.get_connection()
        cursor = conn.cursor()
        cursor.execute("SELECT id_op, num_piece FROM operations ORDER BY id_op ASC;")
        rows = {r["id_op"]: r["num_piece"] for r in cursor.fetchall()}
        conn.close()

        self.assertEqual(rows[100], 1)
        self.assertEqual(rows[105], 2)
        self.assertEqual(rows[200], 1)

    def test_unicite_num_piece_par_exercice(self):
        """Vérifie que l'index unique bloque les doublons (annee, num_piece) mais autorise le même numéro sur un autre exercice."""
        conn = bdd.get_connection()
        conn.execute(
            "INSERT OR IGNORE INTO exercices (annee, est_cloture) VALUES (2025, 0);"
        )
        conn.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (2026, 1, '10/01/2026', 'Op 1');"
        )
        # Même num_piece sur 2025 : autorisé
        conn.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (2025, 1, '10/01/2025', 'Op 1 2025');"
        )
        # Doublon sur 2026 : rejeté par SQLite
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (2026, 1, '11/01/2026', 'Doublon');"
            )
        conn.close()

    def test_contrat_menus_xml_et_routage_ui(self):
        """Vérifie que chaque action déclarée dans config/menus.xml est référencée dans ui/menu.py."""
        import ui.menu as menu_ui

        arbre = menu_ui.charger_arbre_menus_xml()
        actions_xml = set()

        def collecter_actions(noeuds):
            for n in noeuds:
                if n["action"]:
                    actions_xml.add(n["action"])
                if n["enfants"]:
                    collecter_actions(n["enfants"])

        collecter_actions(arbre)
        self.assertGreater(len(actions_xml), 0)

        actions_connues = (
            menu_ui.ACTIONS_IMPLEMENTEES | menu_ui.ACTIONS_EN_DEVELOPPEMENT
        )
        actions_orphelines = actions_xml - actions_connues
        self.assertEqual(
            actions_orphelines,
            set(),
            f"Actions XML non déclarées dans ui/menu.py : {actions_orphelines}",
        )

    def test_exercice_est_cloture(self):
        self.assertFalse(bdd.exercice_est_cloture(2026))
        conn = bdd.get_connection()
        conn.execute("UPDATE exercices SET est_cloture = 1 WHERE annee = 2026;")
        conn.commit()
        conn.close()
        self.assertTrue(bdd.exercice_est_cloture(2026))
        self.assertFalse(bdd.exercice_est_cloture(2099))

    def test_compte_a_des_mouvements(self):
        self.inserer_compte_test("51200", "Banque")
        self.inserer_compte_test("60700", "Achats")
        self.assertFalse(bdd.compte_a_des_mouvements("51200"))

        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (2026, 1, '10/01/2026', 'Test');"
        )
        id_op = cur.lastrowid
        cur.execute(
            "INSERT INTO mouvements (id_op, id_compte, debit, credit) VALUES (?, '51200', 50.0, 0.0);",
            (id_op,),
        )
        conn.commit()
        conn.close()

        self.assertTrue(bdd.compte_a_des_mouvements("51200"))
        self.assertFalse(bdd.compte_a_des_mouvements("60700"))

    def test_import_export_csv_plan_comptes(self):
        csv_in = os.path.join(self.temp_dir, "plan_source.csv")
        with open(csv_in, "w", encoding="utf-8") as f:
            f.write("COMPTE;LIBELLE\n")
            f.write("5;Comptes financiers\n")
            f.write("51;Banques\n")
            f.write("51200;Compte courant\n")
            f.write("70700;Ventes de marchandises\n")

        ok, _ = bdd.reinitialiser_et_importer_csv(csv_in, 2026)
        self.assertTrue(ok)

        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT id_compte, compte_parent, sens_naturel, est_budgetaire FROM plan_de_comptes WHERE annee = 2026;"
        )
        comptes = {r["id_compte"]: dict(r) for r in cur.fetchall()}
        conn.close()

        self.assertEqual(comptes["51"]["compte_parent"], "5")
        self.assertEqual(comptes["51200"]["sens_naturel"], "D")
        self.assertEqual(comptes["70700"]["sens_naturel"], "C")
        self.assertEqual(comptes["70700"]["est_budgetaire"], 1)

        ok_exp, msg_exp = bdd.exporter_plan_de_comptes_csv("export_test.csv")
        self.assertTrue(ok_exp)
        self.assertTrue(
            os.path.exists(os.path.join(self.test_plan_dir, "export_test.csv"))
        )

    def test_securite_sauvegarde_hash_et_garde_fou(self):
        ok, _ = bdd_security.sauvegarder_et_figer_hash()
        self.assertTrue(ok)
        self.assertTrue(os.path.exists(self.test_hash_file))

        # Intégrité valide -> True sans appeler le popup Curses
        self.assertTrue(bdd_security.verifier_integrite_bdd(None))

        # Modification externe du fichier -> doit déclencher _afficher_popup_alerte_hash
        with open(self.test_db_path, "ab") as f:
            f.write(b"modification_externe")

        with patch(
            "core.bdd_security._afficher_popup_alerte_hash", return_value=False
        ) as mock_popup:
            res = bdd_security.verifier_integrite_bdd(None)
            self.assertFalse(res)
            mock_popup.assert_called_once()

    def test_nettoyage_sauvegardes_garde_fou_10_fichiers(self):
        os.makedirs(self.test_sav_dir, exist_ok=True)
        # Création de 12 fichiers vieux de 30 jours : les 10 plus récents doivent survivre
        base_date = datetime.now() - timedelta(days=30)
        for i in range(12):
            dt = base_date + timedelta(minutes=i)
            nom = f"secours_compta_12345678_{dt.strftime('%Y%m%d_%H%M%S')}.db"
            with open(os.path.join(self.test_sav_dir, nom), "w") as f:
                f.write("dummy")

        bdd_security.nettoyer_anciennes_sauvegardes()
        restants = os.listdir(self.test_sav_dir)
        self.assertEqual(len(restants), 10)

    def test_bdd_security_chemins_absolus_et_backup_sqlite_integre(self):
        """Vérifie les chemins absolus par défaut, connexion_bdd() et l'intégrité SQLite du backup()."""
        self.assertTrue(os.path.isabs(self._orig_sec_db))
        self.assertTrue(os.path.isabs(self._orig_sec_sav))
        self.assertTrue(os.path.isabs(self._orig_sec_hash))

        # Vérification du gestionnaire de contexte connexion_bdd()
        with bdd.connexion_bdd() as conn:
            res = conn.execute("SELECT 1 AS ok;").fetchone()
            self.assertEqual(res["ok"], 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1;")

        # Sauvegarde via Connection.backup() et contrôle PRAGMA integrity_check
        ok, msg = bdd_security.sauvegarder_et_figer_hash()
        self.assertTrue(ok, msg)
        fichiers_sav = [
            f for f in os.listdir(self.test_sav_dir) if f.endswith(".db")
        ]
        self.assertEqual(len(fichiers_sav), 1)
        chemin_sav = os.path.join(self.test_sav_dir, fichiers_sav[0])
        conn_sav = sqlite3.connect(chemin_sav)
        try:
            verif = conn_sav.execute("PRAGMA integrity_check;").fetchone()[0]
            self.assertEqual(verif, "ok")
        finally:
            conn_sav.close()

    def test_figer_hash_bdd_apres_audit_post_sauvegarde(self):
        """Vérifie qu'une écriture d'audit après sauvegarde (USB/Cloud) suivie de figer_hash_bdd reste intègre."""
        from modules.utilisateurs.utilisateurs_data import enregistrer_audit

        ok, msg = bdd_security.sauvegarder_et_figer_hash()
        self.assertTrue(ok, msg)
        hash_avant = bdd_security.calculer_hash_bdd()

        # Simule l'écriture d'audit effectuée par les sauvegardes USB/Cloud à la fermeture
        enregistrer_audit("SAUVEGARDE", "CLOUD_AUTO", "Sauvegarde cloud de fermeture")

        # Re-gel final de l'empreinte après checkpoint WAL
        hash_apres = bdd_security.figer_hash_bdd()
        self.assertTrue(hash_apres)
        self.assertNotEqual(hash_avant, hash_apres)
        # verifier_integrite_bdd doit passer directement sans déclencher de pop-up
        self.assertTrue(bdd_security.verifier_integrite_bdd(None))

    def test_plan_comptes_defaut_config_et_import_complet(self):
        """Vérifie le fichier config/plan_comptes_defaut.csv et son importation fidèle."""
        self.assertTrue(os.path.exists(bdd.DEFAULT_PLAN_COMPTES_CSV))
        nb = bdd.compter_comptes_fichier_csv(bdd.DEFAULT_PLAN_COMPTES_CSV)
        self.assertGreaterEqual(nb, 300)

        ok, msg = bdd.reinitialiser_et_importer_csv(bdd.DEFAULT_PLAN_COMPTES_CSV, 2026)
        self.assertTrue(ok, msg)

        with bdd.connexion_bdd() as conn:
            rows = conn.execute(
                """
                SELECT id_compte, ancien_compte, compte_parent, sens_naturel, est_budgetaire
                FROM plan_de_comptes WHERE annee = 2026;
                """
            ).fetchall()
        comptes = {r["id_compte"]: dict(r) for r in rows}
        self.assertEqual(len(comptes), nb)

        # Préservation fidèle des colonnes ANCIEN_COMPTE, PARENT et SENS
        self.assertEqual(comptes["10100"]["compte_parent"], "10")
        self.assertEqual(comptes["10100"]["ancien_compte"], "101")
        self.assertEqual(comptes["11900"]["sens_naturel"], "D")
        self.assertEqual(comptes["12900"]["sens_naturel"], "D")
        self.assertEqual(comptes["40110"]["sens_naturel"], "C")

        # Aucun compte de longueur > 1 ne doit être orphelin
        orphelins = [
            c for c, data in comptes.items() if len(c) > 1 and not data["compte_parent"]
        ]
        self.assertEqual(orphelins, [])

    def test_import_csv_minimal_parent_plus_long_prefixe_et_exercice_vide(self):
        """Vérifie le rattachement au plus long préfixe sur CSV minimal et la suppression d'un exercice vide."""
        csv_in = os.path.join(self.temp_dir, "minimal.csv")
        with open(csv_in, "w", encoding="utf-8") as f:
            f.write("COMPTE;LIBELLE\n")
            f.write("5;Comptes financiers\n")
            f.write("51;Banques\n")
            f.write("51200;Compte courant\n")

        ok, _ = bdd.reinitialiser_et_importer_csv(csv_in, 2025)
        self.assertTrue(ok)
        with bdd.connexion_bdd() as conn:
            row = conn.execute(
                "SELECT compte_parent FROM plan_de_comptes WHERE id_compte = '51200' AND annee = 2025;"
            ).fetchone()
        self.assertEqual(row["compte_parent"], "51")

        # 2026 est vide -> supprimable ; 2025 contient des comptes -> protégé
        self.assertTrue(bdd.supprimer_exercice_si_vide(2026))
        self.assertFalse(bdd.supprimer_exercice_si_vide(2025))

    def test_premier_lancement_quitter_et_deja_initialise(self):
        """Vérifie la sortie [ÉCHAP], le chargement automatique du plan par défaut et le bypass si déjà initialisé."""
        from unittest.mock import MagicMock
        import ui.menu as menu_ui

        stdscr = MagicMock()
        stdscr.getmaxyx.return_value = (30, 100)
        stdscr.getch.return_value = 10

        # ÉCHAP quitte proprement sans initialiser
        with patch("ui.menu.curses.curs_set"), patch("ui.menu.curses.color_pair", return_value=0), patch(
            "ui.menu.curses.has_colors", return_value=False
        ), patch("ui.menu.saisir_texte_utf8", return_value=None):
            self.assertFalse(menu_ui.verifier_et_forcer_premier_lancement(stdscr, 30, 100))

        # Validation de l'année (2025) -> charge automatiquement le plan par défaut et supprime 2026 vide
        with patch("ui.menu.curses.curs_set"), patch("ui.menu.curses.color_pair", return_value=0), patch(
            "ui.menu.curses.has_colors", return_value=False
        ), patch("ui.menu.saisir_texte_utf8", return_value="2025"):
            self.assertTrue(menu_ui.verifier_et_forcer_premier_lancement(stdscr, 30, 100))
            self.assertEqual(session.obtenir_exercice_actif(), 2025)
            self.assertTrue(bdd.plan_de_comptes_est_initialise())

        # Une fois initialisé, retourne True immédiatement sans rien redemander
        self.assertTrue(menu_ui.verifier_et_forcer_premier_lancement(stdscr, 30, 100))

    def test_relancement_ne_recree_pas_exercice_systeme_si_autre_annee_initialisee(self):
        """Vérifie qu'après initialisation sur 2027 seul, un redémarrage en 2026 ne recrée pas 2026 et sélectionne 2027."""
        ok, msg = bdd.reinitialiser_et_importer_csv(bdd.DEFAULT_PLAN_COMPTES_CSV, 2027)
        self.assertTrue(ok, msg)
        self.assertTrue(bdd.supprimer_exercice_si_vide(2026))

        # Simule un redémarrage du logiciel en année système 2026
        session.definir_exercice_actif(2026)
        bdd.init_database()
        ex_sync = bdd.synchroniser_exercice_actif_bdd()

        self.assertEqual(ex_sync, 2027)
        self.assertEqual(session.obtenir_exercice_actif(), 2027)
        with bdd.connexion_bdd() as conn:
            annees = [r["annee"] for r in conn.execute("SELECT annee FROM exercices ORDER BY annee;").fetchall()]
        self.assertEqual(annees, [2027])
        session.definir_exercice_actif(2026)

    def test_verrou_session_partage_multi_utilisateurs_et_tracabilite(self):
        """Vérifie le mode multi-sessions simultané (LOCK_SH, 1re/dernière session) et cree_par/modifie_par."""
        from core.verrou import VerrouSession
        from modules.comptabilite.journal_data import (
            creer_operation_vide,
            mettre_a_jour_entete_operation,
            obtenir_auteurs_operation,
        )

        # 1. Deux sessions simultanées
        v1 = VerrouSession()
        ok1, prem1 = v1.acquerir_partage()
        self.assertTrue(ok1)
        self.assertTrue(prem1)
        self.assertTrue(v1.est_session_unique())

        v2 = VerrouSession()
        ok2, prem2 = v2.acquerir_partage()
        self.assertTrue(ok2)
        self.assertFalse(prem2)

        # Tant que les deux sont ouvertes, aucune n'est unique (clôture bloquée, sauvegarde différée)
        self.assertFalse(v1.est_session_unique())
        self.assertFalse(v2.est_session_unique())
        self.assertFalse(v1.promouvoir_pour_fermeture())

        # v1 ferme -> v2 devient la dernière session unique (peut sauvegarder et refiger .bdd_hash)
        v1.liberer()
        self.assertTrue(v2.est_session_unique())
        self.assertTrue(v2.promouvoir_pour_fermeture())
        v2.liberer()

        # 2. Traçabilité utilisateur sur les opérations du Journal
        orig_user = session.obtenir_utilisateur_actif()
        try:
            session.definir_utilisateur_actif("Romain")
            ok_op, _, id_op = creer_operation_vide(2026, "10/03/2026", "Achat test")
            self.assertTrue(ok_op)
            auteurs1 = obtenir_auteurs_operation(id_op)
            self.assertEqual(auteurs1, {"cree_par": "Romain", "modifie_par": "Romain"})

            session.definir_utilisateur_actif("Sophie")
            ok_maj, _ = mettre_a_jour_entete_operation(id_op, "10/03/2026", "Achat modifié")
            self.assertTrue(ok_maj)
            auteurs2 = obtenir_auteurs_operation(id_op)
            self.assertEqual(auteurs2, {"cree_par": "Romain", "modifie_par": "Sophie"})
        finally:
            session.definir_utilisateur_actif(orig_user)

    def test_navigation_menu_retour_racine_M_et_00(self):
        """Vérifie que [M] et le code 00 + ENTRÉE ramènent directement au menu principal depuis un sous-menu profond."""
        import ui.menu as menu_ui

        arbre = [
            {"code": "0", "libelle": "Tableau de bord", "action": "TABLEAU_BORD", "enfants": []},
            {
                "code": "1",
                "libelle": "NIVEAU 1",
                "action": None,
                "enfants": [
                    {
                        "code": "1",
                        "libelle": "NIVEAU 2",
                        "action": None,
                        "enfants": [
                            {"code": "1", "libelle": "Écran test", "action": "JOURNAL_SAISIE", "enfants": []},
                        ],
                    }
                ],
            },
        ]

        class _FakeScr:
            def __init__(self, touches):
                self._touches = list(touches)
                self.headers = []

            def getmaxyx(self):
                return (30, 120)

            def clear(self):
                pass

            def addstr(self, *args, **kwargs):
                pass

            def refresh(self):
                pass

            def getch(self):
                return self._touches.pop(0) if self._touches else ord("q")

        def _capturer_header(scr, code, titre):
            scr.headers.append(titre)

        # 1. Descente 1 -> 1 -> touche [M] -> retour direct à MENU GENERAL -> [Q] (confirmé) quitte
        scr_m = _FakeScr([ord("1"), 10, ord("1"), 10, ord("m"), ord("q")])
        with patch("ui.menu.curses.color_pair", return_value=0), patch(
            "ui.menu.draw_header", side_effect=_capturer_header
        ), patch("ui.menu.executer_routage_action") as mock_action, patch(
            "ui.menu.confirmer_action_popup", return_value=True
        ) as mock_conf:
            menu_ui.afficher_moteur_menu_xml(scr_m, arbre, arbre, est_racine=True, fil_ariane="MENU GENERAL")
            mock_action.assert_not_called()
            mock_conf.assert_called_once()
        self.assertEqual(
            scr_m.headers,
            [
                "MENU GENERAL",
                "MENU GENERAL",
                "MENU GENERAL > NIVEAU 1",
                "MENU GENERAL > NIVEAU 1",
                "MENU GENERAL > NIVEAU 1 > NIVEAU 2",
                "MENU GENERAL",
            ],
        )

        # 2. Descente 1 -> 1 -> saisie "00" + ENTRÉE -> retour direct à MENU GENERAL (sans lancer TABLEAU_BORD)
        #    Puis "00" + ENTRÉE à la racine reste sur MENU GENERAL, puis [Q] refusé reste, puis [Q] confirmé quitte
        scr_00 = _FakeScr(
            [ord("1"), 10, ord("1"), 10, ord("0"), ord("0"), 10, ord("0"), ord("0"), 10, ord("q"), ord("q")]
        )
        with patch("ui.menu.curses.color_pair", return_value=0), patch(
            "ui.menu.draw_header", side_effect=_capturer_header
        ), patch("ui.menu.executer_routage_action") as mock_action, patch(
            "ui.menu.confirmer_action_popup", side_effect=[False, True]
        ) as mock_conf2:
            menu_ui.afficher_moteur_menu_xml(scr_00, arbre, arbre, est_racine=True, fil_ariane="MENU GENERAL")
            mock_action.assert_not_called()
            self.assertEqual(mock_conf2.call_count, 2)
        # Vérifie que le dernier écran affiché après les "00" et le 1er [Q] annulé est bien MENU GENERAL
        self.assertEqual(scr_00.headers[-1], "MENU GENERAL")
        self.assertIn("MENU GENERAL > NIVEAU 1 > NIVEAU 2", scr_00.headers)

    def test_garde_fou_prod_branche_master_et_maj(self):
        """Vérifie le contrôle strict de branche master en PROD et la proposition de mise à jour ./maj.sh."""
        import core.version as version
        import ui.menu as menu_ui

        # 1. Détection PROD vs DEV/TEST/PREPROD
        self.assertTrue(version.est_environnement_prod("PROD"))
        self.assertFalse(version.est_environnement_prod("PREPROD"))
        self.assertFalse(version.est_environnement_prod("DEV"))
        self.assertFalse(version.est_environnement_prod("TEST"))
        self.assertFalse(version.est_environnement_prod(""))

        # 2. PROD hors master -> MAUVAISE_BRANCHE
        with patch("core.version.obtenir_branche_git_active", return_value="petitemodifs"):
            etat = version.verifier_etat_prod(nom_env="PROD")
        self.assertEqual(etat["statut"], "MAUVAISE_BRANCHE")
        self.assertEqual(etat["branche"], "petitemodifs")

        # 3. PROD sur master avec 2 commits de retard -> MAJ_DISPONIBLE
        with patch("core.version.obtenir_branche_git_active", return_value="master"), patch(
            "core.version._executer_git",
            side_effect=["", "2", "abc1234 - Fix test (2026-11-27)"],
        ):
            etat_maj = version.verifier_etat_prod(nom_env="PROD")
        self.assertEqual(etat_maj["statut"], "MAJ_DISPONIBLE")
        self.assertEqual(etat_maj["nb_commits_retard"], 2)
        self.assertIn("abc1234", etat_maj["dernier_commit_distant"])

        # 4. PROD sur master hors ligne (fetch échoue) -> HORS_LIGNE (non bloquant)
        with patch("core.version.obtenir_branche_git_active", return_value="master"), patch(
            "core.version._executer_git", return_value=None
        ):
            etat_off = version.verifier_etat_prod(nom_env="PROD")
        self.assertEqual(etat_off["statut"], "HORS_LIGNE")

        # 5. UI garde-fou : MAUVAISE_BRANCHE bloque (retourne False), MAJ_DISPONIBLE + [O] lève LancementMiseAJourDemandee
        class _FakeScr:
            def __init__(self, touches):
                self._touches = list(touches)

            def getmaxyx(self):
                return (30, 120)

            def clear(self):
                pass

            def addstr(self, *args, **kwargs):
                pass

            def refresh(self):
                pass

            def getch(self):
                return self._touches.pop(0) if self._touches else ord("n")

        with patch("ui.menu.est_environnement_prod", return_value=True), patch(
            "ui.menu.curses.color_pair", return_value=0
        ), patch("ui.menu.draw_header"):
            with patch(
                "ui.menu.verifier_etat_prod",
                return_value={"est_prod": True, "statut": "MAUVAISE_BRANCHE", "branche": "petitemodifs"},
            ):
                self.assertFalse(menu_ui.verifier_garde_fou_prod_demarrage(_FakeScr([10])))

            with patch(
                "ui.menu.verifier_etat_prod",
                return_value={
                    "est_prod": True,
                    "statut": "MAJ_DISPONIBLE",
                    "branche": "master",
                    "nb_commits_retard": 1,
                    "dernier_commit_distant": "abc1234 - MAJ",
                },
            ), patch("ui.menu.est_session_unique_active", return_value=True):
                # Refus [N] -> continue le démarrage (True)
                self.assertTrue(menu_ui.verifier_garde_fou_prod_demarrage(_FakeScr([ord("n")])))
                # Acceptation [O] -> déclenche le signal de lancement de ./maj.sh
                with self.assertRaises(menu_ui.LancementMiseAJourDemandee):
                    menu_ui.verifier_garde_fou_prod_demarrage(_FakeScr([ord("o")]))


if __name__ == "__main__":
    unittest.main()
