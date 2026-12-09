import sqlite3
from decimal import Decimal

import core.bdd as bdd
from modules.analyse.bilan_data import CONFIG_BILAN_PATH, calculer_bilan
from modules.analyse.compte_resultat_data import (
    CONFIG_COMPTE_RESULTAT_PATH,
    calculer_compte_resultat,
)
from modules.analyse.financement_data import (
    CONFIG_FINANCEMENT_PATH,
    calculer_tableau_financement,
    obtenir_bornes_periode,
)
from modules.analyse.moteur_etats import (
    charger_config_etat_xml,
    evaluer_formule_securisee,
)
from modules.comptabilite.journal_data import (
    basculer_type_operation_ouverture,
    definir_type_operation,
    obtenir_types_operations,
)
from tests.base_test import BaseComptaTestCase


class TestAnalyseFinancement(BaseComptaTestCase):
    """Tests du moteur d'états XML, du Tableau de financement et du marqueur [AN]."""

    def _inserer_operation_complete(
        self,
        date_op: str,
        libelle: str,
        lignes: list[tuple[str, float, float]],
        type_op: str = "COURANTE",
        annee: int = 2026,
    ) -> int:
        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT COALESCE(MAX(num_piece), 0) + 1 FROM operations WHERE annee = ?;",
            (annee,),
        )
        num_piece = int(cur.fetchone()[0])
        cur.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle, type_op) VALUES (?, ?, ?, ?, ?);",
            (annee, num_piece, date_op, libelle, type_op),
        )
        id_op = cur.lastrowid
        for cpt, deb, cred in lignes:
            cur.execute(
                "INSERT INTO mouvements (id_op, id_compte, debit, credit, est_rapproche) VALUES (?, ?, ?, ?, 0);",
                (id_op, cpt, deb, cred),
            )
        conn.commit()
        conn.close()
        return id_op

    def test_chargement_config_xml_financement(self):
        """Le fichier config/analyse_financement_et_budget.xml doit être valide et complet."""
        cfg = charger_config_etat_xml(CONFIG_FINANCEMENT_PATH)
        self.assertEqual(cfg["id"], "analyse_financement")
        ids = [e["id"] for e in cfg["elements"]]
        for attendu in (
            "produits_encaissables",
            "charges_decaissables",
            "caf_brute",
            "remb_emprunts",
            "caf_nette",
            "nouveaux_emprunts",
            "produits_vente_immo",
            "retraits_epargne_vmp",
            "achats_immo_corp",
            "achats_immo_fin",
            "augm_capital",
            "red_capital",
            "apport_cca",
            "retrait_cca",
            "dividendes_verses",
            "treso_potentielle",
            "variation_bfr",
            "flux_attendu",
            "treso_initiale",
            "treso_nette",
        ):
            self.assertIn(attendu, ids)
        self.assertIsNotNone(cfg["perimetre_controle"])
        self.assertEqual(cfg["perimetre_controle"]["total_cible"], "treso_nette")

    def test_evaluateur_formule_ast_securise(self):
        """L'évaluateur AST calcule exactement en Decimal et rejette les opérations interdites."""
        ctx = {
            "a": Decimal("100.10"),
            "b": Decimal("40.05"),
            "c": Decimal("10.00"),
        }
        self.assertEqual(evaluer_formule_securisee("a - b + c", ctx), Decimal("70.05"))
        self.assertEqual(evaluer_formule_securisee("-b + a", ctx), Decimal("60.05"))

        with self.assertRaises(ValueError):
            evaluer_formule_securisee("a * b", ctx)
        with self.assertRaises(ValueError):
            evaluer_formule_securisee("__import__('os').system('echo x')", ctx)
        with self.assertRaises(ValueError):
            evaluer_formule_securisee("a + variable_inconnue", ctx)

    def test_bornes_periode(self):
        """Vérifie le calcul des bornes Exercice, Trimestre et Mois."""
        self.assertEqual(
            obtenir_bornes_periode(2026, "EXERCICE")[:2],
            ("01/01/2026", "31/12/2026"),
        )
        self.assertEqual(
            obtenir_bornes_periode(2026, "TRIMESTRE", 2)[:2],
            ("01/04/2026", "30/06/2026"),
        )
        self.assertEqual(
            obtenir_bornes_periode(2026, "MOIS", 2)[:2],
            ("01/02/2026", "28/02/2026"),
        )

    def test_tableau_financement_complet_et_bouclage_exact(self):
        """Scénario complet en partie double : chaque rubrique et le bouclage à 0,00 €."""
        # Plan de comptes de test
        comptes = [
            ("10100", "Patrimoine initial"),
            ("12000", "Résultat bénéfice"),
            ("16411", "Emprunt immobilier ALPAF"),
            ("16811", "Emprunt ECOPTZ"),
            ("21830", "Matériel Hitech"),
            ("27110", "Epargne de précaution"),
            ("28183", "Amortissement Hitech"),
            ("40110", "Dettes fournisseur"),
            ("41110", "Créances client"),
            ("45510", "CCA Romain"),
            ("45710", "Dividendes à payer"),
            ("50310", "VMP CTO"),
            ("51210", "CCJ BNP"),
            ("51710", "Epargne charges futures"),
            ("53010", "Caisse"),
            ("60700", "Achats courants"),
            ("67560", "VNC immo fin cédées"),
            ("68100", "Dotations amortissements"),
            ("70600", "Salaires"),
            ("77560", "Produit cession immo fin"),
            ("78110", "Reprise amortissements"),
            ("79110", "Cadeaux reçus"),
        ]
        for cid, lib in comptes:
            self.inserer_compte_test(cid, lib)

        # 1. Bilan d'ouverture [AN] : Tréso initiale = 1000 (512) + 200 (517) + 50 (53) = 1250
        #    (VMP 50310 = 500 et Epargne 27110 = 1500 sont hors trésorerie)
        self._inserer_operation_complete(
            "01/01/2026",
            "Bilan d'ouverture 2026",
            [
                ("51210", 1000.0, 0.0),
                ("51710", 200.0, 0.0),
                ("53010", 50.0, 0.0),
                ("50310", 500.0, 0.0),
                ("27110", 1500.0, 0.0),
                ("16411", 0.0, 1000.0),
                ("10100", 0.0, 2250.0),
            ],
            type_op="OUVERTURE",
        )

        # 2. Produits encaissables : salaire 3000 (encaissé) + cadeau 100 (encaissé) + facture client 400 (BFR)
        self._inserer_operation_complete(
            "15/01/2026",
            "Salaire + Cadeau",
            [("51210", 3100.0, 0.0), ("70600", 0.0, 3000.0), ("79110", 0.0, 100.0)],
        )
        self._inserer_operation_complete(
            "20/01/2026",
            "Créance à recevoir",
            [("41110", 400.0, 0.0), ("70600", 0.0, 400.0)],
        )

        # 3. Charges décaissables : 1200 payé + 300 dette fournisseur (BFR)
        self._inserer_operation_complete(
            "25/01/2026",
            "Achats payés",
            [("60700", 1200.0, 0.0), ("51210", 0.0, 1200.0)],
        )
        self._inserer_operation_complete(
            "28/01/2026",
            "Facture fournisseur non payée",
            [("60700", 300.0, 0.0), ("40110", 0.0, 300.0)],
        )

        # 4. Écritures non monétaires (amortissement + reprise) -> doivent être neutres
        self._inserer_operation_complete(
            "31/01/2026",
            "Dotation amortissement",
            [("68100", 250.0, 0.0), ("28183", 0.0, 250.0)],
        )
        self._inserer_operation_complete(
            "31/01/2026",
            "Reprise provision",
            [("28183", 50.0, 0.0), ("78110", 0.0, 50.0)],
        )

        # 5. Remboursement emprunt (164 + 168) et nouvel emprunt (168)
        self._inserer_operation_complete(
            "05/02/2026",
            "Remboursement ALPAF",
            [("16411", 300.0, 0.0), ("51210", 0.0, 300.0)],
        )
        self._inserer_operation_complete(
            "10/02/2026",
            "Nouvel ECOPTZ",
            [("51210", 600.0, 0.0), ("16811", 0.0, 600.0)],
        )
        self._inserer_operation_complete(
            "20/02/2026",
            "Remboursement ECOPTZ",
            [("16811", 100.0, 0.0), ("51210", 0.0, 100.0)],
        )

        # 6. Achat immo corporelle (21830)
        self._inserer_operation_complete(
            "01/03/2026",
            "Achat ordinateur",
            [("21830", 800.0, 0.0), ("51210", 0.0, 800.0)],
        )

        # 7. Versement épargne durable (27) + retrait direct épargne durable (27)
        self._inserer_operation_complete(
            "05/03/2026",
            "Virement vers Livret A",
            [("27110", 500.0, 0.0), ("51210", 0.0, 500.0)],
        )
        self._inserer_operation_complete(
            "10/03/2026",
            "Retrait Livret A",
            [("51210", 200.0, 0.0), ("27110", 0.0, 200.0)],
        )

        # 8. VMP (50310) : achat 250 + cession formelle via 67560/77560 (ne doit pas être doublée !)
        self._inserer_operation_complete(
            "12/03/2026",
            "Achat VMP",
            [("50310", 250.0, 0.0), ("51210", 0.0, 250.0)],
        )
        self._inserer_operation_complete(
            "15/03/2026",
            "Cession formelle VMP",
            [
                ("67560", 100.0, 0.0),
                ("50310", 0.0, 100.0),
                ("51210", 120.0, 0.0),
                ("77560", 0.0, 120.0),
            ],
        )

        # 9. Apport / Retrait CCA + Dividendes
        self._inserer_operation_complete(
            "20/03/2026",
            "Apport CCA",
            [("51210", 350.0, 0.0), ("45510", 0.0, 350.0)],
        )
        self._inserer_operation_complete(
            "22/03/2026",
            "Retrait CCA",
            [("45510", 150.0, 0.0), ("51210", 0.0, 150.0)],
        )
        self._inserer_operation_complete(
            "25/03/2026",
            "Paiement dividendes",
            [("45710", 50.0, 0.0), ("51210", 0.0, 50.0)],
        )

        # 10. Écriture de clôture (doit être totalement ignorée)
        self._inserer_operation_complete(
            "31/12/2026",
            "Détermination du résultat de l'exercice 2026",
            [("70600", 3400.0, 0.0), ("12000", 0.0, 3400.0)],
            type_op="CLOTURE",
        )

        res = calculer_tableau_financement(annee=2026)
        v = res["valeurs"]

        self.assertEqual(res["nb_pieces_ouverture"], 1)
        self.assertEqual(res["nb_pieces_cloture"], 1)

        self.assertEqual(v["produits_encaissables"], Decimal("3500.00"))
        self.assertEqual(v["charges_decaissables"], Decimal("1500.00"))
        self.assertEqual(v["caf_brute"], Decimal("2000.00"))
        self.assertEqual(v["remb_emprunts"], Decimal("400.00"))
        self.assertEqual(v["caf_nette"], Decimal("1600.00"))
        self.assertEqual(v["nouveaux_emprunts"], Decimal("600.00"))
        self.assertEqual(v["produits_vente_immo"], Decimal("120.00"))
        self.assertEqual(v["retraits_epargne_vmp"], Decimal("200.00"))
        self.assertEqual(v["achats_immo_corp"], Decimal("800.00"))
        self.assertEqual(v["achats_immo_fin"], Decimal("750.00"))
        self.assertEqual(v["apport_cca"], Decimal("350.00"))
        self.assertEqual(v["retrait_cca"], Decimal("150.00"))
        self.assertEqual(v["dividendes_verses"], Decimal("50.00"))
        self.assertEqual(v["treso_potentielle"], Decimal("1120.00"))
        # Variation BFR = +400 (créance) - 300 (dette) = +100
        self.assertEqual(v["variation_bfr"], Decimal("100.00"))
        self.assertEqual(v["flux_attendu"], Decimal("1020.00"))
        self.assertEqual(v["treso_initiale"], Decimal("1250.00"))
        self.assertEqual(v["treso_nette"], Decimal("2270.00"))

        # Contrôle de bouclage exact à 0,00 € !
        ctrl = res["controle"]
        self.assertTrue(ctrl["est_boucle"])
        self.assertEqual(ctrl["solde_reel"], Decimal("2270.00"))
        self.assertEqual(ctrl["ecart"], Decimal("0.00"))

        # Vérification sur une sous-période (Février 2026 uniquement) : bouclage aussi à 0,00 €
        d_deb, d_fin, _ = obtenir_bornes_periode(2026, "MOIS", 2)
        res_fev = calculer_tableau_financement(
            annee=2026, date_debut=d_deb, date_fin=d_fin
        )
        # Solde ouverture fin janvier = 1250 + 3100 - 1200 = 3150
        self.assertEqual(res_fev["valeurs"]["treso_initiale"], Decimal("3150.00"))
        # Flux février = -300 + 600 - 100 = +200
        self.assertEqual(res_fev["valeurs"]["flux_attendu"], Decimal("200.00"))
        self.assertEqual(res_fev["valeurs"]["treso_nette"], Decimal("3350.00"))
        self.assertTrue(res_fev["controle"]["est_boucle"])
        self.assertEqual(res_fev["controle"]["ecart"], Decimal("0.00"))

    def test_basculer_type_operation_ouverture_et_migration(self):
        """Vérifie le basculement COURANTE <-> OUVERTURE et la protection CLOTURE."""
        self.inserer_compte_test("51210", "Banque")
        self.inserer_compte_test("10100", "Capital")
        id_op = self._inserer_operation_complete(
            "01/01/2026",
            "Bilan d'ouverture",
            [("51210", 500.0, 0.0), ("10100", 0.0, 500.0)],
        )

        self.assertEqual(obtenir_types_operations(2026)[id_op], "COURANTE")
        ok, _ = basculer_type_operation_ouverture(id_op)
        self.assertTrue(ok)
        self.assertEqual(obtenir_types_operations(2026)[id_op], "OUVERTURE")

        ok2, _ = basculer_type_operation_ouverture(id_op)
        self.assertTrue(ok2)
        self.assertEqual(obtenir_types_operations(2026)[id_op], "COURANTE")

        ok_cl, _ = definir_type_operation(id_op, "CLOTURE")
        self.assertTrue(ok_cl)
        ok_refus, _ = basculer_type_operation_ouverture(id_op)
        self.assertFalse(ok_refus)

    def test_migration_colonne_type_op_sur_ancienne_base(self):
        """Simule une ancienne BDD sans colonne type_op et vérifie la migration auto."""
        conn = bdd.get_connection()
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys = OFF;")
        cur.execute("DROP TABLE mouvements;")
        cur.execute("DROP TABLE operations;")
        cur.execute(
            """
            CREATE TABLE operations (
                id_op INTEGER PRIMARY KEY AUTOINCREMENT,
                annee INTEGER NOT NULL,
                num_piece INTEGER NOT NULL DEFAULT 1,
                date_op TEXT NOT NULL,
                libelle TEXT NOT NULL,
                commentaire TEXT NOT NULL DEFAULT '',
                commentaire_important INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        cur.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (2026, 1, '01/01/2026', 'Report à nouveau exercice 2025');"
        )
        cur.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (2026, 2, '10/01/2026', 'Achat normal');"
        )
        cur.execute(
            "INSERT INTO operations (annee, num_piece, date_op, libelle) VALUES (2026, 3, '31/12/2026', 'Détermination du résultat de l''exercice 2026');"
        )
        conn.commit()
        conn.close()

        bdd.init_database()

        types = obtenir_types_operations(2026)
        self.assertEqual(types[1], "OUVERTURE")
        self.assertEqual(types[2], "COURANTE")
        self.assertEqual(types[3], "CLOTURE")

    def test_chargement_configs_xml_compte_resultat_et_bilan(self):
        """Les fichiers XML du Compte de Résultat et du Bilan doivent être valides et complets."""
        cfg_cr = charger_config_etat_xml(CONFIG_COMPTE_RESULTAT_PATH)
        self.assertEqual(cfg_cr["id"], "analyse_compte_resultat")
        ids_cr = [e["id"] for e in cfg_cr["elements"]]
        for attendu in (
            "prod_traitements",
            "total_produits_expl",
            "total_charges_expl",
            "resultat_exploitation",
            "resultat_financier",
            "resultat_exceptionnel",
            "total_produits",
            "total_charges",
            "resultat_net",
        ):
            self.assertIn(attendu, ids_cr)
        self.assertEqual(cfg_cr["perimetre_controle"]["total_cible"], "resultat_net")

        cfg_bil = charger_config_etat_xml(CONFIG_BILAN_PATH)
        self.assertEqual(cfg_bil["id"], "analyse_bilan")
        ids_bil = [e["id"] for e in cfg_bil["elements"]]
        for attendu in (
            "immo_corp_brut",
            "amort_immo",
            "immo_corp_net",
            "immo_fin",
            "total_actif_immo",
            "total_actif_circulant",
            "total_actif",
            "capital_reserves",
            "report_a_nouveau",
            "resultat_exercice",
            "total_capitaux_propres",
            "provisions",
            "total_dettes",
            "total_passif",
        ):
            self.assertIn(attendu, ids_bil)
        self.assertEqual(cfg_bil["perimetre_controle"]["total_cible"], "total_actif")
        self.assertEqual(cfg_bil["perimetre_controle"]["total_reference"], "total_passif")

    def test_compte_resultat_et_bilan_complets_et_boucles(self):
        """Scénario complet en partie double : Compte de Résultat et Bilan bouclés à 0,00 €."""
        comptes = [
            ("10100", "Patrimoine initial"),
            ("11000", "RAN Créditeur"),
            ("12000", "Résultat bénéfice"),
            ("15110", "Provisions pour investissement"),
            ("16411", "Emprunt immobilier ALPAF"),
            ("21830", "Matériel Hitech"),
            ("27110", "Epargne de précaution"),
            ("28183", "Amortissement Hitech"),
            ("40110", "Dettes fournisseur"),
            ("41110", "Créances client"),
            ("45510", "CCA Romain"),
            ("48600", "Charges constatées d'avance"),
            ("48700", "Produits constatés d'avance"),
            ("50310", "VMP CTO"),
            ("51210", "CCJ BNP"),
            ("51710", "Epargne charges futures"),
            ("53010", "Caisse"),
            ("59000", "Dépréciation comptes financiers"),
            ("60610", "Alimentaire"),
            ("64110", "Santé"),
            ("66100", "Intérêts d'emprunts"),
            ("67810", "Frais pro hébergement"),
            ("68100", "Dotations amortissements"),
            ("68600", "Dotations financières"),
            ("69100", "Cadeaux payés"),
            ("70100", "Salaire"),
            ("74100", "Remboursement frais médicaux"),
            ("76100", "Intérêts perçus"),
            ("77810", "Remboursement frais pro"),
            ("78110", "Reprise amortissements"),
            ("79110", "Cadeaux reçus"),
        ]
        for cid, lib in comptes:
            self.inserer_compte_test(cid, lib)

        # 1. Bilan d'ouverture [AN] équilibré (Actif = 5500, Passif = 5500)
        self._inserer_operation_complete(
            "01/01/2026",
            "Bilan d'ouverture 2026",
            [
                ("21830", 2000.0, 0.0),
                ("28183", 0.0, 400.0),
                ("27110", 1500.0, 0.0),
                ("50310", 500.0, 0.0),
                ("51210", 1600.0, 0.0),
                ("51710", 250.0, 0.0),
                ("53010", 50.0, 0.0),
                ("10100", 0.0, 3500.0),
                ("11000", 0.0, 500.0),
                ("15110", 0.0, 300.0),
                ("16411", 0.0, 1200.0),
            ],
            type_op="OUVERTURE",
        )

        # 2. Opérations de janvier (Exploitation + Financier + Exceptionnel/Frais Pro)
        self._inserer_operation_complete(
            "10/01/2026",
            "Salaire + Remb médical + Cadeau reçu",
            [
                ("51210", 3350.0, 0.0),
                ("70100", 0.0, 3000.0),
                ("74100", 0.0, 200.0),
                ("79110", 0.0, 150.0),
            ],
        )
        self._inserer_operation_complete(
            "15/01/2026",
            "Charges courantes (Alimentaire, Santé, Cadeau, CCA)",
            [
                ("60610", 600.0, 0.0),
                ("64110", 250.0, 0.0),
                ("69100", 100.0, 0.0),
                ("48600", 150.0, 0.0),
                ("51210", 0.0, 900.0),
                ("40110", 0.0, 200.0),
            ],
        )
        self._inserer_operation_complete(
            "20/01/2026",
            "Échéance emprunt (capital + intérêts) & intérêts livret",
            [
                ("16411", 200.0, 0.0),
                ("66100", 50.0, 0.0),
                ("51210", 0.0, 250.0),
            ],
        )
        self._inserer_operation_complete(
            "22/01/2026",
            "Intérêts perçus sur placement",
            [("51210", 80.0, 0.0), ("76100", 0.0, 80.0)],
        )
        self._inserer_operation_complete(
            "25/01/2026",
            "Frais pro avancés + remboursement",
            [
                ("67810", 180.0, 0.0),
                ("51210", 0.0, 180.0),
                ("41110", 180.0, 0.0),
                ("77810", 0.0, 180.0),
            ],
        )

        # 3. Opération de février : amortissement + dépréciation VMP + PCA + CCA
        self._inserer_operation_complete(
            "15/02/2026",
            "Dotations amortissement & dépréciation VMP",
            [
                ("68100", 300.0, 0.0),
                ("28183", 0.0, 300.0),
                ("68600", 40.0, 0.0),
                ("59000", 0.0, 40.0),
            ],
        )
        self._inserer_operation_complete(
            "20/02/2026",
            "Apport CCA + PCA",
            [
                ("51210", 500.0, 0.0),
                ("45510", 0.0, 400.0),
                ("48700", 0.0, 100.0),
            ],
        )

        # 4. Écriture de clôture factice (doit être ignorée par CR et Bilan)
        self._inserer_operation_complete(
            "31/12/2026",
            "Détermination du résultat de l'exercice 2026",
            [("70100", 3000.0, 0.0), ("12000", 0.0, 3000.0)],
            type_op="CLOTURE",
        )

        # --- Vérification COMPTE DE RÉSULTAT annuel ---
        cr = calculer_compte_resultat(annee=2026)
        v_cr = cr["valeurs"]
        self.assertEqual(v_cr["total_produits_expl"], Decimal("3350.00"))
        self.assertEqual(v_cr["total_charges_expl"], Decimal("1250.00"))
        self.assertEqual(v_cr["resultat_exploitation"], Decimal("2100.00"))
        self.assertEqual(v_cr["prod_financiers"], Decimal("80.00"))
        self.assertEqual(v_cr["chg_financieres"], Decimal("90.00"))
        self.assertEqual(v_cr["resultat_financier"], Decimal("-10.00"))
        self.assertEqual(v_cr["resultat_exceptionnel"], Decimal("0.00"))
        self.assertEqual(v_cr["resultat_net"], Decimal("2090.00"))
        self.assertTrue(cr["controle"]["est_boucle"])
        self.assertEqual(cr["controle"]["ecart"], Decimal("0.00"))

        # --- Vérification BILAN annuel (avant ou après clôture : Actif == Passif) ---
        bil = calculer_bilan(annee=2026)
        v_b = bil["valeurs"]
        # Actif immo : 2000 - (400 + 300) = 1300 net + 1500 épargne = 2800
        self.assertEqual(v_b["immo_corp_net"], Decimal("1300.00"))
        self.assertEqual(v_b["total_actif_immo"], Decimal("2800.00"))
        # Résultat de l'exercice calculé au Passif = exactement 2090.00 €
        self.assertEqual(v_b["resultat_exercice"], Decimal("2090.00"))
        # Bouclage exact TOTAL ACTIF == TOTAL PASSIF
        self.assertEqual(v_b["total_actif"], v_b["total_passif"])
        self.assertTrue(bil["controle"]["est_boucle"])
        self.assertEqual(bil["controle"]["ecart"], Decimal("0.00"))

        # --- Vérification BILAN & CR sur Janvier uniquement (sous-période) ---
        d_deb, d_fin, _ = obtenir_bornes_periode(2026, "MOIS", 1)
        cr_jan = calculer_compte_resultat(annee=2026, date_debut=d_deb, date_fin=d_fin)
        bil_jan = calculer_bilan(annee=2026, date_debut=d_deb, date_fin=d_fin)
        # Sans les dotations de février (300 + 40 = 340), résultat janvier = 2090 + 340 = 2430
        self.assertEqual(cr_jan["valeurs"]["resultat_net"], Decimal("2430.00"))
        self.assertTrue(cr_jan["controle"]["est_boucle"])
        self.assertEqual(bil_jan["valeurs"]["resultat_exercice"], Decimal("2430.00"))
        self.assertTrue(bil_jan["controle"]["est_boucle"])
        self.assertEqual(bil_jan["controle"]["ecart"], Decimal("0.00"))
