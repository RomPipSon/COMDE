"""Tests de non-régression pour l'export/import à chaud (Pack XML) et la sauvegarde mensuelle des référentiels."""

import os
from datetime import datetime

import core.bdd as bdd
import modules.referentiels.referentiels_data as ref_data
from modules.comptabilite.abonnements_data import (
    creer_abonnement,
    lister_abonnements,
    lister_echeances_abonnement,
)
from modules.comptabilite.immobilisations_data import (
    creer_immobilisation,
    lister_immobilisations,
    lister_plan_amortissement,
)
from tests.base_test import BaseComptaTestCase


class TestPackReferentiels(BaseComptaTestCase):
    """Vérifie le cycle complet Export -> Analyse -> Import à chaud -> Sauvegarde mensuelle."""

    def setUp(self):
        super().setUp()
        # Isole aussi CONFIG_DIR pour tester configs_xml sans toucher aux vrais fichiers config/
        self._orig_config_dir = ref_data.CONFIG_DIR
        self.test_config_dir = os.path.join(self.temp_dir, "config_ref")
        os.makedirs(self.test_config_dir, exist_ok=True)
        ref_data.CONFIG_DIR = self.test_config_dir

        with open(
            os.path.join(self.test_config_dir, "enveloppes_livret.xml"),
            "w",
            encoding="utf-8",
        ) as f:
            f.write('<?xml version="1.0" encoding="UTF-8"?>\n<enveloppes seuil="100" />\n')

        # Peuple quelques comptes de base en 2026
        with bdd.connexion_bdd() as conn:
            cur = conn.cursor()
            for cid, lib, par, cl, rac, sens in (
                ("1", "Capitaux", None, 1, 1, "C"),
                ("16412", "Emprunt BNP", "1", 1, 0, "C"),
                ("2", "Immobilisations", None, 2, 1, "D"),
                ("21830", "Matériel info", "2", 2, 0, "D"),
                ("28183", "Amort. matériel info", "2", 2, 0, "C"),
                ("4", "Tiers", None, 4, 1, "A"),
                ("40101", "Fournisseur Test", "4", 4, 0, "C"),
                ("5", "Financiers", None, 5, 1, "D"),
                ("51210", "CCJ BNP", "5", 5, 0, "D"),
                ("53000", "Caisse liquide", "5", 5, 0, "D"),
                ("6", "Charges", None, 6, 1, "D"),
                ("60610", "Énergie", "6", 6, 0, "D"),
                ("66110", "Intérêts emprunt", "6", 6, 0, "D"),
                ("68100", "Dotations amort.", "6", 6, 0, "D"),
            ):
                cur.execute(
                    """
                    INSERT OR IGNORE INTO plan_de_comptes
                    (id_compte, annee, libelle, compte_parent, classe_pcg, est_racine, sens_naturel)
                    VALUES (?, 2026, ?, ?, ?, ?, ?);
                    """,
                    (cid, lib, par, cl, rac, sens),
                )
            conn.commit()

    def tearDown(self):
        ref_data.CONFIG_DIR = self._orig_config_dir
        super().tearDown()

    def _peupler_tous_referentiels(self):
        with bdd.connexion_bdd() as conn:
            cur = conn.cursor()
            # Tiers cl. 4 + répertoire
            cur.execute(
                """
                INSERT INTO tiers (id_tiers, type_tiers, nom, delai_paiement_jours, actif)
                VALUES ('40101', 'FOURNISSEUR', 'Fournisseur Test', 30, 1);
                """
            )
            cur.execute(
                """
                INSERT INTO repertoire_tiers (nom, id_tiers_cl4, est_divers, actif)
                VALUES ('ENGIE', NULL, 0, 1);
                """
            )
            id_engie = int(cur.lastrowid)

            # Banque + Caisse + liaisons
            cur.execute(
                """
                INSERT INTO comptes_bancaires
                (nom_banque, libelle, iban, bic, solde_initial, actif, est_principal, type_compte)
                VALUES ('BNP Paribas', 'Compte Courant', 'FR7630004000031234567890143', 'BNPAFRPP', 1000.0, 1, 1, 'BANQUE');
                """
            )
            id_b = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO comptes_bancaires_liaisons (id_compte_banque, id_compte) VALUES (?, '51210');",
                (id_b,),
            )
            cur.execute(
                """
                INSERT INTO comptes_bancaires
                (nom_banque, libelle, iban, bic, solde_initial, actif, est_principal, type_compte)
                VALUES ('Caisse', 'Portefeuille', 'CAISSE_PORT_1', '', 50.0, 1, 0, 'CAISSE');
                """
            )
            id_c = int(cur.lastrowid)
            cur.execute(
                "INSERT INTO comptes_bancaires_liaisons (id_compte_banque, id_compte) VALUES (?, '53000');",
                (id_c,),
            )

            # Budget modèle mois = 0
            cur.execute(
                """
                INSERT INTO budget_lignes (annee, mois, id_rubrique, id_compte, montant)
                VALUES (2026, 0, 'charges_courantes', '60610', 120.50);
                """
            )
            conn.commit()

        # Abonnement avec partenaire ENGIE + plan pluriannuel
        ok_a, msg_a, id_abo = creer_abonnement(
            libelle="ENGIE Énergie",
            date_debut="01/01/2026",
            date_fin="31/12/2027",
            jour_prelevement=10,
            montant=120.50,
            compte_debit="60610",
            compte_credit="51210",
            annee=2026,
            id_partenaire=id_engie,
        )
        self.assertTrue(ok_a, msg_a)

        with bdd.connexion_bdd() as conn:
            conn.execute(
                """
                INSERT INTO abonnements_plan_pluriannuel
                (id_abonnement, annee, mois, date_echeance, libelle, ordre, id_compte, debit, credit)
                VALUES
                (?, 2027, 1, '10/01/2027', 'ENGIE (01/2027)', 0, '60610', 125.00, 0.0),
                (?, 2027, 1, '10/01/2027', 'ENGIE (01/2027)', 1, '51210', 0.0, 125.00);
                """,
                (id_abo, id_abo),
            )
            conn.commit()

        # Immobilisation corporelle
        ok_i, msg_i, _ = creer_immobilisation(
            libelle="PC Portable",
            id_compte_immo="21830",
            date_acquisition="01/01/2026",
            valeur_origine=1500.0,
            duree_annees=3,
        )
        self.assertTrue(ok_i, msg_i)

    def test_roundtrip_export_et_import_a_chaud_sur_base_vierge_et_fusion(self):
        self._peupler_tous_referentiels()

        chemin_pack = os.path.join(self.temp_dir, "pack_complet.xml")
        ok_e, msg_e, res_e = ref_data.exporter_pack_referentiels(chemin_pack, annee=2026)
        self.assertTrue(ok_e, msg_e)
        self.assertEqual(len(res_e["blocs"]), 7)

        # Analyse du Pack XML
        ok_an, msg_an, resume = ref_data.analyser_pack_referentiels(chemin_pack)
        self.assertTrue(ok_an, msg_an)
        self.assertGreaterEqual(resume["blocs_presents"]["plan_de_comptes"], 14)
        self.assertEqual(resume["blocs_presents"]["banques"], 2)
        self.assertEqual(resume["blocs_presents"]["abonnements"], 1)
        self.assertEqual(resume["blocs_presents"]["budget_modele"], 1)
        self.assertEqual(resume["blocs_presents"]["immobilisations"], 1)
        self.assertEqual(resume["blocs_presents"]["configs_xml"], 1)

        # Réinitialise totalement la BDD et supprime la config XML pour simuler une base vierge
        os.remove(self.test_db_path)
        os.remove(os.path.join(self.test_config_dir, "enveloppes_livret.xml"))
        bdd.init_database()

        # Import à chaud intégral sur la base vierge
        ok_i, msg_i, res_i = ref_data.importer_pack_referentiels(chemin_pack, annee=2026)
        self.assertTrue(ok_i, msg_i)
        self.assertEqual(len(res_i["blocs_importes"]), 7)

        # Vérifie la reconstruction complète
        compteurs = ref_data.obtenir_compteurs_referentiels_bdd(2026)
        self.assertGreaterEqual(compteurs["plan_de_comptes"], 14)
        self.assertEqual(compteurs["banques"], 2)
        self.assertEqual(compteurs["abonnements"], 1)
        self.assertEqual(compteurs["budget_modele"], 1)
        self.assertEqual(compteurs["immobilisations"], 1)
        self.assertTrue(
            os.path.isfile(os.path.join(self.test_config_dir, "enveloppes_livret.xml"))
        )

        # Vérifie que le partenaire ENGIE est bien relié à l'abonnement et le plan 2027 restauré
        abos = lister_abonnements(2026)
        self.assertEqual(abos[0]["nom_partenaire"], "ENGIE")
        self.assertEqual(abos[0]["nb_plan_pluriannuel"], 1)

        # Vérifie l'immobilisation et son plan d'amortissement
        immos = lister_immobilisations()
        self.assertEqual(len(immos), 1)
        self.assertEqual(len(lister_plan_amortissement(immos[0]["id_immo"])), 3)

        # Second import en mode Fusion sécurisé : 0 doublon créé !
        ok_i2, msg_i2, res_i2 = ref_data.importer_pack_referentiels(
            chemin_pack, annee=2026, mode_mise_a_jour=False
        )
        self.assertTrue(ok_i2, msg_i2)
        self.assertEqual(res_i2["bilan"]["banques"]["ajoutes"], 0)
        self.assertEqual(res_i2["bilan"]["abonnements"]["ajoutes"], 0)
        self.assertEqual(res_i2["bilan"]["immobilisations"]["ajoutes"], 0)
        self.assertEqual(len(lister_abonnements(2026)), 1)

    def test_sauvegarde_mensuelle_automatique_et_idempotence(self):
        self._peupler_tous_referentiels()

        dt_dec = datetime(2026, 12, 2, 16, 0, 0)
        ok1, msg1, ch1 = ref_data.sauvegarder_referentiels_mensuel(
            annee=2026, forcer=False, date_reference=dt_dec
        )
        self.assertTrue(ok1, msg1)
        self.assertTrue(os.path.isfile(ch1))
        self.assertTrue(ch1.endswith("referentiels_2026_12.xml"))

        # Appel suivant le même mois sans forcer -> ne réécrit pas
        mtime1 = os.path.getmtime(ch1)
        ok2, msg2, ch2 = ref_data.sauvegarder_referentiels_mensuel(
            annee=2026, forcer=False, date_reference=dt_dec
        )
        self.assertTrue(ok2, msg2)
        self.assertEqual(ch1, ch2)
        self.assertEqual(os.path.getmtime(ch2), mtime1)
        self.assertIn("déjà présente", msg2)

        # Mois suivant -> crée un nouveau fichier mensuel
        dt_jan = datetime(2027, 1, 5, 9, 0, 0)
        ok3, msg3, ch3 = ref_data.sauvegarder_referentiels_mensuel(
            annee=2026, forcer=False, date_reference=dt_jan
        )
        self.assertTrue(ok3, msg3)
        self.assertTrue(ch3.endswith("referentiels_2027_01.xml"))
        self.assertEqual(len(ref_data.lister_sauvegardes_referentiels()), 2)
