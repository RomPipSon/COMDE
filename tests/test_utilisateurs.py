import curses
from unittest.mock import MagicMock, patch

import core.bdd as bdd
import core.session as session
from modules.comptabilite.immobilisations_data import creer_immobilisation
from modules.comptabilite.journal_data import (
    creer_operation_vide,
    supprimer_operation_et_mouvements,
)
from modules.utilisateurs.utilisateurs_data import (
    LETTRES_AUDIT,
    LOGIN_ADMIN,
    authentifier_utilisateur,
    basculer_actif_utilisateur,
    changer_mot_de_passe,
    compter_utilisateurs,
    creer_utilisateur,
    decoder_index_code_audit,
    encoder_code_audit,
    enregistrer_audit,
    est_administrateur,
    lister_journal_audit,
    lister_utilisateurs,
    supprimer_utilisateur,
)
from tests.base_test import BaseComptaTestCase


class TestUtilisateursEtAudit(BaseComptaTestCase):
    """Tests unitaires de la gestion des utilisateurs et du journal d'audit AAA001."""

    def test_creation_validation_10_caracteres_et_hachage_pbkdf2(self):
        """Vérifie la règle 1..10 caractères (tout autorisé) et le stockage haché salé."""
        # Trop long (> 10 car.) ou vide -> refusé
        ok_vide, _, _ = creer_utilisateur("", "toto")
        self.assertFalse(ok_vide)
        ok_long_l, _, _ = creer_utilisateur("utilisateur1", "toto")
        self.assertFalse(ok_long_l)
        ok_long_m, _, _ = creer_utilisateur("romain", "12345678901")
        self.assertFalse(ok_long_m)

        # Tout caractère autorisé jusqu'à 10 caractères (accents, symboles, chiffres)
        ok_ok, msg_ok, uid = creer_utilisateur("rôm@in!99", "p@ss#12345")
        self.assertTrue(ok_ok, msg_ok)
        self.assertIsNotNone(uid)
        self.assertEqual(compter_utilisateurs(), 1)

        # Doublon refusé
        ok_dup, _, _ = creer_utilisateur("rôm@in!99", "autre")
        self.assertFalse(ok_dup)

        # Le mot de passe n'est jamais stocké en clair
        with bdd.connexion_bdd() as conn:
            row = conn.execute(
                "SELECT mdp_hash FROM utilisateurs WHERE id_utilisateur = ?;", (uid,)
            ).fetchone()
        self.assertTrue(row["mdp_hash"].startswith("pbkdf2_sha256$"))
        self.assertNotIn("p@ss#12345", row["mdp_hash"])

    def test_authentification_mot_de_passe_et_gardes_fous_dernier_actif(self):
        """Vérifie connexion, changement de mot de passe et interdiction de supprimer le dernier actif."""
        ok1, _, id1 = creer_utilisateur("romain", "toto")
        self.assertTrue(ok1)

        # Connexion valide / invalide
        ok_auth, _, u_info = authentifier_utilisateur("romain", "toto")
        self.assertTrue(ok_auth)
        self.assertEqual(u_info["login"], "romain")

        ok_bad, _, _ = authentifier_utilisateur("romain", "faux")
        self.assertFalse(ok_bad)

        # Impossible de désactiver ou supprimer le seul utilisateur actif (ni soi-même)
        ok_des, _ = basculer_actif_utilisateur(id1, login_courant="romain")
        self.assertFalse(ok_des)
        ok_sup, _ = supprimer_utilisateur(id1, login_courant="romain")
        self.assertFalse(ok_sup)

        # Ajout d'un 2e utilisateur -> désactivation, blocage connexion, réactivation, changement mdp, suppression
        ok2, _, id2 = creer_utilisateur("sophie", "1234")
        self.assertTrue(ok2)
        self.assertEqual(len(lister_utilisateurs()), 2)

        ok_des2, _ = basculer_actif_utilisateur(id2, login_courant="romain")
        self.assertTrue(ok_des2)
        ok_auth_inactif, msg_inactif, _ = authentifier_utilisateur("sophie", "1234")
        self.assertFalse(ok_auth_inactif)
        self.assertIn("désactivé", msg_inactif)

        # Réactivation + changement de mot de passe
        self.assertTrue(basculer_actif_utilisateur(id2, login_courant="romain")[0])
        self.assertTrue(changer_mot_de_passe(id2, "nouveau")[0])
        self.assertFalse(authentifier_utilisateur("sophie", "1234")[0])
        self.assertTrue(authentifier_utilisateur("sophie", "nouveau")[0])

        # Suppression de sophie autorisée car romain reste actif
        self.assertTrue(supprimer_utilisateur(id2, login_courant="romain")[0])
        self.assertEqual(compter_utilisateurs(), 1)

    def test_codes_audit_aaa001_par_categorie_et_filtres(self):
        """Vérifie AAA001 (1re lettre + AA..ZZ, 675 324 codes/an), renouvellement annuel et filtres."""
        # 1. Encodage / décodage de la séquence AAA001 -> AZZ999
        self.assertEqual(encoder_code_audit("E", 1), "EAA001")
        self.assertEqual(encoder_code_audit("E", 999), "EAA999")
        self.assertEqual(encoder_code_audit("E", 1000), "EAB001")
        self.assertEqual(encoder_code_audit("E", 26 * 999 + 1), "EBA001")
        self.assertEqual(encoder_code_audit("E", 26 * 26 * 999), "EZZ999")
        self.assertEqual(decoder_index_code_audit("EAB001", "E"), 1000)
        self.assertEqual(decoder_index_code_audit("EZZ999", "E"), 26 * 26 * 999)

        # 2. Génération réelle par catégorie sur 2026
        orig_user = session.obtenir_utilisateur_actif()
        try:
            session.definir_utilisateur_actif("romain")
            creer_utilisateur("romain", "toto")  # UAA001
            authentifier_utilisateur("romain", "toto")  # CAA001
            ok_op, _, id_op = creer_operation_vide(2026, "12/04/2026", "Achat test")  # EAA001
            self.assertTrue(ok_op)
            supprimer_operation_et_mouvements(id_op)  # EAA002
            creer_immobilisation("TV", "21830", "01/01/2026", 500.0, 5)  # IAA001
            code_clo = enregistrer_audit("CLOTURE", "CLOTURE_EXERCICE", "Clôture 2026")
            self.assertEqual(code_clo, "XAA001")
            code_autre = enregistrer_audit("INCONNUE", "TEST_DIVERS", "Fallback Z")
            self.assertEqual(code_autre, "ZAA001")

            # Contrat d'unicité stricte des lettres dans LETTRES_AUDIT
            self.assertEqual(len(LETTRES_AUDIT.values()), len(set(LETTRES_AUDIT.values())))

            tous_2026 = lister_journal_audit(annee=2026)
            codes_2026 = {l["code_op"] for l in tous_2026}
            self.assertTrue(
                {"UAA001", "CAA001", "EAA001", "EAA002", "IAA001", "XAA001", "ZAA001"}.issubset(
                    codes_2026
                )
            )

            # 3. Renouvellement automatique à chaque nouvel exercice (2027 repart à EAA001)
            code_2027 = enregistrer_audit("ECRITURE", "CREATION_PIECE", "1re pièce 2027", annee=2027)
            self.assertEqual(code_2027, "EAA001")
            self.assertEqual(len(lister_journal_audit(annee=2027)), 1)

            # Filtrage par préfixe EAA sur 2026
            ecrs = lister_journal_audit(filtre_code="EAA", annee=2026)
            self.assertEqual([l["code_op"] for l in ecrs], ["EAA002", "EAA001"])

            # Filtrage par utilisateur
            par_romain = lister_journal_audit(filtre_utilisateur="romain")
            self.assertGreaterEqual(len(par_romain), 7)
        finally:
            session.definir_utilisateur_actif(orig_user)

    def test_role_admin_acces_exclusif_debug_et_filtrage_menus(self):
        """Vérifie que seul 'admin' accède au menu Debug et aux actions DEBUG_*."""
        import ui.menu as menu_ui

        orig_user = session.obtenir_utilisateur_actif()
        try:
            self.assertEqual(LOGIN_ADMIN, "admin")
            self.assertTrue(est_administrateur("admin"))
            self.assertFalse(est_administrateur("Admin"))
            self.assertFalse(est_administrateur("romain"))
            self.assertFalse(est_administrateur(""))

            arbre_complet = menu_ui.charger_arbre_menus_xml()
            codes_complets = [m["code"] for m in arbre_complet]
            self.assertIn("7", codes_complets)
            self.assertIn("9", codes_complets)

            # Pour admin : tout est visible (y compris Menu 9 Debug)
            session.definir_utilisateur_actif("admin")
            arbre_admin = menu_ui.filtrer_arbre_menus_pour_utilisateur(arbre_complet)
            self.assertEqual([m["code"] for m in arbre_admin], codes_complets)

            # Pour un utilisateur standard : Menu 9 (Debug) masqué, Menu 8 (Configuration) visible
            session.definir_utilisateur_actif("romain")
            arbre_user = menu_ui.filtrer_arbre_menus_pour_utilisateur(arbre_complet)
            codes_user = [m["code"] for m in arbre_user]
            self.assertIn("8", codes_user)
            self.assertNotIn("9", codes_user)
            self.assertEqual(codes_user, [c for c in codes_complets if c != "9"])

            def collecter_actions(noeuds):
                res = set()
                for n in noeuds:
                    if n["action"]:
                        res.add(n["action"])
                    res.update(collecter_actions(n["enfants"]))
                return res

            actions_user = collecter_actions(arbre_user)
            self.assertFalse(any(a.startswith("DEBUG_") for a in actions_user))
            self.assertIn("USR_GESTION", actions_user)
            self.assertIn("JOURNAL_SAISIE", actions_user)

            # Garde-fou de routage : une action DEBUG_* est bloquée pour un non-admin
            stdscr = MagicMock()
            stdscr.getmaxyx.return_value = (30, 100)
            stdscr.getch.return_value = 10
            with patch("ui.menu.curses.color_pair", return_value=0), patch(
                "ui.menu.curses.has_colors", return_value=False
            ), patch("ui.menu.formulaire_vider_journal_debug") as mock_debug:
                menu_ui.executer_routage_action(stdscr, "DEBUG_VIDER", 30, 100)
                mock_debug.assert_not_called()
        finally:
            session.definir_utilisateur_actif(orig_user)

    def test_premier_lancement_cree_admin_et_connexion_liste_deroulante(self):
        """Vérifie la création imposée de 'admin' au 1er lancement et la liste déroulante de connexion."""
        import ui.utilisateurs_ui.utilisateurs_ui as usr_ui

        orig_user = session.obtenir_utilisateur_actif()
        try:
            stdscr = MagicMock()
            stdscr.getmaxyx.return_value = (30, 100)
            draw_header_mock = MagicMock()

            # 1. Premier lancement (0 utilisateur en base) -> doit créer 'admin' sans demander le login
            # Focus initial = 1 (mdp) -> ENTRÉE saisit mdp -> focus passe à 2 (conf) -> ENTRÉE saisit conf -> valide
            stdscr.getch.side_effect = [10, 10]
            with patch("ui.utilisateurs_ui.utilisateurs_ui.curses.curs_set"), patch(
                "ui.utilisateurs_ui.utilisateurs_ui.curses.color_pair", return_value=0
            ), patch(
                "ui.utilisateurs_ui.utilisateurs_ui.saisir_texte_utf8",
                side_effect=["secret1", "secret1"],
            ):
                ok_init = usr_ui.ecran_authentification_demarrage(stdscr, draw_header_mock)

            self.assertTrue(ok_init)
            self.assertEqual(session.obtenir_utilisateur_actif(), "admin")
            users = lister_utilisateurs()
            self.assertEqual([u["login"] for u in users], ["admin"])

            # 2. Ajout d'un 2e utilisateur actif + un 3e inactif (exclu de la liste déroulante)
            ok2, _, _ = creer_utilisateur("sophie", "mdp2")
            self.assertTrue(ok2)
            ok3, _, id3 = creer_utilisateur("zoe", "mdp3")
            self.assertTrue(ok3)
            self.assertTrue(basculer_actif_utilisateur(id3, login_courant="admin")[0])
            self.assertEqual(
                [u["login"] for u in lister_utilisateurs(actifs_uniquement=True)],
                ["admin", "sophie"],
            )

            # 3. Écran de connexion avec liste déroulante :
            #    ENTRÉE ouvre la liste -> KEY_DOWN sélectionne 'sophie' -> ENTRÉE valide et passe au mdp
            #    -> ENTRÉE saisit 'mdp2' -> connexion réussie sur 'sophie'
            stdscr.getch.side_effect = [10, curses.KEY_DOWN, 10, 10]
            with patch("ui.utilisateurs_ui.utilisateurs_ui.curses.curs_set"), patch(
                "ui.utilisateurs_ui.utilisateurs_ui.curses.color_pair", return_value=0
            ), patch(
                "ui.utilisateurs_ui.utilisateurs_ui.saisir_texte_utf8",
                side_effect=["mdp2"],
            ):
                ok_login = usr_ui.ecran_authentification_demarrage(stdscr, draw_header_mock)

            self.assertTrue(ok_login)
            self.assertEqual(session.obtenir_utilisateur_actif(), "sophie")
        finally:
            session.definir_utilisateur_actif(orig_user)
